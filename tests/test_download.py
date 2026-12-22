import subprocess

import pytest

from app import config, db, media, tasks
from tests import flaky
from tests.test_api import api, drain, ok  # noqa: F401


class Ctx:
    def __init__(self):
        self.messages = []

    def cancelled(self):
        return False

    def progress(self, value, message=None):
        self.messages.append(message)


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    p = tmp_path_factory.mktemp("big") / "v.mp4"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=20", "-f", "lavfi",
                    "-i", "sine=d=20", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac",
                    "-movflags", "+faststart", str(p)], check=True)
    return p.read_bytes()


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    monkeypatch.setattr(tasks, "SOCKET_TIMEOUT", 1)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")


def test_full_download_resumes_after_stalls(big, tmp_path):
    s, url, log = flaky.serve(big, stalls=2, hang=3)
    ctx = Ctx()
    path, _ = tasks.download(url, tmp_path, ctx)
    assert path.read_bytes() == big and s.left == 0
    assert any(a > 0 for a in log)  # продолжил, а не начал сначала
    assert any(m and "прервалась" in m for m in ctx.messages)


def test_part_download_survives_stall(big, tmp_path):
    s, url, _ = flaky.serve(big, stalls=1, hang=3)
    path, _ = tasks.download(url, tmp_path, Ctx(), 5, 12)
    assert s.left == 0 and abs(media.probe(path)["duration"] - 7) < 1.5


def test_dead_server_gives_clear_error_and_retry_works(api, big, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tasks, "RETRIES", 0)
    s, url, log = flaky.serve(big, stalls=2, hang=3)  # первый зависший запрос — разведка ссылки
    src = ok(api.post("/api/sources/url", json={"url": url, "transcribe": False}))
    drain()
    d = db.get("sources", src["id"])
    assert d["status"] == "error" and "Повторить" in d["error"]
    ok(api.post(f"/api/sources/{src['id']}/retry"))
    assert api.post(f"/api/sources/{src['id']}/retry").status_code == 409
    drain()
    assert db.get("sources", src["id"])["status"] == "ready" and log[-1] > 0
