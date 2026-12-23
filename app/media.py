"""Чтение видео, запуск ffmpeg, поиск ярких моментов."""
import re
import subprocess
import tempfile
from pathlib import Path

import av
import numpy as np

from . import config

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".ts", ".flv", ".gif"}
HOP = 0.1  # шаг анализа громкости, секунды


class MediaError(Exception):
    pass


class Cancelled(Exception):
    pass


def run_ffmpeg(args: list[str], duration: float = 0, on_progress=None, cancelled=None) -> None:
    """Запускает ffmpeg, сообщает прогресс 0..1, при ошибке отдаёт понятный хвост лога."""
    cmd = [config.ffmpeg(), "-hide_banner", "-nostdin", "-y", "-v", "error", "-progress", "pipe:1", *args]
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8", errors="replace")
        try:
            for line in p.stdout:
                if cancelled and cancelled():
                    raise Cancelled()
                m = re.match(r"out_time_us=(\d+)", line)
                if m and duration and on_progress:
                    on_progress(min(0.99, int(m[1]) / 1e6 / duration))
            code = p.wait()
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
        if code:
            err.seek(0)
            tail = err.read().decode("utf-8", "replace").strip()[-900:]
            raise MediaError(tail or f"ffmpeg завершился с кодом {code}")


def poster(src: Path, out: Path, at: float = 0) -> None:
    # sar: анаморфные записи приводим к квадратному пикселю, как и в рендере
    run_ffmpeg(["-ss", f"{at:.2f}", "-i", str(src), "-frames:v", "1",
                "-vf", color_fix(src) + "scale=trunc(iw*sar/2)*2:ih,setsar=1", "-q:v", "4", str(out)])


def probe(path: Path) -> dict:
    """Длительность, звук, кодеки. Размер кадра уточняется по постеру (там учтён поворот)."""
    try:
        with av.open(str(path)) as c:
            if not c.streams.video:
                raise MediaError("В файле нет видеодорожки")
            v = c.streams.video[0]
            dur = c.duration / 1e6 if c.duration else 0
            if not dur and v.duration:
                dur = float(v.duration * v.time_base)
            alpha = v.metadata.get("alpha_mode") == "1" or "a" in (v.codec_context.pix_fmt or "").replace("gray", "")
            return {"duration": round(dur, 3), "width": v.codec_context.width, "height": v.codec_context.height,
                    "fps": round(float(v.average_rate or 30), 3), "vcodec": v.codec_context.name,
                    "pix_fmt": v.codec_context.pix_fmt or "", "alpha": alpha,
                    "acodec": c.streams.audio[0].codec_context.name if c.streams.audio else None}
    except (av.error.FFmpegError, OSError) as e:
        raise MediaError(f"Не удалось прочитать файл: {e}") from e


def length(path: Path) -> float:
    """Длительность любого файла, в том числе без картинки."""
    try:
        with av.open(str(path)) as c:
            return round((c.duration or 0) / 1e6, 3)
    except (av.error.FFmpegError, OSError) as e:
        raise MediaError(f"Не удалось прочитать файл: {e}") from e


def color_fix(path: Path) -> str:
    """Начало цепочки фильтров. У HD-видео без пометки таблица цветов BT.709, так его читают и браузеры, а ffmpeg взял бы BT.601."""
    try:
        with av.open(str(path)) as c:
            v = c.streams.video[0].codec_context
            if v.colorspace in (0, 2) and v.height >= 720 and (v.pix_fmt or "").startswith("yuv"):
                return "setparams=colorspace=bt709,"
    except (av.error.FFmpegError, OSError, IndexError, AttributeError):
        pass
    return ""


def image_size(path: Path) -> tuple[int, int]:
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        return v.codec_context.width, v.codec_context.height


def make_preview(src: Path, info: dict, out: Path, on_progress=None, cancelled=None) -> Path:
    """Файл, который точно проиграет браузер. Если исходник и так годится — вернёт его."""
    plain = info["vcodec"] == "h264" and info["pix_fmt"] in ("yuv420p", "yuvj420p")
    audio_ok = info["acodec"] in (None, "aac", "mp3")
    if plain and audio_ok and src.suffix.lower() in (".mp4", ".m4v", ".mov"):
        return src
    if info["vcodec"] in ("vp8", "vp9", "libvpx-vp9") and src.suffix.lower() == ".webm":
        return src
    video = ["-c:v", "copy"] if plain else [
        "-vf", color_fix(src) + "scale=-2:'min(540,ih)'", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"]
    run_ffmpeg(["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", *video, "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                "-movflags", "+faststart", str(out)], info["duration"], on_progress, cancelled)
    return out


# Звук в файле может начинаться позже картинки, прерываться или накладываться сам на себя на стыках. Если читать его
# подряд, время уползает: на склейке стрима субтитры отставали от голоса на шесть секунд. Так отсчёты стоят по меткам файла.
IN_TIME = ["-af", "aresample=async=1:first_pts=0"]


def loudness(path: Path, cancelled=None) -> np.ndarray:
    """Громкость (дБ) каждые HOP секунд. Читает потоком — память не растёт на длинных стримах."""
    rate = 8000
    n = int(rate * HOP)
    cmd = [config.ffmpeg(), "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", *IN_TIME, "-ac", "1", "-ar", str(rate),
           "-f", "s16le", "pipe:1"]
    out = []
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while buf := p.stdout.read(n * 2 * 600):
            if cancelled and cancelled():
                raise Cancelled()
            a = np.frombuffer(buf[: len(buf) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768
            pad = (-len(a)) % n
            a = np.pad(a, (0, pad)).reshape(-1, n)
            out.append(10 * np.log10((a**2).mean(axis=1) + 1e-7))
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdout.close()
    return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


# Слова-маркеры эмоций и поворотов: усиливают момент, если есть расшифровка
HOT = re.compile(
    r"(а{3,}|о{3,}|ха(ха)+|ору|жесть|капец|офиге|охре|пипец|нифига|смотри|прикол|секрет|никогда|почему|представь|"
    r"\bwow\b|omg|insane|crazy|no way|secret|never|\bwhy\b|\bwhat\b|\bholy\b|clutch|unreal|unbeliev|imagine|\bbruh\b|\bdamn\b|\bjesus\b|\blmao\b|\bwtf\b|\bha(?:ha)+\b|\bno{3,}\b|\ba{4,}\b)", re.I)


def _smooth(x: np.ndarray, sec: float) -> np.ndarray:
    k = max(1, int(sec / HOP))
    if len(x) < 2:
        return x
    c = np.cumsum(np.insert(np.pad(x, (k // 2, k - 1 - k // 2), mode="edge"), 0, 0.0))
    return (c[k:] - c[:-k]) / k


def find_moments(db: np.ndarray, duration: float, words: list[dict] | None = None,
                 count: int = 10, min_len: float = 20, max_len: float = 45, chat: np.ndarray | None = None) -> list[dict]:
    """chat — дополнительная кривая 0..1: реакции чата, смех, крик.

    Ищет куски, где звук резко живее обычного, и подгоняет границы под паузы и фразы."""
    if duration <= 0:
        return []
    min_len = min(min_len, duration)
    max_len = max(min_len, min(max_len, duration))
    words = words or []
    n = max(1, int(duration / HOP))
    db = np.resize(db, n) if len(db) == 0 else np.pad(db[:n], (0, max(0, n - len(db))), mode="edge")
    db = np.clip(db.astype(np.float64), -60, 0)

    base = _smooth(db, 120)  # «обычная» громкость вокруг — крик на тихом стриме важнее ровного шума
    heat = np.clip(_smooth(db, 1.0) - base, 0, None)
    heat += 0.6 * np.clip(_smooth(db, 0.5) - _smooth(db, 6), 0, None)
    if heat.max() > 0:
        heat = heat / heat.max()
    speech = np.zeros(n)
    for w in words:
        a, b = int(w["s"] / HOP), int(w["e"] / HOP) + 1
        speech[a:b] = 0.25
        if HOT.search(w["w"]) or w["w"].rstrip().endswith(("!", "?")):
            speech[max(0, a - 5): b + 5] += 0.8
    heat = heat + speech
    if chat is not None:  # реакция разных людей надёжнее громкости
        heat = heat + 1.4 * chat[:n]

    c = np.cumsum(np.insert(heat, 0, 0.0))
    step = max(1, int(1 / HOP))

    def worth(s: int, L: int) -> float:
        # пик важнее среднего: ролик держится на одном сильном месте,
        # и хорошо, когда уже в первые секунды что-то происходит
        w = heat[s: s + L]
        return float((c[min(n, s + L)] - c[s]) / max(1, len(w)) + 0.5 * w.max() + 0.35 * w[: int(3 / HOP)].mean()) if len(w) else 0.0

    cands = []  # (оценка, начало, длина окна)
    for length in {min_len, (min_len + max_len) / 2, max_len}:
        L = min(n, max(1, int(length / HOP)))
        for s in range(0, n - L + 1, step):
            cands.append((worth(s, L), s, L))
    cands.sort(key=lambda x: (-x[0], x[1]))

    picked: list[dict] = []
    tries, floor = 0, 0.35 * cands[0][0]
    for v, s0, L in cands:
        if v < floor or tries > 400:
            break  # дальше только тихие места: лучше меньше моментов, чем пустые
        s = s0 * HOP
        # свободное место между уже выбранными кусками; окно ужимаем под него, но не короче min_len
        lo = max((m["end"] for m in picked if m["start"] <= s), default=0.0)
        hi = min((m["start"] for m in picked if m["start"] > s), default=duration)
        if s < lo - 2 or hi - lo < min_len:
            continue
        s = max(lo, min(s, hi - min_len))
        tries += 1
        a, b = _snap(s, min(hi, s + L * HOP), db, words, duration, min_len, min(max_len, hi - s))
        if any(a < m["end"] and m["start"] < b for m in picked):
            continue
        v = worth(int(a / HOP), int((b - a) / HOP))  # границы сдвинулись, считаем заново
        if picked and v < floor:
            continue
        k = int(np.argmax(heat[int(a / HOP): max(int(a / HOP) + 1, int(b / HOP))]))
        picked.append({"start": round(a, 2), "end": round(b, 2), "score": float(v),
                       "peak": round(a + k * HOP, 1),
                       "text": " ".join(w["w"].strip() for w in words if a <= w["s"] < b)[:160]})
        if len(picked) >= count:
            break
    top = max((m["score"] for m in picked), default=1) or 1
    for m in picked:
        m["score"] = round(100 * m["score"] / top)
    return picked



def _snap(a, b, db, words, duration, min_len, max_len):
    """Сдвигает границы к паузе или к началу/концу фразы, не выходя за лимиты длины."""
    def quiet(t, lo, hi):
        i, j = max(0, int((t + lo) / HOP)), min(len(db), int((t + hi) / HOP))
        return t if j <= i else (i + int(np.argmin(db[i:j]))) * HOP

    if words:
        begins = [w["s"] for i, w in enumerate(words)
                  if i == 0 or words[i - 1]["w"].rstrip().endswith((".", "!", "?", "…")) or w["s"] - words[i - 1]["e"] > 0.6]
        ends = [w["e"] for i, w in enumerate(words)
                if i == len(words) - 1 or w["w"].rstrip().endswith((".", "!", "?", "…")) or words[i + 1]["s"] - w["e"] > 0.6]
        na = min(begins, key=lambda t: abs(t - a), default=a)
        a = max(0.0, na - 0.15) if abs(na - a) <= 5 else quiet(a, -2, 1)
        fit = [t for t in ends if a + min_len <= t + 0.25 <= a + max_len]
        b = min(fit, key=lambda t: abs(t - b)) + 0.25 if fit else quiet(b, -2, 2)
    else:
        a, b = quiet(a, -2, 1), quiet(b, -2, 2)
    a = max(0.0, min(a, duration - min_len))
    b = max(a + min_len, min(b, a + max_len, duration))
    return a, min(b, duration)
