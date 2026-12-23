"""Вырезание пауз и правка субтитров."""
import json

import numpy as np
import pytest

from app import brain, captions, db, media, render, tasks, tight
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_people import claude  # noqa: F401
from tests.test_scout import second, stream  # noqa: F401

W = [{"s": 10.0, "e": 11.0, "w": "раз"}, {"s": 11.2, "e": 12.0, "w": "два"}, {"s": 20.0, "e": 21.0, "w": "три"}, {"s": 26.0, "e": 27.0, "w": "четыре"}]


def test_segments():
    s = tight.segments(W, 9.5, 28)
    assert [(g["start"], round(g["end"], 1)) for g in s] == [(9.5, 12.3), (19.82, 21.3), (25.82, 28.0)] and all(a["t1"] == b["t0"] for a, b in zip(s, s[1:]))
    assert all(abs((g["t1"] - g["t0"]) * 30 - round((g["t1"] - g["t0"]) * 30)) < .01 for g in s)
    loud = np.full(400, -30.0)
    loud[215:255] = -5  # в паузе после «три» стреляют
    assert [round(g["start"], 1) for g in tight.segments(W, 9.5, 28, loud)] == [9.5, 19.8] and tight.segments(W[:1], 9, 20)[0]["end"] == 20
    assert tight.segments(W, 5, 35)[0]["start"] == 9.82 and tight.segments(W, 5, 35)[-1]["end"] < 28  # молчание по краям тоже лишнее
    assert tight.place(15, s) is None and tight.near(15, s) == s[1]["t0"] and tight.place(20, s) == pytest.approx(s[1]["t0"] + .18, abs=.01)
    c = tight.spans([{"s": 11.2, "e": 20.5, "words": [{"s": 11.2, "e": 12, "w": "а"}, {"s": 20, "e": 20.5, "w": "б"}]}, {"s": 14, "e": 15}], s)
    assert len(c) == 1 and c[0]["words"][1]["s"] == tight.place(20, s)


def test_render_without_pauses(api, stream, monkeypatch):  # noqa: F811
    s = ok(api.put("/api/sources/upload?name=v.mp4", content=(stream / "v.mp4").read_bytes()))
    drain()
    tasks.src_dir(s["id"]).joinpath("words.json").write_text(json.dumps(W))
    np.save(tasks.src_dir(s["id"]) / "loudness.npy", np.full(1800, -30.0))
    db.update("sources", s["id"], transcript="ready")
    c = ok(api.post(f"/api/sources/{s['id']}/clips", json={"moments": [{"start": 9.5, "end": 28}], "settings": {"layout": "crop", "tight": True, "captions": {"on": True}}}))[0]
    r = ok(api.post("/api/check", json={**c, "source_id": s["id"]}))
    assert abs(r["duration"] - 6.47) < .1 and len(r["cuts"]) == 3 and ok(api.get("/api/clips"))[0]["duration"] == pytest.approx(r["duration"], abs=.01)
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    c = db.get("clips", c["id"])
    assert c["status"] == "done", c["error"]
    f = tasks.clip_file(c["id"])
    assert abs(media.probe(f)["duration"] - r["duration"]) < .1 and not list(f.parent.glob("*.tight.mp4"))
    st = render.merge(c["settings"], {"captions": {"on": False}})
    ok(api.patch(f"/api/clips/{c['id']}", json={"settings": st}))
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    got = [second(f, t) for t in (1, 3.6, 5.5)]
    assert np.abs(np.array(got) - [10, 20, 27]).max() < 1.6, got  # секунды записи: между ними ничего нет
    plain = ok(api.post("/api/check", json={**c, "settings": {"tight": False}, "source_id": s["id"]}))
    assert plain["cuts"] is None and plain["duration"] == 18.5


def test_tidy_fixes_but_does_not_invent(monkeypatch):
    monkeypatch.setattr(brain, "ask", lambda *a, **k: ({"lines": [{"id": 0, "text": "Вы лишили меня работы, ютуберы."}, {"id": 1, "text": "Он украл сто миллионов у бабушки"}, {"id": 2, "text": ""}, {"id": 3, "text": "Букмекер заметил накрутку"}]}, "gpt"))
    out = brain.tidy(["вы вы лишили меня работой ютуберы", "пойду куплю себе новый телефон", "elder fromactive 2005", "полowed на крутку с буфизом", "хвост"], "букмекер заметил накрутку вот", "С", "ru", [])
    assert out == ["Вы лишили меня работы, ютуберы.", "пойду куплю себе новый телефон", "", "Букмекер заметил накрутку", "хвост"]


def test_fixed_words_keep_their_time():
    ws = [{"s": 1, "e": 1.4, "w": "вы"}, {"s": 1.5, "e": 1.8, "w": "вы"}, {"s": 5, "e": 5.5, "w": "лишили"}, {"s": 5.6, "e": 6, "w": "меня"}, {"s": 6.1, "e": 6.8, "w": "работай"}]
    p = {"s": 1, "e": 6.8, "text": "", "words": ws}
    got = [w for c in captions.refit(p, "Вы лишили меня работы!") for w in c["words"]]
    assert [(w["w"], w["s"]) for w in got] == [("Вы", 1.5), ("лишили", 5), ("меня", 5.6), ("работы!", 6)] and got[-1]["e"] == 6.8
    assert captions.refit(p, "") == [] and [w["s"] for c in captions.refit(p, "совсем другое") for w in c["words"]][0] == 1


def test_tidy_clip(api, src, claude):  # noqa: F811
    tasks.src_dir(src["id"]).joinpath("words.json").write_text(json.dumps(W))
    tasks.src_dir(src["id"]).joinpath("rough.json").write_text(json.dumps([{"s": 11, "e": 12, "w": "черновик"}]))
    db.update("sources", src["id"], transcript="ready")
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 9, "end": 29}]}))[0]
    claude.answer = {"lines": [{"id": 0, "text": "Раз, два!"}, {"id": 1, "text": "Три."}, {"id": 2, "text": ""}]}
    got = ok(api.post(f"/api/clips/{c['id']}/tidy"))
    assert [x["text"] for x in got] == ["Раз, два!", "Три."] and got[0]["s"] == 10
    assert json.loads(claude.calls[0]["messages"][0]["content"][-1]["text"])["rough"] == "черновик"
    assert db.get("clips", c["id"])["settings"]["captions"]["chunks"][1]["text"] == "Три."
