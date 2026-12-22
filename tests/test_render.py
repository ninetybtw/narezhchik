import shutil

import pytest

from app import captions, media, render
from tests.conftest import mean_db


def go(samples, data, file=None, src="src.mp4", start=10, end=20, chunks=(), **settings):
    info = media.probe(samples / src)
    source = {"width": info["width"], "height": info["height"], "has_audio": bool(info["acodec"])}
    b = None
    if file:
        i = media.probe(samples / file)
        b = {"id": "x", "kind": "image" if file.endswith("png") else "video", "width": i["width"], "height": i["height"],
             "duration": i["duration"], "vcodec": i["vcodec"], "alpha": i["alpha"], "has_audio": bool(i["acodec"])}
    out = data / "clips" / "o.mp4"
    clip = {"start": start, "end": end, "settings": render.merge({**render.DEFAULTS, "loud": False}, settings)}
    render.render(clip, source, samples / src, b, samples / file if file else None, list(chunks), out)
    r = media.probe(out)
    assert (r["width"], r["height"], r["vcodec"], r["acodec"]) == (1080, 1920, "h264", "aac")
    assert abs(r["duration"] - render.out_duration(clip)) < 0.15
    assert [p.name for p in out.parent.iterdir()] == ["o.mp4"]  # временные файлы убраны
    return out


def red(c):
    return c[0] > 150 and c[1] < 90 and c[2] < 90


def test_image_banner_full(samples, data, pixel):
    out = go(samples, data, "ban.png", banner={"id": "x", "x": .1, "y": .5, "w": .8}, end=14)
    assert red(pixel(out, 0, .5, .55)) and red(pixel(out, 3.5, .5, .55)) and not red(pixel(out, 1, .5, .4))


def test_video_banner_middle_chroma_and_ducking(samples, data, pixel):
    out = go(samples, data, "green.mp4", start=13, end=19, layout="crop",
             banner={"id": "x", "mode": "middle", "x": 0, "y": .3, "w": 1, "chroma": True, "volume": 0})
    mid = .3 + .5 * (9 / 16) * (9 / 16)
    assert not red(pixel(out, 1, .5, mid)) and red(pixel(out, 3, .5, mid)) and not red(pixel(out, 5.5, .5, mid))
    g = pixel(out, 3, .05, mid)
    assert g[1] < 90 and g[2] > 120, g  # зелёный вырезан, виден синий исходник
    assert mean_db(out, 2.3, 3.7) < mean_db(out, 1.2, 1.8) - 8  # игра тише, пока говорит баннер


def test_banner_sound_audible(samples, data):
    out = go(samples, data, "green.mp4", src="mute.mp4", start=0, end=6, banner={"id": "x", "mode": "once", "at": 3})
    assert mean_db(out, 3.3, 4.7) > mean_db(out, .5, 2.5) + 20


def test_split_speed_captions_60fps(samples, data, pixel):
    ch = captions.group([{"s": 11, "e": 13, "w": "Привет"}, {"s": 13, "e": 15, "w": "мир"}])
    out = go(samples, data, layout="split", speed=1.25, fps=60, chunks=ch, start=10, end=16,
             captions={"on": True, "size": 160, "style": "box", "box_color": "#ff0000", "color": "#ff0000", "y": .5},
             hook={"text": "ХУК"})
    assert red(pixel(out, 2, .5, .5)) and not red(pixel(out, .3, .5, .5))
    assert media.probe(out)["fps"] == 60


@pytest.mark.parametrize("layout,zoom", [("blur", 2.5), ("crop", 1)])
def test_vertical_mute_source(samples, data, layout, zoom):
    go(samples, data, src="mute.mp4", start=0, end=2, layout=layout, zoom=zoom)


def test_cancel_and_error(samples, data):
    out = data / "clips" / "o.mp4"
    clip = {"start": 0, "end": 20, "settings": {}}
    source = {"width": 640, "height": 360, "has_audio": True}
    with pytest.raises(media.Cancelled):
        render.render(clip, source, samples / "src.mp4", None, None, [], out, cancelled=lambda: True)
    shutil.copy(samples / "ban.png", data / "junk.mp4")
    (data / "junk.mp4").write_bytes(b"junk")
    with pytest.raises(media.MediaError):
        render.render(clip, source, data / "junk.mp4", None, None, [], out)
    assert list(out.parent.iterdir()) == []
