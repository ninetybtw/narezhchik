"""Работа для нейросетей: оценка моментов, поиск истории, тексты, карточка заказчика. Промпты выросли из комплекта «Ферма»."""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import db, llm

PROMPTS = Path(__file__).parent / "prompts"
BrainError = llm.AIError


def obj(**props) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


S, N, I, B = ({"type": t} for t in ("string", "number", "integer", "boolean"))
maybe = lambda t: {"type": [t["type"], "null"]}  # noqa: E731
arr = lambda t: {"type": "array", "items": t}  # noqa: E731

SCHEMAS = {
    "poisk": obj(moments=arr(obj(start=N, end=N, score=I, why=S))),
    "otbor": obj(results=arr(obj(id=S, start=N, end=N, hook=I, clear=I, emotion=I, payoff=I, quote=I, needs_eyes=B, see=S,
                                 add={"type": "string", "enum": ["context", "pair", "none"]}, add_text=S, pair_with=S, reject=S, reason=S))),
    "istoriya": obj(story={"anyOf": [obj(
        parts=arr(obj(id=S, start=N, end=N)), peak=obj(start=N, end=N), title=S,
        counter={"anyOf": [obj(label=S, unit=S, points=arr(obj(t=N, v=N, proof=S))), {"type": "null"}]}, question=S), {"type": "null"}]}, reason=S),
    "sut": obj(variants=arr(obj(text=S, proof=S)), cover=S, caption=S, hashtags=arr(S)),
    "pravka": obj(lines=arr(obj(id=I, text=S))),
    "perevod": obj(lines=arr(obj(id=I, text=S)), hook=S, outro=S, title=S, description=S),
    "kartochka": obj(card=obj(
        name=S, kind={"type": "string", "enum": ["banner", "streamer"]}, platforms=arr({"type": "string", "enum": ["tt", "ig", "yt"]}),
        games=arr(S), min_area=maybe(N), min_width=maybe(N), native_min=B,
        mode={"anyOf": [{"type": "string", "enum": ["full", "middle", "early", "once"]}, {"type": "null"}]}, dur=maybe(N), sound=B,
        center_solid=B, clear_icons=B, no_banner=B, game_share=maybe(N), max_speed=maybe(N), min_len=maybe(N), max_len=maybe(N),
        desc_start=S, desc_end=S, submit_days=maybe(I), min_views=maybe(I), day_first=maybe(I), day_next=maybe(I), refresh_days=maybe(I),
        rate=S, contact=S, case=B, manual=arr(S), ask=arr(S)), proof=arr(obj(field=S, text=S))),
}


def ask(kind: str, data: dict, **k) -> tuple[dict, str]:
    """Один запрос со строгой схемой ответа. Речь, чат и кадры уходят данными, а не инструкцией."""
    return llm.ask(kind, (PROMPTS / f"{kind}.md").read_text("utf-8"), data, SCHEMAS[kind], **k)


# ---------- данные для промптов ----------
norm = lambda t: re.sub(r"[^\w]+", " ", t.lower().replace("ё", "е")).strip()  # noqa: E731


def heard(proof: str, words: list[dict]) -> bool:
    """Есть ли эта фраза в расшифровке на самом деле."""
    return bool(norm(proof)) and norm(proof) in norm(" ".join(w["w"] for w in words))


def _between(words, a, b):
    return [w for w in words if w["e"] > a and w["s"] < b and not w.get("x")]


def candidate(i: int, m: dict, words: list[dict], chat: list[dict]) -> dict:
    a, b = max(0, m["start"] - 8), m["end"] + 8  # запас, чтобы было куда двигать границы
    return {"id": f"m{i}", "start": m["start"], "end": m["end"], "words": [[w["w"], w["s"], w["e"]] for w in _between(words, a, b)],
            "before": " ".join(w["w"] for w in _between(words, a - 60, a)),
            **({"hint": m["hint"]} if m.get("hint") else {}),
            "chat": [[c["t"], c["text"]] for c in chat if m["start"] - 5 <= c["t"] <= m["end"] + 10][:60], "local_score": m.get("local", m["score"])}


PIECE, LAP = 1500, 60  # читаем кусками по 25 минут с нахлёстом, чтобы не разрезать момент


def lines(words: list[dict], loud=None, hop: float = 0.1, chat=None) -> list[list]:
    """Расшифровка строками [секунда, текст]: так в разы короче, чем слова с таймкодами."""
    out: list[list] = []
    end = -9.0
    for w in words:
        if w.get("x"):
            continue
        if not out or w["s"] - end > 1.2 or len(out[-1][1]) > 110 or out[-1][1].endswith((".", "!", "?", "…")) and len(out[-1][1]) > 50:
            out.append([round(w["s"]), w["w"]])
        else:
            out[-1][1] += " " + w["w"]
        end = w["e"]
    if loud is not None and len(loud):
        import numpy as np

        high = np.percentile(loud, 98.5)
        for a, b in zip(out, [*out[1:], [out[-1][0] + 5]] if out else []):
            i, j = int(a[0] / hop), max(int(a[0] / hop) + 1, int(b[0] / hop))
            a[1] = ("!" if loud[i:j].max(initial=-99) > high else "") + ("+" if chat is not None and chat[i:j].max(initial=0) > .5 else "") + a[1]
    return out


def scan(words, duration: float, title: str, kind: str = "stream", lang: str = "ru", rules: str = "", loud=None, hop: float = 0.1, chat=None, on_progress=None) -> list[dict]:
    """Читает всю расшифровку и предлагает моменты по смыслу. Один сбойный кусок остальным не мешает."""
    rows = lines(words, loud, hop, chat)
    parts = [[r for r in rows if a <= r[0] < a + PIECE + LAP] for a in range(0, max(1, int(duration)), PIECE)]
    parts = [p for p in parts if sum(len(r[1]) for r in p) > 200]
    first, fails, done = next(iter(llm.line("poisk")), None), [], [0]

    def one(p):
        try:
            got = ask("poisk", {"streamer": title, "kind": kind, "lang": lang, "rules": rules, "lines": p}, first=first)[0].get("moments") or []
        except BrainError as e:
            fails.append(e)
            got = []
        done[0] += 1
        if on_progress:
            on_progress(done[0] / len(parts))
        lo, hi = p[0][0] - 2, p[-1][0] + 15
        return [m for m in got if lo <= m["start"] < m["end"] <= hi and m["end"] - m["start"] >= 6]
    with ThreadPoolExecutor(3) as pool:
        found = [m for ms in pool.map(one, parts) for m in ms]
    if parts and len(fails) == len(parts):
        raise fails[0]
    out: list[dict] = []
    for m in sorted(found, key=lambda m: -m["score"]):
        a, b = max(0.0, float(m["start"])), min(float(duration), float(m["end"]), float(m["start"]) + 75)
        if all(min(b, o["end"]) - max(a, o["start"]) < 0.4 * min(b - a, o["end"] - o["start"]) for o in out):
            out.append({"start": round(a, 2), "end": round(b, 2), "score": max(0, min(100, int(m["score"]))), "hint": str(m["why"])[:300]})
    return out


def score(r: dict) -> int:
    return sum(max(0, min(20, r[x])) for x in ("hook", "clear", "emotion", "payoff", "quote"))


def judge(moments: list[dict], words, chat, duration, title: str, rules: str = "", on_progress=None, senses: list[dict] | None = None,
          kind: str = "stream", lang: str = "ru", taste: str = "") -> list[dict]:
    """Моменты с баллами и границами: 35% балл программы, 65% нейросети.

    Один список оценивает кто-то один: у моделей разная строгость, и баллы вперемешку нельзя сравнивать.
    «Два мнения» — список оценивают двое, берём среднее. «Экономно» — дешёвая модель отсеивает, сильная смотрит лучшее.
    """
    senses = senses or [{} for _ in moments]
    mode = db.setting("ai_mode", "balance")
    total = {"n": 0, "all": len(moments) * (2 if mode == "council" else 1.5 if mode == "thrift" else 1)}

    def tell(n):
        total["n"] += n
        if on_progress:
            on_progress(min(0.99, total["n"] / max(1, total["all"])))

    def run(ids: list[int], only=None, cheap=False) -> dict[int, tuple[dict, str]]:
        first = only or next(iter(llm.line("otbor")), None)

        def one(batch):
            data = {"streamer": title, "kind": kind, "lang": lang, "rules": rules, **({"taste": taste} if taste else {}), "candidates": [
                {**candidate(i, moments[i], words, chat), **{k: v for k, v in senses[i].items() if k not in ("sheet", "audio")}} for i in batch]}
            pics = [] if cheap else [(f"Кадры момента m{i}", senses[i]["sheet"]) for i in batch if senses[i].get("sheet")]
            sound = [] if cheap else [(f"Звук момента m{i}", senses[i]["audio"]) for i in batch if senses[i].get("audio")]
            got, who = ask("otbor", data, images=pics, audio=sound, only=only, first=first, cheap=cheap)
            tell(len(batch))
            return {int(r["id"][1:]): (r, who) for r in got["results"] if re.fullmatch(r"m\d+", r["id"]) and int(r["id"][1:]) in batch}
        out: dict = {}
        with ThreadPoolExecutor(3) as pool:
            for d in pool.map(one, [ids[k:k + 5] for k in range(0, len(ids), 5)]):
                out |= d
        return out

    ids = list(range(len(moments)))
    pair = llm.line("otbor")[:2]
    extra: dict[int, tuple[dict, str]] = {}
    if mode == "council" and len(pair) == 2:
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(run, ids, p) for p in pair]
            done, fails = [], []
            for j in jobs:
                try:
                    done.append(j.result())
                except BrainError as e:
                    fails.append(e)
        if not done:
            raise fails[0]
        main, extra = done[0], done[1] if len(done) > 1 else {}
    elif mode == "thrift" and len(moments) > 4:
        rough = run(ids, cheap=True)
        rank = sorted(ids, key=lambda i: -(score(rough[i][0]) + 15 * rough[i][0]["needs_eyes"] - 1000 * bool(rough[i][0]["reject"]) if i in rough else 0))
        best = sorted(rank[: max(4, (len(ids) + 1) // 2)])
        main = {**rough, **run(best)}
        floor = min((score(main[i][0]) for i in best if i in main), default=100)
        for i in set(ids) - set(best):
            if i in main:  # отсеянный не должен обогнать того, кого смотрела сильная модель
                r = main[i][0]
                k = min(1.0, floor / max(1, score(r)))
                main[i] = ({**r, **{x: int(r[x] * k) for x in ("hook", "clear", "emotion", "payoff", "quote")}}, main[i][1])
    else:
        main = run(ids)

    out = []
    for i, m in enumerate(moments):
        r, who = main.get(i) or extra.get(i) or (None, None)
        if not r:
            out.append(m)
            continue
        local, mine, by, split = m.get("local", m["score"]), score(r), llm.PROVIDERS[who]["name"], ""
        if i in main and i in extra:
            r2, who2 = extra[i]
            two = score(r2)
            by += f" {mine}, {llm.PROVIDERS[who2]['name']} {two}"
            if abs(mine - two) >= 25 or bool(r["reject"]) != bool(r2["reject"]):
                split = r2["reject"] or r2["reason"]
            mine = (mine + two) / 2
            r = {**r, "reject": r["reject"] and r2["reject"]}  # в брак — только если согласны оба
        a, b = r["start"], r["end"]
        if not (m["start"] - 10 <= a < b <= m["end"] + 10 and b - a >= 5):
            a, b = m["start"], m["end"]
        out.append({**m, "start": round(max(0, a), 2), "end": round(min(duration, b), 2), "local": local,
                    "score": 0 if r["reject"] else round(0.35 * local + 0.65 * mine), "reason": r["reason"][:300], "reject": r["reject"][:200],
                    "marks": {k: r[k] for k in ("hook", "clear", "emotion", "payoff", "quote")}, "eyes": r["needs_eyes"], "see": r["see"][:300], "by": by, "split": split[:300], "card": r["add_text"][:60] if r["add"] == "context" else ""})
    return sorted(out, key=lambda m: -m["score"])


def titles(words: list[dict], before: str, chat: list[dict], title: str, sheet: bytes | None = None, kind: str = "stream", lang: str = "ru", taste: str = "") -> dict:
    r, who = ask("sut", images=[("Кадры ролика", sheet)] if sheet else [], data={"streamer": title, "kind": kind, "lang": lang, **({"taste": taste} if taste else {}), "words": " ".join(w["w"] for w in words), "before": before, "chat": [c["text"] for c in chat][:80]})
    return {"by": llm.PROVIDERS[who]["name"], "variants": [{"text": v["text"][:80], "ok": heard(v["proof"], words), "proof": v["proof"][:200]} for v in r["variants"][:3]],
            "cover": r["cover"][:40], "caption": r["caption"][:600], "hashtags": ["#" + re.sub(r"[^\w]", "", h) for h in r["hashtags"][:5] if re.sub(r"[^\w]", "", h)]}


def alike(a: str, b: str) -> float:
    """Насколько похожи на слух: сравниваем буквы без пробелов."""
    from difflib import SequenceMatcher

    a, b = norm(a).replace(" ", ""), norm(b).replace(" ", "")
    return SequenceMatcher(None, a, b, False).ratio() if a and b else 0.0


def tidy(lines: list[str], rough: str, streamer: str, lang: str, names: list[str]) -> list[str]:
    """Правит ошибки распознавания. Если нейросеть сочинила своё, оставляем как было."""
    r, _ = ask("pravka", {"streamer": streamer, "lang": lang, "names": names, "lines": [{"id": i, "text": t} for i, t in enumerate(lines)], "rough": rough[:6000]})
    got = {x["id"]: re.sub(r"\s+", " ", x["text"]).strip() for x in r["lines"]}
    out = []
    for i, was in enumerate(lines):
        now = got.get(i, was)
        ok = not now or len(norm(was).split()) < 3 or alike(was, now) >= 0.45 or norm(now) in norm(rough) or _part(now, rough)
        out.append(now if ok else was)
    return out


def _part(text: str, rough: str) -> bool:
    """Больше половины слов есть в черновой расшифровке: значит, взято оттуда, а не выдумано."""
    have, ws = set(norm(rough).split()), [w for w in norm(text).split() if len(w) > 2]
    return bool(ws) and sum(w in have for w in ws) / len(ws) > 0.5


def translate(to: str, streamer: str, lines: list[str], texts: dict) -> dict:
    """Перевод ролика. Потерянные фразы переспрашиваем один раз, чтобы в субтитрах не было дыр."""
    out: dict[int, str] = {}
    first = None
    for _ in range(2):
        left = [i for i in range(len(lines)) if not out.get(i)]
        if not left and first:
            break
        r, _who = ask("perevod", {"to": to, "streamer": streamer, "lines": [{"id": i, "text": lines[i]} for i in left], **texts})
        first = first or r
        out |= {x["id"]: re.sub(r"\s+", " ", x["text"]).strip() for x in r["lines"] if x["id"] in left}
    if any(not out.get(i) for i in range(len(lines))):
        raise BrainError("Перевод вышел с пропусками. Попробуй ещё раз")
    return {"lines": [out[i] for i in range(len(lines))], "hook": first["hook"][:120], "outro": first["outro"][:120], "title": first["title"][:100], "description": first["description"][:3000]}


def find_story(moments, words, chat, duration, title: str, lang: str = "ru") -> dict:
    """Предложение истории. Всё, что не подтверждается расшифровкой, выключаем."""
    r, who = ask("istoriya", {"streamer": title, "lang": lang, "rules": "", "candidates": [
        {**candidate(i, m, words, chat), "clock": m["start"], "see": m.get("see", "")} for i, m in enumerate(moments[:15])]})
    st = r["story"]
    if not st:
        return {"story": None, "reason": r["reason"]}
    parts = sorted(({"start": max(0, p["start"]), "end": min(duration, p["end"])} for p in st["parts"]), key=lambda p: p["start"])
    parts = [p for p in parts if p["end"] - p["start"] >= 1]
    if len(parts) < 2:
        return {"story": None, "reason": "Нашлась история из одного куска, это обычный ролик"}
    notes, c = [], st["counter"]
    if c:
        ok = len(c["points"]) >= 2 and all(heard(p["proof"], _between(words, p["t"] - 20, p["t"] + 20)) for p in c["points"])
        if ok:
            c = {**c, "points": [{"t": p["t"], "v": p["v"]} for p in c["points"]]}
        else:
            c = None
            notes.append("Числа для счётчика не нашлись в речи, счётчик выключен")
    last, peak = parts[-1], st["peak"]
    if not last["start"] <= peak["start"] < peak["end"] <= last["end"] + 0.5:
        peak = None
    return {"story": {"parts": parts, "peak": peak, "counter": c, "question": st["question"], "title": st["title"]}, "reason": r["reason"], "notes": notes}


def card(name: str, text: str) -> dict:
    r, _ = ask("kartochka", {"name": name, "text": text[:20000]})
    flat = norm(text)
    return {"card": r["card"], "proof": [{**p, "ok": bool(norm(p["text"])) and norm(p["text"]) in flat} for p in r["proof"]]}
