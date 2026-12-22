import numpy as np

from app import banners, captions, media, render, rules

IMG = {"id": "b", "kind": "image", "width": 1080, "height": 1080, "duration": 0, "has_audio": False}
VID = {**IMG, "kind": "video", "duration": 4, "has_audio": True}


def st(**k):
    return render.merge(render.DEFAULTS, k)


def bad(settings, dur, banner):
    return [c["text"] for c in rules.check(settings, dur, banner) if c["ok"] is False]


def test_windows():
    w = lambda mode, d, **k: banners.windows({"mode": mode, "dur": 4, **k}, d, VID)  # noqa: E731
    assert w("full", 30) == [(0, 30)]
    assert w("middle", 30) == [(13, 17)]
    assert w("middle", 90) == [(30, 34)]
    assert w("middle", 130) == [(30, 34), (90, 94)]
    assert w("early", 40)[0][0] <= 0.3 * 40
    assert len(w("early", 130)) == 3
    assert w("once", 10, at=99) == [(6, 10)]  # не выходит за конец
    assert banners.windows({"mode": "full"}, 30, None) == []


def test_topskin_rules():
    ok = st(profile="topskin", speed=1.4, banner={"mode": "middle", "x": 0, "y": .3, "w": 1})
    assert bad(ok, 30, VID) == []
    assert any("звука" in t for t in bad(ok, 30, IMG))
    assert any("Площадь" in t for t in bad(render.merge(ok, {"banner": {"w": .5}}), 30, VID))
    assert any("Скорость" in t for t in bad(render.merge(ok, {"speed": 1.5}), 30, VID))
    assert any("Длина" in t for t in bad(ok, 8, VID))
    assert any("посередине" in t for t in bad(render.merge(ok, {"banner": {"mode": "once", "at": 0}}), 30, VID))


def test_playerok_area_counts_only_visible_part():
    b = {**IMG, "height": 660}
    s = st(profile="playerok", banner={"x": 0, "y": .1, "w": .87})
    assert bad(s, 30, b) == [] and banners.visible_area(s["banner"], b) > 1 / 6
    off = render.merge(s, {"banner": {"x": .6}})
    assert any("обрезан" in t for t in bad(off, 30, b)) and any("Площадь" in t for t in bad(off, 30, b))


def test_strogo_forbids_banner():
    assert bad(st(profile="strogo"), 30, None) == []
    assert bad(st(profile="strogo"), 30, IMG)


def words(*ws):
    return [{"s": s, "e": s + .3, "w": w} for s, w in ws]


def test_captions_group_and_edit():
    g = captions.group(words((0, "Ну"), (.4, "привет,"), (.8, "друзья."), (1.2, "Дальше"), (5, "потом")))
    assert [c["text"] for c in g] == ["Ну привет, друзья.", "Дальше", "потом"]
    e = captions.retext(g[0], "Ну приветик, друзья.")
    assert [w["s"] for w in e["words"]] == [0, .4, .8]
    e = captions.retext(g[0], "Раз два")
    assert e["words"][1]["s"] == (g[0]["s"] + g[0]["e"]) / 2
    assert captions.for_clip([captions.retext(g[0], "  ")], 0, 5, 1) == []


def test_ass_time_speed_and_escaping():
    g = captions.group(words((10, "{\\b1}злой"), (10.4, "текст")))
    c = captions.for_clip(g, 10, 20, 2)
    assert c[0]["words"][1]["s"] == 0.2 or abs(c[0]["words"][1]["s"] - .2) < 1e-6
    a = captions.ass(c, {"on": True, "style": "karaoke", "upper": True}, {"text": "Хук\nвторая"}, 5)
    assert "{\\b1}" not in a.lower() and "ЗЛОЙ" in a and "Хук\\Nвторая" in a
    assert captions._time(59.999) == "0:01:00.00"


def test_moments_find_loud_parts_and_respect_limits():
    rng = np.random.default_rng(1)
    d = -45 + rng.normal(0, 1, 6000)
    d[2000:2060] = -8
    d[4500:4560] = -10
    m = media.find_moments(d, 600, None, 5, 20, 40)
    top = sorted(m[:2], key=lambda x: x["start"])
    assert top[0]["start"] < 200 < top[0]["end"] and top[1]["start"] < 450 < top[1]["end"]
    assert all(20 <= x["end"] - x["start"] <= 40.01 and x["end"] <= 600 for x in m)
    s = sorted(m, key=lambda x: x["start"])
    assert all(a["end"] <= b["start"] for a, b in zip(s, s[1:]))


def test_moments_edge_cases():
    assert media.find_moments(np.zeros(0), 0) == []
    assert len(media.find_moments(np.zeros(0), 8, None, 5, 20, 40)) == 1
    m = media.find_moments(np.full(3000, -30.0), 300, words((50, "Смотри!"), (52, "жесть.")), 3)
    assert m[0]["start"] <= 50 < m[0]["end"] and "Смотри!" in m[0]["text"]


def test_audio_parts_cover_everything(samples):
    from app import transcribe
    parts = list(transcribe._parts(samples / "src.mp4", 25))
    assert len(parts) == 2 and parts[0][0] == 0
    assert abs(parts[1][0] - len(parts[0][1]) / transcribe.RATE) < 1e-6
    assert abs(sum(len(p) for _, p in parts) / transcribe.RATE - 30) < 0.2


def test_bundled_ffmpeg_is_visible_to_ytdlp(monkeypatch, tmp_path):
    """Системного ffmpeg нет, а скачивание куска по ссылке всё равно должно его найти."""
    import shutil

    from yt_dlp.downloader.external import FFmpegFD

    from app import config
    monkeypatch.setattr(config, "DATA", tmp_path / "plain")  # двоеточие в PATH — разделитель
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("NAREZCHIK_FFMPEG", raising=False)
    config.ffmpeg.cache_clear()
    try:
        assert shutil.which("ffmpeg") is None
        assert config.ffmpeg().startswith(str(config.DATA)) and FFmpegFD.available()
    finally:
        config.ffmpeg.cache_clear()


def test_silence_is_not_offered():
    d = np.full(1850, -60.0)
    d[520:600] = -12
    d[1500:1560] = -10
    m = media.find_moments(d, 185, None, 10, 20, 45)
    assert len(m) == 2 and all(any(a <= x["end"] and x["start"] <= b for a, b in ((52, 60), (150, 156))) for x in m)
