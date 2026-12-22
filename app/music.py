"""Музыка: доли такта, самое сильное место трека и подгонка под ролик."""
from pathlib import Path

import numpy as np

from . import senses, sounds

HOP = 0.01


def analyse(path: Path, duration: float) -> dict:
    """{bpm, beats, drop}: темп, времена долей и момент, где трек «взрывается»."""
    x = senses.pcm(path, 0, min(duration, 600))
    n = int(HOP * sounds.RATE)
    if len(x) < n * 400:
        return {"bpm": None, "beats": [], "drop": 0.0}
    win = np.lib.stride_tricks.sliding_window_view(np.pad(x, (0, 512)), 512)[::n] * np.hanning(512)
    spec = np.log1p(50 * np.abs(np.fft.rfft(win, axis=1)))
    flux = np.concatenate([[0], np.clip(np.diff(spec, axis=0), 0, None).sum(1)])
    flux = np.clip(flux - np.convolve(flux, np.ones(40) / 40, "same"), 0, None)
    if flux.max() < 1e-6:
        return {"bpm": None, "beats": [], "drop": 0.0}
    flux /= flux.max()
    lo, hi = int(60 / 180 / HOP), int(60 / 70 / HOP)
    f = np.fft.rfft(flux - flux.mean(), 2 * len(flux))
    ac = np.fft.irfft(np.abs(f) ** 2)[: hi * 2 + 2]
    lags = np.arange(lo, hi + 1)
    pref = np.exp(-0.5 * (np.log2(60 / (lags * HOP) / 120) / 0.7) ** 2)  # при равных выбираем темп ближе к 120
    lag = lags[int(np.argmax((ac[lags] + 0.5 * ac[2 * lags]) * pref))]
    # уточняем период дробно, иначе к концу трека доли уедут
    best, period, phase = -1.0, float(lag), 0.0
    m = min(len(flux), int(60 / HOP))
    for p in np.arange(lag - 1.5, lag + 1.51, 0.05):
        for ph in np.arange(0, p, max(1.0, p / 24)):
            idx = np.round(np.arange(ph, m - 1, p)).astype(int)
            v = flux[idx].mean()
            if v > best:
                best, period, phase = v, float(p), float(ph)
    beats, t = [], phase
    while t < len(flux):  # каждая доля чуть подтягивается к ближайшему удару
        i = int(round(t))
        a, b = max(0, i - 4), min(len(flux), i + 5)
        k = a + int(flux[a:b].argmax()) if b > a and flux[a:b].max() > 0.1 else i
        beats.append(round(k * HOP, 2))
        t = t + period + 0.15 * (k - t)
    e = np.convolve((win**2).mean(1), np.ones(100) / 100, "same")  # громкость секундами
    e = 10 * np.log10(e + 1e-8)
    gap = 200
    rise = np.array([e[i: i + gap].mean() - e[max(0, i - gap): i].mean() for i in range(gap, max(gap + 1, len(e) - gap), 10)])
    drop = (gap + int(rise.argmax()) * 10) * HOP if len(rise) and rise.max() > 3 else 0.0
    if drop and beats:
        drop = min(beats, key=lambda b: abs(b - drop))
    return {"bpm": round(60 / (period * HOP), 1), "beats": beats, "drop": round(float(drop), 2)}


def start_for(track: dict, peak: float, total: float) -> float:
    """Откуда включить трек, чтобы его сильное место совпало с пиком ролика."""
    drop, dur = track.get("drop") or 0.0, track.get("duration") or 0.0
    return round(min(max(0.0, drop - peak), max(0.0, dur - min(total, dur))), 2)


def on_beat(times: list[float], beats: list[float], start: float) -> list[float]:
    """Подтягивает приближения к ближайшей доле музыки."""
    local = [b - start for b in beats if b >= start]
    return sorted({round(min(local, key=lambda b: abs(b - t)), 2) for t in times}) if local else times


def pulses(beats: list[float], start: float, total: float, every: int = 4, limit: int = 16) -> list[float]:
    """Каждая четвёртая доля: приближения в ритм для музыкальных роликов."""
    local = [round(b - start, 2) for b in beats if 0 <= b - start < total - 0.5]
    return local[::every][:limit]
