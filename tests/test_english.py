"""Английские записи и перевод роликов."""
import json
import types

import numpy as np
import pytest

from app import brain, brand, captions, chat, config, db, llm, media, story, tasks, transcribe
from app.profanity import is_bad
from app.publish import youtube
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_people import claude  # noqa: F401

EN = [{"s": 12 + i * .4, "e": 12.35 + i * .4, "w": w} for i, w in enumerate("I bet it all on red. Oh my god, we actually lost everything, chat!".split())]


@pytest.fixture
def ears(monkeypatch):
    """Подставное распознавание: помнит, какую модель и на каком языке позвали."""
    calls = []

    class Model:
        def __init__(self, name):
            self.name = name

        def detect_language(self, audio, **k):
            calls.append(("detect", self.name))
            return "en", .99, []

        def transcribe(self, audio, language=None, **k):
            calls.append((self.name, language))
            w = types.SimpleNamespace(start=1, end=2, word=" hi")
            return [types.SimpleNamespace(words=[w], end=2)], None
    monkeypatch.setattr(transcribe, "_load", Model)
    monkeypatch.setattr(transcribe, "_parts", lambda p: iter([(0, np.zeros(10)), (600, np.zeros(10))]))
    return calls


def test_language_is_detected_once(ears):
    heard = []
    out = transcribe.words("x", 700, "small", None, on_lang=heard.append)
    assert ears == [("detect", "small"), ("small.en", "en"), ("small.en", "en")] and heard == ["en"] and [w["s"] for w in out] == [1, 601]
    ears.clear()
    transcribe.words("x", 700, "medium", "en")
    transcribe.words("x", 700, "small", "ru")
    assert [c[0] for c in ears] == ["medium", "medium", "small", "small"]


def test_where_language_comes_from(api, src, ears):  # noqa: F811
    s = lambda: db.get("sources", src["id"])  # noqa: E731
    assert tasks.lang_choice(s()) == "ru"
    who = ok(api.post("/api/streamers", json={"name": "Kai", "lang": "en"}))
    assert who["lang"] == "en" and ok(api.patch(f"/api/streamers/{who['id']}", json={"lang": "zz"}))["lang"] is None
    ok(api.patch(f"/api/streamers/{who['id']}", json={"lang": "en"}))
    ok(api.patch(f"/api/sources/{src['id']}", json={"streamer": who["id"]}))
    assert tasks.lang_choice(s()) == tasks.lang_of(s()) == "en"
    assert ok(api.patch(f"/api/sources/{src['id']}", json={"lang": ""}))["lang"] == "" and tasks.lang_choice(s()) is None
    ok(api.post(f"/api/sources/{src['id']}/transcribe"))
    drain()
    assert s()["heard"] == "en" and s()["transcript"] == "ready"
    ok(api.patch(f"/api/sources/{src['id']}", json={"lang": "ru"}))
    assert tasks.lang_of(s()) == "ru"
    ok(api.patch(f"/api/sources/{src['id']}", json={"lang": "default"}))
    assert s()["lang"] is None and tasks.lang_choice(s()) == "en"


def test_english_slang_and_swearing():
    assert all(map(is_bad, ("fucking", "Motherfucker!", "bullshit,", "bitches", "asshole", "f**k", "s***", "Shitty")))
    assert not any(map(is_bad, ("Dickens", "shiitake", "cocktail", "assume", "glass", "class", "push-up", "Scunthorpe", "bass", "hello")))
    assert all(chat.REACTION.search(x) for x in ("W", "LLLL", "LETSGO", "hahaha", "holy moly", "LMFAO")) and not chat.REACTION.search("well") and chat.CLIP.search("clip that")
    assert media.HOT.search("Holy") and media.HOT.search("unbelievable") and not media.HOT.search("table")


def test_story_speaks_english():
    parts = [{"start": 100, "end": 110}, {"start": 4000, "end": 4010}]
    opt = {**story.DEFAULTS, "lang": "en", "counter": {"label": "balance", "unit": "$", "points": [{"t": 101, "v": 1_000_000}, {"t": 4005, "v": 2500}]}}
    segs = story.plan(parts, {"start": 4006, "end": 4008}, opt)
    text = [e["text"].replace("\n", " ") for e in story.events(segs, opt, [])]
    assert "1 HOUR EARLIER" in text and "1 HOUR LATER" in text and "REPLAY" in text and "1,000,000$" in text
    assert [story.short_money(v, "en") for v in (1e6, 2.5e6, 640_000, 900)] == ["1M", "2.5M", "640K", "900"]
    assert story.rubric(story.RUBRICS_EN[0], "Kai", opt["counter"], 1, "en") == "Kai lost *1M* in one stream"
    assert story.gap_text(45 * 60, lang="en") == "45 minutes later" and story.gap_text(3600) == "через час"


def test_phrases_and_timing():
    p = captions.phrases(captions.group(EN))
    assert [x["text"] for x in p] == ["I bet it all on red.", "Oh my god, we actually lost everything, chat!"] and p[0]["s"] == 12
    ch = captions.spread(p[1], "Боже, мы реально всё проиграли, чат!")
    ws = [w for c in ch for w in c["words"]]
    assert ws[0]["s"] == p[1]["s"] and abs(ws[-1]["e"] - p[1]["e"]) < .01 and all(a["e"] <= b["s"] + .002 for a, b in zip(ws, ws[1:])) and all(len(c["words"]) <= 3 for c in ch)
    assert captions.spread(p[0], "") == [] and captions.phrases([]) == []


def test_translate_clip(api, src, claude):  # noqa: F811
    tasks.src_dir(src["id"]).joinpath("words.json").write_text(json.dumps(EN))
    db.update("sources", src["id"], transcript="ready", heard="en")
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 11, "end": 20}], "settings": {"hook": {"text": "He lost *it all*"}, "outro": {"text": "Follow"}}}))[0]
    claude.answer = {"lines": [{"id": 0, "text": "Поставил всё на красное."}, {"id": 1, "text": " Боже,\nмы всё слили, чат! "}], "hook": "Он слил *всё*", "outro": "Подпишись", "title": "Слил всё", "description": "Вот так #казино"}
    n = ok(api.post(f"/api/clips/{c['id']}/translate", json={"to": "ru"}))
    st = n["settings"]
    assert n["lang"] == "ru" and n["id"] != c["id"] and n["title"] == "Слил всё" and st["hook"]["text"] == "Он слил *всё*" and st["outro"]["text"] == "Подпишись" and st["captions"]["on"]
    assert " ".join(x["text"] for x in st["captions"]["chunks"]) == "Поставил всё на красное. Боже, мы всё слили, чат!"
    d = json.loads(claude.calls[0]["messages"][0]["content"][-1]["text"])
    assert d["to"] == "Русский" and [x["text"] for x in d["lines"]][0] == "I bet it all on red."
    ok(api.post("/api/render", json={"ids": [n["id"]]}))
    drain()
    assert db.get("clips", n["id"])["status"] == "done"
    ok(api.post(f"/api/clips/{c['id']}/apply-style"))
    after = db.get("clips", n["id"])["settings"]
    assert after["outro"]["text"] == "Подпишись" and after["hook"]["text"] == "Он слил *всё*"  # стиль не затирает перевод
    assert api.post(f"/api/clips/{c['id']}/translate", json={"to": "zz"}).status_code == 400


def test_lost_lines_are_asked_again(monkeypatch):
    got = []

    def ask(kind, data, **k):
        got.append([x["id"] for x in data["lines"]])
        return {"lines": [{"id": i, "text": f"t{i}"} for i in got[-1] if i != 1 or len(got) > 1], "hook": "h", "outro": "", "title": "", "description": ""}, "gpt"
    monkeypatch.setattr(brain, "ask", ask)
    assert brain.translate("Английский", "x", ["а", "б", "в"], {})["lines"] == ["t0", "t1", "t2"] and got == [[0, 1, 2], [1]]
    monkeypatch.setattr(brain, "ask", lambda *a, **k: ({"lines": [], "hook": "", "outro": "", "title": "", "description": ""}, "gpt"))
    with pytest.raises(llm.AIError, match="пропусками"):
        brain.translate("Английский", "x", ["а"], {})


def test_youtube_knows_the_languages():
    s = youtube.metadata({"title": "x", "lang": "en", "speech": "ru"})["snippet"]
    assert s["defaultLanguage"] == "en" and s["defaultAudioLanguage"] == "ru" and "defaultLanguage" not in youtube.metadata({"title": "x"})["snippet"]


def test_latin_only_font(data):
    import io

    from fontTools.subset import Options, Subsetter
    from fontTools.ttLib import TTFont
    f = TTFont(config.FONTS / "Rubik-Bold.ttf")
    s = Subsetter(Options())
    s.populate(text="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 !")
    s.subset(f)
    b = io.BytesIO()
    f.save(b)
    x = brand.add_font(b.getvalue(), "Latin")
    assert x["latin"] and x["name"].endswith("(только латиница)")
