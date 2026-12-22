"""Автопилот от загрузки до решения человека, Telegram и обложки."""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import cv2
import httpx
import numpy as np
import pytest

from app import brain, covers, db, llm, media, notify, pilot, render, tasks, transcribe
from tests.test_api import api, drain, ok, src  # noqa: F401
from tests.test_people import W, claude  # noqa: F401

TOKEN = "123456:" + "a" * 30


@pytest.fixture
def bot(monkeypatch):
    """Подставной Telegram."""
    box = type("B", (), {"calls": [], "updates": [], "id": 100})()

    def server(r):
        m = r.url.path.split("/")[-1]
        body = json.loads(r.content) if "json" in r.headers["content-type"] else {"raw": r.read()}
        box.calls.append((m, body))
        if m == "getUpdates":
            got = [u for u in box.updates if u["update_id"] >= body.get("offset", 0)]
            return httpx.Response(200, json={"ok": True, "result": got})
        box.id += 1
        return httpx.Response(200, json={"ok": True, "result": {"message_id": box.id}})
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(server)))
    db.set_setting("tg_token", TOKEN)
    db.set_setting("tg_chat", 5)
    box.press = lambda data, chat=5: box.updates.append({"update_id": len(box.updates) + 1, "callback_query": {"id": "q", "data": data, "message": {"message_id": 9, "caption": "К", "chat": {"id": chat}}}})
    box.write = lambda text, chat=5: box.updates.append({"update_id": len(box.updates) + 1, "message": {"text": text, "chat": {"id": chat}}})
    box.poll = lambda: notify.poll(pilot.button, pilot.message, 0)
    box.of = lambda m: [b for k, b in box.calls if k == m]
    return box


@pytest.fixture
def mind(monkeypatch):
    """Подставная нейросеть: оценивает, пишет надписи, переводит."""
    def ask(kind, data, **k):
        if kind == "otbor":
            return {"results": [{"id": c["id"], "start": c["start"], "end": c["end"], **dict.fromkeys(("hook", "clear", "emotion", "payoff", "quote"), 18), "needs_eyes": False, "see": "",
                                 "add": "none", "add_text": "", "pair_with": "", "reject": "", "reason": "огонь"} for c in data["candidates"]]}, "gpt"
        if kind == "sut":
            return {"variants": [{"text": "Выдумка", "proof": "такого не было"}, {"text": "Слил *всё*", "proof": W[0]["w"]}], "cover": "Слил всё", "caption": "Ну как так", "hashtags": ["кс2"]}, "gpt"
        return {"lines": [{"id": x["id"], "text": "lost it all"} for x in data["lines"]], "hook": "Lost *it all*", "outro": "", "title": "Lost it all", "description": "How"}, "gpt"
    monkeypatch.setattr(brain, "ask", ask)
    monkeypatch.setattr(llm, "line", lambda task, only=None: ["gpt"])
    monkeypatch.setattr(transcribe, "words", lambda *a, **k: (a[7] if len(a) > 7 else k.get("on_lang", lambda x: 0)) and W or W)


def upload(api, samples, **k):  # noqa: F811
    q = "".join(f"&{a}={b}" for a, b in k.items())
    return ok(api.put(f"/api/sources/upload?name=a.mp4&auto=true{q}", content=(samples / "src.mp4").read_bytes()))["id"]


def test_from_file_to_telegram_and_out(api, samples, bot, mind):  # noqa: F811
    a = db.insert("accounts", {"platform": "yt", "external_id": "1", "name": "Канал", "tokens": {}, "footer": "t.me/x"})
    ok(api.post("/api/pilot", json={"count": 1, "accounts": [a["id"], "нет"], "times": ["12:00"], "zone": "America/New_York"}))
    id = upload(api, samples)
    drain()
    s = db.get("sources", id)
    assert s["auto"] == "done" and s["moments"][0]["by"] == "GPT"
    kinds = [j["kind"] for j in db.all("jobs")]
    assert kinds == ["analyze", "transcribe", "judge", "pilot", "render"], kinds  # ни одного лишнего шага
    c = db.all("clips", source_id=id)[0]
    assert c["title"] == "Слил всё" and c["settings"]["hook"]["text"] == "Слил *всё*" and "#кс2" in c["description"] and c["auto"] == "wait" and c["status"] == "done"
    assert covers.of(c) and c["cover"]["text"] == "Слил всё" and not db.all("posts") and not db.all("decisions")
    raw = bot.of("sendVideo")[0]["raw"]
    assert b"yes:" + c["id"].encode() in raw and b"ftyp" in raw and "Слил всё".encode() in raw and len(bot.of("sendVideo")) == 1

    assert ok(api.get("/api/pilot"))["wait"][0]["id"] == c["id"]
    bot.press(f"yes:{c['id']}", chat=666)  # чужой чат ничего не решает
    bot.poll()
    assert not db.all("posts")
    bot.press(f"yes:{c['id']}")
    bot.press(f"yes:{c['id']}")
    bot.poll()
    p = db.all("posts")
    assert len(p) == 1 and p[0]["title"] == "Слил всё" and p[0]["privacy"] == "public" and p[0]["description"].endswith("t.me/x")
    ny = datetime.fromtimestamp(p[0]["scheduled_at"], ZoneInfo("America/New_York"))
    assert (ny.hour, ny.minute) == (12, 0) and p[0]["scheduled_at"] > time.time()
    said = [b["text"] for b in bot.of("answerCallbackQuery")]
    assert said[0].startswith("Выложу. Канал:") and said[1] == "Уже решено: выкладываем" and "reply_markup" not in bot.of("editMessageCaption")[0]
    n = len(bot.of("answerCallbackQuery"))
    bot.poll()
    assert len(bot.of("answerCallbackQuery")) == n  # старые нажатия второй раз не читаются
    assert db.all("decisions")[0]["taken"] is True and ok(api.get("/api/pilot"))["wait"] == []


def test_throw_away_and_no_accounts(api, samples, mind):  # noqa: F811
    ok(api.post("/api/pilot", json={"count": 2, "covers": False, "translate": "en"}))
    id = upload(api, samples)
    drain()
    cs = db.all("clips", source_id=id)
    en = [c for c in cs if c.get("lang") == "en"]
    assert en and en[0]["auto"] == "wait" and en[0]["status"] == "done" and en[0]["title"] == "Lost it all" and en[0]["settings"]["hook"]["text"] == "Lost *it all*"
    assert "Выкинул" in ok(api.post(f"/api/clips/{en[0]['id']}/decide", json={"yes": False}))["text"]
    t = ok(api.post(f"/api/clips/{cs[0]['id']}/decide", json={"yes": True}))["text"]
    assert "Аккаунты для автопилота не выбраны" in t and not db.all("posts") and db.get("clips", cs[0]["id"])["auto"] == "yes"
    assert "Уже решено" in pilot.decide(cs[0]["id"], False)


def test_without_ai_and_speech(api, samples, bot):  # noqa: F811
    s = ok(api.put("/api/sources/upload?name=m.mp4&auto=true", content=(samples / "mute.mp4").read_bytes()))
    drain()
    c = db.all("clips", source_id=s["id"])
    assert db.get("sources", s["id"])["auto"] == "done" and c and all(x["status"] == "done" for x in c) and not c[0]["settings"]["captions"]["on"]
    assert len(bot.of("sendVideo")) == len(c)


def test_weak_and_broken_recordings_are_reported(api, samples, bot, mind, monkeypatch):  # noqa: F811
    db.set_setting("threshold", 99)
    id = upload(api, samples)
    drain()
    assert db.get("sources", id)["auto"] == "done" and not db.all("clips") and "сильных моментов не нашлось" in bot.of("sendMessage")[-1]["text"]
    s = ok(api.put("/api/sources/upload?name=x.mp4&auto=true", content=b"junk"))
    drain()
    assert db.get("sources", s["id"])["auto"] == "failed" and "Автопилот остановился" in bot.of("sendMessage")[-1]["text"]


def test_start_on_ready_video_and_resume(api, src, mind):  # noqa: F811
    ok(api.post(f"/api/sources/{src['id']}/auto"))
    assert api.post(f"/api/sources/{src['id']}/auto").status_code == 409
    drain()
    assert db.get("sources", src["id"])["auto"] == "done" and db.all("clips")
    db.update("sources", src["id"], auto="on")  # программу закрыли между шагами
    n = len(db.all("jobs"))
    pilot.nudge()
    pilot.nudge()
    assert len(db.all("jobs")) == n + 1


def test_bot_takes_links(api, bot, monkeypatch):  # noqa: F811
    bot.write("https://youtu.be/abc вот", chat=77)
    bot.write("https://youtu.be/abc вот")
    bot.write("привет")
    bot.poll()
    s = db.all("sources")
    assert len(s) == 1 and s[0]["url"] == "https://youtu.be/abc" and s[0]["auto"] == "on" and s[0]["want_text"]
    assert "Пришли ссылку" in bot.of("sendMessage")[-1]["text"]
    assert all(b["chat_id"] == 5 for b in bot.of("sendMessage"))


def test_big_file_is_squeezed(api, src, bot, monkeypatch):  # noqa: F811
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 4}]}))[0]
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    monkeypatch.setattr(notify, "MAX_FILE", 1000)
    pilot.show(db.get("clips", c["id"]))
    assert len(bot.of("sendVideo")) == 1 and not list(tasks.config.CLIPS.glob("*.tg.mp4"))


def test_slots_do_not_collide():
    ny = ZoneInfo("America/New_York")
    now = datetime(2026, 12, 22, 13, 0, tzinfo=ny).timestamp()
    at = [pilot.slot("a", ["12:00", "18:00"], "America/New_York", now)]
    for _ in range(2):
        db.insert("posts", {"account_id": "a", "status": "scheduled", "scheduled_at": at[-1]})
        at.append(pilot.slot("a", ["12:00", "18:00"], "America/New_York", now))
    assert [datetime.fromtimestamp(x, ny).strftime("%d %H") for x in at] == ["22 18", "23 12", "23 18"]
    assert pilot.slot("b", [], "", now) is None
    spring = datetime(2027, 3, 13, 20, 0, tzinfo=ny).timestamp()  # ночью в Америке переводят часы
    assert datetime.fromtimestamp(pilot.slot("b", ["12:00"], "America/New_York", spring), ny).hour == 12


def test_options_are_checked(api):  # noqa: F811
    assert api.post("/api/pilot", json={"times": ["25:00"]}).status_code == 400 and api.post("/api/pilot", json={"times": ["в обед"]}).status_code == 400
    r = ok(api.post("/api/pilot", json={"times": ["18.30", "9:05", ""], "count": 99, "zone": "zz", "privacy": "zz", "translate": "zz", "template": "нет"}))
    assert r["times"] == ["09:05", "18:30"] and r["count"] == 20 and r["zone"] == "" and r["privacy"] == "public" and r["translate"] is None and r["template"] is None


# ---------- обложки ----------
def test_covers(api, src):  # noqa: F811
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 10, "end": 20}], "settings": {"layout": "crop", "captions": {"on": True}, "look": {"grade": "juice"}}}))[0]
    v = ok(api.post(f"/api/clips/{c['id']}/covers", json={"text": "ШШШ", "place": "top"}))
    assert len(v) == 4 and all(10 <= x["t"] <= 20 for x in v) and len({x["t"] for x in v}) == 4
    im = cv2.imdecode(np.frombuffer(api.get(f"/media/cover/{v[0]['file']}").content, np.uint8), 1)
    assert im.shape == (1920, 1080, 3) and (im[380:540].min(-1) > 220).sum() > 3000 and (im[900:1100].min(-1) > 220).sum() == 0
    b, g, r = map(int, im[1500, 500])
    assert b > 225 and r < 20 and g < 20  # цвет не уплыл
    got = ok(api.post(f"/api/clips/{c['id']}/cover", json={**v[1], "text": "ШШШ"}))
    assert got["cover"]["file"] == v[1]["file"]
    ok(api.post(f"/api/clips/{c['id']}/covers", json={"text": "Другая"}))
    assert covers.file(v[1]["file"]) and not covers.file(v[0]["file"])  # выбранную не стираем
    assert api.get("/media/cover/..%2Fnarezchik.db").status_code == 404 and api.post(f"/api/clips/{c['id']}/cover", json={"file": "нет.jpg"}).status_code == 404

    st = {**got["settings"], "cover": {"embed": True}}
    ok(api.patch(f"/api/clips/{c['id']}", json={"settings": st}))
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    c = db.get("clips", c["id"])
    f = tasks.clip_file(c["id"])
    assert c["status"] == "done", c["error"]
    d = media.probe(f)["duration"]
    assert abs(d - 10 - render.COVER_TAIL) < .1
    cap = cv2.VideoCapture(str(f))

    def white(t):
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        return (cap.read()[1][880:1040].min(-1) > 215).sum()
    cover = cv2.imread(str(covers.of(c)))
    cap.set(cv2.CAP_PROP_POS_MSEC, 10200)
    assert np.abs(cap.read()[1].astype(int) - cover).mean() < 4
    cap.set(cv2.CAP_PROP_POS_MSEC, 9800)
    assert np.abs(cap.read()[1][380:540].astype(int) - cover[380:540]).mean() > 10  # до конца ролика обложки нет
    assert abs(covers.moment_ms(c, f) - 10200) < 60 and covers.moment_ms({**c, "settings": {"speed": 2}, "cover": {"t": 14}}, f) == 2000
    assert ok(api.post(f"/api/clips/{c['id']}/cover", json={"file": None}))["status"] == "draft"
    ok(api.delete(f"/api/clips/{c['id']}"))
    assert not list(tasks.config.COVERS.glob("*.jpg"))
