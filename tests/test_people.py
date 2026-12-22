"""Карточки заказчиков, Claude, учёт."""
import json
import types

import anthropic
import numpy as np
import pytest

from app import banners, brain, db, llm, render, rules, tasks
from app.cards import DEFAULT
from tests.test_api import api, ok  # noqa: F401
from tests.test_logic import IMG, VID, st


def bad(s, d, b, **k):
    return [c["text"] for c in rules.check(s, d, b, **k) if c["ok"] is False]


def test_all_cards_are_clean():
    assert len(DEFAULT) == 20
    for c in DEFAULT.values():
        assert rules.clean_card(c) == {k: v for k, v in c.items() if k != "id"}, c["id"]
        assert c["name"] and (c["source"] or c["contact"])


def test_pause_satisfies_middle_and_early():
    s = st(profile="topskin", banner={"id": "b", "mode": "pause", "x": 0, "y": .3, "w": 1})
    for base in (12, 30, 50):
        clip = {"start": 0, "end": base, "settings": s}
        total, p = render.timeline(clip, VID, [{"s": i, "e": i + .6, "w": "а"} for i in range(base)])
        assert total == base + 4 and bad(s, total, VID, pause=p) == []
    s = st(profile="dogdrop", banner={"id": "b", "mode": "pause", "where": "early", "x": .05, "y": .3, "w": .5})
    total, p = render.timeline({"start": 0, "end": 50, "settings": s}, VID)
    assert p[0] + p[1] <= .3 * total + .1 and bad(s, total, VID, pause=p) == []


def test_pause_prefers_joint_then_silence():
    b = {"mode": "pause", "auto": True}
    words = [{"s": 0, "e": 9}, {"s": 9.1, "e": 14}, {"s": 15, "e": 20}]
    assert banners.pause(b, 26, VID, words, [12.5])[0] == 12.5
    assert abs(banners.pause(b, 26, VID, words)[0] - 14.05) < .04


def test_transparent_banner_counts_only_solid_part():
    s = st(profile="topskin", banner={"id": "b", "mode": "middle", "x": 0, "y": .3, "w": 1})
    assert bad(s, 30, VID) == []
    s["banner"]["w"] = .9  # сплошной баннер прошёл бы, а с прозрачными краями — нет
    assert bad(s, 30, VID, solid=(.95, 1)) == [] and any("Площадь" in t for t in bad(s, 30, VID, solid=(.5, 1)))
    a = np.zeros((40, 40, 4), np.uint8)
    a[..., 1] = a[..., 3] = 255
    a[10:30, 10:30] = (255, 0, 0, 255)
    assert banners.solidity(a, None) == (1, 1)
    whole, mid = banners.solidity(a, "#00ff00")
    assert whole == .25 and mid == 1


def test_flat_banner_is_explained():
    s = st(profile="topskin", banner={"id": "b", "mode": "middle", "x": 0, "y": .3, "w": 1})
    assert any("плоский" in t for t in bad(s, 30, {**VID, "height": 420}))


def test_icons_game_share_and_native():
    s = st(profile="dogdrop", banner={"id": "b", "mode": "early", "x": 0, "y": .5, "w": 1})
    assert any("кнопки" in t for t in bad(s, 30, {**VID, "height": 300}))
    s = st(profile="csdog", layout="split", split={"ratio": .5}, banner={"id": "b", "chroma": True})
    assert any("Игра занимает 50%" in t for t in bad(s, 30, VID))
    assert any("исходный" in t for t in bad(st(profile="ggsel", banner={"id": "b", "w": .5}), 30, IMG))


def test_edit_reset_and_own_card(api):  # noqa: F811
    c = ok(api.put("/api/advertisers/topskin", json={"min_area": .3, "name": "TopSkin", "опечатка": 1}))
    assert c["min_area"] == .3 and c["edited"] and c["mode"] == "middle"
    ok(api.delete("/api/advertisers/topskin"))
    assert rules.get("topskin")["min_area"] == .25
    assert api.delete("/api/advertisers/topskin").status_code == 404
    n = ok(api.post("/api/advertisers", json={"name": "Мой", "mode": "full", "platforms": ["yt", "zz"], "min_len": ""}))
    assert n["own"] and n["platforms"] == ["yt"] and n["min_len"] is None
    assert api.post("/api/advertisers", json={"name": " "}).status_code == 400
    assert api.put("/api/advertisers/topskin", json={"min_area": 25}).status_code == 400
    assert api.put("/api/advertisers/topskin", json={"min_area": "abc"}).status_code == 400


@pytest.fixture
def claude(monkeypatch):
    """Подставной Claude: отдаёт заготовленный ответ и запоминает запрос."""
    box = types.SimpleNamespace(answer={}, stop="end_turn", calls=[])

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get_final_message(self):
            u = types.SimpleNamespace(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=None)
            return types.SimpleNamespace(stop_reason=box.stop, usage=u, content=[types.SimpleNamespace(type="text", text=json.dumps(box.answer))])

    def stream(**k):
        box.calls.append(k)
        if isinstance(box.answer, Exception):
            raise box.answer
        return Stream()
    llm._rest.clear()
    db.set_setting("anthropic_key", "k")
    monkeypatch.setattr(llm, "claude_client", lambda: types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(stream=stream))))
    return box


W = [{"s": i, "e": i + .8, "w": w} for i, w in enumerate("ну всё я слил весь баланс прямо сейчас ребята".split())]


def test_judge_mixes_scores_and_ignores_wild_borders(claude):
    base = {"hook": 20, "clear": 20, "emotion": 20, "payoff": 20, "quote": 20, "needs_eyes": False, "see": "орёт", "add": "context", "add_text": "спор на лям",
            "pair_with": "", "reject": "", "reason": "сильно"}
    claude.answer = {"results": [{**base, "id": "m0", "start": 9, "end": 31}, {**base, "id": "m1", "start": 0, "end": 900, "reject": "адрес"}]}
    out = brain.judge([{"start": 10, "end": 30, "score": 40}, {"start": 50, "end": 80, "score": 90}], W, [], 100, "С")
    assert out[0]["score"] == 79 and out[0]["start"] == 9 and out[0]["card"] == "спор на лям"
    assert out[1]["score"] == 0 and out[1]["start"] == 50 and out[1]["reject"]
    again = brain.judge(out, W, [], 100, "С")
    assert again[0]["score"] == 79  # повторная оценка не накручивает балл
    assert llm.spent("claude") == {"usd": .012, "calls": 2}
    k = claude.calls[0]
    assert k["model"] == "claude-opus-5-6" and k["fallbacks"] == "default" and out[0]["see"] == "орёт" and out[0]["by"] == "Claude" and "min" not in json.dumps(k["output_config"]["format"]["schema"]["properties"]["results"])


def test_titles_flag_unproven(claude):
    claude.answer = {"variants": [{"text": "Слил *весь баланс*", "proof": "слил весь баланс"}, {"text": "Проиграл *лям*", "proof": "проиграл миллион"},
                                  {"text": "x", "proof": ""}], "cover": "Обложка", "caption": "к", "hashtags": ["#строго", "cs 2"]}
    r = brain.titles(W, "", [], "С")
    assert [v["ok"] for v in r["variants"]] == [True, False, False] and r["hashtags"] == ["#строго", "#cs2"]


def test_story_numbers_must_be_heard(claude):
    st_ = {"parts": [{"id": "m1", "start": 50, "end": 60}, {"id": "m0", "start": 0, "end": 8}], "peak": {"start": 55, "end": 57}, "title": "т",
           "counter": {"label": "баланс", "unit": "", "points": [{"t": 3, "v": 5, "proof": "слил весь"}, {"t": 55, "v": 0, "proof": "ноль"}]}, "question": "?"}
    claude.answer = {"story": st_, "reason": "р"}
    r = brain.find_story([{"start": 0, "end": 8, "score": 9}], W, [], 100, "С")
    assert r["story"]["counter"] is None and r["notes"] and r["story"]["parts"][0]["start"] == 0
    claude.answer = {"story": None, "reason": "нет связи"}
    assert brain.find_story([], W, [], 100, "С")["story"] is None


def test_claude_failures_are_readable(claude, api, monkeypatch):  # noqa: F811
    claude.stop = "refusal"
    with pytest.raises(brain.BrainError, match="отказался"):
        brain.titles(W, "", [], "С")
    claude.stop = "schema_enforcement_failed"
    claude.calls.clear()
    with pytest.raises(brain.BrainError):
        brain.titles(W, "", [], "С")
    assert len(claude.calls) == 2
    claude.answer = TypeError("Could not resolve authentication method")
    r = api.post("/api/advertisers/parse", json={"text": "баннер от 25% экрана, весь ролик"})
    assert r.status_code == 400 and "ключ" in r.json()["detail"]
    import httpx2
    claude.answer = anthropic.APIConnectionError(request=httpx2.Request("POST", "http://x"))
    with pytest.raises(brain.BrainError, match="Нет связи"):
        brain.titles(W, "", [], "С")


def test_parse_card(claude, api):  # noqa: F811
    claude.answer = {"card": {k: DEFAULT["topskin"][k] for k in brain.SCHEMAS["kartochka"]["properties"]["card"]["properties"]},
                     "proof": [{"field": "min_area", "text": "от 25% экрана"}, {"field": "dur", "text": "выдумал"}]}
    r = ok(api.post("/api/advertisers/parse", json={"name": "T", "text": "Баннер от 25% экрана, со звуком"}))
    assert r["card"]["min_area"] == .25 and [p["ok"] for p in r["proof"]] == [True, False]


def test_manual_post_and_payouts(api):  # noqa: F811
    c = db.insert("clips", {"source_id": "s", "title": "t", "start": 0, "end": 5, "settings": {"profile": "topskin"}, "status": "done"})
    assert api.post("/api/posts/manual", json={"clip_id": c["id"], "platform": "tt", "url": "javascript:alert(1)"}).status_code == 400
    p = ok(api.post("/api/posts/manual", json={"clip_id": c["id"], "platform": "tt", "url": "https://tiktok.com/x", "account": "me"}))
    ok(api.patch(f"/api/posts/{p['id']}", json={"views": "12500", "payout": "sent"}))
    got = ok(api.get("/api/posts"))[0]
    assert got["views"] == 12500 and got["payout"] == "sent" and got["min_views"] == 10_000 and got["submit_by"] and got["account"]["name"] == "me"
    assert api.patch(f"/api/posts/{p['id']}", json={"views": "много"}).status_code == 400
    draft = db.insert("posts", {"clip_id": c["id"], "account_id": "a", "status": "draft_sent"})
    assert ok(api.patch(f"/api/posts/{draft['id']}", json={"url": "https://tiktok.com/y"}))["status"] == "published"
    r = ok(api.post("/api/check", json={"settings": {"profile": "topskin"}, "start": 0, "end": 20}))
    assert r["duration"] == 20 and tasks.solid_of(None, {}) == (1, 1)
