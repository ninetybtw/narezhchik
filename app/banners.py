"""Когда и где в ролике появляется баннер."""
import numpy as np

KEY = (0.20, 0.05)  # похожесть и мягкость края для chromakey


def length(b: dict, banner: dict) -> float:
    return float(b.get("dur") or 0) or float(banner.get("duration") or 0) or (3.0 if b.get("mode") == "pause" else 5.0)


def windows(b: dict, duration: float, banner: dict | None, pause: tuple[float, float] | None = None) -> list[tuple[float, float]]:
    """Интервалы показа баннера в секундах готового ролика.

    full   — весь ролик;
    once   — один раз с секунды `at`;
    middle — посередине; от минуты и дольше — на 0:30 каждой минуты (правило TopSkin);
    early  — в первых 30% ролика и дальше раз в минуту (правило DogDrop);
    every  — с секунды `at` и дальше каждые `gap` секунд;
    pause  — ролик замирает, и баннер идёт поверх стоп-кадра.
    """
    if not banner or duration <= 0:
        return []
    mode = b.get("mode", "full")
    if mode == "full":
        return [(0.0, duration)]
    if mode == "pause":
        if not pause:
            return []
        out = [(pause[0], round(pause[0] + pause[1], 3))]
        if b.get("repeat"):  # заказчик просит баннер на каждую минуту: дальше он идёт поверх видео
            t = 60 + (30 if b.get("where") != "early" else 1)
            while t + 1 < duration:
                if t >= out[-1][1]:
                    out.append((float(t), round(min(duration, t + pause[1]), 3)))
                t += 60
        return out
    dur = min(length(b, banner), duration)
    if mode == "once":
        starts = [float(b.get("at") or 0)]
    elif mode == "middle":
        starts = [duration / 2 - dur / 2] if duration < 60 else [30 + 60 * k for k in range(int(duration // 60))]
    elif mode == "early":
        starts = [0.15 * min(duration, 60) + 60 * k for k in range(max(1, int(-(-duration // 60))))]
    elif mode == "every":
        gap, at = max(dur + 1, float(b.get("gap") or 20)), max(0.0, min(float(b.get("at") or 0), duration - dur))
        starts = [at + gap * k for k in range(int((duration - dur - at) // gap) + 1)]
    else:
        raise ValueError(f"Неизвестный режим баннера: {mode}")
    out = []
    for s in starts:
        s = max(0.0, min(s, duration - dur))
        if not out or s >= out[-1][1]:
            out.append((round(s, 3), round(s + dur, 3)))
    return out


def pause(b: dict, base: float, banner: dict | None, words: list[dict] = (), joints: list[float] = ()) -> tuple[float, float] | None:
    """(когда, сколько) для баннера-паузы. base — длина ролика без неё, words и joints — в его времени.

    Место само ищется на стыке кусков истории, потом в паузе речи, потом в конце слова.
    """
    if not banner or b.get("mode") != "pause" or base < 2:
        return None
    r = lambda x: round(round(x * 30) / 30, 4)  # noqa: E731 — ровно по кадру
    d = r(max(0.5, length(b, banner)))
    if not b.get("auto", True):
        return r(max(0.5, min(float(b.get("at") or 0), base - 0.5))), d
    full = base + d
    if b.get("where") == "early" and full > 30:
        lo, hi = 1.0, max(1.0, 0.3 * full - d)
    elif b.get("repeat") and full >= 60:
        lo, hi = 28.5, 31.5  # правило «на 0:30 каждой минуты»
    else:
        lo, hi = max(1.0, 0.35 * full - d / 2), 0.65 * full - d / 2
    hi = max(lo, min(hi, base - 0.5))
    mid = (lo + hi) / 2
    gaps = [a["e"] + 0.05 for a, z in zip(words, words[1:]) if z["s"] - a["e"] >= 0.25]
    for xs in (joints, gaps, [w["e"] for w in words]):
        fit = [x for x in xs if lo <= x <= hi]
        if fit:
            return r(min(fit, key=lambda x: abs(x - mid))), d
    return r(mid), d


def corner(b: dict, pw: float, ph: float) -> float:
    """Радиус скругления в точках."""
    return max(0.0, min(0.5, float(b.get("radius") or 0))) * min(pw, ph)


def frame(b: dict, pw: int, ph: int) -> tuple[bytes | None, bytes | None]:
    """PNG для ffmpeg: маска скругления и рамка. Чего нет в настройках, то None."""
    import cv2

    r, line = corner(b, pw, ph), max(0, min(60, int(b.get("border") or 0)))
    if r < 1 and not line:
        return None, None
    y, x = np.mgrid[0:ph, 0:pw] + 0.5
    dx, dy = np.abs(x - pw / 2) - (pw / 2 - r), np.abs(y - ph / 2) - (ph / 2 - r)
    d = np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - r  # расстояние до края
    inside = np.clip(0.5 - d, 0, 1)
    png = lambda a: cv2.imencode(".png", a)[1].tobytes()  # noqa: E731
    mask = png((inside * 255).round().astype(np.uint8)) if r >= 1 else None
    if not line:
        return mask, None
    h = str(b.get("border_color") or "#ffffff").lstrip("#")
    ring = np.zeros((ph, pw, 4), np.uint8)
    ring[..., :3] = [int(h[i:i + 2], 16) for i in (4, 2, 0)]
    ring[..., 3] = (inside * np.clip(d + line + 0.5, 0, 1) * 255).round()
    return mask, png(ring)


IN, OUT = 0.35, 0.25  # секунды на появление и уход


def motion(b: dict, t0: float, t1: float, x: float, y: float, w: int, h: int, W: int, H: int) -> tuple[str, str, str | None]:
    """Выражения ffmpeg: x, y и масштаб баннера. Числа те же, что в stage.js."""
    enter = b.get("enter", "fade") if b.get("fade", True) and b.get("mode") != "full" and t1 - t0 > 1 else "none"
    idle = b.get("idle", "none")
    T = f"(t-{t0:.3f})"
    k = f"(1-pow(1-clip({T}/{IN},0,1),3))*(1-pow(1-clip(({t1:.3f}-t)/{OUT},0,1),3))"
    dx, dy, z = "0", "0", "1"
    if enter == "left":
        dx = f"(1-{k})*{-(x + w):.1f}"
    elif enter == "right":
        dx = f"(1-{k})*{W - x:.1f}"
    elif enter == "up":
        dy = f"(1-{k})*{H - y:.1f}"
    elif enter == "down":
        dy = f"(1-{k})*{-(y + h):.1f}"
    elif enter == "pop":
        z = f"{k}*(1+0.18*sin(PI*clip({T}/{IN},0,1)))"
    if idle == "breathe":
        z += f"*(1+0.03*sin(2*PI*{T}/1.8))"
    elif idle == "sway":
        dy += f"+12*sin(2*PI*{T}/2.2)"
    elif idle == "shake":  # короткий толчок раз в 3 секунды
        dx += f"+22*sin(50*mod({T},3))*exp(-7*mod({T},3))"
    return f"{x + w / 2:.1f}+{dx}-overlay_w/2", f"{y + h / 2:.1f}+{dy}-overlay_h/2", None if z == "1" else z


def box(b: dict, banner: dict) -> tuple[float, float, float, float]:
    """x, y, w, h в долях кадра 9:16; высота следует из пропорций баннера."""
    w = float(b.get("w", 0.9))
    h = w * (9 / 16) * banner["height"] / banner["width"]
    return float(b.get("x", 0.05)), float(b.get("y", 0.6)), w, h


def visible_area(b: dict, banner: dict) -> float:
    x, y, w, h = box(b, banner)
    vw = max(0.0, min(1, x + w) - max(0, x))
    vh = max(0.0, min(1, y + h) - max(0, y))
    return vw * vh


def solidity(rgba: np.ndarray, chroma: str | None, sim: float = KEY[0]) -> tuple[float, float]:
    """Доля непрозрачных точек во всём баннере и в его середине. Формула цвета — та же, что у chromakey."""
    a = rgba[..., 3].astype(float) / 255
    if chroma:
        c = chroma.lstrip("#")
        uv = lambda r, g, b: (-.169 * r - .331 * g + .5 * b, .5 * r - .419 * g - .081 * b)  # noqa: E731
        u0, v0 = uv(*(int(c[i:i + 2], 16) for i in (0, 2, 4)))
        u, v = uv(*(rgba[..., i].astype(float) for i in range(3)))
        a = a * np.clip((np.hypot(u - u0, v - v0) / 360 - sim) / KEY[1], 0, 1)
    solid = a > 0.5
    h, w = solid.shape
    return float(solid.mean()), float(solid[h // 4: max(h // 4 + 1, h * 3 // 4), w // 4: max(w // 4 + 1, w * 3 // 4)].mean())
