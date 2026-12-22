"""Проверка ролика по карточке заказчика."""
import datetime as dt

from . import banners, db
from .cards import DEFAULT, FIELDS

P = {"tt": "TikTok", "ig": "Reels", "yt": "Shorts"}
# Где поверх ролика лежит интерфейс приложений, доли кадра: сверху, снизу, справа. Приблизительно.
SAFE = {"tt": (0.07, 0.20, 0.12), "ig": (0.08, 0.19, 0.11), "yt": (0.08, 0.20, 0.13)}


def cards() -> list[dict]:
    """Стартовые карточки, поверх них правки пользователя, затем его собственные."""
    mine = {c["id"]: {k: v for k, v in c.items() if k in FIELDS} for c in db.all("advertisers")}
    out = [{**c, **mine.get(id, {}), "own": False, "edited": id in mine} for id, c in DEFAULT.items()]
    return out + [{**FIELDS, **c, "own": True, "edited": True} for id, c in mine.items() if id not in DEFAULT]


def get(id: str | None) -> dict | None:
    return next((c for c in cards() if c["id"] == id), None) if id else None


def clean_card(body: dict) -> dict:
    """Только известные поля нужного типа: опечатка не должна тихо отключить проверку."""
    out = {}
    for k, default in FIELDS.items():
        if k == "id" or k not in body:
            continue
        v = body[k]
        if isinstance(default, bool):
            v = bool(v)
        elif isinstance(default, list):
            v = [str(x).strip()[:200] for x in v or [] if str(x).strip()][:20]
        elif isinstance(default, str):
            v = str(v or "").strip()[:600]
        elif k == "mode":
            v = v if v in ("full", "middle", "early", "once") else None
        else:
            v = float(v) if v not in (None, "") else None
            if v is not None and v <= 0:
                v = None
            if v and k in ("min_area", "min_width", "game_share") and v > 1:
                raise ValueError("Доля экрана задаётся в процентах от 1 до 100")
            if v and k in ("submit_days", "min_views", "day_first", "day_next", "refresh_days"):
                v = int(v)
        out[k] = v
    if "platforms" in out:
        out["platforms"] = [p for p in dict.fromkeys(out["platforms"]) if p in P] or list(P)
    if "kind" in out and out["kind"] not in ("banner", "streamer"):
        out["kind"] = "banner"
    return out


def _t(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02}"


def game_share(settings: dict, source: dict | None) -> float:
    """Какую долю экрана занимает сама запись (игра), а не вебка, фон или размытие."""
    lay = settings["layout"]
    if lay == "crop":
        return 1.0
    if lay == "split":
        return 1 - float(settings["split"]["ratio"])
    if lay == "blur" and source:
        ar = source["width"] / source["height"]
        h = min(1.0, (9 / 16) / ar * float(settings["zoom"])) if ar > 9 / 16 else 1.0
        return h
    return 0.0


def check(settings: dict, duration: float, banner: dict | None, *, pause=None, source=None, solid=(1.0, 1.0),
          sent_today: int = 0, first_day: bool = False) -> list[dict]:
    """[{ok: true|false|null, text}] — null означает «посмотри сам»."""
    p = get(settings.get("profile"))
    b = settings["banner"]
    out: list[dict] = []

    def add(ok, text):
        out.append({"ok": ok, "text": text})

    if p and p["no_banner"]:
        add(not banner, "Ролик без баннера" if not banner else f"{p['name']} не оплачивает ролики с баннером: убери его")
    elif p and p["kind"] == "banner" and p["id"] != "clipping" and not banner:
        add(False, "Выбери баннер")
    if banner:
        x, y, w, h = banners.box(b, banner)
        area = banners.visible_area(b, banner) * solid[0]
        wins = banners.windows(b, duration, banner, pause)
        if banners.visible_area(b, banner) < w * h - 0.002:
            add(False, "Баннер обрезан краем кадра")
        platforms = p["platforms"] if p else list(P)
        hit = [P[k] for k in platforms if y < SAFE[k][0] or y + h > 1 - SAFE[k][1] or (x + w > 1 - SAFE[k][2] and y + h > 0.42)]
        if p and p["clear_icons"]:
            add(not hit, "Баннер не под кнопками приложения" if not hit
                else f"Баннер заходит под кнопки {', '.join(hit)}, а {p['name']} это запрещает: подвинь или уменьши")
        elif hit:
            add(None, f"Баннер может закрыть интерфейс {', '.join(hit)}: сверь с разметкой в кадре")
        if p and p["min_area"]:
            best = min(1.0, (9 / 16) * banner["height"] / banner["width"]) * solid[0]  # на всю ширину экрана
            if best < p["min_area"] - 1e-4:
                add(False, f"Баннер слишком плоский: даже на всю ширину это {best:.0%} экрана, нужно от {p['min_area']:.0%}. "
                           "Попроси у заказчика файл повыше")
            else:
                add(area >= p["min_area"] - 1e-4, f"Площадь баннера {area:.0%}, нужно от {p['min_area']:.0%}"
                    + (" (прозрачные места не считаются)" if solid[0] < 0.95 else ""))
        if p and p["min_width"]:
            add(p["min_width"] - 1e-4 <= w <= 1.001, f"Ширина баннера {w:.0%}, нужно {p['min_width']:.0%}–100%")
        if p and p["native_min"]:
            need = min(1.0, banner["width"] / 1080)
            add(w >= need - 0.005, f"Ширина баннера {w:.0%}, исходный размер — {need:.0%}")
        if p and p["center_solid"]:
            add(solid[1] >= 0.98, "Центр баннера непрозрачный" if solid[1] >= 0.98 else "Центр баннера просвечивает, нужен непрозрачный")
        if p and p["mode"]:
            _place(p, b, duration, banner, wins, add)
        if p and p["sound"]:
            if not banner.get("has_audio"):
                add(False, "В файле баннера нет звука, а он обязателен")
            else:
                ok = b["sound"] and b["volume"] > 0.05
                add(ok, "Звук баннера включён" if ok else "Включи звук баннера")
        if p and p["refresh_days"] and banner.get("created"):
            days = int((dt.datetime.now().timestamp() - banner["created"]) // 86400)
            if days > p["refresh_days"]:
                add(None, f"Баннеру {days} дн., заказчик меняет их раз в {p['refresh_days']}: возьми свежий")
    if p and p["game_share"]:
        g = game_share(settings, source)
        add(g >= p["game_share"] - 0.005, f"Игра занимает {g:.0%} экрана, нужно от {p['game_share']:.0%}")
    if p and p["max_speed"]:
        sp = float(settings["speed"])
        add(sp <= p["max_speed"], f"Скорость ×{sp:g}, максимум ×{p['max_speed']:g}")
    if p and p["min_len"]:
        add(duration >= p["min_len"], f"Длина {duration:.0f} сек, минимум {p['min_len']:g}")
    if p and p["max_len"]:
        add(duration <= p["max_len"], f"Длина {duration:.0f} сек, максимум {p['max_len']:g}")
    limit = p and (p["day_first"] if first_day else p["day_next"]) or (p and p["day_next"])
    if limit and sent_today >= limit:
        add(None, f"Сегодня уже {sent_today} роликов для {p['name']}, лимит {limit} в день")
    if duration > 180:
        add(None, "Дольше 3 минут: YouTube не примет такой ролик как Shorts")
    return out


def _place(p, b, duration, banner, wins, add) -> None:
    """Стоит ли баннер там, где просит заказчик."""
    shown = ", ".join(_t(a) for a, _ in wins)
    if p["mode"] == "full":
        add(b["mode"] == "full", "Баннер на весь ролик" if b["mode"] == "full" else "Баннер нужен на весь ролик")
    elif p["mode"] == "middle":
        want = banners.windows({**b, "mode": "middle"}, duration, banner)
        if duration < 60:
            ok = any(0.3 * duration <= (a + z) / 2 <= 0.7 * duration for a, z in wins) and b["mode"] != "full"
        else:
            ok = b["mode"] == "middle" or _covers(want, wins)
        add(ok, f"Показ на {shown}" if ok else f"Поставь показ посередине: {', '.join(_t(a) for a, _ in want)}")
    elif p["mode"] == "early":
        need = max(1, int(-(-duration // 60)))
        ok = b["mode"] == "full" or (bool(wins) and (duration <= 30 or wins[0][0] <= 0.3 * duration + 1e-3) and len(wins) >= need)
        add(ok, f"Показ на {shown}" if ok else f"Первый показ до {_t(0.3 * duration)}, всего показов: {need}")
    elif p["mode"] == "once" and p["dur"]:
        ok = bool(wins) and (wins[0][1] - wins[0][0]) >= p["dur"] - 0.05
        add(ok, "Длина вставки подходит" if ok else f"Вставка должна идти {p['dur']:g} сек")


def _covers(want, got) -> bool:
    """Каждый требуемый показ есть с допуском 2 секунды."""
    return len(got) >= len(want) and all(any(abs(a - c) <= 2 for c, _ in got) for a, _ in want)


def checklist(p: dict | None, platform: str) -> list[str]:
    """Что посмотреть глазами перед публикацией."""
    out = list(p["manual"]) if p else []
    if p and p["kind"] == "banner" and not p["no_banner"]:
        out.append("в настройках поста отмечено, что это реклама")
    if p and p["case"]:
        out.append("сайт с кейсами: TikTok такую рекламу запрещает, ролик и аккаунт могут снести" if platform == "tt"
                   else "сайт с кейсами: площадка может снять такую рекламу")
    return out
