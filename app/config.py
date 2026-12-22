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
FONS = DATA / "fons"
SFX = DATA / "sfx"
MUSIC = DATA / "music"
LOGOS = DATA / "logos"
OWN_FONTS = DATA / "fonts"
COVERS = DATA / "covers"
MODELS = DATA / "models"

OUT_W, OUT_H = 1080, 1920


def ensure_dirs() -> None:
    for d in (DATA, SOURCES, BANNERS, CLIPS, FONS, SFX, MUSIC, LOGOS, OWN_FONTS, COVERS, MODELS):
        d.mkdir(parents=True, exist_ok=True)


@lru_cache
def ffmpeg() -> str:
    """Системный ffmpeg, а если его нет — тот, что ставится вместе с pip-пакетом."""
    found = os.environ.get("NAREZCHIK_FFMPEG") or shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg

    return _expose(Path(imageio_ffmpeg.get_ffmpeg_exe()))


def _expose(exe: Path) -> str:
    """Кладёт встроенный ffmpeg в data/bin под обычным именем и добавляет папку в PATH.

    У файла из пакета имя вида ffmpeg-win-x86_64-v7.1.exe, а yt-dlp при скачивании куска
    ищет в PATH именно «ffmpeg» и переданный ему путь не учитывает.
    """
    target = DATA / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not target.exists() or target.stat().st_size != exe.stat().st_size:
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name("part-" + target.name)
        shutil.copy2(exe, part)
        os.replace(part, target)
    os.environ["PATH"] = str(target.parent) + os.pathsep + os.environ.get("PATH", "")
    return str(target)
