"""Рабочий стол оператора: карточки стримеров, решения по моментам, разный стиль, выгрузка, проверка системы."""
import importlib.util
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import banners, config, covers, db, live, llm, media, profanity, render, rules, tasks, tight

REASONS = {"skuchno": "Скучно", "neponyatno": "Непонятно без контекста", "otrezok": "Не тот отрезок", "povtor": "Повтор", "nelzya": "Нельзя публиковать"}
STREAMER = {"name": "", "url": "", "description": "", "ne_brat": "", "face": None, "ads": [], "words": [], "ignore_chat": [], "template": None,
            "no_banner": False, "watch": False, "auto": False, "lang": None, "min_score": None, "per_stream": None}
ACCENTS = ("#ffd700", "#7cff4f", "#4fe3ff", "#ff5fa2", "#ff8a3d")
FONTS = ("montserrat", "rubik", "unbounded")


# ---------- стримеры ----------
def clean_streamer(body: dict) -> dict:
    out = {}
    for k, d in STREAMER.items():
        if k not in body:
            continue
        v = body[k]
        if k in ("face", "ads"):
            box = lambda b: [max(0.0, min(1.0, float(x))) for x in b[:4]]  # noqa: E731
            v = ([box(b) for b in v or [] if len(b) == 4][:8]) if k == "ads" else (box(v) if v and len(v) == 4 else None)
        elif isinstance(d, bool):
            v = bool(v)
        elif isinstance(d, list):
            v = [str(x).strip()[:60] for x in v or [] if str(x).strip()][:60]
        elif isinstance(d, str):
            v = str(v or "").strip()[:1500]
        elif k == "lang":
            from .transcribe import LANGS

            v = v if v in LANGS else None
        elif k == "template":
            v = v if v and db.get("templates", str(v)) else None
        else:
            v = max(1, min(100, int(v))) if v not in (None, "") else None
        out[k] = v
    return out


def dress(settings: dict, who: dict) -> dict:
    """Надевает на новый ролик то, что запомнили про стримера: шаблон, рамку вебки, закрытую рекламу."""
    t = db.get("templates", who["template"]) if who.get("template") else None
    st = render.merge(render.DEFAULTS, {**t["settings"], "ads": []}) if t else settings
    if who.get("face"):
        st["split"]["face"] = who["face"]
    if who.get("ads"):
        st["ads"] = who["ads"]
    if who.get("no_banner"):
        st["banner"]["id"] = None
    return st


def vary(st: dict, last: list[dict]) -> dict:
    """Разный вид у соседних роликов: цвет, шрифт, высота вебки. Видео и звук не трогает."""
    def fresh(options, used):
        return random.choice([o for o in options if o not in used] or list(options))

    accent = fresh(ACCENTS, [x["captions"]["accent"] for x in last[-2:]])
    font = fresh(FONTS, [x["captions"]["font"] for x in last[-1:]])
    small = font == "unbounded"
    over = {"captions": {"accent": accent, "font": font, "size": 90 if small else 112}, "hook": {"font": font, "size": 76 if small else 96}}
    if st["hook"]["style"] == "bold":
        over["hook"]["accent"] = accent
    if st["layout"] == "fon":
        ready = [f["id"] for f in db.all("fons", status="ready")]
        ratio = fresh((0.45, 0.495, 0.54, 0.58), [x["split"]["ratio"] for x in last[-1:]])
        d = ratio - st["split"]["ratio"]
        over |= {"split": {"ratio": ratio}, "fon": {"id": fresh(ready, [x["fon"]["id"] for x in last[-1:]]) if ready else None}}
        if st["split"]["pos"] == "top":  # надпись и субтитры едут вместе со стыком
            over["hook"]["y"], over["captions"]["y"] = round(st["hook"]["y"] + d, 4), round(st["captions"]["y"] + d, 4)
    return render.merge(st, over)


# ---------- решения ----------
def decide(source: str, m: dict, taken: bool, reason: str = "") -> None:
    db.insert("decisions", {"source": source, "score": m.get("score", 0), "judged": "reason" in m, "taken": taken, "reason": reason})


def tuning() -> dict:
    """Сколько решений угадал бы каждый порог, и какой угадал бы больше всего."""
    ds = [d for d in db.all("decisions") if d.get("judged")]
    rows = []
    for t in range(30, 95, 5):
        up = [d for d in ds if d["score"] >= t]
        good = sum(d["taken"] for d in up)
        hit = good + sum(not d["taken"] for d in ds if d["score"] < t)
        rows.append({"t": t, "taken": good, "junk": len(up) - good, "lost": sum(d["taken"] for d in ds if d["score"] < t), "hit": round(hit / len(ds), 3) if ds else 0})
    now = db.setting("threshold", 60)
    best = max(rows, key=lambda r: (r["hit"], -abs(r["t"] - now)))["t"] if len(ds) >= 10 else None
    why: dict[str, int] = {}
    for d in db.all("decisions"):
        if not d["taken"] and d["reason"] in REASONS:
            why[REASONS[d["reason"]]] = why.get(REASONS[d["reason"]], 0) + 1
    return {"count": len(ds), "rows": rows, "best": best, "now": now, "why": sorted(why.items(), key=lambda x: -x[1])}


# ---------- учёт ----------
def sent_before(source: str, clip: dict, profile: str, own: str) -> bool:
    """Отдавали ли этому заказчику тот же кусок той же записи (пересечение больше половины)."""
    for p in db.all("posts", profile=profile):
        c = db.get("clips", p["clip_id"])
        if not c or c["id"] == own or c["source_id"] != source or p["status"] not in ("published", "draft_sent"):
            continue
        both = min(c["end"], clip["end"]) - max(c["start"], clip["start"])
        if both > 0.5 * min(c["end"] - c["start"], clip["end"] - clip["start"]):
            return True
    return False


def series_day(streamer: str | None, template: str) -> int:
    """Номер серии: сколько роликов этой рубрики с этим стримером уже вышло, плюс один."""
    n = set()
    for p in db.all("posts"):
        c = db.get("clips", p["clip_id"]) if p["status"] in ("published", "draft_sent") else None
        s = db.get("sources", c["source_id"]) if c else None
        if s and (s.get("story") or {}).get("rubric") == template and tasks.streamer_of(s).get("id") == streamer:
            n.add(s["id"])
    return len(n) + 1


def export(c: dict, file: Path, clean: Path | None) -> Path:
    folder = config.DATA / "out" / time.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    p = rules.get(c["settings"].get("profile"))
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", c["title"]).strip(" .")[:70] or "ролик"
    shutil.copy2(file, folder / f"{name}.mp4")
    if clean and clean.exists():
        shutil.copy2(clean, folder / f"{name} (без мата, для YouTube).mp4")
    if (cover := covers.of(c)):
        shutil.copy2(cover, folder / f"{name}, обложка.jpg")
    rows = [c["title"], ""]
    rows += [x for x in ((p or {}).get("desc_start"), c.get("description"), (p or {}).get("desc_end")) if x]
    if p:
        rows += ["", f"Заказчик: {p['name']}. {p['rate']}", "Площадки: " + ", ".join(rules.P[k] for k in p["platforms"])]
    rows += ["", "Проверь перед постом:", "[ ] посмотрел ролик целиком со звуком", "[ ] надпись и числа верные"]
    rows += [f"[ ] {x}" for x in rules.checklist(p, "tt")]
    if p:
        rows += ["", "Сдать:"] + [x for x in (p["submit_days"] and f"- за {p['submit_days']} дн. после публикации",
                                             p["min_views"] and f"- когда наберётся {p['min_views']} просмотров", p["contact"] and f"- куда: {p['contact']}") if x]
    (folder / f"{name}.txt").write_text("\n".join(rows) + "\n", "utf-8")
    return folder


# ---------- система ----------
def doctor() -> list[dict]:
    """[{ok, name, text}] — ok: true, false или null, если вещь необязательная."""
    out = []

    def add(ok, name, text):
        out.append({"ok": ok, "name": name, "text": text})

    test = config.DATA / "doctor.mp4"
    try:
        media.run_ffmpeg(["-f", "lavfi", "-i", "color=blue:s=1080x1920:d=1", *render.encoder(), "-pix_fmt", "yuv420p", str(test)])
        gpu = render.encoder()[1] != "libx264"
        add(True, "Сборка роликов", "Работает на видеокарте" if gpu else "Работает на процессоре: подходящей видеокарты нет, сборка медленнее")
    except media.MediaError as e:
        add(False, "Сборка роликов", f"ffmpeg не собрал пробный ролик: {str(e)[:200]}")
    finally:
        test.unlink(missing_ok=True)
    r = subprocess.run([config.ffmpeg(), "-v", "quiet", "-filters"], capture_output=True, text=True)
    lost = [f for f in ("ass", "chromakey", "gblur", "loudnorm", "lutyuv") if not re.search(rf" {f} ", r.stdout)]
    add(not lost, "Эффекты", "Все нужные есть" if not lost else f"В этом ffmpeg нет: {', '.join(lost)}. Удали его из системы, возьмём свой")
    try:
        import ctranslate2

        cuda = ctranslate2.get_cuda_device_count() > 0
        model = db.setting("whisper_model", "small")
        have = any(config.MODELS.glob(f"*{model}*"))
        add(True, "Распознавание речи", ("На видеокарте" if cuda else "На процессоре") + f", модель {model} " + ("скачана" if have else "скачается при первом запуске"))
    except (ImportError, OSError) as e:
        add(False, "Распознавание речи", f"Не загрузилось: {e}")
    add(True if (config.MODELS / "yamnet.onnx").exists() else None, "Смех и крики", "Модель скачана" if (config.MODELS / "yamnet.onnx").exists()
        else "Модель скачается при разборе первого видео")
    free = live.free_gb()
    add(free >= live.STOP_GB, "Место на диске", f"Свободно {free:.0f} ГБ" + ("" if free >= live.WARN_GB else ", для записи эфиров лучше от 50"))
    add(True if importlib.util.find_spec("streamlink") else False, "Запись эфиров", "Streamlink установлен" if importlib.util.find_spec("streamlink") else "Нет Streamlink, запусти start ещё раз")
    add(True if tasks.twitch_tool() else None, "Чат записей Twitch", "TwitchDownloader найден" if tasks.twitch_tool() else "Не обязательно: положи TwitchDownloaderCLI в папку data/bin")
    who = [llm.PROVIDERS[p]["name"] for p in llm.PROVIDERS if llm.connected(p)]
    add(True if who else None, "Нейросети", "Подключены: " + ", ".join(who) if who else "Не обязательно: ключей нет")
    add(True if db.setting("tg_chat") else None, "Telegram", "Подключён" if db.setting("tg_chat") else "Не обязательно: не подключён")
    add(sys.version_info >= (3, 10), "Python", sys.version.split()[0])
    return out


def storage() -> dict:
    size = lambda d: sum(p.stat().st_size for p in d.rglob("*") if p.is_file()) if d.exists() else 0  # noqa: E731
    return {"free": shutil.disk_usage(config.DATA).free, "sources": size(config.SOURCES), "clips": size(config.CLIPS),
            "models": size(config.MODELS), "out": size(config.DATA / "out")}


# ---------- проверка ролика ----------
def check(body: dict) -> dict:
    """Условия заказчика, баннер, мат в надписи и времена, нужные предпросмотру."""
    st = render.merge(render.DEFAULTS, body.get("settings"))
    b = db.get("banners", st["banner"]["id"]) if st["banner"]["id"] else None
    clip = {"start": float(body["start"]), "end": float(body["end"]), "settings": st}
    src = db.get("sources", str(body.get("source_id") or ""))
    real = {**clip, "source_id": src["id"] if src else ""}
    segs = tasks.kept(real) if src else None
    words = tasks.words_of(src["id"]) if src and st["banner"]["mode"] == "pause" else []
    tmp, tsrc = (tight.clip_of(real, segs), tight.source_of(src, segs)) if segs else (clip, src)
    total, pause = render.timeline(tmp, b, tight.spans(words, segs) if segs else words, tsrc)
    mine = [p for p in db.all("posts") if st["profile"] and p.get("profile") == st["profile"] and p["status"] in ("published", "draft_sent")]
    day = time.strftime("%Y-%m-%d")
    today = [p for p in mine if time.strftime("%Y-%m-%d", time.localtime(p.get("published_at") or p["created"])) == day]
    out = rules.check(st, total, b, pause=pause, source=src, solid=tasks.solid_of(b, st), sent_today=len(today), first_day=len(today) == len(mine))
    hook = st["hook"]["text"].replace("*", " ")
    if any(profanity.is_bad(w, tasks.bad_words()) for w in hook.split()):
        out.append({"ok": False, "text": "В тексте на экране мат: за это режут показы"})
    if b and st["banner"]["mode"] == "pause" and pause and pause[1] > 6:
        out.append({"ok": None, "text": f"Баннер идёт {pause[1]:.0f} сек, зрители могут уйти: спроси файл покороче"})
    if b and tasks.streamer_of(src).get("no_banner"):
        out.append({"ok": False, "text": f"Программа стримера {tasks.streamer_of(src)['name']} не платит за ролики с чужой рекламой"})
    if src and st["profile"] and sent_before(src["id"], clip, st["profile"], str(body.get("id") or "")):
        out.append({"ok": False, "text": "Этот момент уже отдавали этому заказчику"})
    speed = render.clamp(st["speed"], 0.5, 2)
    peak = tasks.loud_peak(real) if src else 0
    return {"punches": tasks.zooms_of(real, segs, pause) if src and st["punch"]["on"] else [], "cuts": segs,
            "peak": round(tight.near(clip["start"] + peak * speed, segs) / speed, 2) if segs else peak, "checks": out, "windows": banners.windows(st["banner"], total, b, pause), "pause": pause, "duration": total,
            "solid": tasks.solid_of(b, st)[0]}
