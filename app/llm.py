"""Claude, GPT и Grok за одной дверью: кто отвечает, что делать при сбое, сколько потрачено.

Claude зовём через официальный SDK. У OpenAI и xAI одинаковый протокол Responses, поэтому код один.
"""
import base64
import json
import os
import threading
import time
from pathlib import Path

import httpx

from . import db

# цены за миллион токенов (вход, выход), декабрь 2026: по ним считаем расход и лимит
PROVIDERS = {
    "claude": {"name": "Claude", "key": "anthropic_key", "url": "https://platform.claude.com/settings/keys", "default": "claude-opus-5-6",
               "cheap": "claude-haiku-5-5", "models": {
                   "claude-opus-5-6": ("Opus 5.6: юмор и контекст", 4.0, 20.0), "claude-sonnet-5-6": ("Sonnet 5.6: вдвое дешевле", 2.0, 10.0),
                   "claude-haiku-5-5": ("Haiku 5.5: почти бесплатно, но проще", 0.1, 0.5)}},
    "gpt": {"name": "GPT", "key": "openai_key", "url": "https://platform.openai.com/api-keys", "base": "https://api.openai.com/v1",
            "default": "gpt-6.2-sol", "cheap": "gpt-6-luna", "models": {
                "gpt-6.3-astra": ("Astra 6.3: самая сильная, умеет слушать звук", 8.0, 40.0), "gpt-6.2-sol": ("Sol 6.2: баланс цены и ума", 2.0, 10.0),
                "gpt-6.1-terra": ("Terra 6.1: быстрая, хорошо видит", 1.0, 5.0), "gpt-6-luna": ("Luna 6: почти бесплатно, но проще", 0.1, 0.5)}},
    "grok": {"name": "Grok", "key": "xai_key", "url": "https://console.x.ai", "base": "https://api.x.ai/v1",
             "default": "grok-4.7", "cheap": "grok-4.3", "models": {
                 "grok-4.7": ("Grok 4.7: видит кадры, знает сленг", 2.0, 6.0), "grok-4.6": ("Grok 4.6: предыдущий, тоже видит", 2.0, 6.0),
                 "grok-4.3": ("Grok 4.3: дешевле, кадры не смотрит", 1.25, 2.5)}},
}
BLIND = {"grok-4.3"}  # картинки не принимает
HEARS = {"gpt-6.3-astra"}  # принимает звук
AUDIO_PER_MIN = 1200  # токенов за минуту звука
TASKS = {"poisk": "Поиск моментов по смыслу", "otbor": "Оценка моментов", "istoriya": "Поиск истории", "sut": "Надписи и описания", "perevod": "Перевод", "pravka": "Правка субтитров", "kartochka": "Условия заказчиков"}
MODES = {"balance": "Делить нагрузку", "council": "Два мнения", "thrift": "Экономно"}

_lock = threading.Lock()
_rest: dict[str, float] = {}  # кто сейчас не отвечает и до какого времени его не трогать


class AIError(Exception):
    """kind: key, quota, limit, net, down, refuse, bad, off."""

    def __init__(self, text: str, kind: str = "bad"):
        super().__init__(text)
        self.kind = kind


# ---------- настройки и расход ----------
def config(p: str) -> dict:
    d = PROVIDERS[p]
    own = (db.setting("ai") or {}).get(p) or {}
    model = own.get("model") or (db.setting("claude_model") if p == "claude" else None) or d["default"]
    return {"on": own.get("on", True), "model": model if model in d["models"] else d["default"], "limit": own.get("limit")}


def save_config(p: str, **changes) -> None:
    with _lock:
        all_ = db.setting("ai") or {}
        all_[p] = {**(all_.get(p) or {}), **changes}
        db.set_setting("ai", all_)
    _rest.pop(p, None)


def connected(p: str) -> bool:
    if db.setting(PROVIDERS[p]["key"]):
        return True
    # SDK Claude сам находит вход, сделанный через `ant auth login`
    return p == "claude" and bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                                  or (Path.home() / ".config" / "anthropic").exists())


def month() -> str:
    return time.strftime("%Y-%m")


def spent(p: str) -> dict:
    return ((db.setting("ai_spent") or {}).get(month()) or {}).get(p) or {"usd": 0.0, "calls": 0}


def note(p: str, usd: float) -> None:
    with _lock:
        all_ = db.setting("ai_spent") or {}
        m = all_.setdefault(month(), {})
        now = m.get(p) or {"usd": 0.0, "calls": 0}
        m[p] = {"usd": round(now["usd"] + usd, 6), "calls": now["calls"] + 1}
        db.set_setting("ai_spent", dict(sorted(all_.items())[-12:]))


def over(p: str) -> bool:
    lim = config(p)["limit"]
    return bool(lim) and spent(p)["usd"] >= lim


def line(task: str, only: str | None = None) -> list[str]:
    """Кто возьмёт задачу и кто подстрахует. Без явного выбора первым идёт тот, на кого пока потратили меньше."""
    if only:
        return [only] if connected(only) else []
    ok = [p for p in PROVIDERS if connected(p) and config(p)["on"] and not over(p)]
    want = (db.setting("ai_tasks") or {}).get(task)

    def load(p):
        lim = config(p)["limit"]
        return (p != want, _rest.get(p, 0) > time.time(), spent(p)["usd"] / lim if lim else spent(p)["usd"] / 10, spent(p)["calls"])
    return sorted(ok, key=load)


def state() -> dict:
    return {"providers": {p: {"name": d["name"], "url": d["url"], "key": d["key"], "connected": connected(p), **config(p), "spent": spent(p),
                              "models": {k: f"{v[0]}, ${v[1]:g} / ${v[2]:g}" for k, v in d["models"].items()}} for p, d in PROVIDERS.items()},
            "mode": db.setting("ai_mode", "balance"), "modes": MODES, "tasks": TASKS, "chosen": db.setting("ai_tasks") or {},
            "eyes": db.setting("ai_eyes", True), "ears": db.setting("ai_ears", False)}


# ---------- вызов ----------
def ask(task: str, system: str, data: dict, schema: dict, images: list[tuple[str, bytes]] = (), audio: list[tuple[str, bytes]] = (),
        only: str | None = None, first: str | None = None, cheap: bool = False) -> tuple[dict, str]:
    """→ (ответ по схеме, кто ответил). Не вышло у одного — пробует следующего."""
    who = line(task, only)
    if first in who:
        who = [first] + [p for p in who if p != first]
    if not who:
        if not any(connected(p) for p in PROVIDERS):
            raise AIError("Чтобы звать нейросети, впиши ключ Claude, GPT или Grok в настройках", "off")
        if any(over(p) for p in PROVIDERS if connected(p)):
            raise AIError("Лимит расходов на этот месяц исчерпан. Подними его в настройках", "off")
        raise AIError("Все нейросети выключены. Включи хотя бы одну в настройках", "off")
    errors = []
    for p in who:
        d = PROVIDERS[p]
        model = d["cheap"] if cheap else config(p)["model"]
        pics = [] if model in BLIND else list(images)
        sound = list(audio) if model in HEARS else []
        try:
            out, usd = (_claude if p == "claude" else _responses)(p, model, system, data, schema, task, pics, sound)
            note(p, usd)
            return out, p
        except AIError as e:
            errors.append((p, e))
            _rest[p] = time.time() + {"key": 900, "quota": 900, "limit": 60, "down": 60, "net": 30}.get(e.kind, 0)
    if len(errors) == 1:
        raise errors[0][1]
    raise AIError("Никто не справился. " + " ".join(f"{e}." if not str(e).endswith(".") else str(e) for _, e in errors), errors[0][1].kind)


def price(p: str, model: str, tin: int, tout: int) -> float:
    _, a, b = PROVIDERS[p]["models"][model]
    return (tin * a + tout * b) / 1e6


def claude_client():
    import anthropic

    key = db.setting("anthropic_key")
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def _claude(p, model, system, data, schema, name, images, audio) -> tuple[dict, float]:
    import anthropic

    parts = []
    for label, jpg in images:
        parts += [{"type": "text", "text": label},
                  {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpg).decode()}}]
    parts.append({"type": "text", "text": json.dumps(data, ensure_ascii=False)})
    extra = {}
    if model != "claude-haiku-5-5":  # если модель откажется, сервер сам повторит на другой
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    usd = 0.0
    try:
        for _ in range(2):
            with claude_client().beta.messages.stream(
                model=model, max_tokens=32000, system=system, messages=[{"role": "user", "content": parts}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}}, **extra,
            ) as stream:
                r = stream.get_final_message()
            u = r.usage
            usd += price(p, model, u.input_tokens + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0), u.output_tokens)
            if r.stop_reason == "end_turn":
                return json.loads([b.text for b in r.content if b.type == "text"][-1]), usd
            if r.stop_reason != "schema_enforcement_failed":
                break
        note(p, usd)
        raise AIError(*{"refusal": ("Claude отказался разбирать этот материал", "refuse"),
                        "max_tokens": ("Ответ Claude не поместился. Возьми меньше моментов", "bad")}
                      .get(r.stop_reason, ("Claude не дал ответ в нужном виде. Попробуй ещё раз", "bad")))
    except anthropic.AuthenticationError as e:
        raise AIError("Ключ Claude не подходит. Проверь его в настройках", "key") from e
    except anthropic.PermissionDeniedError as e:
        raise AIError("У ключа Claude нет доступа к выбранной модели", "key") from e
    except anthropic.RateLimitError as e:
        raise AIError("Claude просит подождать: слишком много запросов", "limit") from e
    except anthropic.APIStatusError as e:
        if "credit balance" in str(e.message):
            raise AIError("На счёте Claude закончились деньги", "quota") from e
        raise AIError(f"Claude ответил ошибкой {e.status_code}: {str(e.message)[:200]}", "down" if e.status_code >= 500 else "bad") from e
    except anthropic.APIConnectionError as e:
        raise AIError("Нет связи с Claude", "net") from e
    except (anthropic.AnthropicError, TypeError) as e:
        if any(w in str(e).lower() for w in ("api_key", "auth", "credential")):
            raise AIError("Чтобы звать Claude, впиши ключ в настройках", "key") from e
        raise AIError(f"Claude: {str(e)[:200]}") from e
    except (ValueError, IndexError) as e:
        raise AIError("Claude прислал неполный ответ. Попробуй ещё раз") from e


def http() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30, read=300, write=120))


def _responses(p, model, system, data, schema, name, images, audio, tries: int = 3) -> tuple[dict, float]:
    """OpenAI и xAI: POST /v1/responses."""
    who = PROVIDERS[p]["name"]
    parts = []
    for label, jpg in images:
        parts += [{"type": "input_text", "text": label},
                  {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode(), "detail": "high"}]
    for label, mp3 in audio:
        parts += [{"type": "input_text", "text": label}, {"type": "input_audio", "audio_url": "data:audio/mpeg;base64," + base64.b64encode(mp3).decode()}]
    parts.append({"type": "input_text", "text": json.dumps(data, ensure_ascii=False)})
    body = {"model": model, "input": [{"role": "system", "content": system}, {"role": "user", "content": parts}], "store": False,
            "reasoning": {"effort": "medium"}, "max_output_tokens": 32000,
            "text": {"format": {"type": "json_schema", "name": name, "strict": True, "schema": schema}}}
    for attempt in range(tries):
        try:
            with http() as c:
                r = c.post(PROVIDERS[p]["base"] + "/responses", json=body, headers={"Authorization": f"Bearer {db.setting(PROVIDERS[p]['key'])}"})
        except httpx.HTTPError as e:
            if attempt + 1 < tries and isinstance(e, httpx.ConnectError):
                time.sleep(2 ** attempt)
                continue
            raise AIError(f"Нет связи с {who}", "net") from None  # без подробностей: в них может быть ключ
        if r.status_code == 200:
            break
        err = _failure(p, model, r)
        if audio and r.status_code == 400:  # со звуком не вышло — слушаем своими силами
            return _responses(p, model, system, data, schema, name, images, [], tries)
        if err.kind in ("limit", "down") and attempt + 1 < tries:
            try:
                wait = float(r.headers.get("retry-after", 2 ** (attempt + 1)))
            except ValueError:
                wait = 4
            if wait <= 20:
                time.sleep(wait)
                continue
        raise err
    try:
        j = r.json()
    except ValueError:
        raise AIError(f"{who} прислал непонятный ответ") from None
    usd = _cost(p, model, j.get("usage") or {}, bool(audio))
    texts = [c for o in j.get("output") or [] if o.get("type") == "message" for c in o.get("content") or []]
    bad = None
    if any(c.get("type") == "refusal" for c in texts):
        bad = AIError(f"{who} отказался разбирать этот материал", "refuse")
    elif j.get("status") == "incomplete":
        why = (j.get("incomplete_details") or {}).get("reason")
        bad = AIError(f"{who} отказался разбирать этот материал", "refuse") if why == "content_filter" else AIError(f"Ответ {who} не поместился. Возьми меньше моментов")
    else:
        try:
            return json.loads("".join(c.get("text", "") for c in texts if c.get("type") == "output_text")), usd
        except ValueError:
            bad = AIError(f"{who} прислал неполный ответ. Попробуй ещё раз")
    note(p, usd)  # за неудачный ответ деньги тоже списали
    raise bad


def _cost(p: str, model: str, u: dict, sound: bool) -> float:
    ticks = u.get("cost_in_usd_ticks")
    if ticks:  # xAI присылает точную стоимость: 10^10 в долларе
        return float(ticks) / 1e10
    return price(p, model, int(u.get("input_tokens") or u.get("prompt_tokens") or 0), int(u.get("output_tokens") or u.get("completion_tokens") or 0))


def _failure(p: str, model: str, r: httpx.Response) -> AIError:
    who = PROVIDERS[p]["name"]
    try:
        j = r.json()
    except ValueError:
        j = {}
    e = j.get("error")
    text = (e.get("message") if isinstance(e, dict) else e) or ""  # у OpenAI объект, у xAI строка
    code = str((e.get("code") if isinstance(e, dict) else j.get("code")) or "")
    kind = str(e.get("type") if isinstance(e, dict) else "")
    low = f"{code} {kind} {text}".lower()
    if r.status_code in (402, 403, 429) and any(w in low for w in ("credit", "quota", "billing", "spend_limit", "spending", "usage_limit")):
        return AIError(f"На счёте {who} закончились деньги или лимит", "quota")
    if r.status_code == 401 or "incorrect api key" in low or "invalid api key" in low:
        return AIError(f"Ключ {who} не подходит. Проверь его в настройках", "key")
    if r.status_code == 403:
        return AIError(f"У ключа {who} нет доступа к {model}", "key")
    if r.status_code == 404 or "model_not_found" in low:
        return AIError(f"{who} не знает модель {model}. Выбери другую в настройках", "bad")
    if r.status_code == 429:
        return AIError(f"{who} просит подождать: слишком много запросов", "limit")
    if r.status_code >= 500:
        return AIError(f"{who} сейчас не отвечает (ошибка {r.status_code})", "down")
    return AIError(f"{who} ответил ошибкой {r.status_code}: {str(text)[:200]}")


def test(p: str) -> str:
    """Короткий настоящий запрос: подходит ли ключ и понимает ли модель картинку."""
    import cv2
    import numpy as np

    img = np.zeros((240, 320, 3), np.uint8)
    img[:] = (0, 0, 220)
    jpg = cv2.imencode(".jpg", img)[1].tobytes()
    schema = {"type": "object", "additionalProperties": False, "required": ["color"], "properties": {"color": {"type": "string", "enum": ["red", "green", "blue", "unknown"]}}}
    model = config(p)["model"]
    out, _ = ask("test", "Назови цвет картинки. Картинки нет — ответь unknown.", {"question": "color"}, schema, [("Картинка", jpg)], only=p)
    if model in BLIND:
        return f"{PROVIDERS[p]['name']} отвечает. Кадры эта модель не смотрит"
    return f"{PROVIDERS[p]['name']} отвечает и видит кадры" if out.get("color") == "red" else f"{PROVIDERS[p]['name']} отвечает, но картинку понял неверно"
