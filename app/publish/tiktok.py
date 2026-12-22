"""TikTok Content Posting API: отправка в черновики приложения.

Прямую публикацию не делаем намеренно: пока приложение не прошло аудит TikTok, она разрешена
только «для себя». Черновик автор открывает в телефоне и публикует с любой видимостью.
"""
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx

from .. import db
from .common import PublishError, client, fresh_token, need_setting, read_at

API = "https://open.tiktokapis.com/v2"
MB = 1_000_000
POLL = 5

ERRORS = {
    "spam_risk_too_many_pending_share": "В TikTok уже 5 неопубликованных черновиков за сутки. Опубликуй их в приложении",
    "scope_not_authorized": "Нет права video.upload. Подключи аккаунт заново и разреши загрузку",
    "access_token_invalid": "Доступ к TikTok истёк. Подключи аккаунт заново",
    "rate_limit_exceeded": "Слишком часто. Подожди минуту",
}


def auth_url(redirect: str, state: str) -> tuple[str, str]:
    key, _ = need_setting("tiktok_client_key", "tiktok_client_secret")
    verifier = secrets.token_urlsafe(48)
    q = {"client_key": key, "response_type": "code", "scope": "user.info.basic,video.upload" + (",video.list" if db.setting("tt_stats") else ""), "redirect_uri": redirect,
         "state": state, "code_challenge_method": "S256",
         # у TikTok для компьютера challenge — hex, а не base64url, как в стандарте
         "code_challenge": hashlib.sha256(verifier.encode()).hexdigest()}
    return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode(q), verifier


def _token(data: dict) -> dict:
    key, secret = need_setting("tiktok_client_key", "tiktok_client_secret")
    with client() as c:
        j = c.post(f"{API}/oauth/token/", data={"client_key": key, "client_secret": secret, **data}).json()
    if not j.get("access_token"):
        raise PublishError(f"TikTok: {j.get('error_description') or j.get('error') or 'не выдал доступ'}")
    return {"access_token": j["access_token"], "refresh_token": j["refresh_token"],
            "expires_at": time.time() + j.get("expires_in", 7200), "open_id": j.get("open_id")}


def connect(code: str, redirect: str, verifier: str) -> list[dict]:
    t = _token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier})
    with client() as c:
        u = _data(c.get(f"{API}/user/info/", params={"fields": "open_id,display_name"},
                        headers={"Authorization": f"Bearer {t['access_token']}"}))["user"]
    return [{"platform": "tt", "external_id": u["open_id"], "name": u.get("display_name") or "TikTok", "tokens": t}]


def _data(r: httpx.Response) -> dict:
    try:
        j = r.json()
    except ValueError:
        raise PublishError(f"TikTok ответил кодом {r.status_code}") from None
    e = j.get("error") or {}
    if e.get("code") not in (None, "ok"):
        raise PublishError(ERRORS.get(e["code"]) or f"TikTok: {e.get('message') or e['code']}")
    return j.get("data") or {}


def chunks(size: int) -> tuple[int, int]:
    """(размер части, число частей): до 64 МБ одним куском, иначе по 32 МБ, остаток уходит в последнюю."""
    if size <= 64 * MB:
        return size, 1
    return 32 * MB, size // (32 * MB)


def _refresh(t: dict) -> dict:
    return _token({"grant_type": "refresh_token", "refresh_token": t["refresh_token"]})


def stats(account: dict, posts: list[dict]) -> dict:
    """Сначала узнаём, какие черновики уже опубликованы, потом спрашиваем их просмотры."""
    auth, out = {"Authorization": f"Bearer {fresh_token(account, _refresh)}"}, {}
    with client() as c:
        for p in [p for p in posts if not p.get("video_id") and p.get("remote_id")][:20]:  # не больше 30 запросов в минуту
            d = _data(c.post(f"{API}/post/publish/status/fetch/", headers=auth, json={"publish_id": p["remote_id"]}))
            got = d.get("publicaly_available_post_id") or []  # так, с опечаткой, поле называется в самом TikTok
            if got:
                p["video_id"] = str(got[0])
                out[p["id"]] = {"video_id": p["video_id"], "status": "published", "published_at": p.get("published_at") or time.time()}
        ids = {p["video_id"]: p["id"] for p in posts if p.get("video_id")}
        if ids and db.setting("tt_stats"):
            keys = list(ids)
            for i in range(0, len(keys), 20):
                d = _data(c.post(f"{API}/video/query/", params={"fields": "id,view_count,like_count,comment_count,share_count,share_url"}, headers=auth,
                                 json={"filters": {"video_ids": keys[i:i + 20]}}))
                for v in d.get("videos") or []:
                    if str(v["id"]) in ids:
                        x = {"views": v.get("view_count"), "likes": v.get("like_count"), "comments": v.get("comment_count"), "shares": v.get("share_count"), "url": v.get("share_url")}
                        out.setdefault(ids[str(v["id"])], {}).update({k: n for k, n in x.items() if n is not None})
    return out


def publish(account: dict, path, post: dict, progress) -> dict:
    token = fresh_token(account, _refresh)
    auth = {"Authorization": f"Bearer {token}"}
    size = path.stat().st_size
    step, count = chunks(size)
    with client() as c:
        d = _data(c.post(f"{API}/post/publish/inbox/video/init/", headers=auth, json={"source_info": {
            "source": "FILE_UPLOAD", "video_size": size, "chunk_size": step, "total_chunk_count": count}}))
        for i in range(count):
            a = i * step
            b = size if i == count - 1 else a + step
            for attempt in range(4):
                try:
                    r = c.put(d["upload_url"], content=read_at(path, a, b - a), headers={
                        "Content-Type": "video/mp4", "Content-Range": f"bytes {a}-{b - 1}/{size}"})
                except httpx.TransportError:
                    r = None
                if r is not None and r.status_code < 500:
                    break
                time.sleep(2 ** attempt)
            if r is None or r.status_code not in (200, 201, 206):
                raise PublishError(f"TikTok не принял файл ({r.status_code if r is not None else 'нет связи'})")
            progress(0.8 * (i + 1) / count)
        for _ in range(60):
            s = _data(c.post(f"{API}/post/publish/status/fetch/", headers=auth, json={"publish_id": d["publish_id"]}))
            if s.get("status") in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
                return {"status": "draft_sent", "remote_id": d["publish_id"], "url": None}
            if s.get("status") == "FAILED":
                raise PublishError(f"TikTok отклонил видео: {s.get('fail_reason')}")
            time.sleep(POLL)
    raise PublishError("TikTok обрабатывает видео дольше 5 минут. Проверь уведомления в приложении перед повтором")
