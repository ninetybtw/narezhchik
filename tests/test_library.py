"""Библиотека звуков: загрузка пачкой и архивом, разделы, повторы, звук в нужной секунде."""
import io
import subprocess
import zipfile

import numpy as np
import pytest

from app import config, db, library, media, render, tasks
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_new_render import SRC, tone  # noqa: F401


@pytest.fixture(scope="module")
def wavs(tmp_path_factory):
    d = tmp_path_factory.mktemp("w")

    def make(name, freq, sec, vol=1.0, lead=0.0):
        p = d / name
        subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", f"sine={freq}:d={sec}", "-af", f"volume={vol},adelay={int(lead * 1000)}:all=1", str(p)], check=True)
        return p.read_bytes()
    return {"loud": make("a.wav", 2500, 1, 6), "quiet": make("b.wav", 2500, 1, .3, .6), "long": make("c.wav", 200, 25), "mp3": make("d.mp3", 700, 2)}


def put(api, name, data, folder=""):  # noqa: F811
    return api.put(f"/api/library/upload?name={name}&folder={folder}", content=data)


def test_sorts_by_name_folder_and_length(api, wavs):  # noqa: F811
    a = ok(put(api, "Whoosh_fast.wav", wavs["loud"]))
    assert (a["kind"], a["tag"], a["name"], a["same"]) == ("sfx", "whoosh", "Whoosh fast", False)
    assert ok(put(api, "другое.wav", wavs["loud"]))["id"] == a["id"] and ok(put(api, "x.wav", wavs["loud"]))["same"]  # тот же файл под другим именем
    m = ok(put(api, "грустный трек.wav", wavs["long"]))
    assert (m["kind"], m["tag"]) == ("music", "sad") and "beats" in m
    assert ok(put(api, "001.mp3", wavs["mp3"], "Мемы"))["tag"] == "meme"
    assert put(api, "x.wav", b"junk" * 50).status_code == 400 and put(api, "x.exe", b"1").status_code == 400
    r = ok(api.get("/api/library"))
    assert len(r["sfx"]) == 2 and len(r["music"]) == 1 and "beats" not in r["music"][0]
    assert not list((config.DATA / "in").iterdir())


@pytest.mark.parametrize("name,tag", [("Vine Boom", "hit"), ("вжух быстрый", "whoosh"), ("cash register kaching", "win"), ("sad trombone", "fail"), ("crowd laughing", "laugh"), ("AWP headshot", "game"),
                                      ("mouse-click", "ui"), ("dramatic riser", "tense"), ("amogus", "meme"), ("звук 14", "other"), ("смех зала", "laugh"), ("удар в гонг", "hit")])
def test_guess(name, tag):
    assert library.guess("sfx", name) == tag


def test_guess_music():
    g = lambda n, bpm=None: library.guess("music", n, "", bpm)  # noqa: E731
    assert g("Brazilian PHONK") == "phonk" and g("lofi chill beat") == "calm" and g("track 7", 140) == "energy" and g("track 7", 90) == "other"
    assert library.guess("music", "001", "Фонк") == "phonk" and library.guess("sfx", "boom", "Смех и реакции") == "laugh"


def test_zip(api, wavs):  # noqa: F811
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("пак/Удары/бум.wav", wavs["loud"])
        z.writestr("пак/Удары/копия.wav", wavs["loud"])
        z.writestr("../../../evil.wav", wavs["quiet"])
        z.writestr("пак/музыка.wav", wavs["long"])
        z.writestr("пак/битый.mp3", b"junk" * 99)
        z.writestr("пак/readme.txt", "hi")
        z.writestr("__MACOSX/пак/._бум.wav", b"x")
    ok(api.put("/api/library/zip?name=pack.zip&note=Pixabay", content=b.getvalue()))
    drain()
    r = ok(api.get("/api/library"))
    assert r["last"] == {"new": 3, "same": 1, "bad": 1, "skip": 2, "title": "Архив «pack»"}
    assert {(x["name"], x["tag"], x["note"]) for x in r["sfx"]} == {("бум", "hit", "Pixabay"), ("evil", "other", "Pixabay")} and r["music"][0]["name"] == "музыка"
    assert not list(config.DATA.parent.rglob("evil.wav")) and not list((config.DATA / "in").iterdir())
    ok(api.put("/api/library/zip?name=bad.zip", content=b"not a zip"))
    drain()
    assert [j["status"] for j in db.all("jobs")] == ["done", "error"] and not list((config.DATA / "in").iterdir())


def test_windows_names_in_zip():
    i = zipfile.ZipInfo("смех.wav".encode("cp866").decode("cp437"))
    assert library._name(i) == "смех.wav"


def test_zip_bomb_is_stopped(api, wavs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library, "MAX_ONE", 50_000)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.wav", bytes(5_000_000))
    ok(api.put("/api/library/zip?name=b.zip", content=b.getvalue()))
    drain()
    assert ok(api.get("/api/library"))["last"]["bad"] == 1 and not db.all("sfx")


def test_edit_many_move_and_delete(api, wavs):  # noqa: F811
    a, b, m = (ok(put(api, n, wavs[k])) for n, k in (("a.wav", "loud"), ("b.wav", "quiet"), ("c.wav", "long")))
    assert ok(api.patch("/api/library/sfx", json={"ids": [a["id"], b["id"], "нет"], "tag": "win", "fav": True}))["count"] == 2
    ok(api.patch("/api/library/sfx", json={"ids": [a["id"]], "tag": "нет такого", "name": "Новое", "note": "сам записал"}))
    x = db.get("sfx", a["id"])
    assert (x["tag"], x["fav"], x["name"], x["note"]) == ("win", True, "Новое", "сам записал")
    s = ok(api.post(f"/api/library/music/{m['id']}/move"))
    assert s["kind"] == "sfx" and (config.SFX / s["file"]).exists() and not db.all("music") and not list(config.MUSIC.iterdir()) and api.get(f"/media/sfx/{s['id']}").status_code == 200
    assert api.post(f"/api/library/sfx/{a['id']}/move").status_code == 400  # секунда — не музыка
    assert ok(api.post("/api/library/sfx/delete", json={"ids": [a["id"], b["id"], s["id"]]}))["count"] == 3 and not list(config.SFX.iterdir())
    assert api.patch("/api/library/zz", json={}).status_code == 404


def test_sounds_from_older_version(api, wavs):  # noqa: F811
    (config.SFX / "old.wav").write_bytes(wavs["quiet"])
    db.insert("sfx", {"name": "boom старый", "file": "old.wav"})
    db.insert("sfx", {"name": "потерян", "file": "нет.wav"})
    x = {r["name"]: r for r in ok(api.get("/api/library"))["sfx"]}
    assert x["boom старый"]["tag"] == "hit" and x["boom старый"]["duration"] > 1 and x["boom старый"]["gain"] and x["потерян"]["duration"] == 0
    assert ok(put(api, "b.wav", wavs["quiet"]))["same"]


# ---------- звук в ролике ----------
def heard(path, freq, step=.1):
    """В какие моменты слышна частота и насколько громко (дБ)."""
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, np.int16).astype(float) / 32768
    n = int(16000 * step)
    w = x[: len(x) // n * n].reshape(-1, n) * np.hanning(n)
    k = int(freq * n / 16000)
    return 20 * np.log10(np.abs(np.fft.rfft(w, axis=1))[:, k - 2:k + 3].max(1) / n * 4 + 1e-6)


def test_sound_lands_on_its_second(api, src, wavs):  # noqa: F811
    q = [ok(put(api, n, wavs[k])) for n, k in (("a.wav", "loud"), ("b.wav", "quiet"))]
    assert q[1]["lead"] == pytest.approx(.6, abs=.11) and q[1]["gain"] > q[0]["gain"] + 10
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 2, "end": 12}], "settings": {"loud": False, "volume": 0,
           "cues": [{"id": q[0]["id"], "at": 2, "volume": 1}, {"id": q[1]["id"], "at": 6.5, "volume": 1}, {"id": "удалён", "at": 1, "volume": 1}, {"id": q[0]["id"], "at": 99, "volume": 1}]}}))[0]
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    c = db.get("clips", c["id"])
    assert c["status"] == "done", c["error"]
    f = tasks.clip_file(c["id"])
    v = heard(f, 2500)
    on = np.flatnonzero(v > v.max() - 20) / 10
    assert on[0] == pytest.approx(2, abs=.11) and any(abs(on - 6.5) < .11) and not any((on > 3.1) & (on < 6.3)) and on[-1] < 7.7
    assert abs(v[25] - v[70]) < 3.5  # тихий файл поднят до громкости остальных
    assert abs(media.probe(f)["duration"] - 10) < .1
    t = ok(api.post("/api/templates", json={"name": "t", "settings": c["settings"]}))
    assert t["settings"]["cues"] == []  # в шаблон чужие секунды не попадают


def test_sound_after_banner_pause(data, tone, samples, wavs):  # noqa: F811
    p = data / "sfx" / "a.wav"
    p.write_bytes(wavs["loud"])
    st = render.merge({**render.DEFAULTS, "layout": "crop", "loud": False, "volume": 0.0}, {"banner": {"id": "b", "mode": "pause", "auto": False, "at": 2, "dur": 3}})
    b = {"kind": "image", "width": 900, "height": 400, "duration": 0, "has_audio": False}
    out = data / "clips" / "o.mp4"
    render.render({"start": 0, "end": 6, "settings": st}, SRC, tone, b, samples / "ban.png", [], out, cues=[{"path": p, "at": 4.0, "volume": 1}])
    v = heard(out, 2500)
    assert np.flatnonzero(v > v.max() - 20)[0] == pytest.approx(70, abs=1)  # 4-я секунда ролика плюс 3 секунды паузы
