"""Глаза и уши для отбора: кадры момента, события звука, интонация голоса, пересмотры зрителей.

Всё считается на этом компьютере. Модели получают готовую картинку и короткий текст, а не видео.
"""
import subprocess
from pathlib import Path

import numpy as np

from . import config, media, sounds

# классы AudioSet, которые что-то говорят о моменте
EVENTS = {"смех": range(13, 19), "крик": range(6, 12), "плач": range(19, 24), "пение": range(24, 32), "аплодисменты": (56, 57, 58, 62),
          "толпа ликует": (61,), "музыка": (132,), "выстрелы": range(421, 426), "взрыв": (420, 429, 430)}
CELL = (480, 270)


def frames(video: Path, m: dict, face: list[float] | None = None, duration: float = 1e9) -> bytes | None:
    """Лист кадров момента (JPEG): сверху экран целиком, снизу лицо крупно, на каждом кадре подписано время."""
    import cv2

    a, b, p = m["start"], m["end"], m.get("peak") or (m["start"] + m["end"]) / 2
    times = [a + 0.4, max(a, p - 1.5), min(b, p + 0.4), min(b, p + 2), (p + b) / 2 + 1, b - 0.4]
    near, times = sorted({round(min(max(a, t), b - 0.1, duration - 0.1), 1) for t in times}), []
    for t in near:
        if not times or t - times[-1] >= 0.8:  # одинаковые кадры только занимают место
            times.append(t)
    if face and face[2] > 0.5:
        face = None  # лицо и так крупно
    cap = cv2.VideoCapture(str(video))
    top, low = [], []
    try:
        for t in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, img = cap.read()
            if not ok:
                continue
            top.append(_cell(cv2, img, f"{int(t) // 60}:{t % 60:04.1f}"))
            if face:
                H, W = img.shape[:2]
                x, y, w, h = face
                crop = img[int(y * H): max(int(y * H) + 2, int((y + h) * H)), int(x * W): max(int(x * W) + 2, int((x + w) * W))]
                low.append(_cell(cv2, crop, ""))
    finally:
        cap.release()
    if not top:
        return None
    cols = 3
    rows = []
    for cells in (top, low):
        while len(cells) % cols:
            cells.append(np.zeros((CELL[1], CELL[0], 3), np.uint8))
        rows += [np.hstack(cells[i:i + cols]) for i in range(0, len(cells), cols)]
    ok, jpg = cv2.imencode(".jpg", np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 78])
    return jpg.tobytes() if ok else None


def _cell(cv2, img, label: str):
    k = min(CELL[0] / img.shape[1], CELL[1] / img.shape[0])
    img = cv2.resize(img, (max(1, round(img.shape[1] * k)), max(1, round(img.shape[0] * k))), interpolation=cv2.INTER_AREA)
    out = np.zeros((CELL[1], CELL[0], 3), np.uint8)
    y, x = (CELL[1] - img.shape[0]) // 2, (CELL[0] - img.shape[1]) // 2
    out[y:y + img.shape[0], x:x + img.shape[1]] = img
    if label:
        cv2.rectangle(out, (0, 0), (96, 28), (0, 0, 0), -1)
        cv2.putText(out, label, (6, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2, cv2.LINE_AA)
    return out


def pcm(video: Path, start: float, end: float) -> np.ndarray:
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-nostdin", "-ss", f"{max(0, start):.2f}", "-t", f"{end - start:.2f}", "-i", str(video),
                          "-map", "0:a:0", *media.IN_TIME, "-ac", "1", "-ar", str(sounds.RATE), "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(raw[: len(raw) // 2 * 2], np.int16).astype(np.float32) / 32768


def mp3(video: Path, start: float, end: float) -> bytes | None:
    """Звук момента для модели, которая умеет слушать."""
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-nostdin", "-ss", f"{max(0, start):.2f}", "-t", f"{end - start:.2f}", "-i", str(video),
                          "-map", "0:a:0", "-ac", "1", "-ar", "24000", "-b:a", "48k", "-f", "mp3", "-"], capture_output=True).stdout
    return raw or None


def events(audio: np.ndarray, start: float) -> list[str]:
    """Что слышно, кроме речи: «0:42 смех, сильно»."""
    if len(audio) < sounds.RATE:
        return []
    p = sounds.scores(audio)
    out = []
    for name, ids in EVENTS.items():
        q = p[:, list(ids)].max(1)
        i = 0
        while i < len(q):
            if q[i] < 0.3:
                i += 1
                continue
            j = i
            while j + 1 < len(q) and q[j + 1] >= 0.2:
                j += 1
            t = start + i * sounds.STEP
            out.append((t, f"{int(t) // 60}:{int(t) % 60:02} {name}, {max(1, round((j - i + 1) * sounds.STEP))} сек" + (", сильно" if q[i:j + 1].max() > 0.7 else "")))
            i = j + 1
    return [x for _, x in sorted(out)][:14]


def pitch(audio: np.ndarray) -> float | None:
    """Высота голоса в герцах (медиана по громким звонким кускам)."""
    n, hop = int(0.064 * sounds.RATE), int(0.032 * sounds.RATE)
    if len(audio) < n * 4:
        return None
    x = np.lib.stride_tricks.sliding_window_view(audio, n)[::hop]
    e = (x**2).mean(1)
    x = x[e >= max(1e-6, np.percentile(e, 60))]
    if len(x) < 5:
        return None
    x = (x - x.mean(1, keepdims=True)) * np.hanning(n)
    s = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * n)) ** 2)[:, :n]
    lo, hi = sounds.RATE // 450, sounds.RATE // 70
    r = s[:, lo:hi] / np.maximum(s[:, :1], 1e-9)
    good = r.max(1) > 0.45  # звонкий звук, а не шум
    return float(np.median(sounds.RATE / (lo + r[good].argmax(1)))) if good.sum() >= 5 else None


def voice(m: dict, words: list[dict], loud: np.ndarray, audio: np.ndarray, normal: dict) -> str:
    """Чем голос в моменте отличается от обычного: громче, выше, быстрее."""
    out = []
    a, b = int(m["start"] / media.HOP), int(m["end"] / media.HOP) + 1
    seg = loud[a:b]
    if len(seg) and normal.get("loud") is not None:
        d = float(np.percentile(seg, 95)) - normal["loud"]
        if d > 5:
            out.append(f"на {d:.0f} дБ громче обычного")
        jump = float(np.max(seg[5:] - seg[:-5])) if len(seg) > 10 else 0
        if jump > 22:
            out.append("резкий скачок громкости")
    p = pitch(audio)
    if p and normal.get("pitch") and p > 1.2 * normal["pitch"]:
        out.append(f"голос выше обычного на {100 * (p / normal['pitch'] - 1):.0f}%")
    w = [x for x in words if m["start"] <= x["s"] < m["end"] and not x.get("x")]
    talk = sum(x["e"] - x["s"] for x in w)
    if len(w) >= 8 and talk > 1 and normal.get("rate") and len(w) / talk > 1.3 * normal["rate"]:
        out.append("говорит быстрее обычного")
    return ", ".join(out) or "как обычно"


def normal_voice(video: Path, duration: float, words: list[dict], loud: np.ndarray) -> dict:
    """Обычный голос этой записи: сравниваем с ней самой, а не с чужими людьми."""
    talk = sum(w["e"] - w["s"] for w in words)
    ps = [p for t in np.linspace(0.05, 0.9, 6) if (p := pitch(pcm(video, duration * t, min(duration, duration * t + 12))))]
    return {"loud": float(np.percentile(loud, 80)) if len(loud) else None, "pitch": float(np.median(ps)) if ps else None,
            "rate": len(words) / talk if talk > 20 else None}


def replay_heat(points: list[dict], hop: float, duration: float) -> np.ndarray:
    """Что зрители YouTube пересматривают чаще всего: 0..1 с шагом hop."""
    out = np.zeros(max(1, int(duration / hop)))
    if not points:
        return out
    late = [p for p in points if p["start_time"] > 0.02 * duration] or points  # начало пересматривают просто потому, что оттуда начинают
    points, v = late, np.array([p["value"] for p in late], float)
    for p, x in zip(points, np.clip((v - np.median(v)) / max(0.15, v.max() - np.median(v)), 0, 1)):
        out[max(0, int(p["start_time"] / hop)): max(0, int(p["end_time"] / hop) + 1)] = x
    return out
