"""Вызовы Claude: оценка моментов, поиск истории, тексты, карточка заказчика. Промпты — из комплекта «Ферма»."""
import json
import re
from pathlib import Path

from . import db

PROMPTS = Path(__file__).parent / "prompts"
# цены за миллион токенов: вход, выход
MODELS = {"claude-opus-5-6": ("Opus 5.6: лучше всего понимает юмор и контекст", 4.0, 20.0),
          "claude-sonnet-5-6": ("Sonnet 5.6: вдвое дешевле", 2.0, 10.0),
          "claude-haiku-5-5": ("Haiku 5.5: почти бесплатно, но проще", 0.1, 0.5)}


class BrainError(Exception):
    pass


def obj(**props) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


S, N, I, B = ({"type": t} for t in ("string", "number", "integer", "boolean"))
maybe = lambda t: {"type": [t["type"], "null"]}  # noqa: E731
arr = lambda t: {"type": "array", "items": t}  # noqa: E731

SCHEMAS = {
    "otbor": obj(results=arr(obj(id=S, start=N, end=N, hook=I, clear=I, emotion=I, payoff=I, quote=I, needs_eyes=B,
                                 add={"type": "string", "enum": ["context", "pair", "none"]}, add_text=S, pair_with=S, reject=S, reason=S))),
    "istoriya": obj(story={"anyOf": [obj(
        parts=arr(obj(id=S, start=N, end=N)), peak=obj(start=N, end=N), title=S,
        counter={"anyOf": [obj(label=S, unit=S, points=arr(obj(t=N, v=N, proof=S))), {"type": "null"}]}, question=S), {"type": "null"}]}, reason=S),
    "sut": obj(variants=arr(obj(text=S, proof=S)), caption=S, hashtags=arr(S)),
    "kartochka": obj(card=obj(
        name=S, kind={"type": "string", "enum": ["banner", "streamer"]}, platforms=arr({"type": "string", "enum": ["tt", "ig", "yt"]}),
        games=arr(S), min_area=maybe(N), min_width=maybe(N), native_min=B,
        mode={"anyOf": [{"type": "string", "enum": ["full", "middle", "early", "once"]}, {"type": "null"}]}, dur=maybe(N), sound=B,
        center_solid=B, clear_icons=B, no_banner=B, game_share=maybe(N), max_speed=maybe(N), min_len=maybe(N), max_len=maybe(N),
        desc_start=S, desc_end=S, submit_days=maybe(I), min_views=maybe(I), day_first=maybe(I), day_next=maybe(I), refresh_days=maybe(I),
        rate=S, contact=S, case=B, manual=arr(S), ask=arr(S)), proof=arr(obj(field=S, text=S))),
}


def _client():
    import anthropic

    key = db.setting("anthropic_key")
    # без ключа в настройках SDK сам найдёт вход: ANTHROPIC_API_KEY или `ant auth login`
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def ask(kind: str, data: dict) -> dict:
    """Один запрос со строгой схемой ответа. Речь и чат уходят данными, а не инструкцией."""
    import anthropic

    model = db.setting("claude_model", "claude-opus-5-6")
    extra = {}
    if model != "claude-haiku-5-5":  # если модель откажется, сервер сам повторит на другой
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        for attempt in range(2):
            with _client().beta.messages.stream(
                model=model, max_tokens=32000, system=(PROMPTS / f"{kind}.md").read_text("utf-8"),
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMAS[kind]}},
                messages=[{"role": "user", "content": json.dumps(data, ensure_ascii=False)}], **extra,
            ) as stream:
                r = stream.get_final_message()
            _spend(model, r.usage)
            if r.stop_reason == "end_turn":
                text = [b.text for b in r.content if b.type == "text"]
                return json.loads(text[-1])
            if r.stop_reason != "schema_enforcement_failed":
                break
        raise BrainError({"refusal": "Claude отказался разбирать этот материал", "max_tokens": "Ответ Claude не поместился. Возьми меньше моментов"}
                         .get(r.stop_reason, "Claude не дал ответ в нужном виде. Попробуй ещё раз"))
    except anthropic.AuthenticationError as e:
        raise BrainError("Ключ Claude не подходит. Проверь его в настройках") from e
    except anthropic.PermissionDeniedError as e:
        raise BrainError("У этого ключа нет доступа к выбранной модели") from e
    except anthropic.RateLimitError as e:
        raise BrainError("Claude просит подождать: слишком много запросов. Попробуй через минуту") from e
    except anthropic.APIStatusError as e:
        if "credit balance" in str(e.message):
            raise BrainError("На счёте Claude закончились деньги. Пополни его в Console") from e
        raise BrainError(f"Claude ответил ошибкой {e.status_code}: {str(e.message)[:200]}") from e
    except anthropic.APIConnectionError as e:
        raise BrainError("Нет связи с Claude. Проверь интернет") from e
    except (anthropic.AnthropicError, TypeError) as e:
        if "api_key" in str(e) or "auth" in str(e).lower() or "credential" in str(e).lower():
            raise BrainError("Чтобы звать Claude, впиши ключ в настройках") from e
        raise BrainError(f"Claude: {str(e)[:200]}") from e
    except (ValueError, IndexError) as e:
        raise BrainError("Claude прислал неполный ответ. Попробуй ещё раз") from e


def _spend(model: str, u) -> None:
    _, a, b = MODELS[model]
    total = (u.input_tokens + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)) * a + u.output_tokens * b
    db.set_setting("claude_spent", round(db.setting("claude_spent", 0) + total / 1e6, 4))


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
            "chat": [[c["t"], c["text"]] for c in chat if m["start"] - 5 <= c["t"] <= m["end"] + 10][:60], "local_score": m.get("local", m["score"])}


def judge(moments: list[dict], words, chat, duration, title: str, rules: str = "", on_progress=None) -> list[dict]:
    """Моменты с баллами и границами от Claude: 35% наш балл, 65% его."""
    out = []
    for k in range(0, len(moments), 6):
        batch = moments[k:k + 6]
        got = ask("otbor", {"streamer": title, "game": "", "rules": rules, "candidates": [candidate(k + i, m, words, chat) for i, m in enumerate(batch)]})
        by = {r["id"]: r for r in got["results"]}
        for i, m in enumerate(batch):
            r = by.get(f"m{k + i}")
            if not r:
                out.append(m)
                continue
            local = m.get("local", m["score"])
            mine = sum(max(0, min(20, r[x])) for x in ("hook", "clear", "emotion", "payoff", "quote"))
            a, b = r["start"], r["end"]
            if not (m["start"] - 10 <= a < b <= m["end"] + 10 and b - a >= 5):
                a, b = m["start"], m["end"]
            out.append({**m, "start": round(max(0, a), 2), "end": round(min(duration, b), 2), "local": local,
                        "score": 0 if r["reject"] else round(0.35 * local + 0.65 * mine), "reason": r["reason"][:300], "reject": r["reject"][:200],
                        "eyes": r["needs_eyes"], "card": r["add_text"][:60] if r["add"] == "context" else ""})
        if on_progress:
            on_progress(min(0.99, (k + 6) / len(moments)))
    return sorted(out, key=lambda m: -m["score"])


def titles(words: list[dict], before: str, chat: list[dict], title: str) -> dict:
    r = ask("sut", {"streamer": title, "game": "", "words": " ".join(w["w"] for w in words), "before": before, "chat": [c["text"] for c in chat][:80]})
    return {"variants": [{"text": v["text"][:80], "ok": heard(v["proof"], words), "proof": v["proof"][:200]} for v in r["variants"][:3]],
            "caption": r["caption"][:600], "hashtags": ["#" + re.sub(r"[^\w]", "", h) for h in r["hashtags"][:5] if re.sub(r"[^\w]", "", h)]}


def find_story(moments, words, chat, duration, title: str) -> dict:
    """Предложение истории. Всё, что Claude не подтвердил расшифровкой, выключаем."""
    r = ask("istoriya", {"streamer": title, "game": "", "rules": "", "candidates": [
        {**candidate(i, m, words, chat), "clock": m["start"]} for i, m in enumerate(moments[:15])]})
    st = r["story"]
    if not st:
        return {"story": None, "reason": r["reason"]}
    parts = sorted(({"start": max(0, p["start"]), "end": min(duration, p["end"])} for p in st["parts"]), key=lambda p: p["start"])
    parts = [p for p in parts if p["end"] - p["start"] >= 1]
    if len(parts) < 2:
        return {"story": None, "reason": "Claude предложил историю из одного куска, это обычный ролик"}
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
    r = ask("kartochka", {"name": name, "text": text[:20000]})
    flat = norm(text)
    return {"card": r["card"], "proof": [{**p, "ok": bool(norm(p["text"])) and norm(p["text"]) in flat} for p in r["proof"]]}
