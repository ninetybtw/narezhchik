"""Пути, порт и поиск ffmpeg."""
import os
import shutil
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("NAREZCHIK_DATA") or ROOT.parent / "data").resolve()
STATIC = ROOT / "static"
FONTS = STATIC / "fonts"
HOST = os.environ.get("NAREZCHIK_HOST", "127.0.0.1")
PORT = int(os.environ.get("NAREZCHIK_PORT", "8765"))
PASSWORD = os.environ.get("NAREZCHIK_PASSWORD", "")

SOURCES = DATA / "sources"
BANNERS = DATA / "banners"
CLIPS = DATA / "clips"
MODELS = DATA / "models"

OUT_W, OUT_H = 1080, 1920


def ensure_dirs() -> None:
    for d in (DATA, SOURCES, BANNERS, CLIPS, MODELS):
        d.mkdir(parents=True, exist_ok=True)


@lru_cache
def ffmpeg() -> str:
    """Системный ffmpeg, а если его нет — тот, что ставится вместе с pip-пакетом."""
    found = os.environ.get("NAREZCHIK_FFMPEG") or shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()
