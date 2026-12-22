"""Фоны-«залипалки» под вебку. Всё рисует наш код, чужие ролики не нужны.

Перенос генератора zalipalka из комплекта «Ферма»: koltsa (шарик пробивает кольца), mozaika (шарики
выбивают мозаику), struny (шарики режут друг другу струны). Свои: mayatniki (волна маятников),
dugi (шарики бегают по дугам каждый в своём темпе), plinko (шарики падают через гвозди в столбики). Один seed всегда даёт один и тот же ролик.
"""
import colorsys
import math
import random
import subprocess

import cv2
import numpy as np

from . import config, media

W, H, FPS, SUB = 1080, 1056, 30, 6
MODES = {"koltsa": "Кольца", "mozaika": "Мозаика", "struny": "Струны", "mayatniki": "Маятники", "dugi": "Дуги", "plinko": "Плинко",
         "begun": "Игра: бегун", "zmeyka": "Игра: змейка", "bloki": "Игра: блоки", "pryzhki": "Игра: прыжки", "bashnya": "Игра: башня"}
# Оттенок от центра к краю (0..1). Диапазон больше 1 - радуга по кругу.
PALETTES = {"ogon": (0.13, 0.0), "led": (0.50, 0.66), "kislota": (0.18, 0.42), "neon": (0.78, 0.95),
            "raduga": (0.0, 0.85), "zakat": (0.95, 1.12), "more": (0.38, 0.58)}
BG = (16, 11, 11)
CIRCLE = np.stack([np.cos(np.linspace(0, 2 * math.pi, 361)), np.sin(np.linspace(0, 2 * math.pi, 361))], 1)


def bgr(h, s=0.85, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1, s, v)
    return int(b * 255), int(g * 255), int(r * 255)


def dot(img, x, y, r, col):
    cv2.circle(img, (int(x * 16), int(y * 16)), int(r * 16), col, -1, cv2.LINE_AA, 4)


def line(img, x1, y1, x2, y2, col, th=2):
    cv2.line(img, (int(x1 * 16), int(y1 * 16)), (int(x2 * 16), int(y2 * 16)), col, th, cv2.LINE_AA, 4)


class Scene:
    cx, cy, R = W / 2, H / 2, 470

    def __init__(self, seed, palette=None):
        self.rnd = random.Random(seed)
        self.fixed = palette
        self.sparks = []
        self.start()

    def colors(self):
        self.h0, self.h1 = PALETTES[self.fixed or self.rnd.choice(sorted(PALETTES))]

    def hue(self, k):
        return self.h0 + (self.h1 - self.h0) * k

    def ball(self, x=0.0, y=0.0, speed=700, r=18):
        a = self.rnd.uniform(0, 2 * math.pi)
        return {"x": x, "y": y, "vx": math.cos(a) * speed, "vy": math.sin(a) * speed,
                "v": speed, "r": r, "trail": []}

    def bounce(self, b, nx, ny):
        """Отскок от нормали. Небольшой случайный угол, чтобы шарик не ходил по кругу."""
        d = b["vx"] * nx + b["vy"] * ny
        a = math.atan2(b["vy"] - 2 * d * ny, b["vx"] - 2 * d * nx) + self.rnd.uniform(-0.25, 0.25)
        b["vx"], b["vy"] = math.cos(a) * b["v"], math.sin(a) * b["v"]
        if b["vx"] * nx + b["vy"] * ny < 0:              # после поправки не летим обратно в стену
            b["vx"], b["vy"] = nx * b["v"], ny * b["v"]

    def wall(self, b, R):
        d = math.hypot(b["x"], b["y"])
        if d + b["r"] < R:
            return False
        nx, ny = b["x"] / d, b["y"] / d
        b["x"], b["y"] = nx * (R - b["r"]), ny * (R - b["r"])
        self.bounce(b, -nx, -ny)
        return True

    def burst(self, x, y, col, n=1, speed=260):
        for _ in range(n):
            a, s = self.rnd.uniform(0, 6.283), self.rnd.uniform(0.3, 1) * speed
            self.sparks.append([x, y, math.cos(a) * s, math.sin(a) * s, 1.0, col])

    def draw_common(self, img, balls):
        for p in self.sparks:
            p[0] += p[2] / FPS
            p[1] += p[3] / FPS
            p[3] += 500 / FPS
            p[4] -= 1.6 / FPS
            if p[4] > 0:
                dot(img, self.cx + p[0], self.cy + p[1], 1 + 4 * p[4], tuple(int(c * p[4]) for c in p[5]))
        self.sparks = [p for p in self.sparks if p[4] > 0][-900:]
        for b in balls:
            b["trail"] = (b["trail"] + [(b["x"], b["y"])])[-12:]
            for i, (x, y) in enumerate(b["trail"][:-1]):
                k = (i + 1) / 12
                dot(img, self.cx + x, self.cy + y, b["r"] * k * 0.8, tuple(int(c * k * 0.45) for c in b["col"]))
            dot(img, self.cx + b["x"], self.cy + b["y"], b["r"], b["col"])
            dot(img, self.cx + b["x"] - b["r"] * .3, self.cy + b["y"] - b["r"] * .3, b["r"] * .28, (255, 255, 255))


class Koltsa(Scene):
    INNER = 120

    def start(self):
        self.colors()
        n = self.rnd.randint(18, 26)
        self.step = (self.R - self.INNER) / n
        self.gap = math.radians(self.rnd.uniform(48, 62))
        a0, tw, sp = self.rnd.uniform(0, 6), self.rnd.uniform(0.08, 0.3), self.rnd.uniform(0.7, 1.3)
        sign = self.rnd.choice((-1, 1))
        self.rings = [{"r": self.INNER + i * self.step, "a": a0 + i * tw, "w": sign * sp * (1 - 0.4 * i / n),
                       "k": i / n} for i in range(n)]
        self.b = self.ball(speed=self.rnd.uniform(620, 780), r=17)
        self.b["col"] = bgr(self.hue(0) + 0.5, 0.35)
        self.end = 0

    def tick(self, dt):
        b = self.b
        b["x"] += b["vx"] * dt
        b["y"] += b["vy"] * dt
        for i, q in enumerate(self.rings):
            q["a"] += q["w"] * dt
            q["r"] += (self.INNER + i * self.step - q["r"]) * min(1, dt * 5)   # кольца стягиваются к центру
        if not self.rings:
            self.wall(b, self.R)
            self.end += dt
            if self.end > 1.2:
                self.start()
            return
        q, d = self.rings[0], math.hypot(b["x"], b["y"])
        off = (math.atan2(b["y"], b["x"]) - q["a"] + math.pi) % (2 * math.pi) - math.pi
        if abs(off) < self.gap / 2 - math.asin(min(1, b["r"] / q["r"])) * 0.6:
            if d > q["r"]:
                col = bgr(self.hue(q["k"]))
                for t in np.arange(self.gap / 2, 2 * math.pi - self.gap / 2, 0.09):
                    self.burst(q["r"] * math.cos(q["a"] + t), q["r"] * math.sin(q["a"] + t), col)
                self.rings.pop(0)
        else:
            self.wall(b, q["r"])

    def draw(self, img):
        for q in self.rings:
            t = np.linspace(q["a"] + self.gap / 2, q["a"] + 2 * math.pi - self.gap / 2, 150)
            p = np.stack([self.cx + q["r"] * np.cos(t), self.cy + q["r"] * np.sin(t)], 1)
            cv2.polylines(img, [np.int32(p * 16)], False, bgr(self.hue(q["k"])),
                          max(3, int(self.step * 0.42)), cv2.LINE_AA, 4)
        self.draw_common(img, [self.b])


class Mozaika(Scene):
    def start(self):
        self.colors()
        self.br = self.rnd.choice((13, 14, 16))
        Rc, d, pts = self.rnd.uniform(285, 325), self.br * 2, []
        for j in range(-20, 21):
            for i in range(-22, 23):
                x, y = d * (i + (j % 2) / 2), d * j * 0.866
                r = math.hypot(x, y)
                if r < Rc:
                    pts.append((x, y, r / Rc))
        self.p = np.array(pts)
        self.cols = [bgr(self.hue(k)) for k in self.p[:, 2]]
        self.n0 = len(self.p)
        self.balls = []
        for _ in range(3):
            self.add()
        self.end = 0

    def add(self):
        a = self.rnd.uniform(0, 6.283)
        b = self.ball(math.cos(a) * 420, math.sin(a) * 420, self.rnd.uniform(800, 950), 19)
        b["col"] = (255, 255, 255)
        self.balls.append(b)

    def tick(self, dt):
        # Чем меньше мозаики, тем больше шариков: темп не проседает.
        if len(self.p) and len(self.balls) < min(12, 3 + (self.n0 - len(self.p)) // 25):
            self.add()
        for b in self.balls:
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt
            self.wall(b, self.R)
            if not len(self.p):
                continue
            dx, dy = b["x"] - self.p[:, 0], b["y"] - self.p[:, 1]
            dist = np.hypot(dx, dy)
            i = int(dist.argmin())
            if dist[i] < b["r"] + self.br:
                nx, ny = dx[i] / (dist[i] + 1e-6), dy[i] / (dist[i] + 1e-6)
                self.burst(self.p[i, 0], self.p[i, 1], self.cols[i], 5)
                b["hits"] = b.get("hits", 0) + 1
                if b["hits"] % 3 == 0:                   # пробивает два шарика, от третьего отскакивает
                    self.bounce(b, nx, ny)
                self.p = np.delete(self.p, i, 0)
                self.cols.pop(i)
        if not len(self.p):
            self.end += dt
            if self.end > 1.0:
                self.start()

    def draw(self, img):
        cv2.circle(img, (int(self.cx), int(self.cy)), self.R, (235, 235, 235), 5, cv2.LINE_AA)
        for (x, y, _), c in zip(self.p, self.cols):
            dot(img, self.cx + x, self.cy + y, self.br - 1, c)
            dot(img, self.cx + x - 4, self.cy + y - 4, 3, tuple(min(255, v + 110) for v in c))
        self.draw_common(img, self.balls)


class Struny(Scene):
    MAX = 26

    def start(self):
        self.colors()
        n = self.rnd.choice((3, 4, 5))
        h = self.rnd.random()
        self.balls = []
        for i in range(n):
            a = 2 * math.pi * i / n
            b = self.ball(math.cos(a) * 230, math.sin(a) * 230, self.rnd.uniform(560, 680), 26)
            b["col"], b["s"] = bgr(h + i / n), []
            self.balls.append(b)

    def tick(self, dt):
        for b in self.balls:
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt
            if self.wall(b, self.R):
                t = math.atan2(b["y"], b["x"])           # от удара расходится веер из пяти струн
                b["s"] = (b["s"] + [(self.R * math.cos(t + i * 0.09), self.R * math.sin(t + i * 0.09))
                                    for i in range(-2, 3)])[-self.MAX:]
            b["wait"] = b.get("wait", 0) - dt
        for i, a in enumerate(self.balls):
            for c in self.balls[i + 1:]:
                dx, dy = a["x"] - c["x"], a["y"] - c["y"]
                d = math.hypot(dx, dy) or 1
                if d < a["r"] + c["r"]:
                    nx, ny, push = dx / d, dy / d, (a["r"] + c["r"] - d) / 2
                    a["x"] += nx * push
                    a["y"] += ny * push
                    c["x"] -= nx * push
                    c["y"] -= ny * push
                    self.bounce(a, nx, ny)
                    self.bounce(c, -nx, -ny)
            for c in self.balls:                         # шарик a режет струны шарика c
                if c is a or not c["s"] or a["wait"] > 0:
                    continue
                keep = []
                for px, py in c["s"]:
                    lx, ly = c["x"] - px, c["y"] - py
                    t = max(0, min(1, ((a["x"] - px) * lx + (a["y"] - py) * ly) / (lx * lx + ly * ly + 1e-6)))
                    if a["wait"] <= 0 and t < 0.93 and math.hypot(a["x"] - px - t * lx, a["y"] - py - t * ly) < a["r"] * 0.45:
                        self.burst(px + t * lx, py + t * ly, c["col"], 7)
                        a["wait"] = 0.12                 # режет по одной, иначе струны не успевают копиться
                    else:
                        keep.append((px, py))
                c["s"] = keep

    def draw(self, img):
        for b in self.balls:
            for x, y in b["s"]:
                line(img, self.cx + x, self.cy + y, self.cx + b["x"], self.cy + b["y"],
                     tuple(int(c * 0.8) for c in b["col"]), 3)
        cv2.circle(img, (int(self.cx), int(self.cy)), self.R, (235, 235, 235), 6, cv2.LINE_AA)
        self.draw_common(img, self.balls)


class Mayatniki(Scene):
    """Маятники расходятся волной и через цикл снова сходятся."""
    TOP, CYCLE = 60, 40

    def start(self):
        self.colors()
        n = self.n = self.rnd.randint(14, 18)
        slow, self.amp, self.t = self.rnd.randint(17, 21), self.rnd.uniform(.62, .8), 0.0
        self.w = 2 * math.pi * (slow + np.arange(n)[::-1]) / self.CYCLE
        self.len = np.linspace(330, 900, n)
        self.amp = np.minimum(self.amp, np.arcsin(490 / np.maximum(self.len, 491)))  # не вылетать за край
        self.balls = [{"x": 0, "y": 0, "r": 17 + 13 * i / n, "trail": [], "col": bgr(self.hue(i / n)), "side": 0} for i in range(n)]

    def tick(self, dt):
        self.t += dt
        a = self.amp * np.cos(self.w * self.t)
        for i, b in enumerate(self.balls):
            b["x"], b["y"] = self.len[i] * math.sin(a[i]), self.TOP + self.len[i] * math.cos(a[i]) - self.cy
            side = b["x"] > 0
            if side != b["side"]:  # искры в нижней точке
                b["side"] = side
                self.burst(b["x"], b["y"] + b["r"], b["col"], 3, 120)

    def draw(self, img):
        for b in self.balls:
            line(img, self.cx, self.TOP, self.cx + b["x"], self.cy + b["y"], tuple(int(c * .3) for c in b["col"]), 2)
        self.draw_common(img, self.balls)
        dot(img, self.cx, self.TOP, 9, (235, 235, 235))


class Dugi(Scene):
    """Шарики бегают по дугам, у каждого свой темп: узор всё время новый, а раз в цикл все сходятся."""
    CYCLE = 60

    def start(self):
        self.colors()
        n = self.rnd.randint(13, 17)
        base, self.t = self.rnd.randint(38, 46), 0.0
        self.cy = H - 110
        self.r = np.linspace(110, 500, n)
        self.v = base - np.arange(n)  # сколько раз пробежит дугу за цикл
        self.cols = [bgr(self.hue(i / n)) for i in range(n)]
        self.flash, self.last = np.zeros(n), np.zeros(n, int)
        self.balls = [{"x": 0, "y": 0, "r": 13, "trail": [], "col": (255, 255, 255)} for _ in range(n)]

    def tick(self, dt):
        self.t += dt
        self.flash *= math.exp(-dt * 3.2)
        p = self.t * self.v / self.CYCLE * 1.6
        for i, b in enumerate(self.balls):
            k = int(p[i])
            u = p[i] - k
            a = math.pi * (u if k % 2 == 0 else 1 - u)
            b["x"], b["y"] = -self.r[i] * 1.0 * math.cos(a), -self.r[i] * 1.0 * math.sin(a) * 1.55
            if k != self.last[i]:
                self.last[i], self.flash[i] = k, 1.0
                self.burst(b["x"], b["y"], self.cols[i], 6, 170)

    def draw(self, img):
        c0 = (int(self.cx), int(self.cy))
        for i, r in enumerate(self.r):
            f = self.flash[i]
            cv2.ellipse(img, c0, (int(r), int(r * 1.55)), 0, 180, 360, tuple(int(c * (.28 + .72 * f)) for c in self.cols[i]), 3 + int(5 * f), cv2.LINE_AA)
        line(img, self.cx - 520, self.cy, self.cx + 520, self.cy, (235, 235, 235), 4)
        self.draw_common(img, self.balls)


class Plinko(Scene):
    """Шарики скачут по гвоздям и наполняют столбики."""
    BINS, FLOOR = 9, 1010

    def start(self):
        self.colors()
        self.balls, self.wait, self.hit = [], 0.0, {}
        self.cx = self.cy = 0
        self.w = W / self.BINS
        self.pegs = np.array([((i + (j % 2) / 2) * self.w, 150 + j * 78) for j in range(8) for i in range(self.BINS + 1)])
        self.glow = np.zeros(len(self.pegs))
        self.full = np.zeros(self.BINS)
        self.drop = self.rnd.uniform(.35, .65) * W

    def tick(self, dt):
        self.wait -= dt
        self.glow *= math.exp(-dt * 6)
        if self.wait <= 0 and len(self.balls) < 26:
            self.wait = .16
            self.drop = min(W * .85, max(W * .15, self.drop + self.rnd.uniform(-90, 90)))
            self.balls.append({"x": self.drop, "y": -20, "vx": self.rnd.uniform(-60, 60), "vy": 80, "r": 14, "trail": [], "col": bgr(self.hue(self.rnd.random()))})
        for b in list(self.balls):
            b["vy"] += 900 * dt
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt
            if b["x"] < b["r"] or b["x"] > W - b["r"]:
                b["x"] = min(W - b["r"], max(b["r"], b["x"]))
                b["vx"] *= -.7
            dx, dy = b["x"] - self.pegs[:, 0], b["y"] - self.pegs[:, 1]
            d = np.hypot(dx, dy)
            i = int(d.argmin())
            if d[i] < b["r"] + 9:
                nx, ny = dx[i] / (d[i] + 1e-6), dy[i] / (d[i] + 1e-6)
                v = b["vx"] * nx + b["vy"] * ny
                b["x"], b["y"] = self.pegs[i, 0] + nx * (b["r"] + 9), self.pegs[i, 1] + ny * (b["r"] + 9)
                if v < 0:
                    b["vx"], b["vy"] = b["vx"] - 1.55 * v * nx + self.rnd.uniform(-40, 40), b["vy"] - 1.55 * v * ny
                    self.glow[i] = 1
            k = min(self.BINS - 1, int(b["x"] / self.w))
            if b["y"] > self.FLOOR - self.full[k] - b["r"]:
                self.full[k] += 11
                self.burst(b["x"], b["y"], b["col"], 9, 200)
                self.balls.remove(b)
        if self.full.max() > 235:  # столбик дорос до гвоздей
            for k, h in enumerate(self.full):
                for y in np.arange(0, h, 14):
                    self.burst((k + .5) * self.w, self.FLOOR - y, bgr(self.hue(k / self.BINS)), 2, 420)
            self.full[:] = 0

    def draw(self, img):
        for k, h in enumerate(self.full):
            x, c = int(k * self.w), bgr(self.hue(k / self.BINS))
            cv2.rectangle(img, (x + 6, int(self.FLOOR - h)), (int(x + self.w) - 6, self.FLOOR), tuple(int(v * .85) for v in c), -1, cv2.LINE_AA)
            cv2.rectangle(img, (x + 6, self.FLOOR), (int(x + self.w) - 6, self.FLOOR + 8), (235, 235, 235), -1)
        for (x, y), g in zip(self.pegs, self.glow):
            dot(img, x, y, 9 + 5 * g, tuple(int(110 + 145 * g) for _ in range(3)))
        self.draw_common(img, self.balls)


SCENES = {"koltsa": Koltsa, "mozaika": Mozaika, "struny": Struny, "mayatniki": Mayatniki, "dugi": Dugi, "plinko": Plinko}
from . import games  # noqa: E402 — играм нужен Scene отсюда

SCENES |= games.SCENES


def frames(mode, seed, dur, palette=None):
    sc = SCENES[mode](seed, palette)
    for _ in range(round(dur * FPS)):
        for _ in range(SUB):
            sc.tick(1 / FPS / SUB)
        img = np.empty((H, W, 3), np.uint8)
        img[:] = BG
        sc.draw(img)
        small = cv2.GaussianBlur(cv2.resize(img, (W // 4, H // 4), interpolation=cv2.INTER_AREA), (0, 0), 6)
        yield cv2.addWeighted(img, 1.0, cv2.resize(small, (W, H)), 0.45, 0)


def make(mode, seed, dur, out, palette=None, on_progress=None, cancelled=None) -> None:
    p = subprocess.Popen([config.ffmpeg(), "-y", "-v", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                          "-r", str(FPS), "-i", "pipe:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-vf", "scale=out_color_matrix=bt709:out_range=tv",
                          "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-movflags", "+faststart", str(out)], stdin=subprocess.PIPE)
    try:
        for i, img in enumerate(frames(mode, seed, dur, palette)):
            if cancelled and cancelled():
                raise media.Cancelled()
            p.stdin.write(img.tobytes())
            if on_progress and i % 15 == 0:
                on_progress(i / (dur * FPS))
        p.stdin.close()
        if p.wait():
            raise media.MediaError("Не удалось записать фон")
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
