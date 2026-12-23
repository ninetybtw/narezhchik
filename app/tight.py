"""Вырезание пауз: молчание в речи укорачивается, и ролик не провисает. Время ролика и записи связаны кусками."""
import numpy as np

from . import media

GAP, HEAD, TAIL = 1.1, 0.18, 0.28  # какую паузу считаем лишней, сколько тишины оставить до и после слов


def segments(words: list[dict], start: float, end: float, loud: np.ndarray | None = None, fps: int = 30) -> list[dict]:
    """Что оставить: [{start, end, t0, t1}]. Громкую паузу не трогаем: там стрельба, смех или реакция."""
    ws = [w for w in words if w["e"] > start and w["s"] < end and not w.get("x")]
    if len(ws) < 2:
        return whole(start, end, fps)
    lv = np.array([loud[int(w["s"] / media.HOP): int(w["e"] / media.HOP) + 1].max(initial=-60) for w in ws]) if loud is not None and len(loud) else np.array([0.0])
    level = float(np.median(lv))
    keep, a = [], start if ws[0]["s"] - start <= GAP else max(start, ws[0]["s"] - HEAD)
    for x, y in zip(ws, ws[1:]):
        if y["s"] - x["e"] <= GAP:
            continue
        if loud is not None and len(loud):
            quiet = loud[int((x["e"] + .2) / media.HOP): max(int((x["e"] + .2) / media.HOP) + 1, int((y["s"] - .2) / media.HOP))]
            if len(quiet) and np.percentile(quiet, 90) > level + 2:
                continue
        keep.append((a, x["e"] + TAIL))
        a = y["s"] - HEAD
    keep.append((a, end if end - ws[-1]["e"] <= GAP else ws[-1]["e"] + 0.6))
    out, t = [], 0.0
    for a, b in keep:
        n = max(1, round((b - a) * fps)) / fps  # ровно по кадрам, иначе звук уползёт от картинки
        out.append({"start": round(a, 4), "end": round(a + n, 4), "t0": round(t, 4), "t1": round(t + n, 4)})
        t += n
    return out


def whole(start: float, end: float, fps: int = 30) -> list[dict]:
    return [{"start": start, "end": end, "t0": 0.0, "t1": round(end - start, 4)}]


def place(t: float, segs: list[dict]) -> float | None:
    """Секунда записи → секунда склейки. None — это место вырезано."""
    for g in segs:
        if g["start"] <= t <= g["end"]:
            return round(g["t0"] + t - g["start"], 4)
    return None


def near(t: float, segs: list[dict]) -> float:
    """То же, но вырезанное место прижимается к ближайшему стыку."""
    for g in segs:
        if t < g["start"]:
            return g["t0"]
        if t <= g["end"]:
            return round(g["t0"] + t - g["start"], 4)
    return segs[-1]["t1"]


def spans(items: list[dict], segs: list[dict]) -> list[dict]:
    """Отрезки {s, e}: сдвигает, а что целиком в вырезанном — выбрасывает. Слова внутри строк двигаются вместе с ней."""
    out = []
    for x in items:
        s, e = near(x["s"], segs), near(x["e"], segs)
        if e - s < 0.02:
            continue
        y = {**x, "s": s, "e": e}
        if isinstance(x.get("words"), list):
            y["words"] = [{**w, "s": near(w["s"], segs), **({"e": near(w["e"], segs)} if "e" in w else {})} for w in x["words"]]
        out.append(y)
    return out


def clip_of(clip: dict, segs: list[dict]) -> dict:
    """Ролик во времени склейки: с нуля и без пауз."""
    st = {**clip["settings"]}
    if st.get("follow"):
        st["follow"] = [{**p, "t": near(p["t"], segs)} for p in st["follow"]]
    return {**clip, "start": 0.0, "end": segs[-1]["t1"], "settings": st}


def source_of(source: dict, segs: list[dict]) -> dict:
    return {**source, "joints": [t for t in (place(j, segs) for j in source.get("joints") or []) if t is not None], "overlays": spans(source.get("overlays") or [], segs)}
