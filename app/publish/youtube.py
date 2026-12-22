"""YouTube Data API v3: полная автопубликация и отложенный выход на стороне YouTube."""
import base64
import hashlib
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx

from .common import PublishError, client, fresh_token, need_setting, read_at

TOKEN = "https://oauth2.googleapis.com/token"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
CHUNK = 8 * 1024 * 1024  # кратно 256 КБ — требование протокола


def auth_url(redirect: str, state: str) -> tuple[str, str]:
    cid, _ = need_setting("google_client_id", "google_client_secret")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": cid, "redirect_uri": redirect, "response_type": "code", "state": state,
         "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
         "access_type": "offline", "prompt": "consent select_account", "code_challenge": challenge,
         "code_challenge_method": "S256"}
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(q), verifier


def _token(data: dict) -> dict:
    cid, secret = need_setting("google_client_id", "google_client_secret")
    with client() as c:
        r = c.post(TOKEN, data={"client_id": cid, "client_secret": secret, **data})
    j = r.json()
    if "access_token" not in j:
        if j.get("error") == "invalid_grant":
            raise PublishError("Google отозвал доступ. Подключи канал заново")
        raise PublishError(f"Google: {j.get('error_description') or j.get('error') or r.status_code}")
    out = {"access_token": j["access_token"], "expires_at": time.time() + j.get("expires_in", 3600)}
    if j.get("refresh_token"):
        out["refresh_token"] = j["refresh_token"]
    return out


def connect(code: str, redirect: str, verifier: str) -> list[dict]:
    t = _token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier})
    with client() as c:
        r = c.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"},
                  headers={"Authorization": f"Bearer {t['access_token']}"})
    if r.status_code != 200:
        raise PublishError(_error(r))
    items = r.json().get("items") or []
    if not items:
        raise PublishError("У этого аккаунта Google нет канала YouTube")
    return [{"platform": "yt", "external_id": i["id"], "name": i["snippet"]["title"], "tokens": t} for i in items]


def _error(r: httpx.Response) -> str:
    try:
        e = r.json()["error"]
        reason = (e.get("errors") or [{}])[0].get("reason", "")
        known = {"quotaExceeded": "Дневной лимит загрузок YouTube исчерпан, попробуй завтра",
                 "uploadLimitExceeded": "Канал упёрся в суточный лимит загрузок YouTube",
                 "youtubeSignupRequired": "У аккаунта Google нет канала YouTube",
                 "accessNotConfigured": "В Google Cloud не включён YouTube Data API v3"}
        return known.get(reason) or f"YouTube: {e.get('message')}"
    except (ValueError, KeyError, TypeError):
        return f"YouTube ответил кодом {r.status_code}"


def clean(text: str, limit: int) -> str:
    return text.replace("<", "‹").replace(">", "›").strip()[:limit]


def metadata(post: dict, now: float | None = None) -> dict:
    status = {"privacyStatus": post.get("privacy") or "private", "selfDeclaredMadeForKids": False}
    when = post.get("scheduled_at")
    if when and when > (now or time.time()) + 60:
        status["privacyStatus"] = "private"  # publishAt работает только у приватных
        status["publishAt"] = datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"snippet": {"title": clean(post.get("title") or "Shorts", 100),
                        "description": clean(post.get("description") or "", 4900), "categoryId": "20",
                        **({"defaultLanguage": post["lang"]} if post.get("lang") else {}), **({"defaultAudioLanguage": post["speech"]} if post.get("speech") else {})},
            "status": status, "paidProductPlacementDetails": {"hasPaidProductPlacement": bool(post.get("paid"))}}


def _refresh(t: dict) -> dict:
    return _token({"grant_type": "refresh_token", "refresh_token": t.get("refresh_token", "")})


def publish(account: dict, path, post: dict, progress) -> dict:
    size = path.stat().st_size
    auth = {"Authorization": f"Bearer {fresh_token(account, _refresh)}"}
    meta = metadata(post)
    with client() as c:
        r = c.post(UPLOAD, params={"uploadType": "resumable", "part": "snippet,status,paidProductPlacementDetails"},
                   headers={**auth, "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"}, json=meta)
        if r.status_code != 200:
            raise PublishError(_error(r))
        url, pos, fails = r.headers["location"], 0, 0
        while True:
            try:
                if fails:  # после сбоя спрашиваем, сколько байт дошло, и продолжаем оттуда
                    time.sleep(min(60, 2 ** fails))
                    r = c.put(url, headers={**auth, "Content-Range": f"bytes */{size}"})
                else:
                    part = read_at(path, pos, CHUNK)
                    r = c.put(url, content=part, headers={
                        **auth, "Content-Type": "video/mp4", "Content-Range": f"bytes {pos}-{pos + len(part) - 1}/{size}"})
            except httpx.TransportError as e:
                fails += 1
                if fails > 6:
                    raise PublishError("Связь с YouTube обрывается, попробуй позже") from e
                continue
            if r.status_code in (200, 201):
                vid = r.json()["id"]
                return {"status": "published", "remote_id": vid, "url": f"https://youtube.com/shorts/{vid}",
                        "publish_at": meta["status"].get("publishAt")}
            if r.status_code == 308:
                got = r.headers.get("range")
                pos, fails = int(got.split("-")[1]) + 1 if got else 0, 0
                progress(pos / size)
            elif r.status_code >= 500 and fails < 6:
                fails += 1
            else:
                raise PublishError(_error(r))
