"""Автопилот: от ссылки до готовых роликов без участия человека. Публикует только после его «да»."""
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import brain, config, db, desk, jobs, llm, media, notify, render, rules, scout, tasks, transcribe

log = logging.getLogger("narezchik")
DEFAULTS = {"count": 5, "template": None, "covers": True, "translate": None, "accounts": [], "privacy": "public", "times": ["12:00", "18:00"], "zone": ""}
ZONES = {"": "Как на этом компьютере", "Europe/Moscow": "Москва", "America/New_York": "Нью-Йорк", "America/Los_Angeles": "Лос-Анджелес", "Europe/London": "Лондон"}
_lock = threading.RLock()


def options() -> dict:
    return {**DEFAULTS, **(db.setting("pilot") or {})}


def save(body: dict) -> dict:
    o = options()
    if "count" in body:
        o["count"] = max(1, min(20, int(body["count"] or 5)))
    if "template" in body:
        o["template"] = body["template"] if body["template"] and db.get("templates", str(body["template"])) else None
    if "covers" in body:
        o["covers"] = bool(body["covers"])
    if "translate" in body:
        o["translate"] = body["translate"] if body["translate"] in transcribe.LANGS else None
    if "accounts" in body:
        o["accounts"] = [a for a in body["accounts"] if db.get("accounts", str(a))]
    if body.get("privacy") in ("public", "unlisted", "private"):
        o["privacy"] = body["privacy"]
    if "times" in body:
        got = [m.groups() for x in body["times"] if (m := re.fullmatch(r"\s*(\d{1,2})[:.](\d\d)\s*", str(x)))]
        if len(got) != len([x for x in body["times"] if str(x).strip()]) or any(int(h) > 23 or int(m) > 59 for h, m in got):
            raise ValueError("Время пишется так: 12:00, 18:30")
        o["times"] = sorted({f"{int(h):02}:{m}" for h, m in got})[:12]
    if body.get("zone") in ZONES:
        o["zone"] = body["zone"]
    db.set_setting("pilot", o)
    return o


# ---------- путь записи ----------
def advance(id: str) -> None:
    """Делает следующий шаг, если предыдущий закончился. Можно звать сколько угодно раз: лишнего не запустит."""
    with _lock:
        s = db.get("sources", id)
        if not s or s.get("auto") != "on":
            return
        if s["status"] == "error":
            db.update("sources", id, auto="failed")
            notify.send(f"Автопилот остановился на «{s['title']}»: {s.get('error')}")
            return
        if s["status"] != "ready" or s.get("judging") or s.get("transcript") == "running":
            return
        if s.get("has_audio") and not s.get("transcript"):
            db.update("sources", id, transcript="running")
            jobs.add("transcribe", id, s["title"])
        elif s.get("transcript") == "ready" and s.get("moments") and not s.get("auto_judged") and llm.line("otbor"):
            db.update("sources", id, judging=True, judge_error=None, auto_judged=True)
            jobs.add("judge", id, f"Оценка: {s['title']}")
        else:
            db.update("sources", id, auto="making")
            jobs.add("pilot", id, f"Автопилот: {s['title']}")


def nudge() -> None:
    """Раз в минуту: вдруг программу закрыли между двумя шагами."""
    for s in db.all("sources", auto="on"):
        advance(s["id"])


def _fail(job, text, cancelled):
    s = db.update("sources", job["ref"], auto=None if cancelled else "failed")
    if s and not cancelled:
        notify.send(f"Автопилот остановился на «{s['title']}»: {text}")


def dress(s: dict) -> dict:
    """Оформление: шаблон стримера, шаблон автопилота или подходящий вид по типу записи."""
    who, t = tasks.streamer_of(s), db.get("templates", options()["template"] or "")
    if who.get("template") or t:
        return render.merge(render.DEFAULTS, {**t["settings"], "ads": []} if t else {})
    subs = {"captions": {"on": True}}
    if s.get("kind") == "film":
        return render.merge(render.DEFAULTS, {**subs, "layout": "crop", "zoom": round(1 / max(.5, s.get("inner") or 1) + .004, 2), "captions": {"on": True, "style": "bold", "font": "rubik", "size": 92, "upper": False, "y": .74}})
    if who.get("face"):
        return render.merge(render.DEFAULTS, {"layout": "split", "split": {"ratio": .4}, "punch": {"on": True}, "hook": {"style": "bold", "font": "montserrat", "size": 96, "color": "#ffffff", "accent": "#ffd700", "y": .45},
                                              "captions": {"on": True, "accent": "#ffd700", "y": .72}})
    return render.merge(render.DEFAULTS, {"zoom": 1.25, "punch": {"on": True}, "captions": {"on": True, "y": .72}})


@jobs.handler("pilot", "net", _fail)
def work(job: dict, ctx: jobs.Ctx) -> None:
    s, o = db.get("sources", job["ref"]), options()
    if not s:
        return
    judged = any("reason" in m for m in s.get("moments") or [])
    who = tasks.streamer_of(s)
    bar = who.get("min_score") or db.setting("threshold", 60)
    good = [m for m in s.get("moments") or [] if not m.get("reject") and (not judged or m["score"] >= bar)][: who.get("per_stream") or o["count"]]
    if not good:
        best = max((m["score"] for m in s.get("moments") or []), default=0)
        db.update("sources", s["id"], auto="done")
        notify.send(f"«{s['title']}»: сильных моментов не нашлось, лучший набрал {best} из 100 при пороге {bar}. Роликов не делал.")
        return
    ctx.progress(.02, "Делаю ролики")
    base = dress(s)
    if s.get("transcript") != "ready":
        base["captions"]["on"] = False
    made = tasks.new_clips(s, good, base, decide=False)
    ai = bool(llm.line("sut")) and s.get("transcript") == "ready"
    todo = []
    for i, c in enumerate(made):
        if ctx.cancelled():
            raise media.Cancelled()
        ctx.progress(.05 + .9 * i / len(made), f"Оформляю ролик {i + 1} из {len(made)}")
        st, ch = c["settings"], {"auto": "wait"}
        if s.get("transcript") == "ready" and tasks.voice_model(s) != transcribe.BEST:
            try:
                tasks.refine(s["id"], c["start"], c["end"], ctx)
            except (media.MediaError, OSError, RuntimeError, ValueError) as e:  # модель не скачалась — останется прежний текст
                log.warning("Точное распознавание: %s", e)
        text, notes = "", []
        if ai:
            try:
                x = tasks.ideas(c)
                v = next((v for v in x["variants"] if v["ok"]), (x["variants"] or [None])[0])
                if v:
                    st["hook"]["text"], ch["title"] = v["text"], v["text"].replace("*", "")[:100]
                    if not v["ok"]:
                        notes.append("надписи нет в речи, проверь её")
                text = x["cover"] or ch.get("title", "")
                ch["description"] = "\n\n".join(t for t in (c.get("description"), x["caption"], " ".join(x["hashtags"])) if t)
            except (brain.BrainError, media.MediaError) as e:
                notes.append(f"тексты не придумались: {e}")
        if s.get("kind") == "film" and st["layout"] == "crop":
            from . import film

            st["follow"] = film.follow(tasks.src_file(s), c["start"], c["end"], tasks.cuts_of(s["id"]))
        st["tight"] = s.get("kind") != "film"  # в разговоре паузы лишние, в кино они часть сцены
        c = db.update("clips", c["id"], settings=st, auto_note="; ".join(notes) or None, **ch)
        if ai:
            try:
                tasks.tidy_clip(c["id"])
                c = db.get("clips", c["id"])
            except (brain.BrainError, media.MediaError) as e:
                log.warning("Правка субтитров: %s", e)
        todo.append(c)
        if o["translate"] and ai and o["translate"] != tasks.lang_of(s):
            try:
                todo.append(db.update("clips", tasks.translate_clip(c["id"], o["translate"])["id"], auto="wait"))
            except brain.BrainError as e:
                db.update("clips", c["id"], auto_note="; ".join([*notes, f"перевод не вышел: {e}"]))
        if o["covers"]:
            for x in todo[-2:] if len(todo) > 1 and todo[-1].get("from") == c["id"] else [c]:
                try:
                    words = text if x["id"] == c["id"] else x["settings"]["hook"]["text"].replace("*", "")
                    if got := tasks.make_covers(x["id"], words[:40], count=1):
                        db.update("clips", x["id"], cover={**got[0], "text": words[:40]})
                except media.MediaError as e:
                    log.warning("Обложка: %s", e)
    db.update("sources", s["id"], auto="done")
    for c in todo:
        if db.claim("clips", c["id"], "draft", "queued"):
            jobs.add("render", c["id"], c["title"])


def after(job: dict) -> None:
    """Зовётся после каждой фоновой задачи."""
    if job["kind"] in ("analyze", "scout", "fetch", "download", "transcribe", "judge", "live", "film"):
        advance(job["ref"])
    elif job["kind"] == "render":
        c = db.get("clips", job["ref"])
        if c and c.get("auto") == "wait" and not c.get("asked") and c["status"] in ("done", "error"):
            db.update("clips", c["id"], asked=True)
            show(c)


# ---------- решение человека ----------
def warnings(c: dict) -> list[str]:
    st = render.merge(render.DEFAULTS, c["settings"])
    bad = [x["text"] for x in desk.check({"settings": st, "start": c["start"], "end": c["end"], "source_id": c["source_id"], "id": c["id"]})["checks"] if x["ok"] is False]
    return ([c["auto_note"]] if c.get("auto_note") else []) + bad


def show(c: dict) -> None:
    """Присылает готовый ролик в Telegram с кнопками."""
    if c["status"] == "error":
        notify.send(f"Ролик «{c['title']}» не собрался: {c.get('error')}")
        return
    s, m = db.get("sources", c["source_id"]) or {}, c.get("moment") or {}
    rows = [c["title"], "", f"Из «{s.get('title', '')}», {media_time(scout.origin(s, c['start']))}" + (f", балл {m['score']}" if m.get("score") else "")]
    rows += [f"⚠ {w}" for w in warnings(c)]
    if c.get("description"):
        rows += ["", c["description"]]
    path = tasks.clip_file(c["id"])
    small = None
    try:
        if path.stat().st_size > notify.MAX_FILE:
            small = config.CLIPS / f"{c['id']}.tg.mp4"
            media.run_ffmpeg(["-i", str(path), "-vf", "scale=720:-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-maxrate", "3M", "-bufsize", "6M",
                              "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(small)])
        id = notify.video(small or path, "\n".join(rows), [("Выложить", f"yes:{c['id']}"), ("Выкинуть", f"no:{c['id']}")])
        if id:
            db.update("clips", c["id"], tg_message=id)
    except (OSError, media.MediaError) as e:
        log.warning("Ролик не ушёл в Telegram: %s", e)
    finally:
        if small:
            Path(small).unlink(missing_ok=True)


def media_time(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02}:{t % 60:02}" if t >= 3600 else f"{t // 60}:{t % 60:02}"


def zone(name: str):
    try:
        return ZoneInfo(name) if name else None
    except ZoneInfoNotFoundError:
        return None


def slot(account: str, times: list[str], tz: str, now: float | None = None) -> float | None:
    """Ближайшее свободное время этого аккаунта. Нет расписания — None, то есть сразу."""
    if not times:
        return None
    now = now or time.time()
    z = zone(tz)
    busy = [p.get("scheduled_at") or 0 for p in db.all("posts", account_id=account) if p["status"] not in ("error", "cancelled", "missed")]
    day = datetime.fromtimestamp(now, z)
    for d in range(120):
        for t in times:
            h, m = map(int, t.split(":"))
            at = (day + timedelta(days=d)).replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
            if at > now + 300 and all(abs(at - b) > 600 for b in busy):
                return at
    return None


def describe(c: dict, account: dict) -> str:
    p = rules.get(c["settings"].get("profile")) or {}
    return "\n\n".join(t.strip() for t in (p.get("desc_start"), c.get("description"), p.get("desc_end"), account.get("footer")) if (t or "").strip())


def decide(id: str, yes: bool) -> str:
    """Человек решил. → что ответить."""
    with _lock:
        c = db.get("clips", id)
        if not c:
            return "Этого ролика уже нет"
        if c.get("auto") != "wait":
            return "Уже решено: " + ("выкладываем" if c.get("auto") == "yes" else "выкинут")
        if yes and (c["status"] != "done" or not tasks.clip_file(id).exists()):
            return "Ролик сейчас пересобирается, реши чуть позже"
        m = c.get("moment") or {}
        if m:
            desk.decide(c["source_id"], {"score": m.get("score", 0), **({"reason": ""} if m.get("marks") else {})}, yes)
        if not yes:
            db.update("clips", id, auto="no")
            return "Выкинул"
        o = options()
        accs = [a for a in (db.get("accounts", x) for x in o["accounts"]) if a]
        p = rules.get(c["settings"].get("profile")) or {}
        accs = [a for a in accs if not p.get("platforms") or a["platform"] in p["platforms"]]
        db.update("clips", id, auto="yes")
        if not accs:
            return "Одобрен. Аккаунты для автопилота не выбраны, поэтому ролик ждёт в «Публикации»"
        out = []
        for a in accs:
            at = slot(a["id"], o["times"], o["zone"])
            tasks.new_post(c, a, c["title"], describe(c, a), o["privacy"] if a["platform"] == "yt" else None, bool(c["settings"].get("banner", {}).get("id")), at)
            when = datetime.fromtimestamp(at, zone(o["zone"])).strftime("%d.%m в %H:%M") if at else "сейчас"
            out.append(f"{a['name']}: {when}" + (", черновиком" if a["platform"] == "tt" else ""))
        return "Выложу. " + "; ".join(out)


def button(data: str) -> str:
    kind, _, id = data.partition(":")
    return decide(id, kind == "yes") if kind in ("yes", "no") else "Не понял кнопку"


def message(text: str) -> str:
    """Сообщение боту: ссылка запускает автопилот."""
    url = re.search(r"https?://\S+", text)
    if url:
        s = tasks.from_url(url[0], auto="on", lean=True)
        return f"Взял в работу. Пришлю ролики, когда соберу. Одновременно в очереди задач: {sum(j['status'] in ('queued', 'running') for j in db.all('jobs'))}" if s else "Не вышло"
    wait = sum(c.get("auto") == "wait" for c in db.all("clips"))
    return f"Пришли ссылку на видео, и я сделаю из него ролики. Сейчас ждут твоего решения: {wait}"
