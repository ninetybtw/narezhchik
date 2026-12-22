"""Instagram Graph API через Facebook Login: только он принимает файл с компьютера, без публичной ссылки."""
import time

import httpx

from .common import PublishError, client, need_setting

V = "v27.0"
GRAPH = f"https://graph.facebook.com/{V}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{V}"
POLL = 10


def _json(r: httpx.Response) -> dict:
    try:
        j = r.json()
    except ValueError:
        raise PublishError(f"Instagram ответил кодом {r.status_code}") from None
    if r.status_code >= 400 or "error" in j:
        e = j.get("error") or {}
        if isinstance(e, dict):
            if e.get("code") == 190:
                raise PublishError("Доступ к Instagram истёк. Подключи аккаунт заново")
            raise PublishError(f"Instagram: {e.get('error_user_msg') or e.get('message') or r.status_code}")
        raise PublishError(f"Instagram: {e}")
    return j


def connect_token(user_token: str) -> list[dict]:
    """Короткий токен из Graph API Explorer → бессрочные токены страниц → аккаунты Instagram."""
    app_id, secret = need_setting("fb_app_id", "fb_app_secret")
    with client() as c:
        long = _json(c.get(f"{GRAPH}/oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret,
            "fb_exchange_token": user_token.strip()}))["access_token"]
        pages = _json(c.get(f"{GRAPH}/me/accounts", params={
            "fields": "name,access_token,instagram_business_account{id,username}", "limit": 100, "access_token": long}))
    out = [{"platform": "ig", "external_id": p["instagram_business_account"]["id"],
            "name": p["instagram_business_account"].get("username") or p["name"],
            "tokens": {"access_token": p["access_token"]}}
           for p in pages.get("data", []) if p.get("instagram_business_account")]
    if not out:
        raise PublishError("Не нашёл ни одного Instagram. Аккаунт должен быть профессиональным и привязан к странице "
                           "Facebook, а в токене нужны права pages_show_list, instagram_basic и instagram_content_publish")
    return out


def caption(post: dict) -> str:
    parts = [post.get("title") or "", post.get("description") or ""]
    return "\n\n".join(p.strip() for p in parts if p.strip())[:2200]


def publish(account: dict, path, post: dict, progress) -> dict:
    token, ig = account["tokens"]["access_token"], account["external_id"]
    size = path.stat().st_size
    if size > 300 * 1024 * 1024:
        raise PublishError("Файл больше 300 МБ — Instagram такой не примет")

    def state(c, id):
        return _json(c.get(f"{GRAPH}/{id}", params={"fields": "status_code,status", "access_token": token}))

    with client() as c:
        box = _json(c.post(f"{GRAPH}/{ig}/media", data={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption(post),
            "share_to_feed": "true", "access_token": token, **({"thumb_offset": post["cover_ms"]} if post.get("cover_ms") else {})}))["id"]
        progress(0.1)
        with open(path, "rb") as f:
            _json(c.post(f"{RUPLOAD}/{box}", content=f, headers={
                "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size), "Content-Length": str(size)}))
        progress(0.6)
        for _ in range(60):
            s = state(c, box)
            if s["status_code"] == "FINISHED":
                break
            if s["status_code"] in ("ERROR", "EXPIRED"):
                raise PublishError(f"Instagram не принял видео: {s.get('status') or s['status_code']}")
            time.sleep(POLL)
        else:
            raise PublishError("Instagram обрабатывает видео дольше 10 минут, попробуй ещё раз")
        progress(0.9)
        try:
            media_id = _json(c.post(f"{GRAPH}/{ig}/media_publish", data={"creation_id": box, "access_token": token}))["id"]
        except httpx.TransportError:
            # ответ потерялся: прежде чем говорить об ошибке, узнаём, вышел ли ролик
            time.sleep(POLL)
            if state(c, box)["status_code"] != "PUBLISHED":
                raise PublishError("Связь оборвалась при публикации. Проверь профиль перед повтором") from None
            return {"status": "published", "remote_id": None, "url": None}
        try:
            link = _json(c.get(f"{GRAPH}/{media_id}", params={"fields": "permalink", "access_token": token})).get("permalink")
        except (PublishError, httpx.TransportError):
            link = None
    return {"status": "published", "remote_id": media_id, "url": link}


def stats(account: dict, posts: list[dict]) -> dict:
    token, out, last = account["tokens"]["access_token"], {}, None
    with client() as c:
        for p in posts:
            if not p.get("video_id"):
                continue
            r = c.get(f"{GRAPH}/{p['video_id']}/insights", params={"metric": "views,likes,comments,shares,saved,ig_reels_avg_watch_time", "access_token": token})
            try:
                rows = _json(r).get("data") or []
            except PublishError as e:
                code = ((r.json().get("error") or {}).get("code") if r.headers.get("content-type", "").startswith("application/json") else None)
                if code in (10, 200, 190):  # нет права или доступ истёк: остальные ролики не спрашиваем
                    raise PublishError("Нет права на просмотры. Получи новый токен с правом instagram_manage_insights и подключи аккаунт заново"
                                       if code != 190 else str(e)) from e
                last = e  # один ролик могли удалить
                continue
            v = {x["name"]: (x.get("values") or [{}])[0].get("value") for x in rows}
            got = {k: v[n] for k, n in (("views", "views"), ("likes", "likes"), ("comments", "comments"), ("shares", "shares"), ("saves", "saved")) if v.get(n) is not None}
            if v.get("ig_reels_avg_watch_time"):
                got["watch"] = round(v["ig_reels_avg_watch_time"] / 1000, 1)  # приходит в миллисекундах
            out[p["id"]] = got
    if last and not out:
        raise last
    return out
