"""Субтитры: разбивка слов на короткие строки и файл ASS для ffmpeg."""
import re
from difflib import SequenceMatcher

from . import brand, overlays

def group(words: list[dict], max_words: int = 3, max_chars: int = 18) -> list[dict]:
    """Слова → фразы по 1–3 слова: так их успевают прочитать на телефоне."""
    out, cur = [], []
    for w in words:
        text = w["w"].strip()
        if not text:
            continue
        if cur and (len(cur) >= max_words or len(" ".join(x["w"] for x in cur)) + 1 + len(text) > max_chars
                    or w["s"] - cur[-1]["e"] > 0.6 or cur[-1]["w"].endswith((".", "!", "?", "…"))):
            out.append(cur)
            cur = []
        cur.append({"s": w["s"], "e": w["e"], "w": text})
    if cur:
        out.append(cur)
    return [{"s": c[0]["s"], "e": c[-1]["e"], "text": " ".join(x["w"] for x in c), "words": c} for c in out]


def phrases(chunks: list[dict], limit: int = 70) -> list[dict]:
    """Короткие строки → фразы целиком: по обрывкам из трёх слов перевести нельзя."""
    out: list[dict] = []
    for w in (w for c in chunks for w in c.get("words") or []):
        cur = out[-1] if out else None
        if not cur or cur["text"].endswith((".", "!", "?", "…")) or w["s"] - cur["e"] > 0.7 or len(cur["text"]) + len(w["w"]) >= limit:
            out.append({"s": w["s"], "e": w["e"], "text": w["w"], "words": [w]})
        else:
            cur["text"], cur["e"] = f"{cur['text']} {w['w']}", w["e"]
            cur["words"].append(w)
    return out


def spread(phrase: dict, text: str) -> list[dict]:
    """Переведённая фраза → строки субтитров: время делим по длине слов."""
    parts = text.split()
    size = sum(len(p) + 1 for p in parts)
    t, out = phrase["s"], []
    for p in parts:
        d = (phrase["e"] - phrase["s"]) * (len(p) + 1) / size
        out.append({"s": round(t, 3), "e": round(t + d, 3), "w": p})
        t += d
    return group(out)


def refit(phrase: dict, text: str) -> list[dict]:
    """Исправленная фраза на том же языке: узнанные слова остаются на своём времени, новые встают между ними."""
    bare = lambda t: re.sub(r"\W+", "", t.lower()).replace("ё", "е")  # noqa: E731
    new, old = text.split(), phrase.get("words") or []
    if not new:
        return []
    at: list = [None] * len(new)
    for a, b, n in SequenceMatcher(None, [bare(w["w"]) for w in old], [bare(w) for w in new], False).get_matching_blocks():
        for k in range(n):
            at[b + k] = (old[a + k]["s"], old[a + k]["e"])
    if not any(at):
        return spread(phrase, text)
    out, i = [], 0
    while i < len(new):
        if at[i]:
            out.append({"s": at[i][0], "e": at[i][1], "w": new[i]})
            i += 1
            continue
        j = i
        while j < len(new) and not at[j]:
            j += 1
        lo = out[-1]["e"] if out else phrase["s"]
        hi = max(lo + 0.05 * (j - i), at[j][0] if j < len(new) else phrase["e"])
        size, t = sum(len(w) + 1 for w in new[i:j]), lo
        for w in new[i:j]:
            d = (hi - lo) * (len(w) + 1) / size
            out.append({"s": round(t, 3), "e": round(t + d, 3), "w": w})
            t += d
        i = j
    return group(out)


def retext(chunk: dict, text: str) -> dict:
    """Пользователь поправил текст: сохраняем тайминги слов, если их число то же, иначе делим поровну."""
    parts = text.split()
    old = chunk.get("words") or []
    if len(parts) == len(old):
        words = [{**o, "w": p} for o, p in zip(old, parts)]
    else:
        step = (chunk["e"] - chunk["s"]) / max(1, len(parts))
        words = [{"s": chunk["s"] + i * step, "e": chunk["s"] + (i + 1) * step, "w": p} for i, p in enumerate(parts)]
    return {"s": chunk["s"], "e": chunk["e"], "text": " ".join(parts), "words": words}


def split_pause(s: float, e: float, pause) -> list[tuple[float, float]]:
    """Отрезок ролика → отрезки с учётом баннера-паузы: на ней текста нет, после неё всё сдвинуто."""
    if not pause:
        return [(s, e)]
    at, d = pause
    out = [(s, min(e, at))] if s < at else []
    if e > at:
        out.append((max(s, at) + d, e + d))
    return [(a, b) for a, b in out if b - a > 0.01]


def for_clip(chunks: list[dict], start: float, end: float, speed: float, pause=None, hide=None) -> list[dict]:
    """Время исходника → время готового ролика. hide закрывает отдельные слова (мат)."""
    out = []
    for c in chunks:
        if c["e"] <= start or c["s"] >= end or not c["text"]:
            continue
        t = lambda x: max(0.0, (min(x, end) - start) / speed)  # noqa: E731
        out.append({"s": t(c["s"]), "e": t(c["e"]),
                    "words": [{"s": t(w["s"]), "w": hide(w["w"]) if hide else w["w"]} for w in c["words"]]})
    for a, b in zip(out, out[1:]):  # не мигаем в коротких паузах и не накладываемся
        if b["s"] - a["e"] < 0.35:
            a["e"] = b["s"]
    if not pause:
        return out
    at, d = pause
    cut = []
    for c in out:
        for s, e in split_pause(c["s"], c["e"], pause):
            late = s >= at
            words = [{**w, "s": max(s, w["s"] + (d if late else 0))} for w in c["words"] if (w["s"] >= at) == late]
            if words:
                cut.append({"s": s, "e": e, "words": words})
    return cut


def accents(text: str) -> list[tuple[str, bool]]:
    """«слил *лям* за стрим» → [(«слил », нет), («лям», да), («за стрим», нет)]"""
    return [(p, i % 2 == 1) for i, p in enumerate(re.split(r"\*([^*\n]+)\*", text)) if p]


def _time(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def rgb(hex_: str) -> str:
    h = str(hex_).lstrip("#")
    return h if re.fullmatch(r"[0-9a-fA-F]{6}", h) else "FFFFFF"


def _color(hex_: str, alpha: str = "00") -> str:
    h = hex_.lstrip("#")
    if len(h) != 6 or any(c not in "0123456789abcdefABCDEF" for c in h):
        h = "FFFFFF"
    return f"&H{alpha}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def _safe(text: str) -> str:
    return text.replace("\\", "⧵").replace("{", "(").replace("}", ")").replace("\n", "\\N").replace("\r", "")


def _enter(anim: str | None, x: float, y: float, first: bool = True) -> str:
    """Место надписи и её появление. Кривые те же, что в stage.js."""
    if first and anim == "pop":
        return f"\\pos({x:g},{y:g})\\fscx70\\fscy70\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)"
    if first and anim == "rise":
        return f"\\move({x:g},{y + 50:g},{x:g},{y:g},0,140)\\fad(80,0)"
    return f"\\pos({x:g},{y:g})"


def ass(caption_chunks: list[dict], cap: dict, hook: dict, duration: float, pause=None, events: list[dict] = (), tag: dict | None = None,
        outro: dict | None = None) -> str:
    def style(name: str, s: dict) -> str:
        family = brand.family(s.get("font"))
        size = int(s.get("size", 112))
        boxed = s.get("style") == "box"
        # BorderStyle 3 — плашка: её цвет берётся из OutlineColour
        back = _color(s.get("box_color", "#000000"), "00") if boxed else "&H00000000"
        border = (3, max(8, size // 5), 0) if boxed else (1, max(4, size // 11), max(2, size // 26))
        return (f"Style: {name},{family},{size},{_color(s.get('color', '#FFFFFF'))},&H000000FF,{back},&H80000000,"
                f"{-1 if family == 'Rubik' else 0},0,0,0,100,100,0,0,{border[0]},{border[1]},{border[2]},5,60,60,0,1")

    out = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0",
           "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
           "MarginR, MarginV, Encoding", style("Cap", cap), style("Hook", hook), style("Tag", {**(tag or {}), "style": "bold"}), style("Outro", {**(outro or {}), "style": "box"}), *overlays.ass_styles(), "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def add(layer, s, e, name, y, text, anim=None, first=True, x=0.5):
        if e - s > 0.01:
            out.append(f"Dialogue: {layer},{_time(s)},{_time(e)},{name},,0,0,0,,{{{_enter(anim, round(x * 1080), round(y * 1920), first)}}}{text}")

    if cap.get("on"):
        y = float(cap.get("y", 0.72))
        upper = cap.get("upper")
        accent, plain, anim = _color(cap.get("accent", "#FFE14D")), _color(cap.get("color", "#FFFFFF")), cap.get("anim")
        for c in caption_chunks:
            words = [_safe(w["w"].upper() if upper else w["w"]) for w in c["words"]]
            if cap.get("style") not in ("karaoke", "word"):
                add(1, c["s"], c["e"], "Cap", y, " ".join(words), anim)
                continue
            for i, w in enumerate(c["words"]):  # подсвечиваем слово, которое звучит сейчас
                s = c["s"] if i == 0 else max(c["s"], w["s"])
                e = c["words"][i + 1]["s"] if i + 1 < len(words) else c["e"]
                if cap["style"] == "word":  # одно слово крупно
                    add(1, s, e, "Cap", y, words[i], anim)
                    continue
                line = " ".join(f"{{\\1c{accent}&}}{x}{{\\1c{plain}&}}" if j == i else x for j, x in enumerate(words))
                add(1, s, e, "Cap", y, line, anim, i == 0)
    if (hook.get("text") or "").strip():
        end = min(duration, float(hook.get("dur") or 0) or duration)
        main, accent = _color(hook.get("color", "#FFFFFF")), _color(hook.get("accent", "#FFE14D"))
        # цвет переключаем только на границах *главного слова*, иначе плашка рвётся на куски
        text = "".join(f"{{\\1c{accent}&}}{_safe(t)}{{\\1c{main}&}}" if hit else _safe(t) for t, hit in accents(hook["text"].strip()))
        for i, (s, e) in enumerate(split_pause(0, end, pause)):
            add(2, s, e, "Hook", float(hook.get("y", 0.14)), text, hook.get("anim"), i == 0)
    if tag and (tag.get("text") or "").strip():  # подпись канала держится весь ролик
        add(0, 0, duration, "Tag", float(tag["y"]), f"{{\\alpha&H{round((1 - float(tag['opacity'])) * 255):02X}&}}" + _safe(tag["text"].strip()), x=float(tag["x"]))
    if outro and (outro.get("text") or "").strip():
        add(2, max(0, duration - float(outro["dur"])), duration, "Outro", float(outro["y"]), _safe(outro["text"].strip()), "pop")
    out += overlays.ass_events(events, _time, _safe)
    return "\n".join(out) + "\n"
