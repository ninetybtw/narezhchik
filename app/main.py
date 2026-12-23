"""HTTP-сервер и API."""
import base64
import hmac
import random
import re
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote, urlparse

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import banners, brain, brand, captions, chat, config, covers, db, desk, faces, film, fon, jobs, learn, library, live, llm, media, notify, overlays, pilot, profanity, render, rules, story, tasks, tight, transcribe
from .publish import PLATFORMS, PublishError, instagram

LOCAL = {"127.0.0.1", "localhost", "::1"}
SECRET_KEYS = ("google_client_id", "google_client_secret", "tiktok_client_key", "tiktok_client_secret", "fb_app_id",
               "fb_app_secret", "anthropic_key", "openai_key", "xai_key", "tg_token")
_oauth: dict[str, dict] = {}


def slow() -> None:
    tasks.slow_tick()
    pilot.nudge()


@asynccontextmanager
async def lifespan(_):
    if config.HOST not in LOCAL and not config.PASSWORD:
        raise RuntimeError("Чтобы открыть программу в сеть, задай пароль в NAREZCHIK_PASSWORD")
    db.connect()
    config.ffmpeg()  # до фоновых потоков: может поменять PATH
    if pilot.after not in jobs.hooks:
        jobs.hooks.append(pilot.after)
    if jobs.start(tasks.scheduler, slow):
        threading.Thread(target=notify.listen, args=(pilot.button, pilot.message), daemon=True).start()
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
@app.exception_handler(brain.BrainError)
@app.exception_handler(notify.NotifyError)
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
            "url", "created", "parent", "streamer", "live", "kind", "lang", "heard", "auto", "full", "map")
    counts: dict[str, int] = {}
    for c in db.all("clips"):
        counts[c["source_id"]] = counts.get(c["source_id"], 0) + 1
    return [{**{k: s.get(k) for k in keys}, "clips": counts.get(s["id"], 0)} for s in db.all("sources")][::-1]


@app.put("/api/sources/upload")
async def upload_source(req: Request, name: str, transcribe: bool = False, streamer: str = "", kind: str = "stream", lang: str = "default", auto: bool = False):
    title, ext = split_name(name, media.VIDEO_EXT - {".gif"})
    s = db.insert("sources", {"title": title, "status": "uploading", "file": f"source{ext}", "want_text": transcribe,
                              "streamer": known_streamer(streamer), "kind": "film" if kind == "film" else "stream", **known_lang(lang), **({"auto": "on"} if auto else {})})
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
    who = known_streamer(body.get("streamer"))
    if body.get("live"):
        if any(s["status"] == "live" and s.get("url") == url for s in db.all("sources")):
            raise HTTPException(409, "Этот эфир уже записывается")
        name = (db.get("streamers", who) or {}).get("name") if who else live.twitch_login(url)
        return tasks.start_live(url, f"{name or url}, эфир {time.strftime('%d.%m %H:%M')}", who, bool(body.get("transcribe")), {**known_lang(body.get("lang")), **({"auto": "on"} if body.get("auto") else {})})
    a, b = body.get("from"), body.get("to")
    if a is not None and b is not None and b <= a:
        raise HTTPException(400, "Конец фрагмента должен быть позже начала")
    return tasks.from_url(url, cut_from=a, cut_to=b, want_text=bool(body.get("transcribe") or body.get("auto")), want_chat=bool(body.get("chat")), streamer=who, lean=bool(body.get("lean")),
                          kind="film" if body.get("kind") == "film" else "stream", **known_lang(body.get("lang")), **({"auto": "on"} if body.get("auto") else {}))


@app.post("/api/sources/{id}/retry")
def retry_source(id: str):
    """Повторяет неудавшийся импорт. Недокачанный файл остаётся в папке, и загрузка идёт с того же места."""
    s = need("sources", id)
    if not db.claim("sources", id, "error", "queued"):
        raise HTTPException(409, "Это видео уже обрабатывается")
    db.update("sources", id, error=None)
    if s.get("live") and not s.get("file"):
        db.update("sources", id, status="live")
    kind = "live" if s.get("live") and not s.get("file") else "story" if s.get("story") else "analyze" if s.get("file") else "download"
    jobs.add(kind, id, s["title"], transcribe=bool(s.get("want_text")), chat=bool(s.get("want_chat")))


@app.get("/api/sources/{id}")
def source(id: str):
    s = need("sources", id)
    return {**s, "who": tasks.streamer_of(s) or None, "wave": wave_of(id, 0, s.get("duration") or 0), "clips": [{**c, "settings": render.merge(render.DEFAULTS, c["settings"])} for c in db.all("clips", source_id=id)]}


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
    if db.get("sources", id)["status"] == "live":
        live.stop(id)
    db.delete("sources", id)
    shutil.rmtree(tasks.src_dir(id), ignore_errors=True)


@app.post("/api/sources/{id}/transcribe")
def start_transcribe(id: str):
    s = need("sources", id)
    if s.get("transcript") != "running":
        db.update("sources", id, transcript="running")
        jobs.add("transcribe", id, s["title"])


def known_lang(x) -> dict:
    """«default» — как у стримера или в настройках, пустая строка — определить самому."""
    return {"lang": x} if x == "" or x in transcribe.LANGS else {}


def known_streamer(id) -> str | None:
    return id if id and db.get("streamers", str(id)) else None


@app.patch("/api/sources/{id}")
def patch_source(id: str, body: dict = Body()):
    s = need("sources", id)
    ch = {}
    if "streamer" in body:
        ch["streamer"] = known_streamer(body["streamer"])
    if "lang" in body and not s.get("story"):
        ch.update(known_lang(body["lang"]) or {"lang": None}, heard=None)
        db.update("sources", id, **ch)
    if body.get("kind") in ("film", "stream") and body["kind"] != (s.get("kind") or "stream") and s["status"] == "ready" and not s.get("story"):
        ch["kind"] = body["kind"]
        if body["kind"] == "film" and not tasks.seen_through(id):
            ch["status"] = "analyzing"
        db.update("sources", id, **ch)
        if ch.get("status"):
            jobs.add("film", id, f"Сцены: {s['title']}")
        else:
            ch["moments"] = tasks.find(id, s["duration"], *((12, 25, 60) if body["kind"] == "film" else ()))
    if str(body.get("title") or "").strip():
        ch["title"] = str(body["title"]).strip()[:160]
    return db.update("sources", id, **ch)


@app.post("/api/sources/{id}/stop")
def stop_live(id: str):
    """Останавливает запись: то, что записано, станет обычным видео."""
    s = need("sources", id)
    if s["status"] != "live":
        raise HTTPException(409, "Эфир сейчас не записывается")
    live.stop(id)
    if s.get("streamer"):
        db.update("streamers", s["streamer"], hold=True)  # этот же эфир сам снова не начнём


@app.post("/api/sources/{id}/face")
def find_face(id: str, body: dict = Body()):
    s = need("sources", id)
    if s["status"] != "ready":
        raise HTTPException(400, "Запись ещё не готова")
    box = faces.find(tasks.src_file(s), s["duration"], max(0.3, min(3.0, float(body.get("aspect") or 1.14))))
    if not box:
        raise HTTPException(400, "Лицо не нашлось. Обведи вебку мышкой")
    return {"face": box}


@app.post("/api/sources/{id}/drop")
def drop_moment(id: str, body: dict = Body()):
    """Момент в брак, с причиной. По этим решениям потом подбирается порог."""
    s = need("sources", id)
    if body.get("reason") not in desk.REASONS:
        raise HTTPException(400, "Выбери причину")
    left, gone = [], None
    for m in s.get("moments") or []:
        if gone is None and abs(m["start"] - float(body["start"])) < 0.01:
            gone = m
        else:
            left.append(m)
    if not gone:
        raise HTTPException(404, "Такого момента уже нет")
    desk.decide(id, gone, False, body["reason"])
    db.update("sources", id, moments=left)
    return left


@app.put("/api/sources/{id}/chat")
async def upload_chat(req: Request, id: str):
    """Файл чата из TwitchDownloader (JSON или текст)."""
    s = need("sources", id)
    raw = b""
    async for part in req.stream():
        raw += part
        if len(raw) > 200_000_000:
            raise HTTPException(400, "Файл чата больше 200 МБ")
    msgs = chat.parse(raw)
    if not msgs:
        raise HTTPException(400, "В файле не нашлось сообщений. Нужен чат из TwitchDownloader: JSON или текст с временем")
    a = s.get("cut_from") or 0
    msgs = [{**m, "t": round(m["t"] - a, 2)} for m in msgs if a <= m["t"] <= a + (s.get("duration") or 1e9)]
    if not msgs:
        raise HTTPException(400, "Время сообщений не совпадает с видео: это чат другой записи?")
    tasks.save_chat(id, msgs)
    db.update("sources", id, chat=len(msgs), **({"moments": tasks.find(id, s["duration"])} if s["status"] == "ready" else {}))
    return {"count": len(msgs)}


@app.post("/api/sources/{id}/judge")
def judge(id: str):
    s = need("sources", id)
    if s.get("transcript") != "ready":
        raise HTTPException(400, "Сначала распознай речь: без текста оценка будет гаданием")
    if not s.get("moments"):
        raise HTTPException(400, "Сначала найди моменты")
    if not s.get("judging"):
        db.update("sources", id, judging=True, judge_error=None)
        jobs.add("judge", id, f"Оценка: {s['title']}")


@app.post("/api/sources/{id}/story/suggest")
def suggest_story(id: str):
    s = need("sources", id)
    if s.get("transcript") != "ready":
        raise HTTPException(400, "Сначала распознай речь: историю ищем по словам")
    if len(s.get("moments") or []) < 2:
        raise HTTPException(400, "Для истории нужно хотя бы два момента")
    return brain.find_story(s["moments"], tasks.words_of(id), tasks.lagged_chat(s), s["duration"], s["title"], tasks.lang_of(s))


@app.post("/api/sources/{id}/story")
def make_story(id: str, body: dict = Body()):
    s = need("sources", id)
    if s["status"] != "ready" or s.get("story"):
        raise HTTPException(400, "Историю собирают из готовой записи")
    spec = story_spec(s, body)
    base = render.merge(render.DEFAULTS, body.get("settings"))
    base["hook"]["text"] = str(body.get("title") or "")[:200]
    title = re.sub(r"\*", "", str(body.get("title") or "")).strip() or s["title"]
    new = db.insert("sources", {"title": f"История: {title}"[:160], "status": "queued", "parent": id, "story": spec, "base": base,
                                "file": "source.mp4"})
    tasks.src_dir(new["id"]).mkdir(parents=True)
    jobs.add("story", new["id"], new["title"])
    return new


@app.put("/api/sources/{id}/story")
def change_story(id: str, body: dict = Body()):
    s = need("sources", id)
    if not s.get("story"):
        raise HTTPException(400, "Это не история")
    if s["status"] not in ("ready", "error") or any(c["status"] in ("queued", "rendering") for c in db.all("clips", source_id=id)):
        raise HTTPException(409, "История сейчас собирается. Дождись конца")
    spec = story_spec(need("sources", s["parent"]), body)
    db.update("sources", id, story=spec, status="queued", error=None)
    jobs.add("story", id, s["title"])


def story_spec(parent: dict, body: dict) -> dict:
    spec = story.check_spec(body, parent["duration"])
    spec["rubric"], spec["lang"] = str(body.get("rubric") or "")[:80], tasks.lang_of(parent)
    if len(spec["parts"]) < 2:
        raise HTTPException(400, "Для истории нужно хотя бы два куска")
    st = render.merge(render.DEFAULTS, body.get("settings"))
    spec["ads"] = [list(map(float, a)) for a in st["ads"][:8]]
    spec["cam"] = st["split"]["face"] if st["layout"] in ("split", "fon", "cam") else None
    story.plan(spec["parts"], spec["peak"] or {"start": spec["parts"][-1]["start"], "end": spec["parts"][-1]["start"] + 1.5}, spec)  # длина
    return spec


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
    for m in body["moments"]:
        clean_range(s, m["start"], m["end"])
    return tasks.new_clips(s, body["moments"], body.get("settings"), bool(body.get("vary")))


@app.get("/api/clips")
def clips():
    srcs = {s["id"]: s for s in db.all("sources")}
    bans = {b["id"]: b for b in db.all("banners")}
    cards = {c["id"]: c for c in rules.cards()}
    out = []
    for c in db.all("clips"):
        p = cards.get(c["settings"].get("profile")) or {}
        b = bans.get(c["settings"].get("banner", {}).get("id"))
        src = srcs.get(c["source_id"]) or {}
        segs = tasks.kept(c) if c["settings"].get("tight") else None
        dur = render.timeline(tight.clip_of(c, segs) if segs else c, b, tasks.words_of(c["source_id"]) if b and c["settings"]["banner"].get("mode") == "pause" else [], src)[0]
        out.append({**{k: c.get(k) for k in ("id", "source_id", "title", "description", "start", "end", "status", "error",
                                             "rendered_at", "size", "clean", "cover", "lang", "auto", "auto_note")},
                    "source_title": src.get("title"), "duration": dur, "profile": p.get("name"), "platforms": p.get("platforms"),
                    "desc_start": p.get("desc_start"), "desc_end": p.get("desc_end"), "has_banner": bool(b),
                    "look": rules.checklist(p or None, "tt")})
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
    covers.drop(id)
    for clean in (False, True):
        try:
            tasks.clip_file(id, clean).unlink(missing_ok=True)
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
        st["captions"]["chunks"], st["hook"]["text"], st["cues"] = own["captions"]["chunks"], own["hook"]["text"], own["cues"]
        st["follow"], st["music"]["start"] = own["follow"], own["music"]["start"] if own["music"]["id"] == st["music"]["id"] else st["music"]["start"]
        if st["fon"]["id"] == own["fon"]["id"]:
            st["fon"]["start"] = own["fon"]["start"]
        if o.get("lang") != c.get("lang"):  # у перевода концовка на своём языке
            st["outro"]["text"] = own["outro"]["text"]
        db.update("clips", o["id"], settings=st, status="draft", error=None)
        n += 1
    return {"count": n}


def flagged(chunks: list[dict]) -> list[dict]:
    """Помечает мат, чтобы предпросмотр закрыл его так же, как рендер."""
    extra = tasks.bad_words()
    return [{**c, "words": [{**{k: v for k, v in w.items() if k != "bad"}, **({"bad": True} if profanity.is_bad(w["w"], extra) else {})}
                            for w in c["words"]]} for c in chunks]


@app.get("/api/clips/{id}/captions")
def clip_captions(id: str):
    return flagged(tasks.clip_chunks(need("clips", id)))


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
    return flagged(tasks.clip_chunks(db.get("clips", id)))


@app.post("/api/clips/{id}/ideas")
def clip_ideas(id: str):
    """Три надписи, подпись к посту и хештеги от Claude."""
    return tasks.ideas(need("clips", id))


@app.post("/api/clips/{id}/covers")
def draw_covers(id: str, body: dict = Body()):
    c = need("clips", id)
    need("sources", c["source_id"])
    return tasks.make_covers(id, str(body.get("text") or "").strip(), str(body.get("place") or "middle"))


@app.post("/api/clips/{id}/cover")
def choose_cover(id: str, body: dict = Body()):
    """Выбирает обложку. Пустой file — без обложки."""
    c = need("clips", id)
    if c["status"] in ("queued", "rendering"):
        raise HTTPException(409, "Ролик сейчас собирается. Дождись конца")
    if not body.get("file"):
        ch = {"cover": None}
    elif not covers.file(str(body["file"])):
        raise HTTPException(404, "Такой обложки уже нет, нарисуй заново")
    else:
        ch = {"cover": {"file": body["file"], "t": float(body.get("t") or 0), "text": str(body.get("text") or "")[:60]}}
    if c["status"] == "done" and render.merge(render.DEFAULTS, c["settings"])["cover"]["embed"]:
        ch["status"] = "draft"  # обложка вклеена в ролик, его надо пересобрать
    return db.update("clips", id, **ch)


@app.get("/media/cover/{name}")
def cover_media(name: str, download: bool = False):
    p = covers.file(name)
    if not p:
        raise HTTPException(404)
    return FileResponse(p, filename="обложка.jpg" if download else None)


@app.post("/api/clips/{id}/refine")
def refine_clip(id: str):
    """Субтитры этого ролика заново, лучшей моделью."""
    c = need("clips", id)
    if c["status"] in ("queued", "rendering"):
        raise HTTPException(409, "Ролик сейчас собирается. Дождись конца")
    if need("sources", c["source_id"]).get("story"):
        raise HTTPException(400, "Историю распознать заново нельзя: слова в ней взяты из исходника")
    tasks.refine(c["source_id"], c["start"], c["end"])
    st = render.merge(render.DEFAULTS, c["settings"])
    st["captions"]["chunks"] = None
    return flagged(tasks.clip_chunks(db.update("clips", id, settings=st, status="draft" if c["status"] == "done" else c["status"])))


@app.post("/api/clips/{id}/tidy")
def tidy_clip(id: str):
    c = need("clips", id)
    if c["status"] in ("queued", "rendering"):
        raise HTTPException(409, "Ролик сейчас собирается. Дождись конца")
    return flagged(tasks.tidy_clip(id))


@app.post("/api/clips/{id}/translate")
def translate_clip(id: str, body: dict = Body()):
    need("clips", id)
    if body.get("to") not in transcribe.LANGS:
        raise HTTPException(400, "Выбери язык")
    return tasks.translate_clip(id, body["to"])


@app.post("/api/check")
def check(body: dict = Body()):
    return desk.check(body)


@app.post("/api/clips/{id}/copy")
def copy_clip(id: str, body: dict = Body()):
    """Тот же ролик ещё для одного заказчика."""
    c = need("clips", id)
    p = rules.get(body.get("profile"))
    st = render.merge(render.DEFAULTS, c["settings"])
    st["profile"] = p["id"] if p else None
    return db.insert("clips", {"source_id": c["source_id"], "title": f"{c['title']}, {p['name'] if p else 'копия'}"[:160], "start": c["start"], "end": c["end"],
                               "settings": st, "status": "draft", "description": c.get("description", ""), **{k: c[k] for k in ("moment", "lang", "cover") if c.get(k)}})


@app.post("/api/clips/{id}/follow")
def follow_face(id: str):
    """Для каждого плана находит, где лицо, чтобы вертикальный кадр держал героя."""
    c = need("clips", id)
    s = need("sources", c["source_id"])
    path = tasks.src_file(s)
    if not path.exists():
        raise HTTPException(400, "Исходник стёрт с диска")
    cut = tasks.cuts_of(s["id"]) or film.cuts(path, c["end"] - c["start"], start=c["start"])
    return {"follow": film.follow(path, c["start"], c["end"], cut)}


@app.post("/api/clips/{id}/export")
def export_clip(id: str):
    """Складывает ролик и памятку в папку с датой."""
    c, p = ready_file(id)
    return {"folder": str(desk.export(c, p, tasks.clip_file(id, True) if c.get("clean") else None))}


@app.post("/api/render")
def start_render(body: dict = Body()):
    n = 0
    for id in body["ids"]:
        c = need("clips", id)
        if db.claim("clips", id, c["status"], "queued") if c["status"] in ("draft", "error", "done") else False:
            jobs.add("render", id, c["title"])
            n += 1
    return {"count": n}


def ready_file(id: str, clean: bool = False) -> tuple[dict, Path]:
    c = need("clips", id)
    p = tasks.clip_file(id, clean and bool(c.get("clean")))
    if c["status"] != "done" or not p.exists():
        raise HTTPException(404, "Ролик ещё не собран")
    return c, p


@app.get("/media/clip/{id}")
def clip_media(id: str, clean: bool = False):
    return FileResponse(ready_file(id, clean)[1], media_type="video/mp4", headers={"Cache-Control": "no-cache"})


@app.get("/media/clip/{id}/download")
def clip_download(id: str, clean: bool = False):
    c, p = ready_file(id, clean)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", c["title"]).strip()[:80] or "clip"
    return FileResponse(p, filename=f"{name}{' (без мата)' if clean and c.get('clean') else ''}.mp4", media_type="video/mp4")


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
    b = {"name": title, "file": file, "preview": preview, "kind": kind, "gif": ext == ".gif", "width": info["width"], "height": info["height"],
         "duration": info["duration"] if kind == "video" else 0, "vcodec": info["vcodec"], "alpha": info["alpha"],
         "has_audio": bool(info["acodec"])}
    tasks.save_solid(path, b)
    return db.insert("banners", b)


@app.patch("/api/banners/{id}")
def rename_banner(id: str, body: dict = Body()):
    need("banners", id)
    ch = {"name": str(body["name"])[:120]} if "name" in body else {}
    if isinstance(body.get("look"), dict):  # как этот баннер ставили в прошлый раз
        ch["look"] = {k: v for k, v in body["look"].items() if k in render.DEFAULTS["banner"] and k != "id"}
    elif "look" in body:
        ch["look"] = None
    return db.update("banners", id, **ch)


@app.delete("/api/banners/{id}")
def delete_banner(id: str):
    b = need("banners", id)
    used = [c for c in db.all("clips") if c["settings"].get("banner", {}).get("id") == id and c["status"] in ("queued", "rendering")]
    if used:
        raise HTTPException(409, "Баннер сейчас в сборке. Дождись конца")
    db.delete("banners", id)
    for f in {b["file"], b["preview"], Path(b["file"]).with_suffix(".rgba.npy").name}:
        (config.BANNERS / f).unlink(missing_ok=True)


@app.get("/media/banner/{id}")
def banner_media(id: str):
    return FileResponse(config.BANNERS / need("banners", id)["preview"])


# ---------- фоны под вебку ----------
@app.get("/api/fons")
def fon_list():
    return db.all("fons")[::-1]


@app.post("/api/fons")
def draw_fon(body: dict = Body()):
    """Рисует залипалку. mode «all» — по одной каждого вида."""
    mode = body.get("mode")
    if mode != "all" and mode not in fon.MODES:
        raise HTTPException(400, "Выбери вид залипалки")
    palette = body.get("palette") if body.get("palette") in fon.PALETTES else None
    for m in fon.MODES if mode == "all" else [mode]:
        seed = random.randrange(1, 10**6)
        f = db.insert("fons", {"name": f"{fon.MODES[m]} {seed % 1000}", "kind": "gen", "mode": m, "seed": seed, "palette": palette,
                               "duration": max(20, min(180, int(body.get("duration") or 60))), "status": "queued"})
        jobs.add("fon", f["id"], f"Залипалка «{f['name']}»")
    return f


@app.put("/api/fons/upload")
async def upload_fon(req: Request, name: str):
    title, ext = split_name(name, media.VIDEO_EXT - {".gif"})
    raw = f"{secrets.token_hex(6)}.raw{ext}"
    await save_body(req, config.FONS / raw)
    try:
        info = media.probe(config.FONS / raw)
        if info["duration"] < 3:
            raise media.MediaError("Видео короче трёх секунд")
    except BaseException:
        (config.FONS / raw).unlink(missing_ok=True)
        raise
    f = db.insert("fons", {"name": title, "kind": "own", "raw": raw, "duration": info["duration"], "status": "queued"})
    jobs.add("fon", f["id"], f"Залипалка «{title}»")
    return f


@app.delete("/api/fons/{id}")
def delete_fon(id: str):
    f = need("fons", id)
    if any(c["settings"].get("fon", {}).get("id") == id and c["status"] in ("queued", "rendering") for c in db.all("clips")):
        raise HTTPException(409, "Залипалка сейчас в сборке. Дождись конца")
    jobs.cancel_ref(id)
    db.delete("fons", id)
    for n in (f.get("file"), f.get("raw"), f"{id}.jpg"):
        if n:
            (config.FONS / n).unlink(missing_ok=True)


@app.get("/media/fon/{id}")
def fon_media(id: str, poster: bool = False):
    f = need("fons", id)
    if f["status"] != "ready":
        raise HTTPException(404)
    return FileResponse(config.FONS / (f"{id}.jpg" if poster else f["file"]))


# ---------- звуки и музыка ----------
@app.get("/api/library")
def library_list():
    return library.listing()


async def take_sound(req: Request, name: str, folder: str = "", kind: str | None = None, note: str = "") -> dict:
    title, ext = split_name(name, library.AUDIO)
    tmp = config.DATA / "in" / f"{secrets.token_hex(6)}{ext}"
    tmp.parent.mkdir(exist_ok=True)
    await save_body(req, tmp)
    try:
        how, x = await run_in_threadpool(library.add, tmp, title, folder[:120], kind, note)
    finally:
        tmp.unlink(missing_ok=True)
    if how == "bad":
        raise HTTPException(400, f"«{title}» не похож на звук: файл пустой, немой или повреждён")
    return {**x, "same": how == "same"}


@app.put("/api/library/upload")
async def upload_sound(req: Request, name: str, folder: str = "", note: str = ""):
    """Звук или трек: куда положить, решает длина."""
    return await take_sound(req, name, folder, None, note)


@app.put("/api/library/zip")
async def upload_zip(req: Request, name: str, note: str = ""):
    title, _ = split_name(name, {".zip"})
    ref = f"{secrets.token_hex(6)}.zip"
    (config.DATA / "in").mkdir(exist_ok=True)
    await save_body(req, config.DATA / "in" / ref)
    return jobs.add("library", ref, f"Архив «{title}»", note=note[:200])


def sound_kind(kind: str) -> str:
    if kind not in library.SECTIONS:
        raise HTTPException(404, "Не найдено")
    return kind


@app.patch("/api/library/{kind}")
def change_sounds(kind: str, body: dict = Body()):
    return {"count": library.change(sound_kind(kind), [str(x) for x in body.get("ids") or []], body)}


@app.post("/api/library/{kind}/delete")
def delete_sounds(kind: str, body: dict = Body()):
    return {"count": library.drop(sound_kind(kind), [str(x) for x in body.get("ids") or []])}


@app.post("/api/library/{kind}/{id}/move")
def move_sound(kind: str, id: str):
    need(sound_kind(kind), id)
    return library.move(kind, id)


@app.get("/api/sfx")
def sfx_list():
    return db.all("sfx")


@app.get("/media/sfx/{id}")
def sfx_media(id: str):
    return FileResponse(config.SFX / need("sfx", id)["file"])


@app.get("/api/music")
def music_list():
    return db.all("music")[::-1]


@app.put("/api/music/upload")
async def upload_music(req: Request, name: str):
    return await take_sound(req, name, kind="music")


@app.delete("/api/music/{id}")
def delete_music(id: str):
    need("music", id)
    library.drop("music", [id])


@app.get("/media/music/{id}")
def music_media(id: str):
    return FileResponse(config.MUSIC / need("music", id)["file"])


# ---------- фирменный стиль ----------
@app.get("/api/logos")
def logo_list():
    return db.all("logos")[::-1]


@app.put("/api/logos/upload")
async def upload_logo(req: Request, name: str):
    title, ext = split_name(name, {".png", ".jpg", ".jpeg", ".webp"})
    raw = config.LOGOS / f"{secrets.token_hex(6)}.raw{ext}"
    await save_body(req, raw)
    try:
        return brand.add_logo(raw, title)
    finally:
        raw.unlink(missing_ok=True)


@app.delete("/api/logos/{id}")
def delete_logo(id: str):
    x = need("logos", id)
    if any(b["settings"].get("logo", {}).get("id") == id for b in db.all("brands")):
        raise HTTPException(409, "Логотип стоит в фирменном стиле. Сначала удали стиль")
    db.delete("logos", id)
    (config.LOGOS / x["file"]).unlink(missing_ok=True)


@app.get("/media/logo/{id}")
def logo_media(id: str):
    return FileResponse(config.LOGOS / need("logos", id)["file"])


@app.get("/api/fonts")
def font_list():
    return [f for f in db.all("fonts") if f.get("file")]


@app.put("/api/fonts/upload")
async def upload_font(req: Request, name: str):
    title, _ = split_name(name, {".ttf", ".otf"})
    data = b""
    async for part in req.stream():
        data += part
        if len(data) > 20_000_000:
            raise HTTPException(400, "Шрифт тяжелее 20 МБ")
    return brand.add_font(data, title)


@app.delete("/api/fonts/{id}")
def delete_font(id: str):
    f = need("fonts", id)
    db.delete("fonts", id)
    (config.OWN_FONTS / f["file"]).unlink(missing_ok=True)


@app.get("/media/font/{id}")
def font_media(id: str):
    return FileResponse(config.OWN_FONTS / need("fonts", id)["file"])


@app.get("/api/brands")
def brand_list():
    now = db.setting("brand")
    return [{**b, "default": b["id"] == now} for b in db.all("brands")]


@app.post("/api/brands")
def save_brand(body: dict = Body()):
    """Сохраняет стиль. С тем же названием — обновляет. Новые ролики сразу начинаются с него."""
    name = str(body.get("name") or "").strip()[:60]
    if not name:
        raise HTTPException(400, "Дай стилю название")
    st = brand.pick(render.merge(render.DEFAULTS, body.get("settings")))
    old = next((b for b in db.all("brands") if b["name"] == name), None)
    b = db.update("brands", old["id"], settings=st) if old else db.insert("brands", {"name": name, "settings": st})
    db.set_setting("brand", b["id"])
    return {**b, "default": True}


@app.patch("/api/brands/{id}")
def use_brand(id: str, body: dict = Body()):
    need("brands", id)
    if body.get("default"):
        db.set_setting("brand", id)
    elif db.setting("brand") == id:
        db.set_setting("brand", "")
    return brand_list()


@app.delete("/api/brands/{id}")
def delete_brand(id: str):
    need("brands", id)
    db.delete("brands", id)


# ---------- автопилот ----------
@app.get("/api/pilot")
def pilot_state():
    wait = [{**{k: c.get(k) for k in ("id", "source_id", "title", "description", "status", "rendered_at", "cover", "lang", "moment")}, "warnings": pilot.warnings(c)}
            for c in db.all("clips") if c.get("auto") == "wait"]
    return {"options": pilot.options(), "zones": pilot.ZONES, "wait": wait}


@app.post("/api/pilot")
def pilot_options(body: dict = Body()):
    try:
        return pilot.save(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/sources/{id}/auto")
def pilot_start(id: str):
    """Запускает автопилот на уже загруженной записи."""
    s = need("sources", id)
    if s.get("story"):
        raise HTTPException(400, "История уже собрана, автопилоту тут делать нечего")
    if s.get("auto") in ("on", "making"):
        raise HTTPException(409, "Автопилот уже работает с этим видео")
    db.update("sources", id, auto="on", auto_judged=any("reason" in m for m in s.get("moments") or []))
    pilot.advance(id)


@app.post("/api/clips/{id}/decide")
def pilot_decide(id: str, body: dict = Body()):
    need("clips", id)
    return {"text": pilot.decide(id, bool(body.get("yes")))}


# ---------- нейросети ----------
@app.post("/api/ai/{provider}/test")
def test_ai(provider: str):
    if provider not in llm.PROVIDERS:
        raise HTTPException(404)
    if not llm.connected(provider):
        raise HTTPException(400, "Сначала сохрани ключ")
    return {"text": llm.test(provider)}


# ---------- стримеры ----------
@app.get("/api/streamers")
def streamers():
    return db.all("streamers")


@app.post("/api/streamers")
def new_streamer(body: dict = Body()):
    return db.insert("streamers", streamer_body({"name": "", **body}))


def streamer_body(body: dict) -> dict:
    try:
        c = desk.clean_streamer(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, "Проверь числа и рамки в карточке стримера") from e
    if "name" in c and not c["name"]:
        raise HTTPException(400, "Впиши имя стримера")
    if c.get("url") and urlparse(c["url"]).scheme not in ("http", "https"):
        raise HTTPException(400, "Ссылка на канал должна начинаться с https://")
    if c.get("watch") and not c.get("url", "x"):
        raise HTTPException(400, "Чтобы следить за эфирами, нужна ссылка на канал")
    return c


@app.patch("/api/streamers/{id}")
def edit_streamer(id: str, body: dict = Body()):
    need("streamers", id)
    return db.update("streamers", id, **streamer_body(body))


@app.delete("/api/streamers/{id}")
def delete_streamer(id: str):
    need("streamers", id)
    db.delete("streamers", id)


@app.get("/api/streamers/{id}/videos")
def streamer_videos(id: str):
    """Последние записи канала, чтобы выбрать их галочками."""
    s = need("streamers", id)
    if not s.get("url"):
        raise HTTPException(400, "Впиши ссылку на канал в карточку стримера")
    have = {x.get("url") for x in db.all("sources")}
    return [{**v, "have": v["url"] in have} for v in tasks.channel_videos(s["url"])]


# ---------- отбор, рубрики, проверка системы ----------
@app.get("/api/tuning")
def tuning():
    return desk.tuning()


@app.post("/api/rubric")
def rubric(body: dict = Body()):
    s = need("sources", str(body.get("source_id") or ""))
    who, t = tasks.streamer_of(s), str(body.get("rubric") or "")
    return {"title": story.rubric(t, who.get("name") or "", body.get("counter"), desk.series_day(who.get("id"), t), tasks.lang_of(s))}


@app.get("/api/doctor")
def doctor():
    return desk.doctor()


@app.get("/api/storage")
def storage():
    return desk.storage()


@app.post("/api/storage/clean")
def clean_storage(body: dict = Body()):
    days = int(body.get("days") or 0)
    if days < 1:
        raise HTTPException(400, "Укажи, старше скольких дней")
    return {"count": tasks.forget_old(days)}


@app.post("/api/telegram")
def connect_telegram():
    if not db.setting("tg_token"):
        raise HTTPException(400, "Сначала сохрани токен бота")
    return {"name": notify.connect()}


# ---------- заказчики ----------
@app.get("/api/advertisers")
def advertisers():
    return rules.cards()


def card_body(body: dict) -> dict:
    try:
        c = rules.clean_card(body)
    except ValueError as e:
        raise HTTPException(400, str(e) if "Доля" in str(e) else "Проверь числа в карточке") from e
    if "name" in c and not c["name"]:
        raise HTTPException(400, "Впиши название заказчика")
    return c


@app.post("/api/advertisers")
def new_advertiser(body: dict = Body()):
    c = card_body({**body, "name": body.get("name") or ""})
    return rules.get(db.insert("advertisers", c)["id"])


@app.put("/api/advertisers/{id}")
def edit_advertiser(id: str, body: dict = Body()):
    if not rules.get(id):
        raise HTTPException(404, "Не найдено")
    c = card_body(body)
    if db.get("advertisers", id):
        db.update("advertisers", id, **c)
    else:
        db.insert("advertisers", c, id=id)
    return rules.get(id)


@app.delete("/api/advertisers/{id}")
def reset_advertiser(id: str):
    """Свою карточку удаляет, у встроенной отменяет правки."""
    need("advertisers", id)
    db.delete("advertisers", id)


@app.post("/api/advertisers/parse")
def parse_advertiser(body: dict = Body()):
    text = str(body.get("text") or "").strip()
    if len(text) < 20:
        raise HTTPException(400, "Вставь текст условий: пост из канала или правила из бота")
    r = brain.card(str(body.get("name") or ""), text)
    return {**r, "card": {**rules.FIELDS, **rules.clean_card(r["card"])}}


@app.get("/api/templates")
def template_list():
    return [{**t, "settings": frameless(t["settings"])} for t in db.all("templates")]


def frameless(settings: dict) -> dict:
    """Рамки вебки и чужой рекламы у каждой записи свои: в шаблон они не входят."""
    return render.merge(render.DEFAULTS, {**settings, "ads": [], "follow": [], "cues": [], "split": {**settings.get("split", {}), "face": render.DEFAULTS["split"]["face"]}})


@app.post("/api/templates")
def save_template(body: dict = Body()):
    st = frameless(body["settings"])
    st["captions"]["chunks"], st["hook"]["text"] = None, ""
    return db.insert("templates", {"name": str(body["name"]).strip()[:80] or "Без названия", "settings": st})


@app.delete("/api/templates/{id}")
def delete_template(id: str):
    db.delete("templates", id)


# ---------- настройки и аккаунты ----------
@app.get("/api/meta")
def meta():
    return {"profiles": rules.cards(), "defaults": render.DEFAULTS, "overlays": overlays.STYLES, "key": banners.KEY,
            "fon_modes": fon.MODES, "fon_palettes": sorted(fon.PALETTES), "bad_words": db.setting("bad_words", ""),
            "judge_rules": db.setting("judge_rules", ""), "threshold": db.setting("threshold", 60), "reasons": desk.REASONS,
            "rubrics": db.setting("rubrics", story.RUBRICS), "rubrics_en": story.RUBRICS_EN, "langs": transcribe.LANGS, "keep_days": db.setting("keep_days", 0), "tg": bool(db.setting("tg_chat")),
            "punch": render.PUNCH, "twitch_tool": bool(tasks.twitch_tool()),
            "ai": llm.state(), "punch_beat": render.BEAT, "grades": {k: {"name": n, "m": m} for k, (n, m) in brand.GRADES.items()},
            "fonts": font_list(), "quality": db.setting("quality", "normal"), "tt_stats": bool(db.setting("tt_stats")), "source_res": db.setting("source_res", 1080),
            "models": transcribe.MODELS, "safe": rules.SAFE, "model": db.setting("whisper_model", "small"), "language": db.setting("language", "ru"),
            "keys": {k: bool(db.setting(k)) for k in SECRET_KEYS}, "redirects": {p: redirect_uri(p) for p in ("yt", "tt")}}


@app.post("/api/settings")
def save_settings(body: dict = Body()):
    for k in SECRET_KEYS:
        if str(body.get(k) or "").strip():
            db.set_setting(k, str(body[k]).strip())
    if body.get("whisper_model") in transcribe.MODELS:
        db.set_setting("whisper_model", body["whisper_model"])
    for p, c in (body.get("ai") or {}).items():
        if p in llm.PROVIDERS:
            lim = c.get("limit")
            llm.save_config(p, **({"model": c["model"]} if c.get("model") in llm.PROVIDERS[p]["models"] else {}),
                            **({"on": bool(c["on"])} if "on" in c else {}), **({"limit": max(0.0, float(lim)) or None if lim else None} if "limit" in c else {}))
    if body.get("ai_mode") in llm.MODES:
        db.set_setting("ai_mode", body["ai_mode"])
    if isinstance(body.get("ai_tasks"), dict):
        db.set_setting("ai_tasks", {t: p for t, p in body["ai_tasks"].items() if t in llm.TASKS and p in llm.PROVIDERS})
    for k in ("ai_eyes", "ai_ears"):
        if k in body:
            db.set_setting(k, bool(body[k]))
    if "threshold" in body:
        db.set_setting("threshold", max(0, min(100, int(body["threshold"]))))
    if "keep_days" in body:
        db.set_setting("keep_days", max(0, min(365, int(body["keep_days"] or 0))))
    if "rubrics" in body:
        lines = [x.strip()[:80] for x in body["rubrics"] if x.strip()][:30]
        for x in lines:
            if set(re.findall(r"{(\w+)}", x)) - {"name", "day", "delta", "last"}:
                raise HTTPException(400, "В рубрике можно писать {name}, {delta}, {last} и {day}")
        db.set_setting("rubrics", lines or story.RUBRICS)
    for k in ("bad_words", "judge_rules"):
        if k in body:
            db.set_setting(k, str(body[k] or "")[:3000])
    if "tt_stats" in body:
        db.set_setting("tt_stats", bool(body["tt_stats"]))
    if body.get("quality") in ("normal", "best"):
        db.set_setting("quality", body["quality"])
    if str(body.get("source_res")) in ("1080", "1440", "2160"):
        db.set_setting("source_res", int(body["source_res"]))
    if body.get("language") == "" or body.get("language") in transcribe.LANGS:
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
    cards = {c["id"]: c for c in rules.cards()}
    out = []
    for p in db.all("posts"):
        prof = cards.get(p.get("profile")) or {}
        days = prof.get("submit_days")
        live = p.get("live_at") or p.get("published_at")
        out.append({**p, "account": acc.get(p["account_id"]) or {"platform": p.get("platform"), "name": p.get("account_name")},
                    "clip_title": (cl.get(p["clip_id"]) or {}).get("title"), "advertiser": prof.get("name"),
                    "min_views": prof.get("min_views"),
                    "submit_by": live + days * 86400 if days and live and p["status"] in ("published", "draft_sent") else None})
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
        p = tasks.new_post(clip, acc, it.get("title"), it.get("description"), it.get("privacy"), bool(it.get("paid")), float(it["scheduled_at"]) if it.get("scheduled_at") else None)
        out.append(p["id"])
    return out


@app.post("/api/posts/manual")
def manual_post(body: dict = Body()):
    """Ролик, который выложили руками: чтобы видеть срок сдачи, просмотры и выплату."""
    c = need("clips", str(body.get("clip_id") or ""))
    if body.get("platform") not in PLATFORMS:
        raise HTTPException(400, "Выбери площадку")
    url = clean_url(body.get("url"))
    return db.insert("posts", {"clip_id": c["id"], "account_id": None, "platform": body["platform"], "account_name": str(body.get("account") or "")[:80] or "вручную",
                               "title": c["title"], "description": "", "url": url, "profile": c["settings"].get("profile"),
                               "published_at": time.time(), "status": "published", "manual": True})


def clean_url(u) -> str | None:
    u = str(u or "").strip()
    if u and urlparse(u).scheme not in ("http", "https"):
        raise HTTPException(400, "Ссылка должна начинаться с https://")
    return u[:500] or None


@app.patch("/api/posts/{id}")
def patch_post(id: str, body: dict = Body()):
    p = need("posts", id)
    ch = {}
    if "views" in body:
        try:
            ch["views"] = max(0, int(body["views"] or 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Просмотры — это число") from None
    if body.get("payout") in ("", "sent", "paid", "rejected"):
        ch["payout"] = body["payout"]
    if "url" in body:
        ch["url"] = clean_url(body["url"])
        if ch["url"] and p["status"] == "draft_sent":  # черновик TikTok опубликовали в телефоне
            ch.update(status="published", published_at=time.time())
    return db.update("posts", id, **ch)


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


# ---------- просмотры ----------
@app.get("/api/learn")
def learned():
    return learn.report()


@app.post("/api/learn/refresh")
def refresh_views():
    if not db.all("accounts"):
        raise HTTPException(400, "Сначала подключи аккаунты в настройках: просмотры приходят оттуда")
    return learn.collect(force=True)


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
