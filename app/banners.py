"""Когда и где в ролике появляется баннер."""


def windows(b: dict, duration: float, banner: dict | None) -> list[tuple[float, float]]:
    """Интервалы показа баннера в секундах готового ролика.

    full   — весь ролик;
    once   — один раз с секунды `at`;
    middle — посередине; от минуты и дольше — на 0:30 каждой минуты (правило TopSkin);
    early  — в первых 30% ролика и дальше раз в минуту (правило DogDrop).
    """
    if not banner or duration <= 0:
        return []
    mode = b.get("mode", "full")
    if mode == "full":
        return [(0.0, duration)]
    dur = float(b.get("dur") or 0) or float(banner.get("duration") or 0) or 5.0
    dur = min(dur, duration)
    if mode == "once":
        starts = [float(b.get("at") or 0)]
    elif mode == "middle":
        starts = [duration / 2 - dur / 2] if duration < 60 else [30 + 60 * k for k in range(int(duration // 60))]
    elif mode == "early":
        starts = [0.15 * min(duration, 60) + 60 * k for k in range(max(1, int(-(-duration // 60))))]
    else:
        raise ValueError(f"Неизвестный режим баннера: {mode}")
    out = []
    for s in starts:
        s = max(0.0, min(s, duration - dur))
        if not out or s >= out[-1][1]:
            out.append((round(s, 3), round(s + dur, 3)))
    return out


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
