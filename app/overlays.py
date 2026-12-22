"""Надписи историй: плашки, счётчик, чат, «ПОВТОР», вопрос. Один набор чисел для ffmpeg и предпросмотра."""

FONT = "Montserrat ExtraBold"
# size — высота строки ASS; anchor: 5 центр, 7 левый верх, 9 правый верх; plate — цвет и прозрачность подложки
STYLES = {
    "card": {"size": 150, "anchor": 5, "color": "#ffffff", "outline": 9},
    "label": {"size": 84, "anchor": 9, "color": "#ffffff", "plate": "#e03c3c", "alpha": 1.0, "pad": 14},
    "counter": {"size": 118, "anchor": 7, "color": "#ffffff", "plate": "#101018", "alpha": 0.7, "pad": 16, "small": 58},
    "chat": {"size": 82, "anchor": 7, "color": "#ffffff", "plate": "#343a5a", "alpha": 0.85, "pad": 14},
    "question": {"size": 130, "anchor": 5, "color": "#ffffff", "outline": 9, "accent": "#ffe14d"},
}


def _bgr(h: str, alpha: float = 1.0) -> str:
    return f"&H{round((1 - alpha) * 255):02X}{h[5:7]}{h[3:5]}{h[1:3]}".upper()


def ass_styles() -> list[str]:
    out = []
    for name, s in STYLES.items():
        plate = _bgr(s["plate"], s["alpha"]) if "plate" in s else "&H00000000"
        border = f"3,{s['pad']},0" if "plate" in s else f"1,{s['outline']},2"
        out.append(f"Style: ov_{name},{FONT},{s['size']},{_bgr(s['color'])},&H000000FF,{plate},{plate},0,0,0,0,100,100,0,0,"
                   f"{border},{s['anchor']},50,50,0,1")
    return out


def ass_events(events, time, safe) -> list[str]:
    from .captions import accents

    out = []
    for e in events:
        if e["e"] - e["s"] <= 0.01:
            continue
        s = STYLES[e["kind"]]
        pos = f"\\pos({e['x']},{e['y']})"
        if e.get("rise"):
            pos = f"\\move({e['x']},{e['y'] + 40},{e['x']},{e['y']},0,140)\\fad(100,0)"
        elif e["kind"] == "card":
            pos += "\\fad(120,120)"
        text = safe(e["text"])
        if e["kind"] == "question":
            text = "".join(f"{{\\1c{_bgr(s['accent'])}&}}{safe(t)}{{\\1c{_bgr(s['color'])}&}}" if hit else safe(t)
                           for t, hit in accents(e["text"]))
        if e.get("color"):
            text = f"{{\\1c{_bgr(e['color'])}&}}{text}"
        if e.get("label"):
            text = f"{{\\fs{s['small']}}}{safe(e['label'])}\\N{{\\fs{s['size']}}}{text}"
        out.append(f"Dialogue: 3,{time(e['s'])},{time(e['e'])},ov_{e['kind']},,0,0,0,,{{{pos}}}{text}")
    return out


def for_clip(events, start: float, end: float, speed: float, pause=None) -> list[dict]:
    """Время исходника → время ролика, с разрывом на баннере-паузе."""
    from .captions import split_pause

    out = []
    for e in events or []:
        a, b = max(start, e["s"]), min(end, e["e"])
        if b - a <= 0.01:
            continue
        for i, (s, z) in enumerate(split_pause((a - start) / speed, (b - start) / speed, pause)):
            out.append({**e, "s": s, "e": z, "rise": bool(e.get("rise")) and i == 0 and a == e["s"]})
    return out
