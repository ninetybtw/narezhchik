"""Фильмы, музыка, глаза и уши — на настоящем ffmpeg."""
import json
import subprocess
import wave

import numpy as np
import pytest

from app import config, db, film, media, music, render, senses, sounds, tasks
from tests.conftest import mean_db
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_new_render import SRC, go, hz, tone  # noqa: F401
from tests.test_people import W, claude  # noqa: F401
from tests.test_render import red


def beat_track(path, bpm=120, quiet=6, dur=20, rate=16000):
    x = np.random.default_rng(0).normal(0, .003, rate * dur)
    p = 60 / bpm
    for k in range(int(dur / p)):
        i, t = int((k * p + .1) * rate), np.arange(1500) / rate
        s = (.1 if k * p < quiet else .8) * np.sin(2 * np.pi * 80 * t) * np.exp(-t / .02)
        x[i:i + 1500] += s[: len(x[i:i + 1500])]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


@pytest.fixture(scope="module")
def movie(tmp_path_factory):
    """32 секунды с чёрными полосами: планы по 4 секунды, с 16-й — быстрый монтаж по секунде."""
    p = tmp_path_factory.mktemp("film") / "m.mp4"
    cols = ["red", "blue", "green", "white"] + ["yellow", "blue", "white", "red"] * 4
    durs = [4] * 4 + [1] * 16
    args, f = [], ""
    for i, (c, d) in enumerate(zip(cols, durs)):
        args += ["-f", "lavfi", "-i", f"color={c}:s=640x272:r=25:d={d}"]
        f += f"[{i}:v]"
    f += f"concat=n={len(cols)}:v=1:a=0,pad=640:360:0:44:black[v]"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", *args, "-f", "lavfi", "-i", "sine=200:d=32", "-filter_complex", f, "-map", "[v]", "-map", f"{len(cols)}:a",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(p)], check=True)
    return p


def test_cuts_and_bars(movie, samples):
    c = film.cuts(movie, 32)
    assert len(c) == 19 and all(min(abs(x - t) for x in c) < .1 for t in (4, 8, 12, *range(16, 32)))
    assert abs(film.cuts(movie, 6, start=10)[0] - 12) < .1  # время — от начала файла, а не куска
    assert abs(film.bars(movie, 32) - 272 / 360) < .03 and film.bars(samples / "src.mp4", 30) == 1


def test_film_moments_are_whole_scenes():
    words = [{"s": 1000 + i * .5, "e": 1000.4 + i * .5, "w": "слово" + ("." if i % 9 == 8 else "")} for i in range(90)]
    words += [{"s": 3 + i, "e": 3.5 + i, "w": "титры"} for i in range(40)]
    cut = [*range(50, 6900, 60), *[4000 + i for i in range(40)]]
    m = film.moments(7000, sorted(map(float, cut)), words, np.full(70000, -35.0), None, 4)
    talk = next(x for x in m if x["start"] < 1040 and x["end"] > 1005)
    assert "диалог" in talk["why"] and abs(talk["start"] - 999.8) < 1.5 and any(abs(talk["end"] - w["e"] - .35) < .01 for w in words if w["w"].endswith(".") or w is words[89])
    assert any("быстрый монтаж" in x["why"] and x["start"] < 4040 and x["end"] > 4000 for x in m)
    assert all(x["start"] >= 120 and x["end"] <= 7000 * .94 and 25 <= x["end"] - x["start"] <= 60.4 for x in m)
    assert film.moments(3, [], [], np.zeros(0)) == [] and film.moments(40, [], [], np.zeros(0))


def test_film_source_from_start_to_render(api, movie, pixel):  # noqa: F811
    s = ok(api.put("/api/sources/upload?name=m.mp4&kind=film", content=movie.read_bytes()))
    drain()
    d = ok(api.get(f"/api/sources/{s['id']}"))
    assert d["status"] == "ready", d.get("error")
    assert d["kind"] == "film" and d["inner"] < .8 and d["moments"] and tasks.cuts_of(s["id"])
    c = ok(api.post(f"/api/sources/{s['id']}/clips", json={"moments": [{"start": 2, "end": 9}], "settings": {"layout": "crop", "zoom": 1.33}}))[0]
    f = ok(api.post(f"/api/clips/{c['id']}/follow"))["follow"]
    assert f[0] == {"t": 2, "x": .5}
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    assert db.get("clips", c["id"])["status"] == "done"
    assert red(pixel(tasks.clip_file(c["id"]), 1, .5, .02))  # чёрных полос в кадре нет


def test_switch_stream_to_film_and_back(api, src):  # noqa: F811
    r = ok(api.patch(f"/api/sources/{src['id']}", json={"kind": "film"}))
    assert r["status"] == "analyzing"
    drain()
    assert db.get("sources", src["id"])["status"] == "ready"
    assert ok(api.patch(f"/api/sources/{src['id']}", json={"kind": "stream"}))["status"] == "ready"
    assert ok(api.patch(f"/api/sources/{src['id']}", json={"kind": "film"}))["status"] == "ready"  # склейки уже найдены


def test_frame_follows_the_track(data, tone, pixel):  # noqa: F811
    def x(f):
        return pixel(f[0], 1, .5, 60 / 360), pixel(f[0], 3, .5, 60 / 360)
    a, b = x(go(data, tone, end=4, layout="crop", follow=[{"t": 0, "x": .2}, {"t": 2, "x": 540 / 640}]))
    assert not red(a) and red(b)  # красный квадрат справа: во втором плане кадр уехал к нему
    f, _ = go(data, tone, end=4, layout="crop", follow=[{"t": 0, "x": 2}])
    assert pixel(f, 1, .95, .5)[2] > 180  # за край не выходит: там всё ещё синий фон


def test_music_analysis(tmp_path):
    for bpm in (90, 128):
        beat_track(tmp_path / "t.wav", bpm)
        a = music.analyse(tmp_path / "t.wav", 20)
        true = .1 + np.arange(80) * 60 / bpm
        assert abs(a["bpm"] - bpm) < 1 and np.median([abs(true - b).min() for b in a["beats"]]) < .04 and abs(a["drop"] - 6) < .8
    assert music.start_for({"drop": 40, "duration": 180}, 12, 30) == 28 and music.start_for({"drop": 5, "duration": 180}, 12, 30) == 0
    assert music.on_beat([1.1, 3], [.5, 1, 1.5, 3.2], .5) == [1.0, 2.7] and music.pulses([0, 1, 2, 3, 4, 5], 1, 10, 2) == [0, 2, 4]


def test_music_ducks_under_speech_and_alone(data, tone, tmp_path):  # noqa: F811
    m = tmp_path / "m.wav"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=1500:d=4", "-af", "volume=4", str(m)], check=True)

    def make(**k):
        out = data / "clips" / "o.mp4"
        clip = {"start": 0, "end": 10, "settings": render.merge({**render.DEFAULTS, "loud": False}, {"music": {"volume": .5, **k}})}
        render.render(clip, SRC, tone, None, None, [], out, song=m)
        return out

    def level(f, freq):
        raw = subprocess.run([config.ffmpeg(), "-v", "error", "-ss", "2", "-t", "4", "-i", str(f), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True).stdout
        x = np.abs(np.fft.rfft(np.frombuffer(raw, np.int16).astype(float)))
        i = int(freq * len(x) * 2 / 8000)
        return 20 * np.log10(x[i - 20:i + 20].max() + 1)
    loud, duck, only = level(make(duck=False), 1500), level(make(duck=True), 1500), make(only=True)
    assert loud - duck > 6
    assert abs(hz(only, 6, 8) - 1500) < 5 and level(only, 300) < level(only, 1500) - 40  # трек короче ролика и зациклен
    assert abs(media.probe(only)["duration"] - 10) < .1 and mean_db(only, 9.7, 10) < mean_db(only, 5, 8) - 8


def test_music_library_and_beat_punches(api, src, tmp_path):  # noqa: F811
    beat_track(tmp_path / "t.wav")
    m = ok(api.put("/api/music/upload?name=t.wav", content=(tmp_path / "t.wav").read_bytes()))
    assert abs(m["bpm"] - 120) < 1 and api.put("/api/music/upload?name=x.mp3", content=b"junk").status_code == 400
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 10, "end": 20}], "settings": {
        "punch": {"on": True}, "music": {"id": m["id"], "start": 6, "beat": True}}}))[0]
    p = tasks.punches(c)
    assert len(p) == 5 and all(abs(b - a - 2) < .06 for a, b in zip(p, p[1:]))
    q = tasks.punches(c, (3, 2))
    assert all(t < 10 for t in q) and len(q) < len(tasks.punches({**c, "end": 22}))
    r = ok(api.post("/api/check", json={**c, "source_id": src["id"]}))
    assert r["punches"] == p and 3 < r["peak"] < 9  # громко с 14-й по 18-ю секунду записи
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    assert db.get("clips", c["id"])["status"] == "done", db.get("clips", c["id"])["error"]
    ok(api.delete(f"/api/music/{m['id']}"))
    ok(api.patch(f"/api/clips/{c['id']}", json={"start": 11}))
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    assert "Трек удалён" in db.get("clips", c["id"])["error"]


# ---------- глаза и уши ----------
def test_frame_sheet(samples):
    import cv2
    j = senses.frames(samples / "src.mp4", {"start": 2, "end": 12, "peak": 6}, [0, 0, .3, .3], 30)
    im = cv2.imdecode(np.frombuffer(j, np.uint8), 1)
    assert im.shape == (1080, 1440, 3) and im[150, 240, 0] > 200 and len(j) < 200_000
    assert cv2.imdecode(np.frombuffer(senses.frames(samples / "src.mp4", {"start": 2, "end": 3.2}, None, 30), np.uint8), 1).shape[0] == 270


def test_pitch_and_voice():
    t = np.arange(sounds.RATE * 3) / sounds.RATE
    tone_ = lambda f: (.3 * np.sign(np.sin(2 * np.pi * f * t))).astype(np.float32)  # noqa: E731
    assert abs(senses.pitch(tone_(120)) - 120) < 4 and abs(senses.pitch(tone_(240)) - 240) < 6
    assert senses.pitch(np.random.default_rng(0).normal(0, .1, 48000).astype(np.float32)) is None and senses.pitch(np.zeros(100, np.float32)) is None
    loud = np.full(600, -40.0)
    loud[300:320] = -10
    v = senses.voice({"start": 25, "end": 40}, [], loud, tone_(240), {"loud": -40, "pitch": 120, "rate": 2})
    assert "дБ громче" in v and "голос выше обычного на" in v and "скачок" in v
    assert senses.voice({"start": 1, "end": 5}, [], loud, tone_(120), {"loud": -40, "pitch": 120}) == "как обычно"


def test_sound_events_have_time_and_length(monkeypatch):
    p = np.zeros((40, 521), np.float32)
    p[10:16, 16] = .9
    p[30:32, 421] = .5
    monkeypatch.setattr(sounds, "scores", lambda x: p)
    assert senses.events(np.zeros(20 * sounds.RATE, np.float32), 60) == ["1:04 смех, 3 сек, сильно", "1:14 выстрелы, 1 сек"]


def test_replays_make_a_moment(api, src):  # noqa: F811
    pts = [{"start_time": i * .3, "end_time": i * .3 + .3, "value": .95 if 23 < i * .3 < 26 else .2} for i in range(100)]
    pts[0]["value"] = 1  # начало пересматривают всегда
    h = senses.replay_heat(pts, .1, 30)
    assert h[250] == 1 and h[0] == 0 and h[100] == 0 and senses.replay_heat([], .1, 30).max() == 0
    (tasks.src_dir(src["id"]) / "replay.json").write_text(json.dumps(pts))
    np.save(tasks.src_dir(src["id"]) / "loudness.npy", np.full(300, -40.0))
    m = tasks.find(src["id"], 30, 2, 5, 8)[0]
    assert m["start"] < 25 < m["end"] and "пересматривают" in m["why"]


def test_judge_gets_eyes_and_ears(api, src, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sounds, "scores", lambda x: np.zeros((5, 521), np.float32))
    tasks.src_dir(src["id"]).joinpath("words.json").write_text(json.dumps(W))
    db.update("sources", src["id"], transcript="ready", moments=[{"start": 12.0, "end": 20.0, "score": 70, "peak": 15, "text": ""}])
    claude.answer = {"results": [{"id": "m0", "start": 12, "end": 20, "hook": 18, "clear": 18, "emotion": 18, "payoff": 18, "quote": 18, "needs_eyes": False, "see": "синий экран",
                                  "add": "none", "add_text": "", "pair_with": "", "reject": "", "reason": "ок"}]}
    ok(api.post(f"/api/sources/{src['id']}/judge"))
    drain()
    s = db.get("sources", src["id"])
    assert s["judge_error"] is None and s["moments"][0]["see"] == "синий экран" and s["moments"][0]["by"] == "Claude"
    part = claude.calls[0]["messages"][0]["content"]
    assert [p["type"] for p in part] == ["text", "image", "text"] and part[0]["text"] == "Кадры момента m0" and part[1]["source"]["data"].startswith("/9j/")
    d = json.loads(part[2]["text"])
    assert d["kind"] == "stream" and "громче" in d["candidates"][0]["voice"] and d["candidates"][0]["sounds"] == []
    db.set_setting("ai_eyes", False)
    ok(api.post(f"/api/sources/{src['id']}/judge"))
    drain()
    assert [p["type"] for p in claude.calls[1]["messages"][0]["content"]] == ["text"]
