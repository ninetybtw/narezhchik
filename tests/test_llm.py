"""Claude, GPT, Grok: формат запроса по документации, ошибки, подстраховка, лимиты, режимы."""
import json

import httpx
import pytest

from app import brain, db, llm
from tests.test_api import api, ok  # noqa: F401
from tests.test_people import W, claude  # noqa: F401

SCHEMA = brain.obj(x=brain.S)


@pytest.fixture
def net(monkeypatch):
    """Подставной OpenAI и xAI: проверяет запрос так, как его описывает документация."""
    calls, plan = [], {}

    def server(r):
        p = "gpt" if r.url.host == "api.openai.com" else "grok" if r.url.host == "api.x.ai" else None
        assert p and r.url.path == "/v1/responses" and r.url.scheme == "https" and r.method == "POST"
        assert r.headers["authorization"] == f"Bearer {p}-key" and r.headers["content-type"] == "application/json"
        b = json.loads(r.content)
        calls.append((p, b))
        assert set(b) == {"model", "input", "store", "reasoning", "max_output_tokens", "text"} and b["store"] is False
        f = b["text"]["format"]
        assert f["type"] == "json_schema" and f["strict"] is True and len(f["name"]) <= 64
        assert [m["role"] for m in b["input"]] == ["system", "user"] and b["reasoning"]["effort"] == "medium"
        for c in b["input"][1]["content"]:
            assert c["type"] in ("input_text", "input_image", "input_audio")
            if c["type"] == "input_image":
                assert c["image_url"].startswith("data:image/jpeg;base64,") and c["detail"] in ("low", "high", "auto", "original")
            if c["type"] == "input_audio":
                assert c["audio_url"].startswith("data:audio/mpeg;base64,")
        a = plan.get(p, {"x": p})
        a = a(b) if callable(a) else a
        return a if isinstance(a, httpx.Response) else answer(a)
    monkeypatch.setattr(llm, "http", lambda: httpx.Client(transport=httpx.MockTransport(server)))
    monkeypatch.setattr(llm.time, "sleep", lambda *_: None)
    llm._rest.clear()
    db.set_setting("openai_key", "gpt-key")
    db.set_setting("xai_key", "grok-key")
    return type("N", (), {"calls": calls, "plan": plan})


def answer(data, usage=None, status="completed", **k):
    return httpx.Response(200, json={"status": status, "output": [{"type": "reasoning", "summary": []}, {
        "type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": json.dumps(data), "annotations": []}]}],
        "usage": usage or {"input_tokens": 1_000_000, "output_tokens": 100_000}, **k})


def go(**k):
    return llm.ask("sut", "Система", {"a": "данные"}, SCHEMA, **k)


def strict(schema):
    """Требования OpenAI: у каждого объекта все поля обязательны и лишние запрещены, без неподдерживаемых ключей."""
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
        assert not set(schema) & {"minimum", "maximum", "minItems", "maxItems", "minLength", "allOf", "not", "if", "nullable", "oneOf"}
        for v in schema.values():
            strict(v)
    elif isinstance(schema, list):
        for v in schema:
            strict(v)


def test_all_schemas_fit_every_provider():
    for s in brain.SCHEMAS.values():
        assert s["type"] == "object"
        strict(s)


def test_gpt_request_cost_and_pictures(net):
    out, who = go(only="gpt", images=[("Кадры момента m0", b"\xff\xd8jpg")], audio=[("звук", b"mp3")])
    assert (out, who) == ({"x": "gpt"}, "gpt")
    b = net.calls[0][1]
    assert b["model"] == "gpt-6.2-sol" and [c["type"] for c in b["input"][1]["content"]] == ["input_text", "input_image", "input_text"]  # Sol звук не слышит
    assert llm.spent("gpt") == {"usd": 3.0, "calls": 1}  # миллион на входе по $2 и сто тысяч на выходе по $10
    llm.save_config("gpt", model="gpt-6.3-astra")
    go(only="gpt", audio=[("звук", b"mp3")])
    assert [c["type"] for c in net.calls[1][1]["input"][1]["content"]] == ["input_text", "input_audio", "input_text"]


def test_gpt_drops_audio_if_refused(net):
    llm.save_config("gpt", model="gpt-6.3-astra")
    net.plan["gpt"] = lambda b: httpx.Response(400, json={"error": {"message": "audio with json_schema", "type": "invalid_request_error", "code": None}}) \
        if any(c["type"] == "input_audio" for c in b["input"][1]["content"]) else {"x": "без звука"}
    assert go(only="gpt", audio=[("звук", b"mp3")])[0] == {"x": "без звука"} and len(net.calls) == 2


def test_grok_exact_cost_and_blind_model(net):
    net.plan["grok"] = lambda b: answer({"x": "g"}, {"input_tokens": 5, "output_tokens": 5, "cost_in_usd_ticks": 25_000_000_000})
    go(only="grok", images=[("к", b"j")])
    assert llm.spent("grok")["usd"] == 2.5 and net.calls[0][1]["model"] == "grok-4.7"
    go(only="grok", images=[("к", b"j")], cheap=True)
    assert net.calls[1][1]["model"] == "grok-4.3" and all(c["type"] == "input_text" for c in net.calls[1][1]["input"][1]["content"])


ERR = lambda code, msg="m", type="invalid_request_error": {"error": {"message": msg, "type": type, "code": code, "param": None}}  # noqa: E731


@pytest.mark.parametrize("status,body,kind,text", [
    (401, ERR("invalid_api_key", "Incorrect API key provided: sk-SECRET"), "key", "Ключ"),
    (429, ERR("credit_balance_exhausted", type="insufficient_quota"), "quota", "деньги"),
    (429, ERR("organization_spend_limit_exceeded"), "quota", "лимит"),
    (429, ERR("rate_limit_exceeded", "Rate limit reached for requests"), "limit", "подождать"),
    (404, ERR("model_not_found"), "bad", "не знает модель"),
    (503, ERR("server_is_overloaded", type="service_unavailable_error"), "down", "не отвечает"),
    (400, ERR(None, "Invalid schema"), "bad", "Invalid schema"),
    (500, None, "down", "не отвечает"),
])
@pytest.mark.parametrize("p", ["gpt", "grok"])
def test_errors_are_readable(net, p, status, body, kind, text):
    if p == "grok" and body:  # у xAI ошибка приходит строкой рядом с кодом
        body = {"code": body["error"]["code"] or "x", "error": body["error"]["message"]}
    net.plan[p] = lambda b: httpx.Response(status, json=body) if body else httpx.Response(status, text="<html>")
    with pytest.raises(llm.AIError) as e:
        go(only=p)
    assert e.value.kind == kind and text in str(e.value) and "SECRET" not in str(e.value)
    assert len(net.calls) == (3 if kind in ("limit", "down") else 1)


def test_refusal_cut_and_garbage(net):
    say = lambda c, **k: httpx.Response(200, json={"status": "completed", "output": [{"type": "message", "content": [c]}], "usage": {"input_tokens": 1000}, **k})  # noqa: E731
    for r, word in ((say({"type": "refusal", "refusal": "no"}), "отказался"), (answer({}, status="incomplete", incomplete_details={"reason": "max_output_tokens"}), "не поместился"),
                    (answer({}, status="incomplete", incomplete_details={"reason": "content_filter"}), "отказался"), (say({"type": "output_text", "text": '{"x": '}), "неполный")):
        net.plan["gpt"] = r
        with pytest.raises(llm.AIError, match=word):
            go(only="gpt")
    assert llm.spent("gpt")["calls"] == 4  # деньги за неудачу тоже посчитаны


def test_failover_and_rest(net, claude):  # noqa: F811
    db.set_setting("ai_tasks", {"sut": "gpt"})
    net.plan["gpt"] = httpx.Response(429, json=ERR("credit_balance_exhausted"))
    claude.answer = {"x": "claude"}
    assert go()[1] in ("claude", "grok") and [c[0] for c in net.calls].count("gpt") == 1
    n = len([c for c in net.calls if c[0] == "gpt"])
    db.set_setting("ai_tasks", {})
    for _ in range(4):
        go()
    assert len([c for c in net.calls if c[0] == "gpt"]) == n  # без денег его пока не дёргаем


def test_everybody_fails(net):
    net.plan["gpt"] = net.plan["grok"] = httpx.Response(401, json=ERR("invalid_api_key"))
    with pytest.raises(llm.AIError) as e:
        go()
    assert "GPT" in str(e.value) and "Grok" in str(e.value)


def test_load_is_shared_and_limit_holds(net):
    for _ in range(10):
        go()
    a, b = llm.spent("gpt"), llm.spent("grok")
    assert abs(a["usd"] - b["usd"]) <= 3 and a["calls"] >= 3 and b["calls"] >= 3
    llm.save_config("gpt", limit=1)
    llm.save_config("grok", limit=1000)
    net.calls.clear()
    for _ in range(3):
        go()
    assert {p for p, _ in net.calls} == {"grok"}
    llm.save_config("grok", limit=1)
    with pytest.raises(llm.AIError, match="Лимит"):
        go()


def test_no_keys_at_all(monkeypatch):
    monkeypatch.setattr(llm, "connected", lambda p: False)
    with pytest.raises(llm.AIError, match="впиши ключ"):
        go()


def test_network_error_hides_details(net, monkeypatch):
    def boom(r):
        raise httpx.ReadTimeout("Bearer gpt-key")
    monkeypatch.setattr(llm, "http", lambda: httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(llm.AIError) as e:
        go(only="gpt")
    assert "gpt-key" not in str(e.value) and e.value.kind == "net"


# ---------- режимы оценки ----------
def marks(give):
    """Ответ отбора: балл каждого пункта решает give(номер)."""
    def f(b):
        ids = [c["id"] for c in json.loads(b["input"][1]["content"][-1]["text"])["candidates"]]
        return {"results": [{"id": i, "start": 0, "end": 1, **dict.fromkeys(("hook", "clear", "emotion", "payoff", "quote"), give(int(i[1:]))), "needs_eyes": False,
                             "see": "", "add": "none", "add_text": "", "pair_with": "", "reject": "", "reason": b["model"]} for i in ids]}
    return f


MS = [{"start": i * 30.0, "end": i * 30.0 + 20, "score": 50} for i in range(12)]


def test_balance_keeps_one_judge_per_video(net):
    net.plan["gpt"] = net.plan["grok"] = marks(lambda i: i)
    out = brain.judge(MS, W, [], 400, "С", senses=[{"sheet": b"j", "sounds": ["0:01 смех"], "voice": "громче"} for _ in MS])
    assert len({p for p, _ in net.calls}) == 1 and len(net.calls) == 3 and len({m["by"] for m in out}) == 1
    assert [m["start"] for m in out[:2]] == [330, 300]
    b = net.calls[0][1]["input"][1]["content"]
    d = json.loads(b[-1]["text"])["candidates"][0]
    assert d["sounds"] == ["0:01 смех"] and "sheet" not in d and sum(c["type"] == "input_image" for c in b) in (2, 5)


def test_council_averages_and_shows_dispute(net):
    db.set_setting("ai_mode", "council")
    net.plan["gpt"], net.plan["grok"] = marks(lambda i: 16), marks(lambda i: 4 if i == 0 else 16)
    out = {m["start"]: m for m in brain.judge(MS[:3], W, [], 400, "С")}
    assert out[0]["score"] == round(.35 * 50 + .65 * 50) and out[0]["split"] and "80" in out[0]["by"] and "20" in out[0]["by"]
    assert out[30]["score"] == round(.35 * 50 + .65 * 80) and not out[30]["split"]
    net.plan["grok"] = httpx.Response(401, json=ERR("invalid_api_key"))
    assert brain.judge(MS[:3], W, [], 400, "С")[0]["by"] == "GPT"  # один молчит — хватит второго


def test_thrift_shows_pictures_only_for_the_best(net):
    db.set_setting("ai_mode", "thrift")
    llm.save_config("grok", on=False)
    net.plan["gpt"] = marks(lambda i: i + 5)
    out = brain.judge(MS, W, [], 400, "С", senses=[{"sheet": b"j"} for _ in MS])
    luna = [b for _, b in net.calls if b["model"] == "gpt-6-luna"]
    sol = [b for _, b in net.calls if b["model"] == "gpt-6.2-sol"]
    pics = lambda bs: sum(c["type"] == "input_image" for b in bs for c in b["input"][1]["content"])  # noqa: E731
    assert pics(luna) == 0 and pics(sol) == 6 and [m["start"] for m in out[:6]] == [330, 300, 270, 240, 210, 180]


def test_settings_api(api, net):  # noqa: F811
    r = ok(api.post("/api/settings", json={"ai": {"gpt": {"model": "gpt-6.3-astra", "limit": "5"}, "zz": {}}, "ai_mode": "council", "ai_tasks": {"sut": "grok", "x": "gpt"}, "ai_ears": True}))["ai"]
    assert r["providers"]["gpt"]["model"] == "gpt-6.3-astra" and r["providers"]["gpt"]["limit"] == 5 and r["mode"] == "council" and r["chosen"] == {"sut": "grok"} and r["ears"]
    assert "gpt-key" not in json.dumps(r)
    ok(api.post("/api/settings", json={"ai": {"gpt": {"model": "нет такой", "limit": ""}}}))
    assert llm.config("gpt") == {"on": True, "model": "gpt-6.3-astra", "limit": None}
    net.plan["gpt"] = lambda b: {"color": "red"}
    assert "видит" in ok(api.post("/api/ai/gpt/test"))["text"]
    db.set_setting("openai_key", "")
    assert api.post("/api/ai/gpt/test").status_code == 400


# ---------- поиск по смыслу ----------
def test_scan_reads_everything_and_merges(net):
    words = [{"s": i * 2.0, "e": i * 2.0 + 1, "w": f"слово{i}" + ("." if i % 9 == 8 else "")} for i in range(2400)]  # 80 минут речи
    seen = []

    def f(b):
        d = json.loads(b["input"][1]["content"][-1]["text"])
        seen.append((d["lines"][0][0], d["lines"][-1][0]))
        a = d["lines"][0][0]
        return {"moments": [{"start": a + 100, "end": a + 130, "score": 70 + len(seen), "why": "спор"}, {"start": a + 5, "end": a + 900, "score": 40, "why": "длинно"}, {"start": 1e6, "end": 1e6 + 9, "score": 99, "why": "мимо"}]}
    net.plan["gpt"] = net.plan["grok"] = f
    out = brain.scan(words, 4800, "С")
    assert len(seen) == 4 and sorted(seen)[0][0] == 0 and 1500 <= sorted(seen)[1][0] < 1530 and max(b for _, b in seen) > 4780
    assert len({p for p, _ in net.calls}) == 1  # одним взглядом на весь стрим
    assert [m["score"] for m in out[:4]] == [74, 73, 72, 71] and all(m["end"] - m["start"] <= 75 for m in out) and all(m["start"] < 4800 for m in out)
    size = sum(len(json.dumps(b["input"], ensure_ascii=False)) for _, b in net.calls)
    assert size < 60 * 2400  # расшифровка уходит строками, а не словами с таймкодами


def test_scan_survives_one_bad_part(net):
    words = [{"s": float(i), "e": i + .5, "w": "слово"} for i in range(3000)]

    def f(b):
        first = json.loads(b["input"][1]["content"][-1]["text"])["lines"][0][0] == 0
        return httpx.Response(400, json=ERR(None, "x")) if first else {"moments": [{"start": 1600, "end": 1620, "score": 60, "why": "а"}]}
    net.plan["gpt"] = net.plan["grok"] = f
    assert [m["start"] for m in brain.scan(words, 3000, "С")] == [1600]
    net.plan["gpt"] = net.plan["grok"] = httpx.Response(400, json=ERR(None, "x"))
    with pytest.raises(llm.AIError):
        brain.scan(words, 3000, "С")


def test_loud_and_chat_marks():
    import numpy as np
    w = [{"s": 1, "e": 2, "w": "тихо."}, {"s": 10, "e": 11, "w": "орёт"}]
    loud, talk = np.full(200, -40.0), np.zeros(200)
    loud[100:102], talk[100:110] = -5, 1
    assert brain.lines(w, loud, .1, talk) == [[1, "тихо."], [10, "!+орёт"]] and brain.lines([]) == []


def test_long_stream_gets_moments_by_meaning(api, monkeypatch, data):  # noqa: F811
    from app import jobs, tasks
    s = db.insert("sources", {"title": "x", "status": "ready", "duration": 1200, "transcript": "ready", "moments": [{"start": 100, "end": 130, "score": 80, "peak": 110, "text": "", "why": ["чат"]}]})
    tasks.src_dir(s["id"]).mkdir(parents=True)
    (tasks.src_dir(s["id"]) / "words.json").write_text(json.dumps([{"s": float(i), "e": i + .5, "w": "а"} for i in range(1200)]))
    monkeypatch.setattr(brain, "scan", lambda *a, **k: [{"start": 105, "end": 128, "score": 90, "hint": "спор"}, {"start": 700, "end": 730, "score": 65, "hint": "признание"}])
    out = tasks.by_meaning(s, {}, "", jobs.Ctx("j"))
    assert [(m["start"], m["local"], m["why"]) for m in out] == [(100, 90, ["чат", "по смыслу"]), (700, 65, ["по смыслу"])] and out[1]["hint"] == "признание" and out[1]["text"]
    monkeypatch.setattr(brain, "scan", lambda *a, **k: (_ for _ in ()).throw(llm.AIError("нет")))
    assert tasks.by_meaning(s, {}, "", jobs.Ctx("j")) == s["moments"]
