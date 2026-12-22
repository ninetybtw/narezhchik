"""Мини-игры: играют долго, не ломаются и не проигрывают на глазах у зрителя."""
import numpy as np
import pytest

from app import fon, games


def play(mode, seed, sec, each):
    sc = fon.SCENES[mode](seed)
    for i in range(int(sec * 180)):
        sc.tick(1 / 180)
        each(sc)
    return sc


@pytest.mark.parametrize("seed", range(4))
def test_runner_never_crashes(seed):
    def look(s):
        for r in s.rows:
            if abs(r["z"] - s.z - 3) < .3:
                for lane, what in r["at"].items():
                    near = abs(s.x - lane * 1.9) < 1.1
                    assert not (near and what == "wall") and not (near and what == "low" and s.y < .3), (s.z, s.x, s.y, r)
        assert abs(s.x) < 2.5
    assert play("begun", seed, 90, look).z > 1500


@pytest.mark.parametrize("seed", range(3))
def test_snake_does_not_bite_itself(seed):
    top = []

    def look(s):
        b = list(s.body)
        assert s.dead or len(set(b)) == len(b) and all(0 <= x < s.NX and 0 <= y < s.NY for x, y in b)
        top.append(len(b))
    play("zmeyka", seed, 60, look)
    assert max(top) > 60  # доживает до внушительной длины


@pytest.mark.parametrize("seed", range(4))
def test_paddle_keeps_a_ball(seed):
    left = []

    def look(s):
        s.balls = [b for b in s.balls if b["y"] < fon.H + 400]
        left.append(len(s.bricks))
        assert any(b["y"] < fon.H for b in s.balls)
        assert all(0 <= b["x"] <= fon.W for b in s.balls)
    play("bloki", seed, 60, look)
    assert min(left) == 0  # стену добивает


def test_jumper_stays_on_screen_and_climbs():
    def look(s):
        assert 0 < s.b["x"] < fon.W and -60 < s.b["y"] - s.cam < fon.H, (s.b, s.cam)
    assert play("pryzhki", 3, 90, look).n > 60


def test_tower_grows_and_restarts():
    top = []
    play("bashnya", 2, 120, lambda s: top.append(len(s.tower)))
    assert max(top) > 12 and any(b < a for a, b in zip(top, top[1:]))


@pytest.mark.parametrize("mode", games.SCENES)
def test_games_draw_the_same_way_twice(mode):
    a = list(fon.frames(mode, 5, 1.5))
    b = list(fon.frames(mode, 5, .1))
    assert a[0].shape == (fon.H, fon.W, 3) and (a[2] == b[2]).all() and np.abs(a[0].astype(int) - a[-1]).mean() > .3
    assert mode in fon.MODES and set(fon.MODES) == set(fon.SCENES)
