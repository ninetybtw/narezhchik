"""Карточки стримеров, решения, рубрики, выгрузка, Telegram, уборка."""
import json
import time

import httpx
import numpy as np
import pytest

from app import chat, config, db, desk, faces, notify, render, sounds, story, tasks
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_logic import VID, st


def test_streamer_card_dresses_new_clips(api, src):  # noqa: F811
    t = ok(api.post("/api/templates", json={"name": "т", "settings": {"layout": "split", "split": {"ratio": .4, "face": [0, 0, .5, .5]}, "ads": [[0, 0, .2, .2]], "banner": {"id": "b"}}}))
    got = ok(api.get("/api/templates"))[0]["settings"]
    assert got["ads"] == [] and got["split"]["face"] == render.DEFAULTS["split"]["face"]  # рамки у каждой записи свои
    w = ok(api.post("/api/streamers", json={"name": "Строго", "face": [.7, 0, .3, .4], "ads": [[0, 0, .1, .1]], "template": t["id"], "description": "twitch.tv/strogo",
                                            "no_banner": True, "words": ["Строго", " "], "опечатка": 1}))
    assert w["words"] == ["Строго"] and "опечатка" not in w
    ok(api.patch(f"/api/sources/{src['id']}", json={"streamer": w["id"]}))
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 9}]}))[0]
    s = c["settings"]
    assert s["layout"] == "split" and s["split"]["face"] == [.7, 0, .3, .4] and s["ads"] == [[0, 0, .1, .1]] and s["banner"]["id"] is None
    assert c["description"] == "twitch.tv/strogo" and ok(api.get(f"/api/sources/{src['id']}"))["who"]["name"] == "Строго"
    b = db.insert("banners", {**VID, "name": "b", "file": "нет.mp4"})
    r = ok(api.post("/api/check", json={"settings": {**s, "banner": {**s["banner"], "id": b["id"]}}, "start": 1, "end": 9, "source_id": src["id"]}))
    assert any("не платит" in c["text"] for c in r["checks"])
    assert api.post("/api/streamers", json={"name": "", "url": "x"}).status_code == 400
    assert api.post("/api/streamers", json={"name": "a", "url": "file:///x"}).status_code == 400
    assert api.post("/api/streamers", json={"name": "a", "url": "", "watch": True}).status_code == 400


def test_vary_keeps_text_on_the_seam():
    s = st(layout="fon", split={"ratio": .5}, hook={"style": "bold", "y": .55}, captions={"y": .45})
    last = []
    for _ in range(8):
        n = desk.vary(s, last)
        assert abs(n["hook"]["y"] - n["split"]["ratio"] - .05) < .001 and abs(n["split"]["ratio"] - n["captions"]["y"] - .05) < .001
        if last:
            assert n["captions"]["accent"] != last[-1]["captions"]["accent"] and n["captions"]["font"] != last[-1]["captions"]["font"]
        last.append(n)
    assert s["captions"]["y"] == .45


def test_drop_and_tuning(api, src):  # noqa: F811
    db.update("sources", src["id"], moments=[{"start": 1.0, "end": 9.0, "score": 55, "reason": "р", "peak": 2, "text": ""}])
    assert api.post(f"/api/sources/{src['id']}/drop", json={"start": 1, "reason": "нет такой"}).status_code == 400
    assert ok(api.post(f"/api/sources/{src['id']}/drop", json={"start": 1, "reason": "skuchno"})) == []
    assert api.post(f"/api/sources/{src['id']}/drop", json={"start": 1, "reason": "skuchno"}).status_code == 404
    assert ok(api.get("/api/tuning"))["best"] is None  # решений мало, советовать рано
    for score, taken in [(82, True)] * 6 + [(72, False)] * 6 + [(40, False)] * 3:
        desk.decide("s", {"score": score, "reason": ""}, taken, "" if taken else "povtor")
    t = ok(api.get("/api/tuning"))
    assert t["best"] in (75, 80) and t["count"] == 16 and t["why"][0] == ["Повтор", 9]
    assert ok(api.post("/api/settings", json={"threshold": 75}))["threshold"] == 75


def test_rubrics_and_series(api, src):  # noqa: F811
    pts = {"points": [{"t": 9, "v": 0}, {"t": 1, "v": 2_500_000}]}
    assert story.rubric("{name} слил *{delta}* за стрим", "Строго", pts, 1) == "Строго слил *2,5 ляма* за стрим"
    assert [story.short_money(x) for x in (1e6, 2e6, 5e6, 21e6, 640_000, 999, 960_000)] == ["лям", "2 ляма", "5 лямов", "21 лям", "640к", "999", "лям"]
    for t, c in (("{delta}", None), ("{oops}", pts), ("{name}", pts)):
        with pytest.raises(story.StoryError):
            story.rubric(t, "", c, 1)
    w = ok(api.post("/api/streamers", json={"name": "Злой"}))
    ok(api.patch(f"/api/sources/{src['id']}", json={"streamer": w["id"]}))
    r = "{name}, *день {day}*"
    s = db.insert("sources", {"parent": src["id"], "story": {"rubric": r}, "title": "x", "status": "ready"})
    c = db.insert("clips", {"source_id": s["id"], "title": "", "start": 0, "end": 1, "settings": {}, "status": "done"})
    for status in ("published", "published", "error"):
        db.insert("posts", {"clip_id": c["id"], "status": status})
    assert ok(api.post("/api/rubric", json={"source_id": src["id"], "rubric": r}))["title"] == "Злой, *день 2*"
    assert api.post("/api/settings", json={"rubrics": ["{wrong}"]}).status_code == 400


def test_copy_for_another_and_no_double_delivery(api, src):  # noqa: F811
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 11}], "settings": {"profile": "topskin"}}))[0]
    n = ok(api.post(f"/api/clips/{c['id']}/copy", json={"profile": "dogdrop"}))
    assert n["settings"]["profile"] == "dogdrop" and n["id"] != c["id"]
    db.insert("posts", {"clip_id": c["id"], "status": "published", "profile": "topskin", "published_at": time.time()})
    ask = lambda a, b, p, id: [x["text"] for x in ok(api.post("/api/check", json={"id": id, "settings": {"profile": p}, "start": a, "end": b, "source_id": src["id"]}))["checks"]]  # noqa: E731
    assert any("уже отдавали" in t for t in ask(3, 13, "topskin", n["id"]))
    assert not any("уже отдавали" in t for t in ask(3, 13, "dogdrop", n["id"]) + ask(20, 28, "topskin", "x") + ask(1, 11, "topskin", c["id"]))


def test_export_folder(api):  # noqa: F811
    c = db.insert("clips", {"source_id": "s", "title": 'Он: "слил"?', "start": 0, "end": 5, "settings": {"profile": "strogo"}, "status": "done", "clean": True, "description": "#cs2"})
    tasks.clip_file(c["id"]).write_bytes(b"v")
    tasks.clip_file(c["id"], True).write_bytes(b"c")
    ok(api.post(f"/api/clips/{c['id']}/export"))
    files = sorted((config.DATA / "out").rglob("*.*"))
    assert len(files) == 3
    txt = next(f for f in files if f.suffix == ".txt").read_text("utf-8")
    assert "twitch.tv/strogo" in txt and "Строго в кадре" in txt and "за 7 дн." in txt


def test_forget_old_keeps_results(api, src):  # noqa: F811
    c = db.insert("clips", {"source_id": src["id"], "title": "", "start": 0, "end": 1, "settings": {}, "status": "done"})
    tasks.clip_file(c["id"]).write_bytes(b"v")
    assert tasks.forget_old(7) == 0 and tasks.forget_old(0) == 0
    with db._lock:
        db._conn.execute("UPDATE sources SET created=?", (time.time() - 8 * 86400,))
    db.insert("jobs", {"kind": "render", "ref": src["id"], "status": "queued", "title": "", "params": {}})
    assert tasks.forget_old(7) == 0  # с записью ещё работают
    db.update("jobs", db.all("jobs", status="queued")[0]["id"], status="done")
    assert tasks.forget_old(7) == 1
    assert db.get("sources", src["id"])["status"] == "archived" and not list(tasks.src_dir(src["id"]).glob("*.mp4")) and tasks.clip_file(c["id"]).exists()


def test_telegram(api, monkeypatch):  # noqa: F811
    calls = []

    def server(r):
        calls.append((r.url.path.rsplit("/", 1)[1], json.loads(r.content)))
        if r.url.path.endswith("getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": [{"message": {"chat": {"id": 5, "first_name": "Я"}}}]})
        return httpx.Response(200, json={"ok": True, "result": {}})
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(server)))
    assert not notify.send("x") and api.post("/api/telegram").status_code == 400
    ok(api.post("/api/settings", json={"tg_token": "плохой"}))
    assert api.post("/api/telegram").status_code == 400
    ok(api.post("/api/settings", json={"tg_token": "123:" + "a" * 30}))
    assert ok(api.post("/api/telegram"))["name"] == "Я" and "a" * 30 not in api.get("/api/meta").text
    c = db.insert("clips", {"source_id": "s", "title": "t", "start": 0, "end": 5, "settings": {}, "status": "done"})
    db.insert("posts", {"clip_id": c["id"], "title": "Ролик", "profile": "topskin", "status": "published", "published_at": time.time() - 6.5 * 86400})
    tasks.remind_deadlines()
    tasks.remind_deadlines()
    assert [c for c in calls if "последний день" in c[1].get("text", "")].__len__() == 1

    def dead(r):
        raise httpx.ConnectError("https://api.telegram.org/bot123:secret")
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(dead)))
    assert not notify.send("x")


def test_doctor_and_storage(api):  # noqa: F811
    d = {x["name"]: x["ok"] for x in ok(api.get("/api/doctor"))}
    assert d["Сборка роликов"] and d["Эффекты"] and d["Запись эфиров"] and d["Нейросети"] is None
    assert ok(api.get("/api/storage"))["free"] > 0


def test_channel_list(monkeypatch):
    import yt_dlp
    asked = []

    def extract(self, url, download):
        asked.append(url)
        return {"entries": [{"url": "https://t/1", "title": "a", "duration": 5, "timestamp": 1}, {"url": "https://t/2", "live_status": "is_live"}]}
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract)
    assert [v["url"] for v in tasks.channel_videos("https://twitch.tv/strogo/")] == ["https://t/1"] and "archives" in asked[0]
    tasks.channel_videos("https://www.youtube.com/@x")
    assert asked[1].endswith("/@x/streams")


# ---------- отбор моментов ----------
def test_spammer_bots_and_ignored_do_not_make_a_moment():
    spam = [{"t": 300 + i * .1, "user": "spammer", "text": "ахахах"} for i in range(200)] + [{"t": 200 + i * .1, "user": f"Nightbot", "text": "!!!"} for i in range(50)]
    mods = [{"t": 400 + i, "user": u, "text": "ахаха"} for i in range(4) for u in ("Mod1", "mod2", "mod3", "mod4")]
    crowd = [{"t": 500 + i * .2, "user": f"u{i}", "text": "ору"} for i in range(20)]
    z = chat.series(spam + mods + crowd, 600, ["@mod1", "Mod2", "mod3", "mod4"])
    assert z.argmax() == 100 and z[300 // 5] <= 3 and z[200 // 5] == 0 and z[400 // 5] == 0


def test_laughter_finds_a_quiet_moment(api, src):  # noqa: F811
    p = np.zeros((int(30 / sounds.STEP) + 1, 2), np.float32)
    p[int(24 / sounds.STEP): int(27 / sounds.STEP), 0] = .9  # тихий смех там, где громкость ровная
    np.save(tasks.src_dir(src["id"]) / "sounds.npy", p)
    np.save(tasks.src_dir(src["id"]) / "loudness.npy", np.full(300, -40.0))
    m = tasks.find(src["id"], 30, 3, 5, 8)[0]
    assert m["start"] < 27 and m["end"] > 24 and m["why"] == ["смех"]


def test_punches_are_spaced_and_inside(api, src):  # noqa: F811
    x = np.full(300, -45.0)
    for t in (3, 4, 12, 20, 29.5):
        x[int(t * 10):int(t * 10) + 5] = -5
    np.save(tasks.src_dir(src["id"]) / "loudness.npy", x)
    p = tasks.punches({"source_id": src["id"], "start": 0, "end": 30, "settings": {}})
    assert len(p) == 3 and all(b - a > 4 for a, b in zip(p, p[1:])) and p[-1] < 28
    assert tasks.punches({"source_id": "нет", "start": 0, "end": 30, "settings": {}}) == []


def test_pause_repeats_every_minute():
    from app import rules
    s = st(profile="topskin", banner={"id": "b", "mode": "pause", "x": 0, "y": .3, "w": 1, "repeat": True})
    total, p = render.timeline({"start": 0, "end": 140, "settings": s}, VID)
    from app import banners
    w = banners.windows(s["banner"], total, VID, p)
    assert abs(w[0][0] - 30) <= 2 and [a for a, _ in w[1:]] == [90]
    assert [c["text"] for c in rules.check(s, total, VID, pause=p) if c["ok"] is False] == []


def test_no_face_is_not_invented(samples):
    assert faces.find(samples / "src.mp4", 30) is None
