import json
import time

import httpx
import pytest

from app import db
from app.publish import PublishError, instagram, tiktok, youtube


@pytest.fixture
def net(monkeypatch):
    """Подменяет сеть: обработчик получает запрос и возвращает ответ, как настоящий API."""
    calls = []

    def install(fn):
        def handle(req):
            req.read()
            calls.append(req)
            return fn(req)
        for m in (youtube, instagram, tiktok):
            monkeypatch.setattr(m, "client", lambda: httpx.Client(transport=httpx.MockTransport(handle)))
        return calls
    for m in (youtube.time, instagram.time):
        monkeypatch.setattr(m, "sleep", lambda *_: None)
    for k in ("google_client_id", "google_client_secret", "tiktok_client_key", "tiktok_client_secret", "fb_app_id", "fb_app_secret"):
        db.set_setting(k, k)
    return install


def account(platform, **tokens):
    return db.insert("accounts", {"platform": platform, "external_id": "77", "name": "n",
                                  "tokens": {"access_token": "old", "refresh_token": "r1", **tokens}})


def video(data, size):
    p = data / "v.mp4"
    p.write_bytes(bytes(i % 251 for i in range(1000)) * (size // 1000))
    return p


def test_youtube_refresh_and_resume(net, data):
    path = video(data, 20_000_000)
    got, state = bytearray(), {"drops": 0}

    def server(r):
        if r.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "new", "expires_in": 3600})
        assert r.headers["authorization"] == "Bearer new"
        if r.method == "POST":
            b = json.loads(r.content)
            assert b["paidProductPlacementDetails"] == {"hasPaidProductPlacement": True}
            assert b["status"]["privacyStatus"] == "private" and b["status"]["publishAt"].endswith("Z")
            assert "<" not in b["snippet"]["title"]
            return httpx.Response(200, headers={"location": "https://up.example/s"})
        cr = r.headers["content-range"]
        if cr.startswith("bytes */"):
            return httpx.Response(308, headers={"range": f"bytes=0-{len(got) - 1}"})
        if len(got) and not state["drops"]:
            state["drops"] = 1
            got.extend(r.content[:1000])  # сервер успел принять часть и оборвал связь
            raise httpx.ReadError("обрыв")
        assert cr.split()[1].split("-")[0] == str(len(got))
        got.extend(r.content)
        if len(got) == 20_000_000:
            return httpx.Response(200, json={"id": "VID"})
        return httpx.Response(308, headers={"range": f"bytes=0-{len(got) - 1}"})
    net(server)
    acc = account("yt", expires_at=1)
    r = youtube.publish(acc, path, {"title": "<b>Т", "privacy": "public", "paid": True, "scheduled_at": time.time() + 9000}, lambda p: None)
    assert r["url"].endswith("/VID") and bytes(got) == path.read_bytes()
    assert db.get("accounts", acc["id"])["tokens"]["refresh_token"] == "r1"


def test_youtube_errors(net, data):
    net(lambda r: httpx.Response(403, json={"error": {"message": "q", "errors": [{"reason": "quotaExceeded"}]}}))
    with pytest.raises(PublishError, match="лимит"):
        youtube.publish(account("yt"), video(data, 1000), {"title": "a", "privacy": "public"}, lambda p: None)


def test_instagram_flow_and_lost_answer(net, data):
    path, lost = video(data, 50_000), {"on": False}

    def server(r):
        u = str(r.url)
        if "rupload" in u:
            assert r.headers["authorization"] == "OAuth old" and r.headers["file_size"] == "50000" and len(r.content) == 50_000
            return httpx.Response(200, json={"success": True})
        if u.endswith("/77/media"):
            assert b"upload_type=resumable" in r.content
            return httpx.Response(200, json={"id": "BOX"})
        if u.endswith("/media_publish"):
            if lost["on"]:
                lost["done"] = True
                raise httpx.ReadTimeout("x")
            return httpx.Response(200, json={"id": "MID"})
        if "/BOX" in u:
            return httpx.Response(200, json={"status_code": "PUBLISHED" if lost.get("done") else "FINISHED"})
        return httpx.Response(200, json={"permalink": "https://ig/p"})
    net(server)
    post = {"title": "Т", "description": "О"}
    assert instagram.publish(account("ig"), path, post, lambda p: None)["url"] == "https://ig/p"
    lost["on"] = True
    assert instagram.publish(account("ig"), path, post, lambda p: None)["status"] == "published"


def test_instagram_connect(net):
    def server(r):
        if "oauth/access_token" in str(r.url):
            return httpx.Response(200, json={"access_token": "LONG"})
        return httpx.Response(200, json={"data": [{"name": "без инсты", "access_token": "p0"}, {
            "name": "p", "access_token": "PAGE", "instagram_business_account": {"id": "9", "username": "me"}}]})
    net(server)
    assert instagram.connect_token(" t ") == [{"platform": "ig", "external_id": "9", "name": "me", "tokens": {"access_token": "PAGE"}}]


def test_tiktok_draft_chunks_and_rotation(net, data):
    path = video(data, 70_000_000)
    got = bytearray()

    def server(r):
        u = str(r.url)
        if "oauth/token" in u:
            return httpx.Response(200, json={"access_token": "new", "refresh_token": "r2", "expires_in": 7200, "open_id": "o"})
        if "init" in u:
            s = json.loads(r.content)["source_info"]
            assert s["total_chunk_count"] == s["video_size"] // s["chunk_size"] == 2
            return httpx.Response(200, json={"data": {"publish_id": "P", "upload_url": "https://up.example/x?a=1"}, "error": {"code": "ok"}})
        if r.method == "PUT":
            got.extend(r.content)
            return httpx.Response(201 if len(got) == 70_000_000 else 206)
        return httpx.Response(200, json={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}})
    net(server)
    acc = account("tt", expires_at=1)
    assert tiktok.publish(acc, path, {}, lambda p: None)["status"] == "draft_sent"
    assert bytes(got) == path.read_bytes() and db.get("accounts", acc["id"])["tokens"]["refresh_token"] == "r2"


def test_tiktok_known_error(net, data):
    net(lambda r: httpx.Response(403, json={"error": {"code": "spam_risk_too_many_pending_share", "message": ""}}))
    with pytest.raises(PublishError, match="черновиков"):
        tiktok.publish(account("tt"), video(data, 1000), {}, lambda p: None)


def test_pkce(net):
    import base64, hashlib
    from urllib.parse import parse_qs, urlparse
    for m, enc in ((youtube, lambda d: base64.urlsafe_b64encode(d).rstrip(b"=").decode()), (tiktok, bytes.hex)):
        url, v = m.auth_url("http://127.0.0.1:8765/oauth/x", "S")
        q = parse_qs(urlparse(url).query)
        assert q["code_challenge"] == [enc(hashlib.sha256(v.encode()).digest())] and q["state"] == ["S"]
