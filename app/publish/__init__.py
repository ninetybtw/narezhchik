"""Публикация через официальные API площадок."""
from . import instagram, tiktok, youtube
from .common import PublishError

PLATFORMS = {"yt": youtube, "ig": instagram, "tt": tiktok}
__all__ = ["PLATFORMS", "PublishError"]
