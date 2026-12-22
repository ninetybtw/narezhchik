"""Чему учат просмотры: забираем цифры из соцсетей и считаем, что у этого канала заходит, а что нет."""
import logging
import math
import re
import statistics
import time

from . import db, fon, render
from .publish import PLATFORMS, PublishError

log = logging.getLogger("narezchik")
RIPE = 2 * 86400  # раньше двух суток сравнивать рано: ролик ещё раскручивается
NEED = 8  # с какого числа роликов выводы что-то значат
LAYOUTS = {"blur": "размытый фон", "crop": "на весь экран", "split": "вебка и игра", "fon": "залипалка", "cam": "только вебка"}


# ---------- сбор ----------
def video_id(p: dict) -> str | None:
    """Номер ролика на площадке: свой или из ссылки, которую вставили руками."""
    if p.get("video_id"):
        return p["video_id"]
    if p.get("remote_id") and p["platform"] != "tt":
        return p["remote_id"]
    m = re.search({"yt": r"(?:youtu\.be/|/shorts/|[?&]v=)([\w-]{11})", "tt": r"/video/(\d{8,})"}.get(p["platform"], r"(?!)"), p.get("url") or "")
    return m[1] if m else None


def due(p: dict, now: float) -> bool:
    """Свежие ролики спрашиваем чаще, старше двух месяцев не трогаем."""
    if p["status"] not in ("published", "draft_sent"):
        return False
    age = now - (p.get("live_at") or p.get("published_at") or p["created"])
    if age < 600 or age > 60 * 86400:
        return False
    return now - (p.get("stats_at") or 0) > (3 if age < 2 * 86400 else 12 if age < 14 * 86400 else 48) * 3600


def collect(force: bool = False) -> dict:
    """Обходит аккаунты. → {updated, errors: {аккаунт: текст}}"""
    now, accs, done, errors = time.time(), db.all("accounts"), 0, {}
    posts = [p for p in db.all("posts") if (p["status"] in ("published", "draft_sent") if force else due(p, now))]
    for a in accs:
        mine = [p for p in posts if p.get("account_id") == a["id"]]
        if a["id"] == next((x["id"] for x in accs if x["platform"] == a["platform"]), None):  # выложенные руками
            mine += [p for p in posts if not p.get("account_id") and p["platform"] == a["platform"]]
        if not mine or (not force and now - (a.get("stats_fail") or 0) < 6 * 3600):
            continue
        try:
            got = PLATFORMS[a["platform"]].stats(a, [{**p, "video_id": video_id(p)} for p in mine])
            db.update("accounts", a["id"], stats_error=None, stats_fail=None)
        except PublishError as e:
            errors[a["name"]] = str(e)
            db.update("accounts", a["id"], stats_error=str(e)[:300], stats_fail=now)
            continue
        except Exception:  # noqa: BLE001 — сеть моргнула или ответ не такой: спросим позже
            log.exception("Просмотры %s", a["platform"])
            errors[a["name"]] = "Не удалось прочитать ответ"
            db.update("accounts", a["id"], stats_fail=now)
            continue
        for p in mine:
            x = got.get(p["id"])
            ch = {"stats_at": now}
            if x:
                ch |= x
                if x.get("views") is not None:
                    ch["track"] = ((p.get("track") or []) + [[round(now), x["views"]]])[-60:]
                    done += 1
            db.update("posts", p["id"], **ch)
    return {"updated": done, "errors": errors}


# ---------- выводы ----------
def length(sec: float) -> str:
    return "до 20 сек" if sec < 20 else "20–35 сек" if sec < 35 else "35–60 сек" if sec < 60 else "дольше минуты"


def facts(clip: dict, post: dict | None = None) -> set[tuple[str, str]]:
    """Что это был за ролик: набор признаков (о чём, какой)."""
    st = render.merge(render.DEFAULTS, clip["settings"])
    s = db.get("sources", clip["source_id"]) or {}
    m = clip.get("moment") or {}
    f = {("Кадр", LAYOUTS.get(st["layout"], st["layout"])), ("Надпись", "есть" if st["hook"]["text"].strip() else "нет"),
         ("Субтитры", {"karaoke": "с подсветкой", "word": "по слову", "bold": "с обводкой", "box": "на плашке"}.get(st["captions"]["style"], "") if st["captions"]["on"] else "нет"),
         ("Музыка", "есть" if st["music"]["id"] else "нет"), ("Баннер", {"full": "весь ролик", "pause": "на стоп-кадре"}.get(st["banner"]["mode"], "вставкой") if st["banner"]["id"] else "нет"),
         ("Приближения", "есть" if st["punch"]["on"] else "нет"), ("Концовка", "есть" if st["outro"]["text"].strip() else "нет"),
         ("Обложка", "есть" if clip.get("cover") else "нет")}
    f |= traits({"start": clip["start"], "end": clip["end"], **m}, s, st["speed"])
    if st["layout"] == "fon" and (x := db.get("fons", st["fon"]["id"] or "")):
        f.add(("Залипалка", fon.MODES.get(x.get("mode"), "своё видео")))
    if clip.get("lang") and clip["lang"] != (s.get("heard") or s.get("lang") or "ru"):
        f.add(("Перевод", clip["lang"]))
    if post:
        t = time.localtime(post.get("live_at") or post.get("published_at") or post["created"])
        f.add(("Время выхода", "ночь" if t.tm_hour < 6 else "утро" if t.tm_hour < 12 else "день" if t.tm_hour < 18 else "вечер"))
        f.add(("День", "выходные" if t.tm_wday > 4 else "будни"))
    return f


def traits(m: dict, source: dict, speed: float = 1) -> set[tuple[str, str]]:
    """Признаки самого момента: их знаем ещё до того, как сделан ролик."""
    f = {("Длина", length((m["end"] - m["start"]) / (speed or 1))), ("Материал", "фильм" if source.get("kind") == "film" else "история" if source.get("story") else "стрим")}
    f |= {("Реакция", w) for w in m.get("why") or []}
    who = db.get("streamers", source.get("streamer") or "") or {}
    return f | ({("Стример", who["name"])} if who.get("name") else set())


def results(now: float | None = None) -> list[dict]:
    """Вышедшие ролики и насколько каждый лучше обычного для своего аккаунта (двоичный логарифм)."""
    now = now or time.time()
    rows = []
    for p in db.all("posts"):
        if p["status"] != "published" or p.get("views") is None or now - (p.get("live_at") or p.get("published_at") or p["created"]) < RIPE:
            continue
        if c := db.get("clips", p["clip_id"]):
            rows.append({"post": p, "clip": c, "views": p["views"], "key": (p["platform"], p.get("account_name")), "net": p["platform"]})
    for r in rows:
        same = [x["views"] for x in rows if x["key"] == r["key"]]
        if len(same) < 3:  # на аккаунте мало роликов: сравниваем по площадке
            same = [x["views"] for x in rows if x["net"] == r["net"]]
        r["x"] = max(-5.0, min(5.0, math.log2((r["views"] + 10) / (statistics.median(same) + 10))))
        r["facts"] = facts(r["clip"], r["post"])
    return rows


def effects(rows: list[dict] | None = None) -> list[dict]:
    """Какие признаки идут вместе с просмотрами. Маленькие группы прижимаем к нулю: два ролика ничего не доказывают."""
    rows = results() if rows is None else rows
    if len(rows) < NEED:
        return []
    out = []
    for f in {f for r in rows for f in r["facts"]}:
        a, b = [r["x"] for r in rows if f in r["facts"]], [r["x"] for r in rows if f not in r["facts"]]
        if len(a) < 4 or len(b) < 4:
            continue
        k = min(len(a), len(b))
        d = (statistics.mean(a) - statistics.mean(b)) * k / (k + 5)
        spread = math.sqrt(statistics.pvariance(a) / len(a) + statistics.pvariance(b) / len(b)) or .1
        if abs(d) >= .2 and abs(d) > spread:  # отличие должно быть заметнее обычного разброса
            out.append({"what": f[0], "value": f[1], "n": len(a), "x": round(d, 2), "times": round(2 ** abs(d), 1), "up": d > 0})
    return sorted(out, key=lambda e: -abs(e["x"]))


def bonus(m: dict, source: dict, known: list[dict]) -> int:
    """Поправка к баллу момента, от −12 до +12."""
    mine = traits(m, source)
    return round(max(-12, min(12, 7 * sum(e["x"] for e in known if (e["what"], e["value"]) in mine))))


def taste(limit: int = 5) -> str:
    """Подсказка нейросети: что у этого канала уже заходило, а что нет."""
    rows = sorted(results(), key=lambda r: -r["x"])
    if len(rows) < NEED:
        return ""
    say = lambda r: f"«{r['post'].get('title') or r['clip']['title']}»: в {2 ** abs(r['x']):.1f} раза {'больше' if r['x'] > 0 else 'меньше'} обычного"  # noqa: E731
    good, bad = [say(r) for r in rows[:limit] if r["x"] > .3], [say(r) for r in rows[::-1][:limit] if r["x"] < -.3]
    ef = [f"{e['what'].lower()} «{e['value']}»: {'лучше' if e['up'] else 'хуже'} в {e['times']} раза" for e in effects(rows)[:6]]
    return "\n".join([*(["Зашло: " + "; ".join(good)] if good else []), *(["Не зашло: " + "; ".join(bad)] if bad else []), *(["Закономерности: " + "; ".join(ef)] if ef else [])])


def once(es: list[dict], total: int) -> list[dict]:
    """«Надпись есть: больше» и «надписи нет: меньше» — одно и то же. Оставляем то, что можно сделать."""
    out: list[dict] = []
    for e in sorted(es, key=lambda e: (e["value"] == "нет", not e["up"], -abs(e["x"]))):
        if not any(o["what"] == e["what"] and o["n"] + e["n"] == total and o["up"] != e["up"] for o in out):
            out.append(e)
    return sorted(out, key=lambda e: -abs(e["x"]))


def report() -> dict:
    rows = results()
    top = sorted(rows, key=lambda r: -r["x"])
    brief = lambda r: {"title": r["post"].get("title") or r["clip"]["title"], "views": r["views"], "times": round(2 ** abs(r["x"]), 1), "up": r["x"] > 0,  # noqa: E731
                       "clip_id": r["clip"]["id"], "source_id": r["clip"]["source_id"], "net": r["net"]}
    return {"count": len(rows), "need": NEED, "effects": once(effects(rows), len(rows))[:10], "best": [brief(r) for r in top[:5]] if len(rows) >= 3 else [],
            "errors": {a["name"]: a["stats_error"] for a in db.all("accounts") if a.get("stats_error")}}
