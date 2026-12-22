"""Запись эфира: настоящий Streamlink и ffmpeg на локальном потоке, чат — на локальном IRC."""
import functools
import http.server
import json
import socketserver
import subprocess
import threading
import time

import pytest

from app import config, db, live, notify, tasks
from tests.test_api import api, drain, ok  # noqa: F401


@pytest.fixture(scope="module")
def stream(tmp_path_factory):
    d = tmp_path_factory.mktemp("hls")
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6", "-f", "lavfi", "-i", "sine=d=6", "-c:v", "libx264",
                    "-preset", "ultrafast", "-g", "30", "-c:a", "aac", "-hls_time", "2", "-hls_list_size", "0", str(d / "v.m3u8")], check=True)
    h = functools.partial(type("Q", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *_: None}), directory=str(d))
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"hls://http://127.0.0.1:{s.server_port}/v.m3u8"


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(live, "free_gb", lambda: 500)
    sent = []
    monkeypatch.setattr(notify, "send", lambda t: bool(sent.append(t)) or True)
    return sent


def test_live_is_recorded_joined_and_analysed(api, stream, calm, monkeypatch):  # noqa: F811
    runs = {"n": 0}
    real = live._one_run

    def twice(s, *a):
        """Два подхода — как эфир с обрывом посередине, потом канал ушёл."""
        runs["n"] += 1
        if runs["n"] == 3:
            monkeypatch.setattr(live, "GONE", -1)
            return False
        return real(s, *a)
    monkeypatch.setattr(live, "_one_run", twice)
    monkeypatch.setattr(live.time, "sleep", lambda s, z=time.sleep: z(min(s, 0.2)))
    s = tasks.start_live(stream, "Тест", text=False)
    folder = tasks.src_dir(s["id"])
    (folder / "chat.jsonl").write_text(json.dumps({"t": 1.0, "user": "a", "text": "ахаха"}) + "\n" + json.dumps({"t": 9999, "user": "b", "text": "мимо"}) + '\n{"t": 2, "us')
    drain()
    d = db.get("sources", s["id"])
    assert d["status"] == "ready", d.get("error")
    assert abs(d["duration"] - 12) < 1 and d["chat"] == 1 and [m["text"] for m in tasks.chat_of(s["id"])] == ["ахаха"]
    assert not (folder / "live").exists() and any("готова" in t for t in calm)


def test_offline_channel_is_explained_and_can_retry(api, calm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live, "GONE", -1)
    monkeypatch.setattr(live, "_one_run", lambda *_: False)
    s = tasks.start_live("https://twitch.tv/nobody", "Т")
    monkeypatch.setattr(live, "TwitchChat", lambda *_: type("C", (), {"start": lambda s: 0, "done": threading.Event()})())
    drain()
    assert "не записался" in db.get("sources", s["id"])["error"]
    ok(api.post(f"/api/sources/{s['id']}/retry"))
    assert db.get("sources", s["id"])["status"] == "live"


def test_low_disk_stops_before_start(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live, "free_gb", lambda: 5)
    s = tasks.start_live("https://twitch.tv/x", "Т")
    drain()
    assert "20 ГБ" in db.get("sources", s["id"])["error"]


def test_twitch_chat_reader(tmp_path):
    got = []

    class H(socketserver.StreamRequestHandler):
        def handle(self):
            got.extend([self.rfile.readline(), self.rfile.readline()])
            self.wfile.write(b"PING :tmi\r\n:vasya!v@v.tmi.twitch.tv PRIVMSG #ch :\xd0\xb0\xd1\x85\xd0\xb0\xd1\x85")
            self.wfile.flush()
            time.sleep(.1)  # сообщение приходит двумя кусками
            self.wfile.write("а :D\r\n:srv 353 x :names\r\n".encode())
            got.append(self.rfile.readline())
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = live.TwitchChat("ch", tmp_path / "c.jsonl", time.time() - 100, srv.server_address, tls=False)
    c.start()
    for _ in range(40):
        if (tmp_path / "c.jsonl").exists() and len(got) == 3:
            break
        time.sleep(.1)
    c.done.set()
    m = live.read_chat(tmp_path / "c.jsonl")
    assert m[0]["user"] == "vasya" and m[0]["text"] == "ахаха :D" and 100 <= m[0]["t"] < 105
    assert got[0].startswith(b"NICK justinfan") and got[1] == b"JOIN #ch\r\n" and got[2].startswith(b"PONG")


def test_watch_starts_once_and_respects_manual_stop(api, monkeypatch, calm):  # noqa: F811
    on = {"v": True}
    monkeypatch.setattr(live, "is_live", lambda u: on["v"])
    w = ok(api.post("/api/streamers", json={"name": "Строго", "url": "https://twitch.tv/strogo", "watch": True}))
    tasks.watch_streams()
    tasks.watch_streams()
    (s,) = db.all("sources")
    assert s["status"] == "live" and s["streamer"] == w["id"] and any("вышел в эфир" in t for t in calm)
    assert api.post("/api/sources/url", json={"url": "https://twitch.tv/strogo", "live": True}).status_code == 409
    ok(api.post(f"/api/sources/{s['id']}/stop"))
    db.update("sources", s["id"], status="ready")
    tasks.watch_streams()
    assert len(db.all("sources")) == 1  # остановили руками: тот же эфир заново не пишем
    on["v"] = False
    tasks.watch_streams()
    on["v"] = True
    tasks.watch_streams()
    assert len(db.all("sources")) == 2


def test_watcher_notices_chat_burst(tmp_path, calm):
    s = db.insert("sources", {"title": "Т"})
    w = live.Watcher(s, tmp_path, time.time() - 600)
    msgs = [{"t": i * 10, "user": f"q{i % 3}", "text": "привет"} for i in range(58)] + [{"t": 582 + i * .1, "user": f"u{i}", "text": "ахахах"} for i in range(20)]
    (tmp_path / "chat.jsonl").write_text("\n".join(json.dumps(m) for m in msgs))
    w.look()
    w.look()
    assert len(calm) == 1 and "взрыв чата" in calm[0]


def test_streamlink_answers_for_real(stream):
    assert live.is_live(stream) and not live.is_live("hls://http://127.0.0.1:9/x.m3u8")
    assert live.twitch_login("https://www.twitch.tv/Strogo") == "strogo" and live.twitch_login("https://twitch.tv/videos/12") is None
