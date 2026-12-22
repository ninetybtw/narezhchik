import json
import subprocess

import pytest

from app import chat, config, db, fon, media, profanity, render, story, tasks
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_new_render import hz

OPT = {**story.DEFAULTS}


def spec(**k):
    return {**OPT, "parts": [{"start": 10, "end": 14, "card": ""}, {"start": 700, "end": 706, "card": ""}], "peak": {"start": 703, "end": 706}, **k}


def test_plan_order_and_cards():
    s = spec()
    p = story.plan(s["parts"], s["peak"], s)
    assert [g["kind"] for g in p] == ["teaser", "card", "part", "card", "final", "replay"]
    assert p[1]["text"] == "за 12 минут до этого" and p[3]["text"] == "через 11 минут"
    assert all(a["t1"] == b["t0"] for a, b in zip(p, p[1:]))
    assert p[0]["t1"] == 2 and abs(p[-1]["t1"] - p[-1]["t0"] - 3) < 1e-6
    p = story.plan(s["parts"], None, spec(cards=False))
    assert [g["kind"] for g in p] == ["part", "final"]
    with pytest.raises(story.StoryError):
        story.plan([{"start": 0, "end": 200}], None, s)


def test_words_and_overlays_follow_the_cut():
    s = spec(question="Он ещё *вернётся*?", counter={"label": "баланс", "unit": " ₽", "points": [{"t": 11, "v": 1000}, {"t": 704, "v": 0}]})
    seg = story.plan(s["parts"], s["peak"], s)
    w = story.words([{"s": 704, "e": 704.5, "w": "нет"}, {"s": 50, "e": 51, "w": "мимо"}], seg)
    assert [bool(x.get("x")) for x in w] == [False, False, True] and all("мимо" != x["w"] for x in w)
    final = next(g for g in seg if g["kind"] == "final")
    assert abs(w[1]["s"] - (final["t0"] + 4)) < .01
    ev = story.events(seg, s, [{"t": 703.5, "user": "a", "text": "НУ ВСЁ"}, {"t": 704, "user": "b", "text": "иди на site.ru"}, {"t": 705, "user": "c", "text": "пиздец"}])
    kinds = {k: [e for e in ev if e["kind"] == k] for k in ("card", "label", "counter", "chat", "question")}
    assert len(kinds["card"]) == 2 and len(kinds["label"]) == 1 and [e["text"] for e in kinds["chat"]] == ["НУ ВСЁ"]
    assert min(e["s"] for e in kinds["counter"]) >= seg[1]["t0"]  # в затравке итог не выдаём
    assert kinds["counter"][-1]["text"] == "0 ₽" and kinds["question"][0]["e"] == seg[-1]["t1"]


def test_chat_formats_and_lag():
    tw = {"comments": [{"content_offset_seconds": 5.5, "commenter": {"display_name": "A"}, "message": {"body": "ахаха"}}]}
    assert chat.parse(json.dumps(tw).encode()) == [{"t": 5.5, "user": "A", "text": "ахаха"}]
    assert chat.parse("[1:02:03] Вася: привет\n[0:00:05] B: лол".encode())[1] == {"t": 3723, "user": "Вася", "text": "привет"}
    yt = {"replayChatItemAction": {"videoOffsetTimeMsec": "7000", "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
        "message": {"runs": [{"text": "вау"}]}, "authorName": {"simpleText": "C"}}}}}]}}
    assert chat.parse((json.dumps(yt) + "\n").encode())[0]["text"] == "вау"
    assert chat.parse(b"junk") == [] and chat.parse(b'{"a": 1}') == [] and chat.parse(b"[1, 2]") == []
    import numpy as np
    loud = np.full(9000, -40.0)
    for t in (200, 500, 800):
        loud[t * 10:t * 10 + 30] = -8
    msgs = [{"t": t + 10 + i * .2, "user": f"u{i}", "text": "ахахах"} for t in (200, 500, 800) for i in range(15)]
    heat, lag = chat.heat(msgs, loud, .1, 900)
    assert lag == 10 and heat[2010] > .5 and heat[1000] == 0 and len(heat) == 9000


def test_chat_beats_plain_noise():
    import numpy as np
    loud = np.full(6000, -40.0)
    loud[1000:1030] = loud[4000:4030] = -10
    msgs = [{"t": 410 + i * .1, "user": f"u{i}", "text": "ору"} for i in range(30)]
    m = media.find_moments(loud, 600, None, 2, 20, 30, chat.heat(msgs, loud, .1, 600)[0])
    assert m[0]["start"] < 402 and m[0]["end"] > 400


@pytest.mark.parametrize("w,bad", [("блять", 1), ("заебись!", 1), ("Хуйня", 1), ("пиздец", 1), ("fucking", 1), ("вебка", 0), ("страхуй", 0),
                                   ("хуже", 0), ("тебе", 0), ("Екатеринбург", 0), ("ебург", 0), ("потребует", 0), ("учёба", 0), ("употреблять", 0),
                                   ("рубля", 0), ("оскорблять", 0), ("небеса", 0), ("команда", 0), ("психуй", 0), ("мудрый", 0)])
def test_profanity(w, bad):
    assert profanity.is_bad(w) == bool(bad)


def test_mask():
    assert profanity.mask("«блять»,") == "«б***ь»," and profanity.is_bad("дропнул", ("дроп",))


def test_story_end_to_end(api, src, pixel):  # noqa: F811
    tasks.src_dir(src["id"]).joinpath("words.json").write_text(json.dumps([{"s": 15.2, "e": 15.8, "w": "Сука"}, {"s": 16, "e": 16.6, "w": "пиздец"}]))
    body = {"parts": [{"start": 13, "end": 18}, {"start": 1, "end": 4}], "question": "Кто *прав*?", "title": "Он *сдался*", "settings": {"layout": "crop"}}
    new = ok(api.post(f"/api/sources/{src['id']}/story", json=body))
    drain()
    s = ok(api.get(f"/api/sources/{new['id']}"))
    assert s["status"] == "ready", s.get("error")
    assert s["story"]["parts"][0]["start"] == 1  # порядок времени стрима
    kinds = {e["kind"] for e in s["overlays"]}
    assert kinds == {"card", "label", "question"}
    c = s["clips"][0]
    assert abs(c["end"] - s["duration"]) < .1 and c["settings"]["hook"]["text"] == "Он *сдался*"
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    c = db.get("clips", c["id"])
    assert c["status"] == "done" and c["clean"], c
    clean = tasks.clip_file(c["id"], True)
    # мат звучит трижды: в затравке, в развязке и на замедленном повторе
    ws = [w for w in tasks.words_of(new["id"]) if w["w"] == "пиздец"]
    assert len(ws) == 3 and ws[-1]["x"]
    for w in ws:
        assert abs(hz(clean, w["s"] + .05, w["e"] - .05) - 1000) < 15
    ok(api.put(f"/api/sources/{new['id']}/story", json={**body, "replay": False, "teaser": False}))
    drain()
    s2 = ok(api.get(f"/api/sources/{new['id']}"))
    assert s2["duration"] < s["duration"] and len(s2["clips"]) == 1 and s2["clips"][0]["end"] <= s2["duration"] + .01
    assert api.post(f"/api/sources/{src['id']}/story", json={"parts": [{"start": 1, "end": 2}]}).status_code == 400


def test_replay_sound_and_mute_source(samples, tmp_path):
    s = spec(parts=[{"start": 0, "end": 2, "card": "до"}, {"start": 3, "end": 5, "card": ""}], peak={"start": 3, "end": 4})
    seg = story.plan(s["parts"], s["peak"], s)
    out = tmp_path / "o.mp4"
    story.cut(samples / "mute.mp4", seg, (360, 640), False, out, cam=(0, 0, .5, .5), ads=[(0.5, 0.5, .5, .5)])
    i = media.probe(out)
    assert abs(i["duration"] - seg[-1]["t1"]) < .1 and i["acodec"] == "aac" and (i["width"], i["height"]) == (360, 640)


def test_fon_is_drawn(tmp_path):
    for m in fon.MODES:
        fon.make(m, 3, 1, tmp_path / f"{m}.mp4")
        i = media.probe(tmp_path / f"{m}.mp4")
        assert i["duration"] == 1 and i["width"] == 1080 and not i["acodec"]
    a, b = (next(iter(fon.frames("koltsa", s, 1))) for s in (5, 5))
    assert (a == b).all()


def test_missing_fon_is_explained(api, src):  # noqa: F811
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 3}], "settings": {"layout": "fon"}}))[0]
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    assert "Залипалка" in db.get("clips", c["id"])["error"]
    assert render.DEFAULTS["layout"] == "blur" and subprocess and config
