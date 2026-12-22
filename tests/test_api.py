import time

import pytest
from fastapi.testclient import TestClient

from app import db, jobs, tasks
from app.main import app


@pytest.fixture
def api(monkeypatch):
    """Клиент без фоновых потоков: задачи выполняем сами и по порядку."""
    monkeypatch.setattr(jobs, "start", lambda *_: None)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def drain():
    while todo := [j for j in db.all("jobs") if j["status"] == "queued"]:
        j = todo[0]
        db.update("jobs", j["id"], status="running")
        try:
            jobs._handlers[j["kind"]][0](j, jobs.Ctx(j["id"]))
            db.update("jobs", j["id"], status="done")
        except Exception as e:  # noqa: BLE001
            db.update("jobs", j["id"], status="error")
            jobs._fail(j, str(e), False)
        jobs.settle(j)


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def src(api, samples):
    s = ok(api.put("/api/sources/upload?name=%D1%81%D1%82%D1%80%D0%B8%D0%BC.mp4", content=(samples / "src.mp4").read_bytes()))
    drain()
    return ok(api.get(f"/api/sources/{s['id']}"))


def test_full_flow(api, src, samples):
    assert src["status"] == "ready" and src["title"] == "стрим" and src["wave"] and src["moments"]
    assert api.get(f"/media/source/{src['id']}", headers={"Range": "bytes=0-9"}).status_code == 206
    m = ok(api.post(f"/api/sources/{src['id']}/moments", json={"count": 2, "min_len": 5, "max_len": 8}))
    assert m[0]["start"] < 18 and m[0]["end"] > 14
    b = ok(api.put("/api/banners/upload?name=b.png", content=(samples / "ban.png").read_bytes()))
    a, c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 2, "end": 4}, {"start": 5, "end": 7}],
                                                               "settings": {"banner": {"id": b["id"]}, "profile": "playerok"}}))
    st = {**a["settings"], "layout": "crop", "hook": {**a["settings"]["hook"], "text": "свой"}}
    ok(api.patch(f"/api/clips/{a['id']}", json={"settings": st, "title": "Мой/ролик"}))
    assert ok(api.post(f"/api/clips/{a['id']}/apply-style"))["count"] == 1
    other = db.get("clips", c["id"])["settings"]
    assert other["layout"] == "crop" and other["hook"]["text"] == ""
    assert ok(api.post("/api/render", json={"ids": [a["id"], a["id"]]}))["count"] == 1  # без дублей
    assert api.patch(f"/api/clips/{a['id']}", json={"start": 1}).status_code == 409
    drain()
    r = api.get(f"/media/clip/{a['id']}/download")
    assert r.status_code == 200 and len(r.content) > 10_000
    ok(api.patch(f"/api/clips/{a['id']}", json={"description": "x"}))
    assert db.get("clips", a["id"])["status"] == "done"  # подпись не сбрасывает готовый файл
    ok(api.patch(f"/api/clips/{a['id']}", json={"end": 5}))
    assert api.get(f"/media/clip/{a['id']}").status_code == 404
    api.delete(f"/api/sources/{src['id']}")
    assert db.all("clips") == [] and not tasks.src_dir(src["id"]).exists()


def test_captions_edit(api, src):
    import json
    (tasks.src_dir(src["id"]) / "words.json").write_text(json.dumps([{"s": 2, "e": 2.3, "w": "превет"}, {"s": 3.5, "e": 3.9, "w": "мир"}]))
    c = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 6}]}))[0]
    assert [x["text"] for x in ok(api.get(f"/api/clips/{c['id']}/captions"))] == ["превет", "мир"]
    out = ok(api.put(f"/api/clips/{c['id']}/captions", json={"texts": ["Привет", ""]}))
    assert [x["text"] for x in out] == ["Привет", ""] and out[0]["words"][0]["s"] == 2
    assert len(ok(api.put(f"/api/clips/{c['id']}/captions", json={"texts": None}))) == 2


def test_bad_input(api, src):
    assert api.put("/api/sources/upload?name=a.exe", content=b"1").status_code == 400
    assert api.put("/api/sources/upload?name=a.mp4", content=b"").status_code == 400
    assert api.put("/api/banners/upload?name=a.png", content=b"nope").status_code == 400
    assert api.post("/api/sources/url", json={"url": "file:///etc/passwd"}).status_code == 400
    assert api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 5, "end": 5.2}]}).status_code == 400
    s = ok(api.put("/api/sources/upload?name=junk.mp4", content=b"junk"))
    drain()
    assert db.get("sources", s["id"])["status"] == "error" and len(db.all("sources")) == 2


def test_foreign_sites_blocked(api):
    assert api.post("/api/render", json={"ids": []}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert api.get("/api/sources", headers={"Host": "evil.example"}).status_code == 403
    assert api.post("/api/render", json={"ids": []}, headers={"Origin": "http://127.0.0.1:8765"}).status_code == 200


def test_secrets_never_returned(api):
    ok(api.post("/api/settings", json={"google_client_secret": "TOPSECRET"}))
    db.insert("accounts", {"platform": "yt", "external_id": "1", "name": "n", "footer": "", "tokens": {"access_token": "TOPSECRET"}})
    assert "TOPSECRET" not in api.get("/api/meta").text + api.get("/api/accounts").text + api.get("/api/posts").text


def test_schedule(api, monkeypatch):
    acc = {p: db.insert("accounts", {"platform": p, "external_id": p, "name": p, "footer": "", "tokens": {}}) for p in ("yt", "ig")}
    c = db.insert("clips", {"source_id": "s", "title": "t", "start": 0, "end": 5, "settings": {"profile": "topskin"}, "status": "done"})
    tasks.clip_file(c["id"]).write_bytes(b"v")
    sent = []

    class Fake:
        @staticmethod
        def publish(acc, path, post, progress):
            sent.append(acc["platform"])
            return {"status": "published", "url": "u", "remote_id": "r"}
    monkeypatch.setattr(tasks, "PLATFORMS", {"yt": Fake, "ig": Fake})
    soon = time.time() + 3600
    item = {"clip_id": c["id"], "title": "T", "description": "", "scheduled_at": soon}
    assert api.post("/api/posts", json={"items": [{**item, "account_id": acc["yt"]["id"]}]}).status_code == 400  # видимость
    ok(api.post("/api/posts", json={"items": [{**item, "account_id": acc["yt"]["id"], "privacy": "public"},
                                              {**item, "account_id": acc["ig"]["id"]}]}))
    tasks.scheduler()
    drain()
    assert sent == ["yt"]  # YouTube держит расписание сам, Instagram ждёт своего часа
    p = [x for x in ok(api.get("/api/posts")) if x["platform"] == "yt"][0]
    assert p["submit_by"] == soon + 7 * 86400
    ig = db.all("posts", platform="ig")[0]
    db.update("posts", ig["id"], scheduled_at=time.time() - 60)
    tasks.scheduler()
    tasks.scheduler()
    drain()
    assert sent == ["yt", "ig"]
    db.update("posts", ig["id"], status="scheduled", scheduled_at=time.time() - 9000)
    tasks.scheduler()
    assert db.get("posts", ig["id"])["status"] == "missed" and len(sent) == 2


def test_restart_does_not_repost(api):
    p = db.insert("posts", {"status": "publishing"})
    db.insert("jobs", {"kind": "publish", "ref": p["id"], "title": "", "params": {}, "status": "running"})
    r = db.insert("jobs", {"kind": "render", "ref": "нет", "title": "", "params": {}, "status": "running"})
    jobs.recover()
    assert db.get("posts", p["id"])["status"] == "error" and db.get("jobs", r["id"])["status"] == "queued"


def test_clips_from_old_versions_still_open(api, src):
    """В роликах прошлых версий нет новых настроек: сервер дополняет их сам."""
    from app import render
    c = db.insert("clips", {"source_id": src["id"], "title": "старый", "start": 0, "end": 5, "settings": {"layout": "crop", "banner": {"id": None}}, "status": "draft"})
    s = ok(api.get(f"/api/sources/{src['id']}"))["clips"][0]["settings"]
    assert s["layout"] == "crop" and set(s) == set(render.DEFAULTS) and set(s["banner"]) == set(render.DEFAULTS["banner"])
    ok(api.get("/api/clips"))
    ok(api.post("/api/render", json={"ids": [c["id"]]}))
    drain()
    assert db.get("clips", c["id"])["status"] == "done"


def test_meta_has_everything_the_page_reads(api):
    import re
    from pathlib import Path
    code = "".join(p.read_text("utf-8") for p in (Path(__file__).parent.parent / "app/static").glob("*.js"))
    want = set(re.findall(r"\bmeta\.(\w+)", code)) - {"tg"}
    assert want <= set(ok(api.get("/api/meta"))), want - set(ok(api.get("/api/meta")))
