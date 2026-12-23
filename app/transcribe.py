"""Распознавание речи на этом компьютере (faster-whisper)."""
import re
import subprocess
import threading
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import config, media

MODELS = {"tiny": "самая быстрая, много ошибок", "base": "быстрая", "small": "баланс", "medium": "точная, медленная",
          "large-v3-turbo": "самая точная, качать 1,6 ГБ"}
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
    p = subprocess.Popen([config.ffmpeg(), "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", *media.IN_TIME, "-ac", "1", "-ar",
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


BEST = "large-v3-turbo"
CYR, LAT = re.compile(r"[а-яёіїєґ]", re.I), re.compile(r"[a-z]", re.I)


def clean(words: list[dict], lang: str | None) -> list[dict]:
    """Мусор распознавания на криках и шуме: чужие алфавиты, слова из двух алфавитов сразу, «ааааааа» на полэкрана."""
    out = []
    for w in words:
        t = re.sub(r"(\w)\1{4,}", r"\1\1\1", w["w"], flags=re.I)
        letters = [c for c in t if c.isalpha()]
        if any(not (CYR.match(c) or LAT.match(c) or c in "áéíóúñüàèìòùâêîôûãõçäöß") for c in map(str.lower, letters)):
            continue
        if lang in ("ru", "uk") and CYR.search(t) and LAT.search(t):
            continue
        out.append({**w, "w": t})
    # «-7 -6 -7 -6 -7»: на криках модель иногда считает вместо того, чтобы слушать
    dull = [not any(c.isalpha() for c in w["w"]) for w in out]
    long = [False] * len(out)
    for i in range(len(out)):
        if dull[i]:
            j = i
            while j < len(out) and dull[j]:
                j += 1
            if j - i >= 8:
                long[i:j] = [True] * (j - i)
    return [w for w, bad in zip(out, long) if not bad]


def fill(new: list[dict], old: list[dict], start: float, end: float, gap: float = 1.5) -> list[dict]:
    """Точная модель иногда пропускает тихую фразу: такие дыры закрываем словами прежней расшифровки."""
    marks = [start, *(x for w in new for x in (w["s"], w["e"])), end]
    holes = [(a, b) for a, b in zip(marks[::2], marks[1::2]) if b - a > gap]
    out = list(new)
    for a, b in holes:
        lost = [w for w in old if a - 0.05 <= w["s"] and w["e"] <= b + 0.05]
        near = [_bare(w["w"]) for w in new if a - 6 < w["s"] < b + 6]
        # у моделей чуть разное время: если эти слова рядом уже есть, фраза не пропала, а сдвинулась
        again = sum(any(SequenceMatcher(None, _bare(w["w"]), n).ratio() > 0.6 for n in near) for w in lost)
        if lost and again / len(lost) < 0.35:
            out += lost
    return sorted(out, key=lambda w: w["s"])


def _bare(t: str) -> str:
    return re.sub(r"\W+", "", t.lower())


def no_echo(words: list[dict], hints: str) -> list[dict]:
    """На тишине модель «слышит» сами подсказки: «Строго дигл авп смок». Три слова подряд в том же порядке — это эхо, а не речь."""
    order = [h for h in map(_bare, hints.split()) if h]
    known = set(order)
    if len(known) < 2:
        return words
    out, run = [], []
    for w in [*words, None]:
        if w and _bare(w["w"]) in known:
            run.append(w)
            continue
        got = [_bare(x["w"]) for x in run]
        in_order = sum(b == order[(order.index(a) + 1) % len(order)] for a, b in zip(got, got[1:]))
        if len(run) < 3 or in_order < len(run) - 1:
            out += run
        run = []
        if w:
            out.append(w)
    return out


def words(path: Path, duration: float, model: str = "small", language: str | None = None,
          on_progress=None, cancelled=None, hints: str = "", on_lang=None, fast: bool = False) -> list[dict]:
    """on_lang(код) — какой язык услышали. Язык определяем один раз по началу записи, а не на каждом куске заново.

    fast — для разведки длинных записей: куски идут пачкой и без перепроверок, раз в пять быстрее. Запрет повторов
    нужен, чтобы на шуме игры не выходило «давай, давай, давай».
    """
    m, out = None, []
    for offset, audio in _parts(path):
        if m is None:
            if not language:
                language = _load(model).detect_language(audio, vad_filter=True, language_detection_segments=4)[0]
            if on_lang:
                on_lang(language)
            m = _load(best(model, language))
        if fast:
            from faster_whisper import BatchedInferencePipeline

            segments, _ = BatchedInferencePipeline(m).transcribe(audio, language=language or None, word_timestamps=True, vad_filter=True, beam_size=1, temperature=0, batch_size=8,
                                                                 no_repeat_ngram_size=3)
        else:
            segments, _ = m.transcribe(audio, language=language or None, word_timestamps=True, vad_filter=True, hotwords=hints or None,
                                       beam_size=1 if model in ("tiny", "base") else 5)
        for seg in segments:
            if cancelled and cancelled():
                raise media.Cancelled()
            out += [{"s": round(offset + w.start, 2), "e": round(offset + w.end, 2), "w": w.word.strip()}
                    for w in seg.words or [] if w.word.strip()]
            if on_progress and duration:
                on_progress(min(0.99, (offset + seg.end) / duration))
    return clean(no_echo(out, hints), language)
