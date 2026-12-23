"""«История» — ролик из 2–4 кусков одного стрима. Перенос модуля istoriya из комплекта «Ферма».

Порядок: финал на пару секунд, плашка «за 3 часа до этого», куски с плашками «через 45 минут»,
развязка с сообщениями чата, замедленный повтор, вопрос зрителю. Плюс счётчик.
Склейка становится обычным исходником, поэтому дальше она оформляется в том же редакторе.
"""
import re

from . import media
from .profanity import is_bad

FPS = 30
CARD, TEASER_MAX, REPLAY_MAX, REPLAY_SPEED, REPLAY_ZOOM, QUESTION = 1.2, 2.0, 1.5, 0.5, 1.3, 2.0
MIN_GAP = 60  # с какого разрыва ставить плашку «через …»
MAX_LEN = 170
RUBRICS_EN = ["{name} lost *{delta}* in one stream", "{name} won *{delta}* in one stream", "{name} has *{last}* left", "{name} vs cases, *day {day}*"]
RUBRICS = ["{name} слил *{delta}* за стрим", "{name} поднял *{delta}* за стрим", "У {name} осталось *{last}*", "{name} против кейсов, *день {day}*"]
DEFAULTS = {"teaser": True, "cards": True, "replay": True, "chat": True, "question": "", "counter": None, "lang": "ru"}


class StoryError(media.MediaError):
    pass


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def gap_text(sec: float, back: bool = False, lang: str = "ru") -> str:
    sec = abs(sec)
    if lang != "ru":  # всему миру, кроме русскоязычных, понятнее английский
        n, u = (max(1, round(sec)), "second") if sec < 90 else (round(sec / 60), "minute") if sec < 3600 * 0.95 else (round(sec / 3600), "hour")
        return f"{n} {u}{'' if n == 1 else 's'} {'earlier' if back else 'later'}"
    if sec < 90:
        n, u = max(1, round(sec)), ("секунду", "секунды", "секунд")
    elif sec < 3600 * 0.95:
        n, u = round(sec / 60), ("минуту", "минуты", "минут")
    else:
        n, u = round(sec / 3600), ("час", "часа", "часов")
    span = plural(n, *u) if n == 1 else f"{n} {plural(n, *u)}"
    return f"за {span} до этого" if back else f"через {span}"


def plan(parts: list[dict], peak: dict | None, opt: dict) -> list[dict]:
    """→ куски готового ролика: {kind, t0, t1, ...}. kind: teaser, card, part, final, replay."""
    if not parts:
        raise StoryError("В истории нет ни одного куска")
    out: list[dict] = []

    def add(kind, dur, **kw):
        t = out[-1]["t1"] if out else 0.0
        dur = max(1, round(dur * FPS)) / FPS  # ровно по кадрам: иначе звук уползает от картинки
        out.append({"kind": kind, "t0": round(t, 4), "t1": round(t + dur, 4), **kw})

    if opt["teaser"] and peak and len(parts) > 1:
        end = min(peak["end"], peak["start"] + TEASER_MAX)
        add("teaser", end - peak["start"], start=peak["start"], end=end)
        if opt["cards"]:
            add("card", CARD, text=parts[0].get("card") or gap_text(parts[-1]["start"] - parts[0]["start"], True, opt.get("lang", "ru")), frame=parts[0]["start"])
    if not out and parts[0].get("card") and opt["cards"]:
        add("card", CARD, text=parts[0]["card"], frame=parts[0]["start"])
    for i, p in enumerate(parts):
        if i and opt["cards"]:
            shift = p["start"] - parts[i - 1]["end"]
            text = p.get("card") or (gap_text(shift, False, opt.get("lang", "ru")) if shift >= MIN_GAP else "")
            if text:
                add("card", CARD, text=text, frame=p["start"])
        add("final" if i == len(parts) - 1 else "part", p["end"] - p["start"], start=p["start"], end=p["end"])
    if opt["replay"] and peak:
        end = min(peak["end"], peak["start"] + REPLAY_MAX)
        add("replay", (end - peak["start"]) / REPLAY_SPEED, start=peak["start"], end=end)
    if out[-1]["t1"] > MAX_LEN:
        raise StoryError(f"История вышла на {out[-1]['t1']:.0f} сек. Убери кусок или укороти: до {MAX_LEN} сек")
    return out


def cut(src, segs, size, has_audio, out, cam=None, ads=(), on_progress=None, cancelled=None, fps=FPS) -> None:
    """Склейка кусков в один файл. cam и ads — рамки в долях кадра: на повторе вебка увеличена,
    и закрыть чужую рекламу позже уже не попасть, поэтому закрываем здесь."""
    W, H = (int(v) // 2 * 2 for v in size)
    ev = lambda v: max(2, int(v) // 2 * 2)  # noqa: E731
    x, y, w, h = cam or (0, 0, 1, 1)
    cw, ch = ev(w * W), ev(h * H)
    cx, cy = min(int(x * W) // 2 * 2, W - cw), min(int(y * H) // 2 * 2, H - ch)
    inp, f, lab, fix = [], [], "", media.color_fix(src)
    for i, g in enumerate(segs):
        dur = g["t1"] - g["t0"]
        card = g["kind"] == "card"
        inp += ["-ss", f"{g['frame'] if card else g['start']:.3f}", "-t", "0.5" if card else f"{g['end'] - g['start']:.3f}", "-i", str(src)]
        v = f"[{i}:v:0]{fix}scale=trunc(iw*sar/2)*2:ih,scale={W}:{H},setsar=1"
        for j, (ax, ay, aw, ah) in enumerate(ads):
            f.append(f"{v}[r{i}_{j}]")
            f.append(blur_box(f"r{i}_{j}", f"c{i}_{j}", ax, ay, aw, ah, f"{i}_{j}"))
            v = f"[c{i}_{j}]null"
        if card:
            f.append(f"{v},fps={fps},trim=end_frame=1,tpad=stop_mode=clone:stop_duration={dur + 0.1:.3f},trim=0:{dur:.4f},"
                     f"gblur=sigma=22,eq=brightness=-0.3,setpts=PTS-STARTPTS,format=yuv420p[v{i}]")
            f.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.4f}[a{i}]")
        else:
            aud = "anull"
            if g["kind"] == "replay":
                zw, zh = ev(cw / REPLAY_ZOOM), ev(ch / REPLAY_ZOOM)
                f.append(f"{v},setpts=(PTS-STARTPTS)/{REPLAY_SPEED},split[m{i}][q{i}]")
                f.append(f"[q{i}]crop={zw}:{zh}:{cx + (cw - zw) // 2}:{cy + (ch - zh) // 2},scale={cw}:{ch}[z{i}]")
                f.append(f"[m{i}][z{i}]overlay={cx}:{cy}[y{i}]")
                v, aud = f"[y{i}]null", f"atempo={REPLAY_SPEED}"
            f.append(f"{v},fps={fps},tpad=stop_mode=clone:stop_duration=0.5,trim=0:{dur:.4f},setpts=PTS-STARTPTS,format=yuv420p[v{i}]")
            if has_audio:
                fade = min(0.03, dur / 4)  # короткие спады, чтобы на склейках не щёлкало
                f.append(f"[{i}:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,{aud},apad,atrim=0:{dur:.4f},asetpts=PTS-STARTPTS,"
                         f"afade=t=in:d={fade:.3f},afade=t=out:st={dur - fade:.3f}:d={fade:.3f}[a{i}]")
            else:
                f.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.4f}[a{i}]")
        lab += f"[v{i}][a{i}]"
    f.append(f"{lab}concat=n={len(segs)}:v=1:a=1[v][a]")
    media.run_ffmpeg([*inp, "-filter_complex", ";".join(f), "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                      "-crf", "17", "-g", "30", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)],
                     segs[-1]["t1"], on_progress, cancelled)


def blur_box(src: str, dst: str, x: float, y: float, w: float, h: float, tag: str) -> str:
    """Кусок фильтра: размыть прямоугольник, заданный в долях кадра."""
    w, h = max(0.01, min(w, 1)), max(0.01, min(h, 1))
    x, y = max(0, min(x, 1 - w)), max(0, min(y, 1 - h))
    return (f"[{src}]split[ma{tag}][mb{tag}];[mb{tag}]crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f},gblur=sigma=25[mc{tag}];"
            f"[ma{tag}][mc{tag}]overlay=main_w*{x:.4f}:main_h*{y:.4f}[{dst}]")


def move(items: list[dict], segs: list[dict], kinds, key: str = "s") -> list[dict]:
    """Время стрима → время склейки. Что не попало в куски, пропадает."""
    out = []
    for g in segs:
        if g["kind"] not in kinds:
            continue
        k = (g["t1"] - g["t0"]) / (g["end"] - g["start"])
        for x in items:
            if g["start"] <= x[key] < g["end"]:
                y = {**x, key: round(g["t0"] + (x[key] - g["start"]) * k, 3)}
                if "e" in x:
                    y["e"] = round(min(g["t1"], g["t0"] + (x["e"] - g["start"]) * k), 3)
                out.append(y)
    return out


def words(src_words: list[dict], segs: list[dict]) -> list[dict]:
    """Слова склейки. На повторе субтитров нет, но мат там звучит ещё раз: помечаем такие слова x."""
    main = move(src_words, segs, ("teaser", "part", "final"))
    again = [{**w, "x": 1} for w in move(src_words, segs, ("replay",))]
    return sorted(main + again, key=lambda w: w["s"])


# ---------- надписи ----------
def money(v: float, lang: str = "ru") -> str:
    return f"{v:,.0f}".replace(",", " " if lang == "ru" else ",")


def short_money(v: float, lang: str = "ru") -> str:
    """1000000 → лям, 2500000 → 2,5 ляма, 640000 → 640к"""
    v = abs(v)
    if lang != "ru":
        return f"{v / 1e6:.1f}".removesuffix(".0") + "M" if v >= 950_000 else f"{round(v / 1000)}K" if v >= 1000 else str(round(v))
    if v >= 950_000:
        m = round(v / 1e6, 1)
        if m == 1:
            return "лям"
        whole = m == int(m)
        return f"{int(m)} {plural(int(m), 'лям', 'ляма', 'лямов')}" if whole else f"{str(m).replace('.', ',')} ляма"
    return f"{round(v / 1000)}к" if v >= 1000 else str(round(v))


def rubric(template: str, name: str, counter: dict | None, day: int, lang: str = "ru") -> str:
    """«{name} слил *{delta}* за стрим». Сумма берётся из счётчика, поэтому всегда с ним совпадает."""
    data = {"name": name, "day": day}
    pts = sorted((counter or {}).get("points") or [], key=lambda p: p["t"])
    if len(pts) >= 2:
        data |= {"delta": short_money(pts[-1]["v"] - pts[0]["v"], lang), "last": short_money(pts[-1]["v"], lang)}
    need = set(re.findall(r"{(\w+)}", template))
    if need - {"name", "day", "delta", "last"}:
        raise StoryError("В рубрике можно писать {name}, {delta}, {last} и {day}")
    if need & {"delta", "last"} and "delta" not in data:
        raise StoryError("Для этой рубрики нужен счётчик хотя бы с двумя числами")
    if "name" in need and not name:
        raise StoryError("Для этой рубрики нужно имя: выбери стримера у видео")
    return re.sub(r"{(\w+)}", lambda m: str(data[m[1]]), template)


def counter_events(counter: dict, segs: list[dict], lang: str = "ru") -> list[dict]:
    """Счётчик бежит к новому числу. В финале-затравке его нет, чтобы не выдать итог."""
    pts = sorted(counter["points"], key=lambda p: p["t"])
    unit, label = counter.get("unit") or "", (counter.get("label") or "").upper()
    live = [g for g in segs if g["kind"] in ("part", "final")]
    cur, marks = pts[0]["v"], []
    for g in live:
        before = [p["v"] for p in pts if p["t"] <= g["start"]]
        if before and before[-1] != cur:
            cur = before[-1]
            marks.append((g["t0"], cur))
        for p in pts:
            if g["start"] < p["t"] < g["end"] and p["v"] != cur:
                cur = p["v"]
                marks.append((g["t0"] + p["t"] - g["start"], cur))
    total, val, ev = segs[-1]["t1"], pts[0]["v"], []
    t = 0.0 if segs[0]["kind"] != "teaser" else live[0]["t0"]

    def put(a, b, v, color=None):
        if b - a > 0.005:
            ev.append({"kind": "counter", "s": round(a, 3), "e": round(b, 3), "x": 60, "y": 170, "text": money(v, lang) + unit,
                       "label": label, "color": color})

    for i, (at, new) in enumerate(marks):
        put(t, at, val)
        stop = marks[i + 1][0] if i + 1 < len(marks) else total
        run = min(0.8, (stop - at) * 0.8)
        color = "#ff5a5a" if new < val else "#7ae067"
        n = max(1, round(run * 15))
        for k in range(n):
            put(at + run * k / n, at + run * (k + 1) / n, val + (new - val) * (1 - (1 - (k + 1) / n) ** 2), color)
        hold = min(stop, at + run + 0.7)
        put(at + run, hold, new, color)
        val, t = new, hold
    put(t, total, val)
    return ev


def clean_chat(msgs: list[dict], extra=()) -> list[dict]:
    """Ников нет. Ссылки, команды, повторы, мат и длинные сообщения выбрасываем."""
    out, seen = [], set()
    for m in msgs:
        t = re.sub(r"\s+", " ", re.sub(r"@\w+", "", m["text"])).strip()
        low = t.lower()
        if (not t or t[0] in "!/" or re.search(r"https?:|www\.|\w\.(ru|com|gg|tv|io)\b", low) or len(t) > 24 or low in seen
                or any(is_bad(w, extra) for w in t.split())):
            continue
        seen.add(low)
        out.append({"s": m["t"], "text": t})
    return out


def chat_events(msgs: list[dict], segs: list[dict], y: int = 1130, rows: int = 3, count: int = 5) -> list[dict]:
    """Новое сообщение встаёт снизу, старые поднимаются. Только в развязке."""
    ms, last = [], -9.0
    for m in sorted(move(msgs, segs, ("final",)), key=lambda m: m["s"]):
        if m["s"] - last >= 0.5:
            ms.append(m)
            last = m["s"]
    ms = ms[:count]
    if not ms:
        return []
    end = next(g["t1"] for g in segs if g["kind"] == "final")
    till = lambda m: min(end, m["s"] + 2.5)  # noqa: E731
    stops = sorted({m["s"] for m in ms} | {till(m) for m in ms})
    ev = []
    for a, b in zip(stops, stops[1:]):
        now = [m for m in ms if m["s"] <= a and till(m) >= b][-rows:]
        for i, m in enumerate(now):
            ev.append({"kind": "chat", "s": a, "e": b, "x": 70, "y": y + (rows - len(now) + i) * 118, "text": m["text"], "rise": m["s"] == a})
    return ev


def events(segs: list[dict], opt: dict, chat: list[dict], extra=()) -> list[dict]:
    ev = [{"kind": "card", "s": g["t0"], "e": g["t1"], "x": 540, "y": 860, "text": wrap(g["text"].upper(), 14)} for g in segs if g["kind"] == "card"]
    ev += [{"kind": "label", "s": g["t0"], "e": g["t1"], "x": 1020, "y": 180, "text": "ПОВТОР" if opt.get("lang", "ru") == "ru" else "REPLAY"} for g in segs if g["kind"] == "replay"]
    c = opt.get("counter")
    if c and len(c.get("points") or []) >= 2:
        ev += counter_events(c, segs, opt.get("lang", "ru"))
    if opt["chat"]:
        ev += chat_events(clean_chat(chat, extra), segs)
    if q := (opt.get("question") or "").strip():
        total = segs[-1]["t1"]
        ev.append({"kind": "question", "s": max(0, total - QUESTION), "e": total, "x": 540, "y": 1010, "text": wrap(q.upper(), 16)})
    return ev


def wrap(text: str, width: int) -> str:
    """Переносим сами: так перенос одинаков в предпросмотре и в готовом ролике."""
    rows = [""]
    for w in text.split():
        if rows[-1] and len((rows[-1] + " " + w).replace("*", "")) > width:
            rows.append(w)
        else:
            rows[-1] = f"{rows[-1]} {w}".strip()
    return "\n".join(rows)


def check_spec(spec: dict, duration: float) -> dict:
    """Приводит запрос к безопасному виду: куски по порядку, пик внутри последнего."""
    parts = sorted(({"start": max(0.0, float(p["start"])), "end": min(duration, float(p["end"])), "card": str(p.get("card") or "").strip()[:60]}
                    for p in spec.get("parts") or []), key=lambda p: p["start"])
    if not 1 <= len(parts) <= 6:
        raise StoryError("Выбери от 2 до 6 кусков")
    if any(p["end"] - p["start"] < 0.5 for p in parts):
        raise StoryError("Каждый кусок должен длиться хотя бы полсекунды")
    opt = {k: spec.get(k, v) for k, v in DEFAULTS.items()}
    peak = spec.get("peak")
    last = parts[-1]
    if peak:
        a = max(last["start"], min(float(peak["start"]), last["end"] - 0.5))
        peak = {"start": round(a, 3), "end": round(min(last["end"], max(a + 0.5, float(peak["end"]))), 3)}
    c = opt["counter"]
    if c:
        pts = [{"t": float(p["t"]), "v": float(p["v"])} for p in c.get("points") or [] if p.get("t") is not None and p.get("v") is not None]
        opt["counter"] = {"label": str(c.get("label") or "")[:20], "unit": str(c.get("unit") or "")[:6], "points": pts} if len(pts) >= 2 else None
    opt["question"] = str(opt["question"] or "")[:60]
    return {**{k: opt[k] for k in DEFAULTS}, "parts": parts, "peak": peak}
