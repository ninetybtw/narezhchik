"""HTTP-сервер и API."""
import base64
import hmac
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote, urlparse

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import banners, captions, config, db, jobs, media, render, rules, tasks, transcribe
from .publish import PLATFORMS, PublishError, instagram

LOCAL = {"127.0.0.1", "localhost", "::1"}
SECRET_KEYS = ("google_client_id", "google_client_secret", "tiktok_client_key", "tiktok_client_secret", "fb_app_id",
               "fb_app_secret")
_oauth: dict[str, dict] = {}


@asynccontextmanager
async def lifespan(_):
    if config.HOST not in LOCAL and not config.PASSWORD:
        raise RuntimeError("Чтобы открыть программу в сеть, задай пароль в NAREZCHIK_PASSWORD")
    db.connect()
    config.ffmpeg()  # до фоновых потоков: может поменять PATH
    jobs.start(tasks.scheduler)
    yield


app = FastAPI(title="Нарезчик", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(req: Request, call_next):
    """Чужой сайт в браузере не должен управлять программой, запущенной на компьютере."""
    host = urlparse(f"//{req.headers.get('host', '')}").hostname
    if config.HOST in LOCAL and host not in LOCAL:
        return JSONResponse({"detail": "Неверный адрес"}, 403)
    origin = req.headers.get("origin")
    if req.method not in ("GET", "HEAD") and origin and urlparse(origin).netloc != req.headers.get("host"):
        return JSONResponse({"detail": "Запрос с чужого сайта"}, 403)
    if config.PASSWORD:
        try:
            given = base64.b64decode(req.headers.get("authorization", "").removeprefix("Basic ")).split(b":", 1)[1]
        except (ValueError, IndexError):
            given = b""
        if not hmac.compare_digest(given, config.PASSWORD.encode()):
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Narezchik"'})
    return await call_next(req)


@app.exception_handler(PublishError)
@app.exception_handler(media.MediaError)
async def friendly(_, e):
    return JSONResponse({"detail": str(e)}, 400)


def need(table: str, id: str) -> dict:
    d = db.get(table, id)
    if not d:
        raise HTTPException(404, "Не найдено")
    return d


async def save_body(req: Request, path: Path) -> None:
    try:
        with open(path, "wb") as f:
            async for part in req.stream():
                f.write(part)
        if not path.stat().st_size:
            raise HTTPException(400, "Файл пустой")
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def split_name(name: str, allowed: set[str]) -> tuple[str, str]:
    p = Path(unquote(name).replace("\\", "/"))
    if p.suffix.lower() not in allowed:
        raise HTTPException(400, f"Формат {p.suffix or 'без расширения'} не поддерживается. Подойдут: {', '.join(sorted(allowed))}")
    return p.stem[:120], p.suffix.lower()


# ---------- исходники ----------
@app.get("/api/sources")
def sources():
    keys = ("id", "title", "status", "error", "duration", "width", "height", "has_audio", "transcript", "transcript_error",
            "url", "created")
    counts: dict[str, int] = {}
    for c in db.all("clips"):
        counts[c["source_id"]] = counts.get(c["source_id"], 0) + 1
    return [{**{k: s.get(k) for k in keys}, "clips": counts.get(s["id"], 0)} for s in db.all("sources")][::-1]


@app.put("/api/sources/upload")
async def upload_source(req: Request, name: str, transcribe: bool = False):
    title, ext = split_name(name, media.VIDEO_EXT - {".gif"})
    s = db.insert("sources", {"title": title, "status": "uploading", "file": f"source{ext}", "want_text": transcribe})
    folder = tasks.src_dir(s["id"])
    folder.mkdir(parents=True)
    try:
        await save_body(req, folder / s["file"])
    except BaseException:
        db.delete("sources", s["id"])
        shutil.rmtree(folder, ignore_errors=True)
        raise
    db.update("sources", s["id"], status="queued")
    jobs.add("analyze", s["id"], title, transcribe=transcribe)
    return db.get("sources", s["id"])


@app.post("/api/sources/url")
def url_source(body: dict = Body()):
    url = str(body.get("url") or "").strip()
    if urlparse(url).scheme not in ("http", "https"):
        raise HTTPException(400, "Вставь ссылку, которая начинается с https://")
    a, b = body.get("from"), body.get("to")
    if a is not None and b is not None and b <= a:
        raise HTTPException(400, "Конец фрагмента должен быть позже начала")
    s = db.insert("sources", {"title": url, "url": url, "status": "queued", "cut_from": a, "cut_to": b,
                              "want_text": bool(body.get("transcribe"))})
    tasks.src_dir(s["id"]).mkdir(parents=True)
    jobs.add("download", s["id"], url, transcribe=bool(body.get("transcribe")))
    return s


@app.post("/api/sources/{id}/retry")
def retry_source(id: str):
    """Повторяет неудавшийся импорт. Недокачанный файл остаётся в папке, и загрузка идёт с того же места."""
    s = need("sources", id)
    if not db.claim("sources", id, "error", "queued"):
        raise HTTPException(409, "Это видео уже обрабатывается")
    db.update("sources", id, error=None)
    kind = "analyze" if s.get("file") else "download"
    jobs.add(kind, id, s["title"], transcribe=bool(s.get("want_text")))


@app.get("/api/sources/{id}")
def source(id: str):
    s = need("sources", id)
    return {**s, "wave": wave_of(id, 0, s.get("duration") or 0), "clips": db.all("clips", source_id=id)}


def wave_of(id: str, a: float, b: float, points: int = 1200) -> list[float]:
    """Громкость 0..1 на участке a–b секунд для рисования дорожки."""
    x = tasks.loudness_of(id)[max(0, int(a / media.HOP)): max(0, int(b / media.HOP)) + 1]
    if not len(x):
        return []
    step = max(1, len(x) // points)
    cut = x[: len(x) // step * step].reshape(-1, step).max(axis=1)
    return [round(float(min(1, max(0, (v + 50) / 45))), 2) for v in cut]


@app.get("/api/sources/{id}/wave")
def wave(id: str, a: float, b: float):
    need("sources", id)
    return wave_of(id, a, b)


@app.delete("/api/sources/{id}")
def delete_source(id: str):
    need("sources", id)
    for c in db.all("clips", source_id=id):
        delete_clip(c["id"])
    jobs.cancel_ref(id)
    db.delete("sources", id)
    shutil.rmtree(tasks.src_dir(id), ignore_errors=True)


@app.post("/api/sources/{id}/transcribe")
def start_transcribe(id: str):
    s = need("sources", id)
    if s.get("transcript") != "running":
        db.update("sources", id, transcript="running")
        jobs.add("transcribe", id, s["title"])


@app.post("/api/sources/{id}/moments")
def moments(id: str, body: dict = Body()):
    s = need("sources", id)
    lo = max(5, min(170, float(body.get("min_len", 20))))
    hi = max(lo, min(180, float(body.get("max_len", 45))))
    found = tasks.find(id, s["duration"], max(1, min(40, int(body.get("count", 10)))), lo, hi)
    db.update("sources", id, moments=found)
    return found


@app.get("/media/source/{id}")
def source_media(id: str):
    s = need("sources", id)
    return FileResponse(tasks.src_dir(id) / (s.get("preview") or s["file"]))


@app.get("/media/poster/{id}")
def source_poster(id: str):
    p = tasks.src_dir(need("sources", id)["id"]) / "poster.jpg"
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


# ---------- ролики ----------
def clean_range(s: dict, start, end) -> tuple[float, float]:
    start = max(0.0, float(start))
    end = min(float(s["duration"]), float(end))
    if end - start < 1:
        raise HTTPException(400, "Ролик должен длиться хотя бы секунду")
    return round(start, 3), round(end, 3)


@app.post("/api/sources/{id}/clips")
def make_clips(id: str, body: dict = Body()):
    s = need("sources", id)
    if s["status"] != "ready":
        raise HTTPException(400, "Видео ещё обрабатывается")
    settings = render.merge(render.DEFAULTS, body.get("settings"))
    settings["captions"]["chunks"] = None
    n = len(db.all("clips", source_id=id))
    out = []
    for i, m in enumerate(body["moments"]):
        a, b = clean_range(s, m["start"], m["end"])
        out.append(db.insert("clips", {"source_id": id, "title": f"Ролик {n + i + 1}", "start": a, "end": b,
                                       "settings": settings, "status": "draft", "description": ""}))
    return out


@app.get("/api/clips")
def clips():
    titles = {s["id"]: s["title"] for s in db.all("sources")}
    out = []
    for c in db.all("clips"):
        p = rules.BY_ID.get(c["settings"].get("profile")) or {}
        out.append({**{k: c.get(k) for k in ("id", "source_id", "title", "description", "start", "end", "status", "error",
                                             "rendered_at", "size")},
                    "source_title": titles.get(c["source_id"]), "duration": render.out_duration(c), "profile": p.get("name"),
                    "desc_start": p.get("desc_start"), "desc_end": p.get("desc_end"),
                    "has_banner": bool(c["settings"].get("banner", {}).get("id"))})
    return out[::-1]


@app.patch("/api/clips/{id}")
def patch_clip(id: str, body: dict = Body()):
    c = need("clips", id)
    ch = {k: str(body[k])[:5000] for k in ("title", "description") if k in body}
    if "start" in body or "end" in body:
        ch["start"], ch["end"] = clean_range(need("sources", c["source_id"]), body.get("start", c["start"]),
                                             body.get("end", c["end"]))
    if "settings" in body:
        ch["settings"] = render.merge(render.DEFAULTS, body["settings"])
    look = any(k in ch and ch[k] != c[k] for k in ("start", "end", "settings"))
    if look and c["status"] in ("queued", "rendering"):
        raise HTTPException(409, "Ролик сейчас собирается. Дождись конца или отмени сборку")
    if look and c["status"] in ("done", "error"):
        ch["status"], ch["error"] = "draft", None  # готовый файл больше не соответствует настройкам
    return db.update("clips", id, **ch)


@app.delete("/api/clips/{id}")
def delete_clip(id: str):
    need("clips", id)
    jobs.cancel_ref(id)
    for p in db.all("posts", clip_id=id):
        if p["status"] in ("scheduled", "missed"):
            db.delete("posts", p["id"])
    db.delete("clips", id)
    try:
        tasks.clip_file(id).unlink(missing_ok=True)
    except PermissionError:
        pass  # Windows держит файл, пока он открыт в плеере


@app.post("/api/clips/{id}/apply-style")
def apply_style(id: str):
    """Копирует оформление на остальные ролики этого исходника; тексты и тайминги у каждого свои."""
    c = need("clips", id)
    n = 0
    for o in db.all("clips", source_id=c["source_id"]):
        if o["id"] == id or o["status"] in ("queued", "rendering"):
            continue
        st = render.merge(render.DEFAULTS, c["settings"])
        own = render.merge(render.DEFAULTS, o["settings"])
        st["captions"]["chunks"], st["hook"]["text"] = own["captions"]["chunks"], own["hook"]["text"]
        db.update("clips", o["id"], settings=st, status="draft", error=None)
        n += 1
    return {"count": n}


@app.get("/api/clips/{id}/captions")
def clip_captions(id: str):
    return tasks.clip_chunks(need("clips", id))


@app.put("/api/clips/{id}/captions")
def edit_captions(id: str, body: dict = Body()):
    """texts: новые тексты строк в том же порядке; пустая строка убирает фразу. null — вернуть как распознано."""
    c = need("clips", id)
    if c["status"] in ("queued", "rendering"):
        raise HTTPException(409, "Ролик сейчас собирается")
    st = render.merge(render.DEFAULTS, c["settings"])
    if body.get("texts") is None:
        st["captions"]["chunks"] = None
    else:
        old = tasks.clip_chunks(c)
        if len(old) != len(body["texts"]):
            raise HTTPException(409, "Субтитры изменились, открой ролик заново")
        st["captions"]["chunks"] = [o if o["text"] == t.strip() else captions.retext(o, t) for o, t in zip(old, body["texts"])]
    db.update("clips", id, settings=st, status="draft")
    return tasks.clip_chunks(db.get("clips", id))


@app.post("/api/check")
def check(body: dict = Body()):
    st = render.merge(render.DEFAULTS, body.get("settings"))
    b = db.get("banners", st["banner"]["id"]) if st["banner"]["id"] else None
    dur = render.out_duration({"start": float(body["start"]), "end": float(body["end"]), "settings": st})
    return {"checks": rules.check(st, dur, b), "windows": banners.windows(st["banner"], dur, b), "duration": dur}


@app.post("/api/render")
def start_render(body: dict = Body()):
    n = 0
    for id in body["ids"]:
        c = need("clips", id)
        if db.claim("clips", id, c["status"], "queued") if c["status"] in ("draft", "error", "done") else False:
            jobs.add("render", id, c["title"])
            n += 1
    return {"count": n}


def ready_file(id: str) -> tuple[dict, Path]:
    c = need("clips", id)
    p = tasks.clip_file(id)
    if c["status"] != "done" or not p.exists():
        raise HTTPException(404, "Ролик ещё не собран")
    return c, p


@app.get("/media/clip/{id}")
def clip_media(id: str):
    return FileResponse(ready_file(id)[1], media_type="video/mp4", headers={"Cache-Control": "no-cache"})


@app.get("/media/clip/{id}/download")
def clip_download(id: str):
    c, p = ready_file(id)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", c["title"]).strip()[:80] or "clip"
    return FileResponse(p, filename=f"{name}.mp4", media_type="video/mp4")


# ---------- баннеры и шаблоны ----------
@app.get("/api/banners")
def banner_list():
    return db.all("banners")[::-1]


@app.put("/api/banners/upload")
async def upload_banner(req: Request, name: str):
    title, ext = split_name(name, media.IMAGE_EXT | media.VIDEO_EXT)
    file = f"{secrets.token_hex(6)}{ext}"
    path = config.BANNERS / file
    await save_body(req, path)
    try:
        info = media.probe(path)
        if not info["width"] or not info["height"]:
            raise media.MediaError("Не удалось определить размер баннера")
        kind = "image" if ext in media.IMAGE_EXT else "video"
        if ext == ".gif" and info["duration"] < 0.1:
            kind = "image"
        preview = file
        if kind == "video" and ext != ".gif" and not info["alpha"]:
            preview = media.make_preview(path, info, path.with_suffix(".preview.mp4")).name
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return db.insert("banners", {"name": title, "file": file, "preview": preview, "kind": kind, "gif": ext == ".gif",
                                 "width": info["width"], "height": info["height"],
                                 "duration": info["duration"] if kind == "video" else 0, "vcodec": info["vcodec"],
                                 "alpha": info["alpha"], "has_audio": bool(info["acodec"])})


@app.patch("/api/banners/{id}")
def rename_banner(id: str, body: dict = Body()):
    need("banners", id)
    return db.update("banners", id, name=str(body["name"])[:120])


@app.delete("/api/banners/{id}")
def delete_banner(id: str):
    b = need("banners", id)
    used = [c for c in db.all("clips") if c["settings"].get("banner", {}).get("id") == id and c["status"] in ("queued", "rendering")]
    if used:
        raise HTTPException(409, "Баннер сейчас в сборке. Дождись конца")
    db.delete("banners", id)
    for f in {b["file"], b["preview"]}:
        (config.BANNERS / f).unlink(missing_ok=True)


@app.get("/media/banner/{id}")
def banner_media(id: str):
    return FileResponse(config.BANNERS / need("banners", id)["preview"])


@app.get("/api/templates")
def template_list():
    return db.all("templates")


@app.post("/api/templates")
def save_template(body: dict = Body()):
    st = render.merge(render.DEFAULTS, body["settings"])
    st["captions"]["chunks"], st["hook"]["text"] = None, ""
    return db.insert("templates", {"name": str(body["name"]).strip()[:80] or "Без названия", "settings": st})


@app.delete("/api/templates/{id}")
def delete_template(id: str):
    db.delete("templates", id)


# ---------- настройки и аккаунты ----------
@app.get("/api/meta")
def meta():
    return {"profiles": rules.PROFILES, "defaults": render.DEFAULTS, "models": transcribe.MODELS, "safe": rules.SAFE,
            "model": db.setting("whisper_model", "small"), "language": db.setting("language", "ru"),
            "keys": {k: bool(db.setting(k)) for k in SECRET_KEYS}, "redirects": {p: redirect_uri(p) for p in ("yt", "tt")}}


@app.post("/api/settings")
def save_settings(body: dict = Body()):
    for k in SECRET_KEYS:
        if str(body.get(k) or "").strip():
            db.set_setting(k, str(body[k]).strip())
    if body.get("whisper_model") in transcribe.MODELS:
        db.set_setting("whisper_model", body["whisper_model"])
    if body.get("language") in ("ru", "en", ""):
        db.set_setting("language", body["language"])
    return meta()


def redirect_uri(platform: str) -> str:
    return f"http://127.0.0.1:{config.PORT}/oauth/{platform}"


def public_account(a: dict) -> dict:
    return {k: a.get(k) for k in ("id", "platform", "name", "footer", "created")}


def save_account(a: dict) -> dict:
    for old in db.all("accounts", platform=a["platform"], external_id=a["external_id"]):
        return db.update("accounts", old["id"], name=a["name"], tokens={**old["tokens"], **a["tokens"]})
    return db.insert("accounts", {**a, "footer": ""})


@app.get("/api/accounts")
def accounts():
    return [public_account(a) for a in db.all("accounts")]


@app.patch("/api/accounts/{id}")
def patch_account(id: str, body: dict = Body()):
    need("accounts", id)
    return public_account(db.update("accounts", id, footer=str(body.get("footer", ""))[:1000]))


@app.delete("/api/accounts/{id}")
def delete_account(id: str):
    need("accounts", id)
    for p in db.all("posts", account_id=id):
        if p["status"] in ("scheduled", "missed"):
            db.update("posts", p["id"], status="cancelled", error="Аккаунт отключён")
    db.delete("accounts", id)


@app.post("/api/accounts/instagram")
def connect_instagram(body: dict = Body()):
    return [public_account(save_account(a)) for a in instagram.connect_token(str(body.get("token") or ""))]


@app.get("/oauth/{platform}/start")
def oauth_start(platform: str):
    if platform not in ("yt", "tt"):
        raise HTTPException(404)
    for k in [k for k, v in _oauth.items() if v["t"] < time.time() - 900]:
        _oauth.pop(k, None)
    state = secrets.token_urlsafe(24)
    url, verifier = PLATFORMS[platform].auth_url(redirect_uri(platform), state)
    _oauth[state] = {"platform": platform, "verifier": verifier, "t": time.time()}
    return RedirectResponse(url)


@app.get("/oauth/{platform}")
def oauth_done(platform: str, state: str = "", code: str = "", error: str = ""):
    st = _oauth.pop(state, None)
    if not st or st["platform"] != platform or st["t"] < time.time() - 900:
        return page("Ссылка входа устарела. Вернись в Нарезчик и нажми «Подключить» ещё раз.", 400)
    if error or not code:
        return page("Доступ не выдан. Аккаунт не подключён.", 400)
    try:
        for a in PLATFORMS[platform].connect(code, redirect_uri(platform), st["verifier"]):
            save_account(a)
    except PublishError as e:
        return page(str(e), 400)
    return RedirectResponse(f"http://127.0.0.1:{config.PORT}/#/settings")


def page(text: str, code: int) -> HTMLResponse:
    from html import escape

    return HTMLResponse(f'<!doctype html><meta charset=utf-8><title>Нарезчик</title><body style="font:18px/1.5 sans-serif;'
                        f'max-width:36em;margin:15vh auto;padding:0 1em"><p>{escape(text)}<p><a href="/#/settings">'
                        f'Вернуться в настройки</a>', code)


# ---------- публикации ----------
@app.get("/api/posts")
def posts():
    acc = {a["id"]: public_account(a) for a in db.all("accounts")}
    cl = {c["id"]: c for c in db.all("clips")}
    out = []
    for p in db.all("posts"):
        prof = rules.BY_ID.get(p.get("profile")) or {}
        days = prof.get("submit_days")
        live = p.get("live_at") or p.get("published_at")
        out.append({**p, "account": acc.get(p["account_id"]) or {"platform": p.get("platform"), "name": p.get("account_name")},
                    "clip_title": (cl.get(p["clip_id"]) or {}).get("title"), "advertiser": prof.get("name"),
                    "submit_by": live + days * 86400 if days and live and p["status"] == "published" else None})
    return out[::-1]


@app.post("/api/posts")
def create_posts(body: dict = Body()):
    """items: [{clip_id, account_id, title, description, privacy, paid, scheduled_at|null}]"""
    items, now, checked = body["items"], time.time(), []
    for it in items:
        clip, _ = ready_file(it["clip_id"])
        acc = need("accounts", it["account_id"])
        if acc["platform"] == "yt" and it.get("privacy") not in ("public", "unlisted", "private"):
            raise HTTPException(400, "Выбери, кому виден ролик на YouTube")
        if acc["platform"] == "yt" and not str(it.get("title") or "").strip():
            raise HTTPException(400, "Для YouTube нужно название")
        when = it.get("scheduled_at")
        if when is not None and float(when) < now - 60:
            raise HTTPException(400, "Время публикации уже прошло")
        checked.append((it, clip, acc))
    out = []
    for it, clip, acc in checked:
        when = float(it["scheduled_at"]) if it.get("scheduled_at") else None
        # YouTube сам выпустит ролик по расписанию, поэтому публичный отправляем сразу
        remote = acc["platform"] == "yt" and when and it["privacy"] == "public"
        p = db.insert("posts", {
            "clip_id": clip["id"], "account_id": acc["id"], "platform": acc["platform"], "account_name": acc["name"],
            "title": str(it.get("title") or "")[:300], "description": str(it.get("description") or "")[:5000],
            "privacy": it.get("privacy"), "paid": bool(it.get("paid")), "scheduled_at": when,
            "live_at": when if remote else None, "profile": clip["settings"].get("profile"), "status": "scheduled"})
        if remote or not when:
            tasks.enqueue_post(p)
        out.append(p["id"])
    return out


@app.post("/api/posts/{id}/retry")
def retry_post(id: str):
    p = need("posts", id)
    for frm in ("error", "missed", "cancelled"):
        if db.claim("posts", id, frm, "scheduled"):
            tasks.enqueue_post(db.update("posts", id, error=None))
            return
    raise HTTPException(409, f"Эту публикацию нельзя повторить: {p['status']}")


@app.delete("/api/posts/{id}")
def delete_post(id: str):
    p = need("posts", id)
    if p["status"] in ("queued", "publishing"):
        raise HTTPException(409, "Ролик уже отправляется")
    db.delete("posts", id)


# ---------- задачи ----------
@app.get("/api/jobs")
def job_list():
    return jobs.listing()


@app.post("/api/jobs/{id}/cancel")
def cancel_job(id: str):
    if need("jobs", id)["kind"] == "publish" and db.get("jobs", id)["status"] == "running":
        raise HTTPException(409, "Отправку уже не остановить: ролик может выйти")
    jobs.cancel(id)


@app.get("/")
def index():
    return FileResponse(config.STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=config.STATIC), name="static")
