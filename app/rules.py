"""Требования заказчиков к ролику и проверка перед рендером.

Источник — «Баннерка: кому писать» и конспект «Две фермы» (сентябрь–декабрь 2026).
Условия меняются: `checked` показывает, на какой месяц записано правило.
"""
from . import banners

P = {"tt": "TikTok", "ig": "Reels", "yt": "Shorts"}

PROFILES = [
    {"id": "playerok", "name": "Playerok Клипы", "rate": "≈250–300 ₽ / 100к", "checked": "сен 2026",
     "platforms": ["ig", "tt"], "min_area": 1 / 6, "mode": "full", "submit_days": 14, "min_views": 100_000,
     "note": "Баннер виден весь ролик. TikTok — по отбору через менеджера, YouTube закрыт. Нельзя криминал и военку.",
     "contact": "@playerokclips_bot"},
    {"id": "funpay", "name": "FunPay", "rate": "Shorts 700 ₽, TikTok 200 ₽ / 100к", "checked": "сен 2026",
     "platforms": ["yt", "tt"], "min_width": 0.9, "mode": "full",
     "note": "Баннер с надписью Funpay.com на 90–100% ширины. Проверь, открыта ли регистрация новых каналов.",
     "contact": "@funpay_cliphub_bot"},
    {"id": "starvell", "name": "StarVell", "rate": "TikTok 700 ₽, Shorts 500 ₽ / 100к", "checked": "сен 2026",
     "platforms": ["tt", "yt"], "mode": "full", "min_views": 20_000,
     "note": "Только геймплей Roblox с баннером STARVELL.", "contact": "@starvell_clips_bot"},
    {"id": "ggsel", "name": "GGSEL (через Promiqo)", "rate": "до $8 / 100к", "checked": "сен 2026",
     "platforms": ["tt", "yt", "ig"], "mode": "full",
     "note": "Любая тематика. Не уменьшай баннер относительно оригинала: на нём есть требуемый размер.",
     "contact": "@promiqo_bot"},
    {"id": "copybanner", "name": "CopyBanner", "rate": "250–500 ₽ / 100к", "checked": "дек 2026",
     "platforms": ["yt", "ig", "tt"], "mode": "full", "note": "Баннер из каталога, ставка зависит от кампании.",
     "contact": "copybanner.com"},
    {"id": "topskin", "name": "TopSkin", "rate": "$150 / 100к (CS2), Shorts вдвое меньше", "checked": "окт 2026",
     "platforms": ["tt", "yt"], "min_area": 0.25, "mode": "middle", "sound": True, "max_speed": 1.4, "min_len": 10,
     "submit_days": 7, "min_views": 10_000, "case": True,
     "note": "Баннер со звуком посередине, в роликах от минуты — на 0:30 каждой минуты. Без упоминания других проектов.",
     "contact": "@topskin_robot"},
    {"id": "dogdrop", "name": "DogDrop", "rate": "$150 / 100к (CS2)", "checked": "сен 2026",
     "platforms": ["tt", "ig", "yt"], "mode": "early", "max_speed": 1.4, "min_len": 10, "submit_days": 7, "case": True,
     "note": "Баннер в первых 30% ролика, дальше по одному на каждую минуту. Без детского контента. Shorts втрое дешевле.",
     "contact": "@dogdrop_media"},
    {"id": "csdog", "name": "CsDog", "rate": "до $100 / 100к", "checked": "окт 2026",
     "platforms": ["tt", "yt", "ig"], "mode": "full", "chroma": True, "min_views": 10_000, "case": True,
     "note": "Баннер на зелёном фоне. Игра занимает ≥60% экрана. Не показывать % апгрейда.",
     "contact": "@csdog_tiktok"},
    {"id": "csgorun", "name": "CSGORUN, вставка 5 сек", "rate": "$5–40 / 100к", "checked": "окт 2026",
     "platforms": ["tt", "ig", "yt"], "mode": "once", "dur": 5, "min_views": 2_000, "case": True,
     "note": "Короткая вставка. За мемы и обзоры интерфейса ставка выше.", "contact": "@TaskHunterRunBot"},
    {"id": "spyclips", "name": "SpyClips", "rate": "$10 / 100к", "checked": "ноя 2026", "platforms": ["tt", "yt", "ig"],
     "mode": "full", "submit_days": 10, "min_views": 10_000, "case": True,
     "note": "Клипы Dota 2 или CS2, только новый баннер.", "contact": "@spyclips_manager"},
    {"id": "strogo", "name": "Строго (нарезки)", "rate": "ставку спросить", "checked": "сен 2026",
     "platforms": ["tt", "yt"], "no_banner": True, "submit_days": 7, "desc_end": "twitch.tv/strogo",
     "note": "Без баннеров, чужая реклама в кадре замазана. Строго в кадре, стрим не старше 30 дней.",
     "contact": "@MARKL1NCK"},
    {"id": "mellstroy", "name": "Mellstroy (нарезки)", "rate": "≈$20 / 100к", "checked": "дек 2026",
     "platforms": ["tt", "ig", "yt"], "no_banner": True, "min_views": 100_000, "desc_start": "TWITCH: MELLSTROY",
     "note": "Меллстрой в центре кадра, оригинальный звук, без призывов лайкать. Выплаты задерживают.",
     "contact": "@moderatortik"},
    {"id": "clipping", "name": "Content Rewards и другие биржи", "rate": "≈$100 / 100к", "checked": "дек 2026",
     "platforms": ["tt", "ig", "yt"], "submit_days": None,
     "note": "Нужна англоязычная аудитория. Требования к логотипу — в брифе кампании.", "contact": "contentrewards.com"},
]
BY_ID = {p["id"]: p for p in PROFILES}

# Где поверх ролика лежит интерфейс приложений, доли кадра: сверху, снизу, справа. Приблизительно.
SAFE = {"tt": (0.07, 0.20, 0.12), "ig": (0.08, 0.19, 0.11), "yt": (0.08, 0.20, 0.13)}


def _t(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02}"


def check(settings: dict, duration: float, banner: dict | None) -> list[dict]:
    """[{ok: true|false|null, text}] — null означает «посмотри сам»."""
    p = BY_ID.get(settings.get("profile"))
    b = settings["banner"]
    out: list[dict] = []

    def add(ok, text):
        out.append({"ok": ok, "text": text})

    if p and p.get("no_banner"):
        add(not banner, "Ролик без баннера" if not banner else f"{p['name']} не оплачивает ролики с баннером: убери его")
    elif p and p["id"] != "clipping" and not banner:
        add(False, "Выбери баннер")
    if banner:
        x, y, w, h = banners.box(b, banner)
        area = banners.visible_area(b, banner)
        wins = banners.windows(b, duration, banner)
        if area < w * h - 0.002:
            add(False, "Баннер обрезан краем кадра")
        platforms = p["platforms"] if p else ["tt", "ig", "yt"]
        hit = [P[k] for k in platforms if y < SAFE[k][0] or y + h > 1 - SAFE[k][1]]
        if hit:
            add(None, f"Баннер может закрыть интерфейс {', '.join(hit)}: сверь с разметкой в кадре")
        if p and p.get("min_area"):
            need = p["min_area"]
            add(area >= need - 1e-4, f"Площадь баннера {area:.0%}, нужно от {need:.0%}")
        if p and p.get("min_width"):
            add(w >= p["min_width"] - 1e-4 and w <= 1.001, f"Ширина баннера {w:.0%}, нужно {p['min_width']:.0%}–100%")
        if p and p.get("mode"):
            shown = ", ".join(_t(a) for a, _ in wins)
            if p["mode"] == "full":
                add(b["mode"] == "full", "Баннер на весь ролик" if b["mode"] == "full" else "Баннер нужен на весь ролик")
            elif p["mode"] == "middle":
                want = banners.windows({**b, "mode": "middle"}, duration, banner)
                ok = b["mode"] == "middle" or _covers(want, wins)
                add(ok, f"Показ на {shown}" if ok else f"Поставь показ посередине: {', '.join(_t(a) for a, _ in want)}")
            elif p["mode"] == "early":
                need = max(1, int(-(-duration // 60)))
                ok = b["mode"] == "full" or (bool(wins) and wins[0][0] <= 0.3 * duration + 1e-3 and len(wins) >= need)
                add(ok, f"Показ на {shown}" if ok else f"Первый показ до {_t(0.3 * duration)}, всего показов: {need}")
            elif p["mode"] == "once":
                ok = bool(wins) and (wins[0][1] - wins[0][0]) >= p.get("dur", 0) - 0.05
                add(ok, "Длина вставки подходит" if ok else f"Вставка должна идти {p['dur']} сек")
        if p and p.get("sound"):
            if not banner.get("has_audio"):
                add(False, "В файле баннера нет звука, а он обязателен")
            else:
                ok = b["sound"] and b["volume"] > 0.05
                add(ok, "Звук баннера включён" if ok else "Включи звук баннера")
        if p and p.get("chroma"):
            add(None, "Проверь, что зелёный фон вырезан, а центр баннера непрозрачный")
    if p and p.get("max_speed"):
        sp = float(settings["speed"])
        add(sp <= p["max_speed"], f"Скорость ×{sp:g}, максимум ×{p['max_speed']:g}")
    if p and p.get("min_len"):
        add(duration >= p["min_len"], f"Длина {duration:.0f} сек, минимум {p['min_len']}")
    if duration > 180:
        add(None, "Дольше 3 минут: YouTube не примет такой ролик как Shorts")
    return out


def _covers(want, got) -> bool:
    """Каждый требуемый показ есть с допуском 2 секунды."""
    return len(got) >= len(want) and all(any(abs(a - c) <= 2 for c, _ in got) for a, _ in want)
