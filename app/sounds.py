"""Смех и крик в записи: нейросеть YAMNet (Google, Apache 2.0). Скачивается один раз, 16 МБ."""
import hashlib
import os
import threading
from pathlib import Path

import numpy as np

from . import config, media

URL = "https://huggingface.co/audiomagic/yamnet-onnx/resolve/f25b741c2f0bdc6d7e6db24b5fddda23347dbafd/yamnet.onnx"
SHA = "d3835ffbbd4a1bb3e777f0ca217b5007907f5171dd5d17c4236b95b2af8f908e"
RATE, STEP = 16000, 0.48  # модель отвечает каждые 0,48 секунды
LAUGH, SCREAM = slice(13, 19), slice(6, 12)  # классы AudioSet: смех, хихиканье, хохот; крик, вопль, возглас
_lock = threading.Lock()
_session = None


def _load():
    global _session
    with _lock:
        if _session is None:
            import httpx
            import onnxruntime

            path = config.MODELS / "yamnet.onnx"
            if not path.exists():
                r = httpx.get(URL, follow_redirects=True, timeout=120)
                r.raise_for_status()
                if hashlib.sha256(r.content).hexdigest() != SHA:
                    raise media.MediaError("Модель звуков скачалась с ошибкой")
                part = path.with_suffix(".part")
                part.write_bytes(r.content)
                os.replace(part, path)
            _session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        return _session


def scores(audio: np.ndarray) -> np.ndarray:
    s = _load()
    return s.run(None, {s.get_inputs()[0].name: audio.astype(np.float32)})[0]


def listen(path: Path, cancelled=None) -> np.ndarray:
    """(n, 2): вероятность смеха и крика на каждый шаг STEP."""
    from .transcribe import _parts

    out: list[np.ndarray] = []
    for start, x in _parts(path):
        if cancelled and cancelled():
            raise media.Cancelled()
        if len(x) < RATE:
            continue
        p = scores(x)
        at = round(start / STEP)
        have = sum(len(o) for o in out)
        if at > have:
            out.append(np.zeros((at - have, 2), np.float32))
        out.append(np.stack([p[:, LAUGH].max(1), p[:, SCREAM].max(1)], 1).astype(np.float32))
    return np.concatenate(out) if out else np.zeros((0, 2), np.float32)


def heat(p: np.ndarray, hop: float, duration: float) -> np.ndarray:
    """Кривая 0..1 с шагом hop."""
    n = max(1, int(duration / hop))
    if not len(p):
        return np.zeros(n)
    idx = np.minimum((np.arange(n) * hop / STEP).astype(int), len(p) - 1)
    return np.clip(p.max(1)[idx] * 1.5, 0, 1)
