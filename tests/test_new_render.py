"""Баннер-пауза, запикивание, закрытая реклама, раскладки — на настоящем ffmpeg."""
import subprocess

import numpy as np
import pytest

from app import config, media, render
from tests.conftest import mean_db
from tests.test_render import red

SRC = {"width": 640, "height": 360, "has_audio": True}
BAN = {"id": "x", "kind": "video", "width": 640, "height": 360, "duration": 2.0, "vcodec": "h264", "alpha": False, "has_audio": True}


@pytest.fixture(scope="module")
def tone(tmp_path_factory):
    """Синий кадр, с 5-й секунды — жёлтый; ровный тон 300 Гц; красный квадрат «рекламы» в правом верхнем углу."""
    p = tmp_path_factory.mktemp("t") / "t.mp4"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=640x360:r=30:d=12,drawbox=0:0:640:360:yellow:fill:"
                    "enable='gte(t,5)',drawbox=480:20:120:80:red:fill", "-f", "lavfi", "-i", "sine=300:d=12", "-c:v", "libx264", "-preset",
                    "ultrafast", "-c:a", "aac", str(p)], check=True)
    return p


def go(data, src, ban=None, file=None, words=(), chunks=(), fon=None, start=0, end=10, source=SRC, **st):
    out = data / "clips" / "o.mp4"
    clip = {"start": start, "end": end, "settings": render.merge({**render.DEFAULTS, "loud": False}, st)}
    clean = render.render(clip, source, src, ban, file, list(chunks), out, words=list(words), fon_path=fon)
    assert not [p.name for p in out.parent.iterdir() if "part" in p.name or p.suffix == ".ass"]
    return out, clean


def yellow(c):
    return c[0] > 150 and c[1] > 130 and c[2] < 100


def hz(path, a, b):
    """Преобладающая частота на отрезке."""
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", str(path), "-ac", "1", "-ar", "8000", "-f",
                          "s16le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(raw, np.int16).astype(float)
    return np.fft.rfftfreq(len(x), 1 / 8000)[np.abs(np.fft.rfft(x)).argmax()]


def test_pause_freezes_picture_and_shifts_the_rest(data, tone, samples, pixel):
    chunk = [{"s": 4.5, "e": 5.5, "text": "раз два", "words": [{"s": 4.5, "e": 4.9, "w": "раз"}, {"s": 5.0, "e": 5.5, "w": "два"}]}]
    out, _ = go(data, tone, BAN, samples / "green.mp4", chunks=chunk, layout="crop",
                captions={"on": True, "style": "box", "box_color": "#ff0000", "color": "#ff0000", "size": 200, "y": .85},
                banner={"id": "x", "mode": "pause", "auto": False, "at": 4.8, "x": 0, "y": .3, "w": 1, "stop": "none"})
    assert abs(media.probe(out)["duration"] - 12) < 0.1
    mid = .3 + .5 * (9 / 16) ** 2
    assert red(pixel(out, 5.8, .5, mid)) and not red(pixel(out, 4.5, .5, mid)) and not red(pixel(out, 7, .5, mid))
    # сцена меняется на 5-й секунде исходника: с паузой в 2 секунды это 7-я секунда ролика
    assert not yellow(pixel(out, 6.9, .5, .1)) and yellow(pixel(out, 7.15, .5, .1))
    assert red(pixel(out, 4.7, .5, .85)) and not red(pixel(out, 5.8, .5, .85)) and red(pixel(out, 7.2, .5, .85))
    assert abs(hz(out, 1, 4) - 300) < 5 and abs(hz(out, 5, 6.6) - 900) < 5 and abs(hz(out, 7.2, 11) - 300) < 5


def test_bleep_makes_second_file(data, tone):
    words = [{"s": 2.0, "e": 2.6, "w": "нормально"}, {"s": 3.0, "e": 3.6, "w": "блять"}]
    out, clean = go(data, tone, words=words)
    assert clean and abs(hz(out, 3.05, 3.55) - 300) < 5
    c = out.with_suffix(".clean.mp4")
    assert abs(hz(c, 3.05, 3.55) - 1000) < 5 and abs(hz(c, 2, 2.6) - 300) < 5 and abs(hz(c, 4, 6) - 300) < 5
    assert abs(media.probe(c)["duration"] - media.probe(out)["duration"]) < 0.05
    out, clean = go(data, tone, words=words, mat={"clean": "always"})
    assert not clean and abs(hz(out, 3.05, 3.55) - 1000) < 5 and not c.exists()
    out, clean = go(data, tone, words=words[:1])
    assert not clean and not c.exists()


def test_bleep_moves_with_speed_and_pause(data, tone, samples):
    clip = {"start": 0, "end": 10, "settings": render.merge(render.DEFAULTS, {
        "speed": 2, "banner": {"id": "x", "mode": "pause", "auto": False, "at": 1, "dur": 2}})}
    w = [{"s": 4.0, "e": 4.6, "w": "пиздец"}]
    _, pause = render.timeline(clip, BAN, w)
    (a, b), = render.beeps(clip, w, pause)
    assert pause == (1, 2) and abs(a - 3.94) < .02 and abs(b - 4.36) < .02


def test_ads_are_blurred(data, tone, pixel):
    out, _ = go(data, tone, end=4, layout="cam", split={"face": [0, 0, 1, 1]})
    x = .5 + (540 / 640 - .5) * (640 * 1920 / 360) / 1080
    assert x > 1  # при показе во весь экран угол обрезан, поэтому берём правую часть кадра
    face = [.6, 0, .4, 1]
    at = lambda f: pixel(f, 1, .5 + ((540 - 384) / 256 - .5) * (256 * 1920 / 360) / 1080, 60 / 360)  # noqa: E731
    out, _ = go(data, tone, end=4, layout="cam", split={"face": face})
    assert red(at(out))
    out, _ = go(data, tone, end=4, layout="cam", split={"face": face}, ads=[[.70, .0, .28, .45]])
    assert not red(at(out))


@pytest.mark.parametrize("pos", ["top", "bottom"])
def test_fon_layout(data, tone, samples, pixel, pos):
    out, _ = go(data, tone, fon=samples / "green.mp4", end=4, layout="fon", split={"face": [0, 0, .5, 1], "ratio": .4, "pos": pos})
    cam, back = (.2, .7) if pos == "top" else (.8, .3)
    assert red(pixel(out, 3.5, .5, back))  # фон короче ролика и зациклен
    c = pixel(out, 1, .5, cam)
    assert c[2] > 180 and c[0] < 80
    assert abs(hz(out, 1, 3) - 300) < 5  # звук фона не слышен


def test_loudness_is_levelled(data, tone):
    quiet, _ = go(data, tone, volume=.05, loud=True)
    assert mean_db(quiet, 3, 9) > -25


def test_brand_colours_survive(data, samples, pixel, tmp_path):
    """Цвет баннера в ролике — тот же, что в файле заказчика."""
    img = tmp_path / "o.png"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=0xFFD400:s=800x800", "-frames:v", "1", str(img)], check=True)
    b = {**BAN, "kind": "image", "width": 800, "height": 800, "duration": 0, "has_audio": False}
    out, _ = go(data, samples / "src.mp4", b, img, end=2, banner={"id": "x", "x": 0, "y": .2, "w": 1})
    c = pixel(out, 1, .5, .4)
    assert all(abs(x - y) <= 8 for x, y in zip(c, (255, 212, 0))), c
    out, _ = go(data, samples / "src.mp4", {**BAN}, samples / "green.mp4", end=2, banner={"id": "x", "x": 0, "y": .2, "w": 1, "chroma": True})
    c = pixel(out, 1, .5, .2 + .5 * (9 / 16) ** 2)
    assert c[0] > 240 and c[1] < 15 and c[2] < 15, c


def test_zoom_bar_and_sound(data, tone, samples, pixel, tmp_path):
    wav = tmp_path / "s.wav"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=2000:d=0.6", str(wav)], check=True)
    clip = {"start": 0, "end": 10, "settings": render.merge({**render.DEFAULTS, "loud": False}, {
        "layout": "cam", "split": {"face": [.6, 0, .4, 1]}, "punch": {"on": True}, "bar": {"on": True, "color": "#ff0000"}, "sfx": {"volume": 1}, "volume": .1})}
    out = data / "clips" / "o.mp4"
    render.render(clip, SRC, tone, None, None, [], out, punches=[2.0], sfx=wav)
    x, y = .5 + ((540 - 384) / 256 - .5) * (256 * 1920 / 360) / 1080, 510 / 1920  # у нижнего края красного квадрата: при увеличении он уезжает вверх
    assert red(pixel(out, 1, x, y)) and not red(pixel(out, 3, x, y)) and red(pixel(out, 5, x, y))
    bar = lambda t, px: red(pixel(out, t, px, .001))  # noqa: E731
    assert bar(5, .3) and not bar(5, .7) and bar(9, .8)
    assert abs(hz(out, 2.05, 2.5) - 2000) < 5 and abs(hz(out, 5, 8) - 300) < 5
    assert abs(media.probe(out)["duration"] - 10) < .1
