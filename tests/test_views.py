"""Просмотры из соцсетей и выводы из них."""
import json
import time

import httpx
import pytest

from app import db, learn, tasks
from app.publish import PublishError, instagram, tiktok, youtube
from tests.test_api import api, ok, src  # noqa: F401
from tests.test_publish import account, net  # noqa: F401

DAY = 86400


def post(acc, views=None, age=5, **k):
    c = db.insert("clips", {"source_id": "s", "title": "к", "start": 0, "end": k.pop("sec", 25), "settings": k.pop("settings", {}), "moment": {"why": k.pop("why", [])}, "status": "done"})
    return db.insert("posts", {"clip_id": c["id"], "account_id": acc["id"], "account_name": acc["name"], "platform": acc["platform"], "status": "published",
                               "published_at": time.time() - age * DAY, "title": "т", "remote_id": f"r{c['id']}", **({"views": views} if views is not None else {}), **k})


def test_youtube_numbers(net):  # noqa: F811
    a = account("yt")
    ps = [post(a) for _ in range(60)]

    def server(r):
        assert r.method == "GET" and r.url.path == "/youtube/v3/videos" and r.url.params["part"] == "statistics" and r.headers["authorization"] == "Bearer old"
        ids = r.url.params["id"].split(",")
        assert len(ids) <= 50
        return httpx.Response(200, json={"items": [{"id": i, "statistics": {"viewCount": "1500", "commentCount": "2"}} for i in ids if i != ps[0]["remote_id"]]})
    calls = net(server)
    got = learn.collect()
    assert got == {"updated": 59, "errors": {}} and len(calls) == 2
    p = db.get("posts", ps[1]["id"])
    assert p["views"] == 1500 and p["comments"] == 2 and "likes" not in p and p["track"][0][1] == 1500  # лайки скрыты
    assert "views" not in db.get("posts", ps[0]["id"])  # ролик удалили
    assert learn.collect()["updated"] == 0 and len(calls) == 2  # только что спрашивали


def test_instagram_numbers_and_missing_right(net):  # noqa: F811
    a, mode = account("ig"), {"no": False}
    p, gone = post(a), post(a)

    def server(r):
        if mode["no"]:
            return httpx.Response(403, json={"error": {"code": 10, "message": "no permission"}})
        if gone["remote_id"] in r.url.path:
            return httpx.Response(400, json={"error": {"code": 100, "message": "Unsupported get request"}})
        assert r.url.path.endswith("/insights") and "views" in r.url.params["metric"].split(",")
        return httpx.Response(200, json={"data": [{"name": "views", "values": [{"value": 777}]}, {"name": "ig_reels_avg_watch_time", "values": [{"value": 8400}]}]})
    net(server)
    assert learn.collect() == {"updated": 1, "errors": {}} and db.get("posts", p["id"])["views"] == 777 and db.get("posts", p["id"])["watch"] == 8.4
    mode["no"] = True
    r = learn.collect(force=True)
    assert "instagram_manage_insights" in r["errors"]["n"] and "instagram_manage_insights" in learn.report()["errors"]["n"]
    db.update("posts", p["id"], stats_at=0)
    assert learn.collect() == {"updated": 0, "errors": {}}  # после отказа шесть часов не долбимся


def test_tiktok_draft_turns_into_views(net):  # noqa: F811
    a, seen = account("tt"), []
    p = post(a, status="draft_sent")
    db.set_setting("tt_stats", True)

    def server(r):
        seen.append(r.url.path)
        b = json.loads(r.content)
        if r.url.path.endswith("/status/fetch/"):
            assert b == {"publish_id": p["remote_id"]}
            return httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [7300000000000000001]}, "error": {"code": "ok"}})
        assert b == {"filters": {"video_ids": ["7300000000000000001"]}} and "view_count" in r.url.params["fields"]
        return httpx.Response(200, json={"data": {"videos": [{"id": "7300000000000000001", "view_count": 42, "share_url": "https://tiktok.com/x"}]}, "error": {"code": "ok"}})
    net(server)
    learn.collect()
    q = db.get("posts", p["id"])
    assert q["status"] == "published" and q["views"] == 42 and q["url"] == "https://tiktok.com/x"
    db.set_setting("tt_stats", False)
    seen.clear()
    learn.collect(force=True)
    assert seen == []  # без галочки права video.list не трогаем
    assert "video.list" not in tiktok.auth_url("http://x", "s")[0]
    db.set_setting("tt_stats", True)
    assert "video.list" in tiktok.auth_url("http://x", "s")[0]


def test_links_pasted_by_hand():
    v = lambda net_, u: learn.video_id({"platform": net_, "url": u})  # noqa: E731
    assert v("yt", "https://youtube.com/shorts/abcdefghi_1?x=1") == v("yt", "https://youtu.be/abcdefghi_1") == v("yt", "https://www.youtube.com/watch?a=1&v=abcdefghi_1") == "abcdefghi_1"
    assert v("tt", "https://www.tiktok.com/@a/video/7300000000000000001") == "7300000000000000001" and v("ig", "https://instagram.com/reel/x") is None


def test_cover_waits_for_processing(net):  # noqa: F811
    a, state, sent = account("yt"), {"s": "processing"}, []

    def server(r):
        if r.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "v", "processingDetails": {"processingStatus": state["s"]}}]})
        assert r.url.path == "/upload/youtube/v3/thumbnails/set" and r.url.params["videoId"] == "v" and r.headers["content-type"] == "image/jpeg"
        sent.append(r.content)
        return httpx.Response(200, json={})
    net(server)
    assert youtube.set_cover(a, "v", b"jpg") is False and not sent
    state["s"] = "succeeded"
    assert youtube.set_cover(a, "v", b"jpg") and sent == [b"jpg"]
    net(lambda r: httpx.Response(200, json={"items": []}))
    with pytest.raises(PublishError):
        youtube.set_cover(a, "v", b"jpg")


def test_reel_cover_moment(net, data):  # noqa: F811
    p = data / "v.mp4"
    p.write_bytes(b"1" * 1000)
    got = []

    def server(r):
        if r.url.path.endswith("/media"):
            got.append(dict(httpx.QueryParams(r.content.decode())))
        return httpx.Response(200, json={"id": "1", "status_code": "FINISHED", "permalink": "u"})
    net(server)
    instagram.publish(account("ig"), p, {"title": "x", "cover_ms": 4200}, lambda *_: None)
    instagram.publish(account("ig"), p, {"title": "x"}, lambda *_: None)
    assert got[0]["thumb_offset"] == "4200" and "thumb_offset" not in got[1]


# ---------- выводы ----------
def channel(n=12):
    """Канал, у которого со смехом смотрят вчетверо больше."""
    a = account("yt")
    for i in range(n):
        fun = i % 2 == 0
        post(a, (4000 if fun else 1000) + i * 10, why=["смех"] if fun else ["чат"], title=f"Ролик {i}", settings={"layout": "blur"})
    return a


def test_finds_what_works(data):
    channel()
    e = learn.effects()
    laugh = next(x for x in e if x["value"] == "смех")
    assert laugh["up"] and laugh["what"] == "Реакция" and 1.5 < laugh["times"] < 4.5 and laugh["n"] == 6
    assert {x["value"] for x in e} == {"смех", "чат"}  # у остальных признаков различий нет, и мы их не выдумываем
    m = {"start": 0, "end": 25}
    assert learn.bonus({**m, "why": ["смех"]}, {}, e) >= 6 and learn.bonus({**m, "why": ["чат"]}, {}, e) <= -6 and learn.bonus({**m, "why": []}, {}, e) == 0
    t = learn.taste()
    assert "Зашло: «Ролик 10»" in t and "реакция «смех»: лучше" in t
    r = learn.report()
    assert [x["value"] for x in r["effects"]] == ["смех"]  # зеркальный «чат» второй раз не показываем
    assert r["count"] == 12 and r["best"][0]["title"] == "Ролик 10"


def test_does_not_jump_to_conclusions(data):
    channel(6)
    assert learn.effects() == [] and learn.taste() == ""  # роликов мало
    a = account("yt")
    a = db.update("accounts", a["id"], name="другой")
    for i in range(10):  # случайный разброс без закономерности
        post(a, [900, 1100, 1500, 700, 1000, 1300, 800, 1200, 950, 1050][i], why=["крик"] if i in (0, 2, 3, 5, 6) else [])
    assert not any(x["value"] == "крик" for x in learn.effects())


def test_fresh_and_other_accounts_are_fair(data):
    a, b = account("yt"), db.update("accounts", account("yt")["id"], name="большой")
    for _ in range(3):
        post(a, 100), post(b, 100_000)
    post(a, 5, age=1)
    rows = learn.results()
    assert len(rows) == 6 and all(abs(r["x"]) < .01 for r in rows)  # каждый сравнивается со своим аккаунтом


def test_taste_changes_the_order(api, src):  # noqa: F811
    channel()
    s = db.get("sources", src["id"])
    before = tasks.find(src["id"], 30, 3, 5, 8)
    assert "taste" not in before[0]
    import numpy as np
    p = np.zeros((200, 2), np.float32)
    p[int(before[0]["start"] / .48): int(before[0]["end"] / .48)] = [.9, 0]
    np.save(tasks.src_dir(s["id"]) / "sounds.npy", p)
    m = next(x for x in tasks.find(src["id"], 30, 3, 5, 8) if "смех" in x["why"])
    assert m["taste"] > 0 and m["score"] <= 100


def test_views_api(api, src):  # noqa: F811
    assert api.post("/api/learn/refresh").status_code == 400
    r = ok(api.get("/api/learn"))
    assert r["count"] == 0 and r["effects"] == [] and r["need"] == 8
