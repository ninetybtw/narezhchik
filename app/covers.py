"""Обложка: выбираем удачный кадр ролика и собираем его тем же рендером, что и сам ролик, с крупной надписью."""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import brand, config, db, media, render

PLACES = {"top": 0.24, "middle": 0.5, "bottom": 0.72}


def moments(video: Path, clip: dict, peak: float, count: int = 4, shots: int = 24) -> list[float]:
    """Секунды записи с лучшими кадрами: резкие, светлые, с крупным лицом, ближе к сильному месту."""
    import cv2

    from .faces import MODEL

    a, b = clip["start"], clip["end"]
    cap, det = cv2.VideoCapture(str(video)), cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), 0.6)
    rows = []
    try:
        for t in np.linspace(a + 0.2, max(a + 0.3, b - 0.3), shots):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, img = cap.read()
            if not ok:
                continue
            k = min(1.0, 640 / img.shape[1])
            img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
            g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            det.setInputSize((img.shape[1], img.shape[0]))
            f = det.detect(img)[1]
            face = max((q[2] * q[3] * q[-1] for q in f), default=0) / g.size if f is not None else 0
            rows.append((float(t), float(np.log1p(cv2.Laplacian(g, cv2.CV_64F).var())), float(g.mean()), float(face)))
    finally:
        cap.release()
    if not rows:
        return []
    t, sharp, light, face = (np.array(x) for x in zip(*rows))
    unit = lambda x: (x - x.min()) / (np.ptp(x) or 1)  # noqa: E731
    v = unit(sharp) + 0.9 * unit(np.sqrt(face)) + 0.5 * np.exp(-np.abs(t - peak) / 4) - 1.5 * (light < 25) - 0.5 * (light > 235)
    out: list[float] = []
    for i in np.argsort(-v, kind="stable"):
        if all(abs(t[i] - x) > max(0.8, (b - a) / 12) for x in out):
            out.append(round(float(t[i]), 2))
        if len(out) >= count:
            break
    return out


def look(clip: dict, text: str, place: str) -> dict:
    """Оформление ролика без субтитров и баннера, вместо них крупная надпись."""
    st = render.merge(render.DEFAULTS, clip["settings"])
    size = 210 if len(text) <= 12 else 170 if len(text) <= 24 else 130
    if st["hook"]["font"] == "unbounded":
        size = round(size * .78)
    accent = st["captions"]["accent"] if st["hook"]["style"] == "box" else st["hook"]["accent"]
    return render.merge(st, {"captions": {"on": False}, "banner": {"id": None}, "tag": {"text": ""}, "outro": {"text": ""}, "bar": {"on": False}, "punch": {"on": False},
                             "music": {"id": None}, "speed": 1.0, "ads": st["ads"],
                             "hook": {"text": text.upper(), "style": "bold", "size": size, "color": "#ffffff", "accent": accent, "y": PLACES.get(place, .5), "dur": 0, "anim": "none"}})


def make(clip: dict, source: dict, video: Path, times: list[float], text: str, place: str, fon: tuple[Path, bool] | None) -> list[dict]:
    """Рисует варианты. → [{file, t}]"""
    drop(clip["id"], keep=(clip.get("cover") or {}).get("file"))
    st = look(clip, text, place)
    tag = np.random.default_rng().integers(1 << 30)

    def one(k):
        i, t = k
        name = f"{clip['id']}-{tag:x}{i}.jpg"
        t = min(t, source["duration"] - 0.2)
        render.still({**clip, "start": t, "end": t + 1, "settings": st}, source, video, config.COVERS / name, fon, brand.logo_file(st["logo"]["id"]))
        return {"file": name, "t": t}
    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(one, enumerate(times)))


def file(name: str | None) -> Path | None:
    p = config.COVERS / name if name and re.fullmatch(r"[\w-]+\.jpg", name) else None
    return p if p and p.exists() else None


def of(clip: dict | None) -> Path | None:
    return file(((clip or {}).get("cover") or {}).get("file"))


def drop(clip_id: str, keep: str | None = None) -> None:
    """Стирает невыбранные варианты. Картинку, которой пользуется копия ролика, не трогает."""
    used = {(c.get("cover") or {}).get("file") for c in db.all("clips") if c["id"] != clip_id}
    for p in config.COVERS.glob(f"{clip_id}-*.jpg"):
        if p.name != keep and p.name not in used:
            p.unlink(missing_ok=True)


def moment_ms(clip: dict, video: Path) -> int:
    """Где в готовом файле кадр обложки, в миллисекундах: Instagram берёт обложку из самого ролика."""
    c, st = clip.get("cover") or {}, render.merge(render.DEFAULTS, clip["settings"])
    if st["cover"]["embed"]:
        return max(0, round((media.probe(video)["duration"] - render.COVER_TAIL / 2) * 1000))
    return max(0, round((c["t"] - clip["start"]) / (st["speed"] or 1) * 1000)) if c.get("t") is not None else 0
