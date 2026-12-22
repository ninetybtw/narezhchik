"""Распознавание речи на этом компьютере (faster-whisper)."""
import subprocess
import threading
from pathlib import Path

import numpy as np

from . import config, media

MODELS = {"tiny": "самая быстрая, много ошибок", "base": "быстрая", "small": "баланс", "medium": "точная, медленная",
          "large-v3-turbo": "самая точная, нужна видеокарта или терпение"}
LANGS = {"ru": "Русский", "en": "Английский", "es": "Испанский", "pt": "Португальский", "de": "Немецкий", "uk": "Украинский", "kk": "Казахский"}
_lock = threading.Lock()
_model = (None, None)


def _load(name: str):
    global _model
    from faster_whisper import WhisperModel

    with _lock:
        if _model[0] != name:
            try:
                m = WhisperModel(name, device="auto", compute_type="auto", download_root=str(config.MODELS))
            except (RuntimeError, ValueError):  # видеокарта есть, а библиотек CUDA нет
                m = WhisperModel(name, device="cpu", compute_type="int8", download_root=str(config.MODELS))
            _model = (name, m)
        return _model[1]


def best(model: str, language: str | None) -> str:
    """Для английского у маленьких моделей есть отдельная версия того же размера, она точнее."""
    return f"{model}.en" if language == "en" and model in ("tiny", "base", "small") else model


RATE = 16000


def _parts(path: Path, seconds: int = 600):
    """Звук кусками по ~10 минут (начало в секундах, массив). Режем в самом тихом месте, чтобы не рвать слова.

    Декодируем сами, а не средствами faster-whisper: он ломается на новых версиях PyAV
    и держит в памяти всю запись целиком.
    """
    p = subprocess.Popen([config.ffmpeg(), "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar",
                          str(RATE), "-f", "s16le", "pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    rest, start = np.zeros(0, np.float32), 0
    try:
        while True:
            buf = p.stdout.read((seconds * RATE - len(rest)) * 2)
            x = np.concatenate([rest, np.frombuffer(buf[: len(buf) // 2 * 2], np.int16).astype(np.float32) / 32768])
            if len(x) < seconds * RATE:
                if len(x):
                    yield start / RATE, x
                return
            step = RATE // 5
            tail = x[-20 * RATE:].reshape(-1, step)
            cut = len(x) - 20 * RATE + int((tail**2).mean(axis=1).argmin()) * step + step // 2
            yield start / RATE, x[:cut]
            rest, start = x[cut:], start + cut
    finally:
        p.kill()
        p.wait()
        p.stdout.close()


def words(path: Path, duration: float, model: str = "small", language: str | None = None,
          on_progress=None, cancelled=None, hints: str = "", on_lang=None) -> list[dict]:
    """on_lang(код) — какой язык услышали. Язык определяем один раз по началу записи, а не на каждом куске заново."""
    m, out = None, []
    for offset, audio in _parts(path):
        if m is None:
            if not language:
                language = _load(model).detect_language(audio, vad_filter=True, language_detection_segments=4)[0]
            if on_lang:
                on_lang(language)
            m = _load(best(model, language))
        segments, _ = m.transcribe(audio, language=language or None, word_timestamps=True, vad_filter=True, hotwords=hints or None,
                                   beam_size=1 if model in ("tiny", "base") else 5)
        for seg in segments:
            if cancelled and cancelled():
                raise media.Cancelled()
            out += [{"s": round(offset + w.start, 2), "e": round(offset + w.end, 2), "w": w.word.strip()}
                    for w in seg.words or [] if w.word.strip()]
            if on_progress and duration:
                on_progress(min(0.99, (offset + seg.end) / duration))
    return out
