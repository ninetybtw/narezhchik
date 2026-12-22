import subprocess

import numpy as np
import pytest

from app import config, db, media, sounds


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """Каждый тест — в своей папке данных. Кавычка и двоеточие в пути проверяют экранирование."""
    d = tmp_path / "da'ta: x"
    for name, sub in (("DATA", ""), ("SOURCES", "sources"), ("BANNERS", "banners"), ("CLIPS", "clips"), ("FONS", "fons"), ("SFX", "sfx"), ("MUSIC", "music"), ("LOGOS", "logos"), ("OWN_FONTS", "fonts"), ("COVERS", "covers"), ("MODELS", "models")):
        monkeypatch.setattr(config, name, d / sub if sub else d)
    db.connect()
    monkeypatch.setattr(sounds, "listen", lambda *_: np.zeros((0, 2), np.float32))  # модель из сети в тестах не нужна
    return d


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")

    def ff(*a):
        subprocess.run([config.ffmpeg(), "-v", "error", "-y", *a], check=True)
    ff("-f", "lavfi", "-i", "color=blue:s=640x360:r=30:d=30", "-f", "lavfi", "-i", "sine=300:d=30", "-af",
       "volume='if(between(t,14,18),1,0.02)':eval=frame", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(d / "src.mp4"))
    ff("-f", "lavfi", "-i", "color=blue:s=360x640:r=30:d=6", "-c:v", "libx264", "-preset", "ultrafast", str(d / "mute.mp4"))
    ff("-f", "lavfi", "-i", "color=0x00ff00:s=640x360:d=2:r=30,drawbox=x=160:y=90:w=320:h=180:color=red:t=fill", "-f", "lavfi",
       "-i", "sine=900:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "green.mp4"))
    ff("-f", "lavfi", "-i", "color=red:s=900x400", "-frames:v", "1", str(d / "ban.png"))
    return d


@pytest.fixture
def pixel():
    def read(path, t, x, y):
        """Цвет точки (доли кадра) в момент t."""
        out = subprocess.run([config.ffmpeg(), "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-vf",
                              f"crop=4:4:iw*{x}:ih*{y},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, check=True).stdout
        return tuple(out[:3])
    return read


def mean_db(path, a, b):
    return float(media.loudness(path)[int(a * 10):int(b * 10)].mean())
