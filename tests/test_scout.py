"""Разведка длинной записи: слушаем всё, качаем только сильные места, время не путается."""
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest

from app import config, db, media, scout, tasks, transcribe
from tests.test_api import api, drain, ok  # noqa: F401


@pytest.fixture(scope="module")
def stream(tmp_path_factory):
    """Три минуты: шум, по которому узнаётся любое место, две громкие минуты и яркость кадра, равная номеру секунды."""
    d = tmp_path_factory.mktemp("s")
    rate, n = 16000, 180
    x = np.random.default_rng(1).normal(0, .02, rate * n)
    for t in (50, 51, 52, 130, 131, 132):
        x[t * rate:(t + 1) * rate] *= 14
    with wave.open(str(d / "a.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s=320x180:r=25:d={n},geq=lum='16+floor(T)':cb=128:cr=128", "-i", str(d / "a.wav"), "-c:v", "libx264", "-preset", "ultrafast",
                    "-g", "100", "-c:a", "aac", "-shortest", str(d / "v.mp4")], check=True)
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-i", str(d / "a.wav"), "-c:a", "aac", str(d / "a.m4a")], check=True)
    return d


@pytest.fixture
def site(monkeypatch, stream):
    """Сайт, который режет видео неточно: кусок начинается на пару секунд раньше, чем просили."""
    calls = []

    def download(url, folder, ctx, start=None, end=None, ear=False):
        calls.append("ear" if ear else (start, end))
        if ear:
            shutil.copy(stream / "a.m4a", folder / "source.m4a")
            return folder / "source.m4a", "Стрим"
        out = folder / "source.mp4"
        cut = max(0, start - 2.6) if start else 0
        # у кусков HLS звука больше, чем картинки: на стыке он заходит на следующий кусок
        subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-ss", str(cut), "-t", str(end - cut), "-i", str(stream / "v.mp4"), "-ss", str(cut), "-t", str(end - cut + 1.5), "-i", str(stream / "v.mp4"),
                        "-map", "0:v", "-map", "1:a", "-c", "copy", str(out)], check=True)
        return out, "Стрим"
    monkeypatch.setattr(tasks, "download", download)
    monkeypatch.setattr(scout, "worth", lambda url: True)
    monkeypatch.setattr(scout, "BEFORE", 8)
    monkeypatch.setattr(scout, "AFTER", 6)
    models = []

    def words(path, dur, model, lang, prog=None, cancel=None, hints="", on_lang=None, fast=False):
        assert fast == (model == "base")
        models.append((model, round(dur)))
        return [{"s": i + .1, "e": i + .8, "w": f"с{i}"} for i in range(int(dur))]
    monkeypatch.setattr(transcribe, "words", words)
    return type("S", (), {"calls": calls, "models": models})


def second(path, t):
    """Номер секунды записи по яркости кадра."""
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1", "-vf", "extractplanes=y,crop=4:4", "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).mean() - 16


def test_only_strong_places_are_downloaded(api, site):  # noqa: F811
    s = ok(api.post("/api/sources/url", json={"url": "https://x.y/v", "lean": True, "transcribe": True}))
    drain()
    s = db.get("sources", s["id"])
    assert s["status"] == "ready", s.get("error")
    assert site.calls[0] == "ear" and 1 <= len(site.calls) - 1 <= 4 and s["duration"] < 130 < s["full"] and s["title"] == "Стрим"
    assert site.models == [("base", 180), ("large-v3-turbo", round(s["duration"]))]  # начерно весь стрим, начисто — только куски
    f = tasks.src_file(s)
    for m in s["moments"]:  # время в склейке и в записи сходится с картинкой
        for t in (m["start"] + .5, m["end"] - .7):
            assert abs(second(f, t) + .5 - scout.origin(s, t)) < 1.1, (m, t, second(f, t), scout.origin(s, t))
    peaks = [scout.origin(s, m["peak"]) for m in s["moments"]]
    assert any(49 < p < 54 for p in peaks) and any(129 < p < 134 for p in peaks)
    assert s["transcript"] == "ready" and s["moments"][0]["text"].startswith("с")
    assert {p.name for p in tasks.src_dir(s["id"]).iterdir()} <= {"source.mp4", "words.json", "rough.json", "loudness.npy", "sounds.npy", "poster.jpg", "preview.mp4"}
    c = ok(api.post(f"/api/sources/{s['id']}/clips", json={"moments": s["moments"][:1]}))[0]
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    assert db.get("clips", c["id"])["status"] == "done"
    again = ok(api.post(f"/api/sources/{s['id']}/moments", json={"count": 3, "min_len": 8, "max_len": 12}))
    assert again and all(m["end"] <= s["duration"] for m in again)


def test_continues_after_failure(api, site, monkeypatch):  # noqa: F811
    good, n = tasks.download, []

    def flaky(url, folder, ctx, start=None, end=None, ear=False):
        n.append(1)
        if len(n) == 3:
            raise media.MediaError("Сервер видео не отвечает")
        return good(url, folder, ctx, start, end, ear)
    monkeypatch.setattr(tasks, "download", flaky)
    s = ok(api.post("/api/sources/url", json={"url": "https://x.y/v", "lean": True, "transcribe": True}))
    drain()
    if len(n) < 3:
        pytest.skip("понадобился один кусок")
    assert db.get("sources", s["id"])["status"] == "error"
    ok(api.post(f"/api/sources/{s['id']}/retry"))
    drain()
    assert db.get("sources", s["id"])["status"] == "ready"
    assert site.calls.count("ear") == 1 and [m for m, _ in site.models] == ["base", "large-v3-turbo"] and len(site.calls) == len(set(site.calls))  # ничего не сделано дважды


def test_plan():
    m = lambda a, b, s: {"start": a, "end": b, "score": s}  # noqa: E731
    assert scout.plan([m(100, 130, 50), m(160, 190, 60), m(1000, 1030, 90), m(5, 20, 80)], 2000, 4) == [(0, 40), (75, 210), (975, 1050)]
    assert scout.plan([m(100, 130, 50), m(1000, 1030, 90)], 2000, 1) == [(975, 1050)] and scout.plan([], 100, 5) == []
    assert sum(b - a for a, b in scout.plan([m(i * 200, i * 200 + 60, 50) for i in range(90)], 20000, 90)) <= scout.TOTAL


def test_shift_and_origin():
    sp = [{"t0": 0, "t1": 50, "start": 100.0}, {"t0": 50, "t1": 80, "start": 900.0}]
    got = scout.shift([{"s": 110, "e": 112}, {"s": 149, "e": 155}, {"s": 500, "e": 501}, {"s": 905, "e": 906}], sp, "s", "e")
    assert got == [{"s": 10, "e": 12}, {"s": 49, "e": 50}, {"s": 55, "e": 56}]
    assert scout.origin({"map": sp}, 55) == 905 and scout.origin({"cut_from": 30}, 5) == 35 and scout.origin({}, 5) == 5


def test_late_or_broken_sound_keeps_its_time(tmp_path):
    """Звук начинается на две секунды позже картинки и прерывается на три: щелчки должны остаться на своих местах."""
    p = tmp_path / "x.mkv"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=64x64:r=10:d=20", "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t,20),0.3)+between(t,10,10.3),0.8*sin(2000*t),0)':d=18:s=16000",
                    "-filter_complex", "[1:a]aselect='not(between(t,4,7))',asetpts=PTS+2/TB[a]", "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-c:a", "pcm_s16le", str(p)], check=True)
    loud = media.loudness(p)
    assert [round(float(t), 1) for t in np.flatnonzero(loud > -20)[[0, -1]] * .1] == [2.0, 12.2]
    n = sum(len(x) for _, x in transcribe._parts(p)) / transcribe.RATE
    assert abs(n - 20) < .2 and abs(len(scout.pcm(p)) / scout.RATE - 20) < .2


def test_silence_is_not_matched(stream, tmp_path):
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=16000", "-t", "20", str(tmp_path / "z.m4a")], check=True)
    assert scout.locate(stream / "a.m4a", tmp_path / "z.m4a", 2, 50) is None
    got = scout.locate(stream / "a.m4a", stream / "v.mp4", 70, 60)
    assert abs(got - 70) < .1
