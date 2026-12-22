"""Фильмы и сериалы: склейки, моменты по сценам и репликам, кадр, который следит за лицом."""
import subprocess
from pathlib import Path

import numpy as np

from . import config, media
from .faces import MODEL

HOP = 0.5  # шаг оценки, секунды


def cuts(video: Path, duration: float, on_progress=None, cancelled=None, start: float = 0) -> list[float]:
    """Времена монтажных склеек на участке start … start + duration, с точностью до кадра.

    Сравниваем цвет соседних кадров, а не только яркость: склейка между двумя одинаково светлыми
    планами иначе теряется. Быстрое движение отсекаем сравнением с соседями.
    """
    fps = media.probe(video)["fps"] or 25.0
    w, h = 64, 36
    size = w * h * 3
    p = subprocess.Popen([config.ffmpeg(), "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(video), "-an", "-sn",
                          "-vf", f"fps={fps},scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    diff, last, n = [np.zeros(1, np.float32)], None, 0
    try:
        while buf := p.stdout.read(size * 512):
            if cancelled and cancelled():
                raise media.Cancelled()
            x = np.frombuffer(buf[: len(buf) // size * size], np.uint8).reshape(-1, size).astype(np.int16)
            if not len(x):
                break
            if last is not None:
                x = np.concatenate([last, x])
            if len(x) > 1:
                diff.append((np.abs(np.diff(x, axis=0)).mean(1) / 255).astype(np.float32))
            last = x[-1:]
            n += len(buf) // size
            if on_progress and duration:
                on_progress(min(0.99, n / fps / duration))
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdout.close()
    d = np.concatenate(diff)
    out: list[float] = []
    for k in np.flatnonzero(d > 0.07):
        near = np.concatenate([d[max(0, k - 8): k], d[k + 1: k + 9]])
        if len(near) and d[k] > 4 * np.median(near) + 0.03 and d[k] >= near.max():
            t = start + k / fps
            if not out or t - out[-1] > 0.25:
                out.append(round(float(t), 3))
    return out


def bars(video: Path, duration: float) -> float:
    """Какую долю высоты занимает картинка без чёрных полос сверху и снизу (1 — полос нет)."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    inner = []
    try:
        for k in np.linspace(0.15, 0.85, 9):
            cap.set(cv2.CAP_PROP_POS_MSEC, duration * 1000 * k)
            ok, img = cap.read()
            if not ok:
                continue
            row = img.max(axis=2).mean(axis=1)
            lit = np.flatnonzero(row > 14)
            if len(lit) > 0.3 * len(row):  # совсем тёмный кадр ни о чём не говорит
                top, low = lit[0], len(row) - 1 - lit[-1]
                inner.append(1 - 2 * min(top, low) / len(row))
    finally:
        cap.release()
    h = max(inner, default=1.0)  # самая высокая картинка: тёмный верх сцены за полосу не принимаем
    return round(float(h), 3) if h < 0.97 else 1.0


def moments(duration: float, cut: list[float], words: list[dict], loud: np.ndarray, extra: np.ndarray | None = None, count: int = 12,
            min_len: float = 25, max_len: float = 60) -> list[dict]:
    """Законченные сцены: начинаются со склейки или реплики, кончаются после реплики.

    Ценим плотный диалог, быстрый монтаж и перепады громкости. Титры в начале и в конце не берём.
    """
    if duration < 5:
        return []
    if duration < 600:
        first, last = 0.0, duration
    else:
        first, last = min(120, duration * 0.02), duration * 0.94
    min_len = min(min_len, last - first)
    max_len = max(min_len, min(max_len, last - first))
    n = int(duration / HOP) + 1
    talk, fast = np.zeros(n), np.zeros(n)
    for w in words:
        talk[int(w["s"] / HOP): int(w["e"] / HOP) + 1] = 1
        if w["w"].rstrip().endswith(("!", "?")):
            talk[int(w["s"] / HOP): int(w["e"] / HOP) + 1] = 1.8
    for t in cut:
        fast[min(n - 1, int(t / HOP))] += 1
    fast = np.clip(np.convolve(fast, np.ones(20), "same") / 6, 0, 1)  # 6 склеек за 10 секунд — уже экшен
    jump = np.zeros(n)
    if len(loud):
        k = int(HOP / media.HOP)
        x = np.array([loud[i * k:(i + 1) * k].max() if i * k < len(loud) else -60 for i in range(n)])
        jump = np.clip((x - np.percentile(x, 60)) / 18, 0, 1)
    more = np.array([extra[int(i * HOP / media.HOP)] if int(i * HOP / media.HOP) < len(extra) else 0 for i in range(n)]) if extra is not None else 0
    heat = 0.9 * talk + 0.7 * fast + 0.6 * jump + 1.2 * more
    fresh = {max(first, w["s"] - 0.2) for i, w in enumerate(words) if first <= w["s"] <= last and (i == 0 or w["s"] - words[i - 1]["e"] > 1.2)}
    said = np.array([w["e"] for w in words])

    def calm(t: float) -> bool:  # склейка посреди фразы — плохое начало
        i = int(np.searchsorted(said, t, "right")) - 1
        return i < 0 or words[i]["w"].rstrip().endswith((".", "!", "?", "…")) or t - said[i] > 0.5
    begins = sorted(fresh | {t for t in [first, *cut] if first <= t <= last and calm(t)})
    ends = sorted({w["e"] + 0.35 for i, w in enumerate(words) if i == len(words) - 1 or words[i + 1]["s"] - w["e"] > 0.7
                   or w["w"].rstrip().endswith((".", "!", "?", "…"))} | set(cut) | {last})
    if not words:
        ends = sorted({*cut, last})
    ends_a = np.array([e for e in ends if first < e <= last] or [last])
    c = np.cumsum(np.insert(heat, 0, 0.0))
    cands = []
    for a in begins:
        for want in (min_len, (min_len + max_len) / 2, max_len):
            fit = ends_a[(ends_a >= a + min_len) & (ends_a <= a + max_len)]
            b = float(fit[np.abs(fit - a - want).argmin()]) if len(fit) else min(last, a + want)
            if b - a < min_len - 0.01:
                continue
            i, j = int(a / HOP), max(int(a / HOP) + 1, int(b / HOP))
            tail = heat[max(i, j - 12): j].mean()  # сильный конец важнее ровной середины
            cands.append(((c[j] - c[i]) / (j - i) + 0.4 * tail + 0.3 * heat[i: i + 8].mean()
                          + (0.35 if a in fresh else 0) + 0.25 * ((b - a) / max_len), a, b))
    cands.sort(key=lambda x: (-x[0], x[1]))
    out: list[dict] = []
    for v, a, b in cands:
        if len(out) >= count or v < 0.35 * cands[0][0]:
            break
        if any(a < m["end"] and m["start"] < b for m in out):
            continue
        i, j = int(a / HOP), int(b / HOP) + 1
        out.append({"start": round(a, 2), "end": round(b, 2), "score": v, "peak": round(a + int(heat[i:j].argmax()) * HOP, 1),
                    "text": " ".join(w["w"] for w in words if a <= w["s"] < b)[:160],
                    "why": [w for w, on in (("диалог", talk[i:j].mean() > 0.55), ("быстрый монтаж", fast[i:j].mean() > 0.6)) if on]})
    top = max((m["score"] for m in out), default=1) or 1
    for m in out:
        m["score"] = round(100 * m["score"] / top)
    return out


def follow(video: Path, start: float, end: float, cut: list[float]) -> list[dict]:
    """Куда смотреть в каждом плане: [{t, x}] — с секунды t середина кадра в доле ширины x.

    Внутри плана кадр стоит на месте, как у живого оператора: ползущая рамка укачивает.
    """
    import cv2

    marks = [start, *[t for t in cut if start + 0.3 < t < end - 0.3], end]
    cap = cv2.VideoCapture(str(video))
    det = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), 0.6)
    out, x = [], 0.5
    try:
        for a, b in zip(marks, marks[1:]):
            xs, ws = [], []
            for t in np.linspace(a + 0.1, b - 0.1, min(5, max(2, int(b - a) + 1))):
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                ok, img = cap.read()
                if not ok:
                    continue
                k = min(1.0, 960 / img.shape[1])
                img = cv2.resize(img, None, fx=k, fy=k) if k < 1 else img
                det.setInputSize((img.shape[1], img.shape[0]))
                got = det.detect(img)[1]
                if got is not None:
                    f = max(got, key=lambda q: q[2] * q[3])  # самое крупное лицо — о нём и сцена
                    xs.append((f[0] + f[2] / 2) / img.shape[1])
                    ws.append(f[2] * f[3])
            x = float(np.median(xs)) if xs else 0.5
            if not out or abs(out[-1]["x"] - x) > 0.04:
                out.append({"t": round(a, 3), "x": round(x, 3)})
    finally:
        cap.release()
    return out
