"""Качество, фирменный стиль, движение баннера, новые залипалки — на настоящем ffmpeg."""
import io
import subprocess

import cv2
import numpy as np
import pytest

from app import banners, brand, captions, config, db, fon, media, render, tasks
from tests.test_api import api, drain, ok, src  # noqa: F401

SRC = {"width": 640, "height": 360, "has_audio": True}
BAN = {"kind": "image", "width": 900, "height": 400, "duration": 0, "has_audio": False}
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


@pytest.fixture
def go(data, samples):
    def run(ban=None, end=4, logo=None, cover=None, chunks=(), fon_path=None, square=False, **settings):
        out = config.CLIPS / f"{len(list(config.CLIPS.glob('*.mp4')))}.mp4"
        clip = {"start": 0, "end": end, "settings": render.merge({**render.DEFAULTS, "layout": "crop"}, settings)}
        render.render(clip, SRC, samples / "src.mp4", ban, samples / "ban.png" if ban else None, list(chunks), out, logo=logo, fon_path=fon_path, fon_square=square, cover=cover)
        assert sorted(p.suffix for p in config.CLIPS.iterdir() if p.stem.startswith(out.stem)) == [".mp4"]  # временное убрано
        return out
    return run


def shot(path, t):
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(1920, 1080, 3).astype(int)


def red(a):
    return (a[..., 0] > 180) & (a[..., 1] < 80) & (a[..., 2] < 80)


def span(mask, axis):
    x = np.flatnonzero(mask.any(axis))
    return (int(x[0]), int(x[-1])) if len(x) else None


# ---------- цвет и качество ----------
def test_grade_matches_the_matrix(go):
    base = shot(go(), 1)[900, 500]
    for name in ("juice", "warm", "bw"):
        got = shot(go(look={"grade": name, "power": .5}), 1)[900, 500]
        want = np.clip(brand.grade({"grade": name, "power": .5}) @ np.array([*base / 255, 1]), 0, 1) * 255
        assert np.abs(got - want).max() < 7, (name, got, want)
    assert brand.grade({"grade": None}) is None and brand.grade({"grade": "нет"}) is None


def test_hd_without_color_mark(go, tmp_path):
    """Одна и та же запись с пометкой BT.709 и без неё должна выйти одного цвета."""
    out = []
    for mark in ("bt709", None):
        p = tmp_path / f"{mark}.mp4"
        subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=0xfc8a6c:s=1280x720:r=30:d=2", "-vf",
                        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" + ("" if mark else ",setparams=colorspace=unknown"), *(["-colorspace", mark] if mark else []), "-c:v", "libx264", str(p)], check=True)
        f = config.CLIPS / f"{mark}.mp4"
        render.render({"start": 0, "end": 1.5, "settings": {**render.DEFAULTS, "layout": "crop"}}, {**SRC, "has_audio": False}, p, None, None, [], f)
        out.append(shot(f, .5)[900, 500])
    assert media.color_fix(tmp_path / "None.mp4") and not media.color_fix(tmp_path / "bt709.mp4")
    assert np.abs(out[0] - out[1]).max() <= 2 and np.abs(out[0] - [0xfc, 0x8a, 0x6c]).max() < 6, out


def test_cube_is_red_first():
    rows = brand.cube(np.eye(3, 4), 3).splitlines()
    assert rows[0] == "LUT_3D_SIZE 3" and rows[2].split()[0] == "0.50000" and len(rows) == 28


def test_quality_modes_and_source_size(go, api):  # noqa: F811
    go(look={"sharp": .5, "clean": True})
    n, b = render.encoder(), render.encoder(True)
    assert n != b and ("30M" in b or "20M" in b)
    assert tasks.sorting(1080) == ["res:1080", "fps", "vcodec:h264", "acodec:m4a"] and "vcodec:h264" not in tasks.sorting(2160)
    r = ok(api.post("/api/settings", json={"quality": "best", "source_res": "2160"}))
    assert r["quality"] == "best" and r["source_res"] == 2160
    ok(api.post("/api/settings", json={"quality": "zz", "source_res": 7}))
    assert db.setting("quality") == "best" and db.setting("source_res") == 2160


def test_format_choice_by_real_ytdlp():
    """Вертикальное видео 1080×1920 не должно ужиматься, а 4K берётся, только если попросили."""
    import yt_dlp

    def best(res, sizes):
        fs = [{"format_id": f"{w}x{h}{c[:3]}", "url": "http://x/v", "ext": "mp4", "width": w, "height": h, "fps": 30, "vcodec": c, "acodec": "none", "protocol": "https"} for w, h, c in sizes]
        fs.append({"format_id": "a", "url": "http://x/a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "protocol": "https"})
        with yt_dlp.YoutubeDL({"quiet": True, "format": "bv*+ba/b", "format_sort": tasks.sorting(res), "simulate": True}) as y:
            return y.process_ie_result({"id": "1", "title": "t", "extractor": "x", "extractor_key": "X", "formats": fs}, download=False)["format_id"].split("+")[0]
    wide = [(1280, 720, "avc1.1"), (1920, 1080, "avc1.1"), (1920, 1080, "vp9"), (2560, 1440, "vp9"), (3840, 2160, "vp9")]
    assert best(1080, wide) == "1920x1080avc" and best(1440, wide) == "2560x1440vp9" and best(2160, wide) == "3840x2160vp9"
    assert best(1080, [(608, 1080, "avc1.1"), (1080, 1920, "avc1.1")]) == "1080x1920avc" and best(2160, wide[:2]) == "1920x1080avc"


# ---------- логотип, подпись, концовка ----------
def test_logo_tag_and_outro(go, samples):
    raw = config.LOGOS / "x.png"
    raw.write_bytes((samples / "ban.png").read_bytes())
    x = brand.add_logo(raw, "Л")
    clip = {"start": 0, "end": 6, "settings": render.merge({**render.DEFAULTS, "layout": "crop"}, {
        "logo": {"id": x["id"], "x": .1, "y": .1, "w": .3, "opacity": 1}, "tag": {"text": "@канал {\\b1}", "y": .8, "opacity": 1},
        "outro": {"text": "Подпишись", "dur": 2, "y": .4, "box_color": "#00aa00"}})}
    f = config.CLIPS / "z.mp4"
    render.render(clip, SRC, samples / "src.mp4", None, None, [], f, logo=brand.logo_file(x["id"]))
    a, b = shot(f, 1), shot(f, 5)
    r = red(a)
    assert abs(span(r, 0)[0] - 108) < 4 and abs(span(r, 0)[1] - 432) < 4 and abs(span(r, 1)[0] - 192) < 4
    white = lambda im, y: (im[int(y * 1920) - 40:int(y * 1920) + 40].min(-1) > 200).sum()  # noqa: E731
    assert white(a, .8) > 300 and white(b, .8) > 300  # подпись висит весь ролик
    green = lambda im: ((im[700:840, :, 1] > 130) & (im[700:840, :, 0] < 60)).sum()  # noqa: E731
    assert green(a) == 0 and green(b) > 5000


def test_text_keeps_brand_colors(go):
    for c in ("#e0312d", "#ffd700", "#2a7fff"):
        a = shot(go(end=2, hook={"text": "ШШШ", "style": "box", "size": 200, "color": c, "box_color": c, "y": .5}), 1)[960, 540]
        want = [int(c[i:i + 2], 16) for i in (1, 3, 5)]
        assert np.abs(a - want).max() < 10, (c, a)
    assert render.true_colors("Style: A,&H00FFFFFF,&H80000000\nDialogue: &HFF0000 {\\alpha&H33&}") == "Style: A,&H00FFFFFF,&H80000000\nDialogue: &HFF0000 {\\alpha&H33&}"


def test_word_by_word_and_entrances():
    ch = [{"s": 0, "e": 2, "words": [{"s": 0, "w": "раз"}, {"s": 1, "w": "два"}]}]
    t = captions.ass(ch, {"on": True, "style": "word", "anim": "pop", "y": .5}, {"text": "Х", "anim": "rise", "y": .1}, 5)
    rows = [x for x in t.splitlines() if x.startswith("Dialogue")]
    assert len(rows) == 3 and rows[0].endswith("раз") and rows[1].endswith("два") and all("fscx70" in x for x in rows[:2]) and "\\move(540,242,540,192" in rows[2]
    k = captions.ass(ch, {"on": True, "style": "karaoke", "anim": "pop", "y": .5}, {}, 5)
    assert k.count("fscx70") == 1 and "\\r" not in k  # строка выпрыгивает один раз, а не на каждом слове


# ---------- свой шрифт ----------
def test_own_font(go, api):  # noqa: F811
    data = open(FONT, "rb").read()
    f = ok(api.put("/api/fonts/upload?name=Мой.ttf", content=data))
    assert f["name"] == "Мой" and .5 < f["k"] < 1.2 and .5 < f["a"] < 1
    from fontTools.ttLib import TTFont
    t = TTFont(io.BytesIO(api.get(f"/media/font/{f['id']}").content))
    assert t["name"].getDebugName(1) == brand.family(f["id"]) == f"Narezchik {f['id']}"
    width = lambda font: span(shot(go(hook={"text": "Широкая", "font": font, "size": 120, "style": "bold", "color": "#ffffff", "y": .5}), 1).min(-1) > 200, 0)  # noqa: E731
    a, b, c = width(f["id"]), width("montserrat"), width("нет такого")
    assert b == c and abs((a[1] - a[0]) - (b[1] - b[0])) > 12  # свой шрифт правда применился
    adv = t["hmtx"].metrics
    want = sum(adv[t.getBestCmap()[ord(ch)]][0] for ch in "Широкая") / t["head"].unitsPerEm * 120 * f["k"]
    assert abs((a[1] - a[0]) - want) < 22  # размер, по которому рисует предпросмотр
    assert api.put("/api/fonts/upload?name=x.ttf", content=b"junk" * 100).status_code == 400
    assert api.put("/api/fonts/upload?name=x.woff", content=data).status_code == 400
    ok(api.delete(f"/api/fonts/{f['id']}"))
    assert brand.family(f["id"]) == "Montserrat ExtraBold"


def test_variable_font_becomes_bold(data):
    f = brand.add_font((config.FONTS / "Rubik-Variable.ttf").read_bytes(), "Р")
    from fontTools.ttLib import TTFont
    assert "fvar" not in TTFont(config.OWN_FONTS / f["file"]) and brand.fonts_dir() == config.OWN_FONTS
    assert len(list(config.OWN_FONTS.iterdir())) == 4


# ---------- баннер ----------
B = {"id": "b", "mode": "once", "at": 1, "dur": 2, "x": .25, "y": .4, "w": .5}


def test_banner_slides_and_pops(go):
    f = go(BAN, banner={**B, "enter": "left"})
    early, mid = red(shot(f, 1.1)), red(shot(f, 2))
    assert span(mid, 0)[0] == pytest.approx(270, abs=4) and span(mid, 0)[1] == pytest.approx(809, abs=4)
    assert span(early, 0)[1] < 760 and span(early, 0)[0] < 230
    p = go(BAN, banner={**B, "enter": "pop"})
    small, full = red(shot(p, 1.04)).sum(), red(shot(p, 2)).sum()
    assert 0 < small < .6 * full and abs(full - mid.sum()) < .02 * full
    assert not red(shot(p, 3.2)).any() and not red(shot(p, .8)).any()


def test_banner_moves_when_asked(go):
    f = go(BAN, banner={**B, "mode": "full", "idle": "breathe"})
    w = [np.ptp(span(red(shot(f, t)), 0)) for t in (.45, 1.35)]
    assert w[0] - w[1] > 24
    f = go(BAN, banner={**B, "mode": "full", "idle": "sway"})
    y = [span(red(shot(f, t)), 1)[0] for t in (.55, 1.65)]
    assert 18 < y[0] - y[1] < 28


def test_round_corners_and_frame(go):
    f = go(BAN, banner={**B, "mode": "full", "radius": .3, "border": 12, "border_color": "#00ff00"})
    a = shot(f, 1)
    x, y, w, h = 270, 768, 540, 240
    assert a[y + 4, x + 4][2] > 180 and a[y + 4, x + 4][0] < 60  # угол срезан, виден синий исходник
    assert a[y + h // 2, x + 5][1] > 200 and a[y + 5, x + w // 2][1] > 200 and red(a[y + h // 2, x + w // 2])
    st = {"banner": {"radius": .5}}
    assert tasks.solid_of({**BAN, "file": "нет.png"}, st)[0] == pytest.approx(1 - .2146 * 400 / 900, abs=.001)
    assert banners.frame({}, 100, 50) == (None, None)


def test_everything_at_once(go, data, samples):
    """Все новые настройки сразу и мат в субтитрах: они не должны мешать друг другу."""
    raw = config.LOGOS / "x.png"
    raw.write_bytes((samples / "ban.png").read_bytes())
    x = brand.add_logo(raw, "Л")
    ch = [{"s": 0, "e": 3, "text": "вот блять", "words": [{"s": 0, "e": 1, "w": "вот"}, {"s": 1, "e": 3, "w": "блять"}]}]
    cover = data / "cover.jpg"
    cover.write_bytes(cv2.imencode(".jpg", np.full((1920, 1080, 3), 255, np.uint8))[1].tobytes())
    for mode in ("once", "pause", "every", "full"):
        f = go(cover=cover, ban=BAN, end=5, logo=brand.logo_file(x["id"]), chunks=ch, banner={**B, "mode": mode, "enter": "pop", "idle": "shake", "radius": .2, "border": 6, "chroma": True, "opacity": .9, "stop": "blur"},
               look={"grade": "film", "sharp": .3, "clean": True}, captions={"on": True, "style": "word", "anim": "pop"}, hook={"text": "Да *вот*", "anim": "rise"},
               tag={"text": "@я"}, outro={"text": "Конец"}, bar={"on": True})
        assert red(shot(f, 4 if mode == "pause" else 2.2)).any()
        assert shot(f, media.probe(f)["duration"] - .15).min() > 200  # обложка в конце


def test_repeat_every_n_seconds():
    w = lambda d, **k: banners.windows({"mode": "every", "dur": 3, "gap": 10, "at": 2, **k}, d, BAN)  # noqa: E731
    assert w(30) == [(2, 5), (12, 15), (22, 25)] and w(4) == [(1, 4)] and w(2) == [(0, 2)]
    assert w(20, gap=1) == [(2, 5), (6, 9), (10, 13), (14, 17)]


# ---------- залипалки ----------
@pytest.mark.parametrize("mode", ["mayatniki", "dugi", "plinko"])
def test_new_loops_move_and_repeat(mode):
    a, b = list(fon.frames(mode, 5, 1)), next(fon.frames(mode, 5, 1))
    assert a[0].shape == (fon.H, fon.W, 3) and (a[0] == b).all() and np.abs(a[0].astype(int) - a[-1]).mean() > .3
    sc = fon.SCENES[mode](3)
    for _ in range(90 * 60):
        sc.tick(1 / 60)
        assert all(-30 <= sc.cx + q["x"] <= fon.W + 30 for q in sc.balls)


def test_whole_frame_with_loop_below(go, tmp_path):
    p = tmp_path / "f.mp4"
    subprocess.run([config.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=1080x1056:r=30:d=1", "-f", "lavfi", "-i", "color=white:s=1080x1056:r=30:d=9",
                    "-filter_complex", "[0][1]concat", "-pix_fmt", "yuv420p", str(p)], check=True)
    f = go(layout="fon", split={"ratio": .3, "face": [0, 0, .05, .05]}, fon={"id": "f", "top": "full", "speed": 1}, fon_path=p, square=True)
    a = shot(f, .5)
    assert a[300, 500][2] > 180 and red(a[1200, 500])
    f = go(layout="fon", split={"ratio": .3}, fon={"id": "f", "top": "full", "speed": 2}, fon_path=p, square=True)
    assert shot(f, .8)[1200, 500].min() > 200  # вдвое быстрее: красная секунда уже прошла


# ---------- фирменный стиль целиком ----------
def test_brand_dresses_new_clips(api, src, samples):  # noqa: F811
    x = ok(api.put("/api/logos/upload?name=l.png", content=(samples / "ban.png").read_bytes()))
    b = ok(api.post("/api/brands", json={"name": "Канал", "settings": {"logo": {"id": x["id"]}, "tag": {"text": "@я"}, "look": {"grade": "kino", "sharp": 1}, "layout": "cam",
                                                                      "captions": {"accent": "#123456", "on": True, "y": .1}, "speed": 2}}))
    assert b["settings"]["captions"]["accent"] == "#123456" and not {"on", "y"} & set(b["settings"]["captions"]) and "layout" not in b["settings"] and "sharp" not in b["settings"]["look"]
    cs = ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 4}, {"start": 5, "end": 8}], "vary": True, "settings": {"captions": {"on": True, "accent": "#ffffff"}}}))
    for c in cs:
        st = c["settings"]
        assert st["logo"]["id"] == x["id"] and st["tag"]["text"] == "@я" and st["captions"]["accent"] == "#123456" and st["captions"]["on"] and st["layout"] == "blur"
    assert api.delete(f"/api/logos/{x['id']}").status_code == 409
    ok(api.post("/api/render", json={"ids": [cs[0]["id"]]}))
    drain()
    assert db.get("clips", cs[0]["id"])["status"] == "done", db.get("clips", cs[0]["id"])["error"]
    same = ok(api.post("/api/brands", json={"name": "Канал", "settings": {}}))
    assert same["id"] == b["id"] and len(ok(api.get("/api/brands"))) == 1
    assert not ok(api.patch(f"/api/brands/{b['id']}", json={"default": False}))[0]["default"]
    assert ok(api.post(f"/api/sources/{src['id']}/clips", json={"moments": [{"start": 1, "end": 4}]}))[0]["settings"]["tag"]["text"] == ""
    ok(api.delete(f"/api/brands/{b['id']}"))
    ok(api.delete(f"/api/logos/{x['id']}"))
    ok(api.patch(f"/api/clips/{cs[0]['id']}", json={"start": 2}))
    ok(api.post("/api/render", json={"ids": [cs[0]["id"]]}))
    drain()
    assert "Логотип удалён" in db.get("clips", cs[0]["id"])["error"]


def test_banner_remembers_its_look(api, samples):  # noqa: F811
    b = ok(api.put("/api/banners/upload?name=b.png", content=(samples / "ban.png").read_bytes()))
    r = ok(api.patch(f"/api/banners/{b['id']}", json={"look": {"w": .7, "enter": "pop", "id": "x", "zz": 1}}))
    assert r["look"] == {"w": .7, "enter": "pop"} and r["name"] == "b"
    assert ok(api.patch(f"/api/banners/{b['id']}", json={"look": None}))["look"] is None and ok(api.patch(f"/api/banners/{b['id']}", json={"name": "н"}))["name"] == "н"


def test_draw_every_kind_at_once(api):  # noqa: F811
    ok(api.post("/api/fons", json={"mode": "all", "duration": 20}))
    assert {f["mode"] for f in db.all("fons")} == set(fon.MODES) and api.post("/api/fons", json={"mode": "zz"}).status_code == 400
