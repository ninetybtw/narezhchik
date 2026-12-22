"""Мини-игры, которые играют сами в себя: бегун, змейка, блоки, прыжки, башня. Тот же движок, что у остальных залипалок."""
import math
from collections import deque

import cv2
import numpy as np

from .fon import H, W, Scene, bgr, dot, line

WHITE = (240, 240, 240)
dim = lambda c, k: tuple(int(v * k) for v in c)  # noqa: E731


def poly(img, pts, col):
    cv2.fillPoly(img, [np.int32(np.array(pts) * 16)], col, cv2.LINE_AA, 4)


def tile(img, x, y, w, h, col, r=10):
    """Скруглённый прямоугольник с бликом сверху."""
    x, y, w, h = int(x), int(y), int(w), int(h)
    if w < 3 or h < 3:
        return
    r = min(r, w // 2, h // 2)
    cv2.rectangle(img, (x + r, y), (x + w - r, y + h), col, -1, cv2.LINE_AA)
    cv2.rectangle(img, (x, y + r), (x + w, y + h - r), col, -1, cv2.LINE_AA)
    for cx, cy in ((x + r, y + r), (x + w - r, y + r), (x + r, y + h - r), (x + w - r, y + h - r)):
        cv2.circle(img, (cx, cy), r, col, -1, cv2.LINE_AA)
    cv2.line(img, (x + r, y + 4), (x + w - r, y + 4), tuple(min(255, v + 70) for v in col), 3, cv2.LINE_AA)


class Begun(Scene):
    """Бегун по трём дорожкам: перестраивается и прыгает в последний момент."""
    HOR, CAM, F = 250, 2.6, 560  # горизонт, высота камеры, фокус

    def start(self):
        self.colors()
        self.cx = W / 2
        self.z, self.v, self.x, self.lane, self.y, self.vy = 0.0, 15.0, 0.0, 0, 0.0, 0.0
        self.rows, self.coins, self.next, self.balls = [], [], 26.0, []
        self.stars = [(self.rnd.uniform(0, W), self.rnd.uniform(0, self.HOR), self.rnd.uniform(1, 3)) for _ in range(70)]

    def at(self, x, y, z):
        """Точка мира → экран."""
        k = self.F / max(0.35, z)
        return self.cx + x * k, self.HOR + (self.CAM - y) * k

    def tick(self, dt):
        self.v = min(27, self.v + dt * .25)
        self.z += self.v * dt
        while self.next < self.z + 75:  # ряд препятствий: хотя бы одна дорожка проходима
            free = self.rnd.choice((-1, 0, 1))
            row = {l: self.rnd.choice(("wall", "wall", "low", None)) for l in (-1, 0, 1)}
            row[free] = self.rnd.choice((None, None, "low"))
            self.rows.append({"z": self.next, "at": row})
            self.coins += [{"l": free, "z": self.next + 4 + i * 1.5} for i in range(4)]
            self.next += max(11, self.v * .95) * self.rnd.uniform(1, 1.3)  # чтобы успеть приземлиться и на большой скорости
        self.rows = [r for r in self.rows if r["z"] > self.z - 1]
        ahead = next((r for r in self.rows if r["z"] > self.z + 2.6), None)
        if ahead:
            d = (ahead["z"] - self.z - 3) / self.v
            if d < .42 and ahead["at"][self.lane] == "wall":  # уходит в последний момент
                near = [l for l in (-1, 0, 1) if ahead["at"][l] != "wall"]
                want = min(near, key=lambda l: abs(l - self.lane))
                self.lane += int(np.sign(want - self.lane))
            elif d < .2 and ahead["at"][self.lane] == "low" and self.y == 0:
                self.vy = 8.6
        self.x += (self.lane * 1.9 - self.x) * min(1, dt * 15)
        if self.vy or self.y > 0:
            self.y += self.vy * dt
            self.vy -= 26 * dt
            if self.y <= 0:
                self.y = self.vy = 0.0
        for c in list(self.coins):
            if c["z"] - self.z < 3 and abs(c["l"] * 1.9 - self.x) < .9:
                self.coins.remove(c)
                sx, sy = self.at(self.x, .8 + self.y, 3)
                self.burst(sx - self.cx, sy - self.cy, (60, 215, 255), 7, 260)
            elif c["z"] < self.z:
                self.coins.remove(c)

    def box(self, img, x, y, z, w, h, d, col):
        """Коробка: верх, видимый бок и перед."""
        far = z + d
        a, b = x - w / 2, x + w / 2
        poly(img, [self.at(a, y + h, z), self.at(b, y + h, z), self.at(b, y + h, far), self.at(a, y + h, far)], tuple(min(255, v + 45) for v in col))
        if a > 0:
            poly(img, [self.at(a, y, z), self.at(a, y + h, z), self.at(a, y + h, far), self.at(a, y, far)], dim(col, .55))
        if b < 0:
            poly(img, [self.at(b, y, z), self.at(b, y + h, z), self.at(b, y + h, far), self.at(b, y, far)], dim(col, .55))
        poly(img, [self.at(a, y, z), self.at(b, y, z), self.at(b, y + h, z), self.at(a, y + h, z)], col)

    def draw(self, img):
        c0, c1 = bgr(self.hue(0)), bgr(self.hue(1))
        for x, y, r in self.stars:
            dot(img, x, y, r, (120, 110, 110))
        cv2.circle(img, (int(self.cx), self.HOR), 130, dim(c1, .8), -1, cv2.LINE_AA)
        cv2.rectangle(img, (0, self.HOR), (W, H), (16, 11, 11), -1)
        poly(img, [self.at(-3, 0, 90), self.at(3, 0, 90), self.at(3, 0, .6), self.at(-3, 0, .6)], (38, 26, 28))
        for i in range(24):  # поперечные полосы дают скорость
            z = i * 4 - self.z % 4 + .6
            k = max(0, 1 - z / 80)
            line(img, *self.at(-3, 0, z), *self.at(3, 0, z), dim(c0, .1 + .28 * k), 2)
        for x in (-3, -1, 1, 3):
            line(img, *self.at(x, 0, 90), *self.at(x, 0, .6), dim(c0, 1 if abs(x) == 3 else .45), 6 if abs(x) == 3 else 2)
        things = []
        for k in range(int(self.z // 8), int(self.z // 8) + 11):  # дома по бокам
            z = k * 8 - self.z
            for s in (-1, 1):
                if z > .8:
                    hh = 2.5 + (k * 7 + s * 3) % 5
                    things.append((z, lambda z=z, s=s, hh=hh, k=k: self.box(img, s * 6.2, 0, z, 2.6, hh, 4, dim(bgr(self.hue((k * .37) % 1)), .4 * max(.25, 1 - z / 95)))))
        for r in self.rows:
            z = r["z"] - self.z
            for l, what in r["at"].items():
                if what and z > .5:
                    col = dim(bgr(self.hue(.75 if what == "wall" else .25)), max(.3, 1 - z / 80))
                    things.append((z, lambda z=z, l=l, w=what, col=col: self.box(img, l * 1.9, 0, z, 1.6, 1.9 if w == "wall" else .55, .7, col)))
        for c in self.coins:
            z = c["z"] - self.z
            if z > .5:
                things.append((z, lambda z=z, l=c["l"]: dot(img, *self.at(l * 1.9, .8, z), 170 / max(z, 1), (60, 215, 255))))
        things.append((3, self.hero(img)))
        for _, f in sorted(things, key=lambda t: -t[0]):
            f()
        self.draw_common(img, [])

    def hero(self, img):
        def go():
            sx, sy = self.at(self.x, 0, 3)
            cv2.ellipse(img, (int(sx), int(sy)), (int(80 - 12 * self.y), 14), 0, 0, 360, (8, 6, 6), -1, cv2.LINE_AA)
            bx, by = self.at(self.x, .5 + self.y, 3)
            col = bgr(self.hue(.5) + .5, .75)
            dot(img, bx, by, 88, col)
            for i in range(3):  # полоски крутятся: видно, что шар катится
                a = self.z * 1.6 + i * 2.09
                if math.cos(a) > 0:
                    cv2.ellipse(img, (int(bx), int(by + 80 * math.sin(a))), (int(86 * math.cos(a) ** .5 * abs(math.cos(math.asin(max(-1, min(1, math.sin(a))))))), 7), 0, 0, 360, dim(col, .5), -1, cv2.LINE_AA)
            dot(img, bx - 28, by - 34, 17, (255, 255, 255))
        return go


class Zmeyka(Scene):
    """Змейка ищет дорогу к еде и растёт, пока не заполнит поле."""
    C, NX, NY = 60, 18, 17

    def start(self):
        self.colors()
        self.cx, self.cy = 0, 18
        self.body = deque([(5 - i, 8) for i in range(5)])
        self.grow, self.t, self.balls, self.dead, self.hungry = 0, 0.0, [], 0.0, 0
        self.old = list(self.body)
        self.food()

    def food(self):
        free = [(x, y) for x in range(self.NX) for y in range(self.NY) if (x, y) not in self.body]
        self.apple, self.hungry = self.rnd.choice(free), 0

    def path(self, a, b, walls):
        """Первый шаг кратчайшего пути и его длина."""
        seen, q = {a: None}, deque([a])
        while q:
            p = q.popleft()
            if p == b:
                n = 1
                while seen[p] != a and seen[p] is not None:
                    p, n = seen[p], n + 1
                return p, n
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                k = (p[0] + dx, p[1] + dy)
                if 0 <= k[0] < self.NX and 0 <= k[1] < self.NY and k not in seen and (k == b or k not in walls):
                    seen[k] = p
                    q.append(k)
        return None

    def step(self):
        self.hungry += 1
        if self.hungry > 70:  # ходит кругами: кладём еду в другое место
            self.food()
        head, walls = self.body[0], set(self.body)
        got = self.path(head, self.apple, walls - {self.body[-1]})
        safe = lambda p: self.path(p, self.body[-1], walls - {self.body[-1]})  # noqa: E731 — есть ли путь к хвосту
        to = got[0] if got and safe(got[0]) else None
        if not to:  # к еде опасно: тянем время, идём туда, откуда дальше всего до хвоста
            near = [(head[0] + dx, head[1] + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
            ok = [(s[1], p) for p in near if 0 <= p[0] < self.NX and 0 <= p[1] < self.NY and p not in walls - {self.body[-1]} for s in [safe(p)] if s or p == self.body[-1] for s in [s or (p, 0)]]
            to = max(ok)[1] if ok else None
        if not to or len(self.body) > 150:
            self.dead = .01
            for i, (x, y) in enumerate(self.body):
                self.burst((x + .5) * self.C, (y + .5) * self.C, bgr(self.hue(i / len(self.body))), 6, 420)
            return
        self.old = list(self.body)
        self.body.appendleft(to)
        if to == self.apple:
            self.grow += 3
            self.burst((to[0] + .5) * self.C, (to[1] + .5) * self.C, bgr(self.hue(.5) + .5), 26, 380)
            self.food()
        if self.grow:
            self.grow -= 1
        else:
            self.body.pop()

    def tick(self, dt):
        if self.dead:
            self.dead += dt
            if self.dead > 1.1:
                self.start()
            return
        self.t += dt * 12
        if self.t >= 1:
            self.t -= 1
            self.step()

    def draw(self, img):
        for x in range(self.NX):
            for y in range(self.NY):
                if (x + y) % 2:
                    cv2.rectangle(img, (x * self.C, y * self.C + 18), ((x + 1) * self.C, (y + 1) * self.C + 18), (24, 17, 18), -1)
        ax, ay = (self.apple[0] + .5) * self.C, (self.apple[1] + .5) * self.C + 18
        dot(img, ax, ay, 21 + 3 * math.sin(self.t * 6.28), bgr(self.hue(.5) + .5))
        dot(img, ax - 6, ay - 7, 5, (255, 255, 255))
        if not self.dead:
            n, pts = len(self.body), []
            for i, (x, y) in enumerate(self.body):  # плавный ход между клетками
                px, py = self.old[i] if i < len(self.old) else self.old[-1]
                pts.append(((px + (x - px) * self.t + .5) * self.C, (py + (y - py) * self.t + .5) * self.C + 18))
            for i in range(n - 1, 0, -1):
                (x1, y1), (x2, y2) = pts[i], pts[i - 1]
                if abs(x1 - x2) + abs(y1 - y2) < self.C * 1.6:
                    r = 25 - 10 * i / n
                    line(img, x1, y1, x2, y2, bgr(self.hue(i / n)), int(r * 2))
                    dot(img, x1, y1, r, bgr(self.hue(i / n)))
            hx, hy = pts[0]
            dot(img, hx, hy, 28, bgr(self.hue(0)))
            dx, dy = self.body[0][0] - self.body[1][0], self.body[0][1] - self.body[1][1]
            for s in (-1, 1):
                ex, ey = hx + dx * 8 - dy * 11 * s, hy + dy * 8 + dx * 11 * s
                dot(img, ex, ey, 8, (255, 255, 255))
                dot(img, ex + dx * 3, ey + dy * 3, 4, (20, 20, 20))
        self.draw_common(img, [])


class Bloki(Scene):
    """Шарик выбивает стену блоков, ракетка всегда успевает."""
    NX, NY, BH = 10, 8, 44

    def start(self):
        self.colors()
        self.cx = self.cy = 0
        self.w = W / self.NX
        self.bricks = {(x, y): 1 for x in range(self.NX) for y in range(self.NY) if self.rnd.random() > .06}
        self.px, self.pw, self.shake, self.end = W / 2, 200, 0.0, 0.0
        self.balls, self.falls = [], []
        self.add(W / 2, 900)

    def add(self, x, y):
        a = self.rnd.uniform(-.7, .7) - math.pi / 2
        self.balls.append({"x": x, "y": y, "vx": 900 * math.cos(a), "vy": 900 * math.sin(a), "r": 15, "trail": [], "col": WHITE})

    def tick(self, dt):
        self.shake *= math.exp(-dt * 9)
        down = [b for b in self.balls if b["vy"] > 0]
        if down:  # ракетка едет туда, куда прилетит ближайший шарик
            b = min(down, key=lambda b: (960 - b["y"]) / b["vy"])
            x = b["x"] + b["vx"] * max(0, 960 - b["y"]) / b["vy"]
            x = abs(x) % (2 * W)
            self.px += max(-2600 * dt, min(2600 * dt, (min(x, 2 * W - x) + 60 * math.sin(b["y"] / 90) - self.px)))
        self.px = max(self.pw / 2, min(W - self.pw / 2, self.px))
        for b in self.balls:
            b["x"] += b["vx"] * dt
            if not b["r"] < b["x"] < W - b["r"]:
                b["x"], b["vx"] = min(W - b["r"], max(b["r"], b["x"])), -b["vx"]
            self.hit(b, "vx")
            b["y"] += b["vy"] * dt
            if b["y"] < b["r"]:
                b["y"], b["vy"] = b["r"], abs(b["vy"])
            self.hit(b, "vy")
            if b["vy"] > 0 and 945 < b["y"] < 985:
                k = max(-1, min(1, (b["x"] - self.px) / (self.pw / 2)))
                a = -math.pi / 2 + k * .95 + self.rnd.uniform(-.12, .12)
                v = min(1350, math.hypot(b["vx"], b["vy"]) + 12)
                b["vx"], b["vy"], b["y"] = v * math.cos(a), v * math.sin(a), 945
                self.burst(b["x"], 955, WHITE, 6, 220)
        for f in list(self.falls):
            f["y"] += 330 * dt
            if f["y"] > 950:
                self.falls.remove(f)
                if len(self.balls) < 7:
                    self.add(f["x"], 930)
        if not self.bricks:
            self.end += dt
            if self.end > .9:
                self.start()

    def hit(self, b, axis):
        k = int(b["x"] / self.w), int((b["y"] - 90) // self.BH)
        if k in self.bricks:
            del self.bricks[k]
            b[axis] *= -1
            self.shake = 1
            cx, cy = (k[0] + .5) * self.w, 90 + (k[1] + .5) * self.BH
            self.burst(cx, cy, bgr(self.hue(k[1] / self.NY)), 14, 360)
            if self.rnd.random() < .12:
                self.falls.append({"x": cx, "y": cy})

    def draw(self, img):
        s = 5 * self.shake * math.sin(self.shake * 40)
        for x, y in self.bricks:
            tile(img, x * self.w + 4 + s, 90 + y * self.BH + 4, self.w - 8, self.BH - 8, bgr(self.hue(y / self.NY)))
        for f in self.falls:
            dot(img, f["x"], f["y"], 20, bgr(self.hue(.5) + .5))
            line(img, f["x"] - 9, f["y"], f["x"] + 9, f["y"], WHITE, 5)
            line(img, f["x"], f["y"] - 9, f["x"], f["y"] + 9, WHITE, 5)
        tile(img, self.px - self.pw / 2, 962, self.pw, 26, WHITE, 13)
        self.draw_common(img, self.balls)


class Pryzhki(Scene):
    """Шарик скачет вверх по платформам, камера едет за ним."""
    G, GAP = 2600, 190

    def start(self):
        self.colors()
        self.cx = self.cy = 0
        self.n, self.cam, self.plats = 0, 0.0, []
        for _ in range(14):
            self.grow()
        x, y = self.plats[0]["x"], self.plats[0]["y"]
        self.b = {"x": x, "y": y - 20, "vx": 0.0, "vy": 0.0, "r": 20, "trail": [], "col": WHITE}
        self.balls = [self.b]
        self.i = 0
        self.jump()

    def grow(self):
        last = self.plats[-1] if self.plats else {"x": W / 2, "y": H - 120}
        x = last["x"] + self.rnd.choice((-1, 1)) * self.rnd.uniform(170, 420)
        if not 130 < x < W - 130:
            x = 2 * last["x"] - x
        self.plats.append({"x": max(130, min(W - 130, x)), "y": last["y"] - self.GAP, "w": self.rnd.uniform(130, 210), "k": self.n, "hit": 0.0})
        self.n += 1

    def jump(self):
        """Скорость подбираем так, чтобы приземлиться ровно на следующую платформу, иногда через одну."""
        step = 2 if self.rnd.random() < .25 else 1
        to = self.plats[self.i + step]
        up = self.b["y"] + 20 - to["y"] + self.rnd.uniform(90, 170)
        vy = math.sqrt(2 * self.G * up)
        t = (vy + math.sqrt(max(0, vy * vy - 2 * self.G * (self.b["y"] + 20 - to["y"])))) / self.G
        self.b["vx"], self.b["vy"] = (to["x"] + self.rnd.uniform(-.3, .3) * to["w"] - self.b["x"]) / t, -vy
        self.i += step

    def tick(self, dt):
        b, to = self.b, self.plats[self.i]
        b["x"] += b["vx"] * dt
        b["y"] += b["vy"] * dt + self.G * dt * dt / 2
        b["vy"] += self.G * dt
        for p in self.plats:
            p["hit"] *= math.exp(-dt * 5)
        if b["vy"] > 0 and b["y"] >= to["y"] - 20:
            b["y"] = to["y"] - 20
            to["hit"] = 1.0
            self.burst(b["x"], to["y"] - self.cam, bgr(self.hue(to["k"] % 14 / 14)), 16, 330)
            self.jump()
        self.cam += (min(self.cam, b["y"] - H * .52) - self.cam) * min(1, dt * 5)
        while self.plats[0]["y"] > self.cam + H + 200 and self.i > 1:
            self.plats.pop(0)
            self.i -= 1
            self.grow()

    def draw(self, img):
        for p in self.plats:
            y = p["y"] - self.cam + 14 * p["hit"]
            if -40 < y < H + 40:
                c = bgr(self.hue(p["k"] % 14 / 14))
                tile(img, p["x"] - p["w"] / 2, y, p["w"], 26, tuple(min(255, int(v + 90 * p["hit"])) for v in c), 13)
        self.cy = -self.cam
        b = self.b
        self.cy, keep = 0, b["trail"]
        b["trail"] = (keep + [(b["x"], b["y"])])[-14:]
        for i, (x, y) in enumerate(b["trail"][:-1]):
            dot(img, x, y - self.cam, b["r"] * (i + 1) / 16, dim(bgr(self.hue(.5) + .5), .2 + .5 * i / 14))
        dot(img, b["x"], b["y"] - self.cam, b["r"], WHITE)
        self.draw_common(img, [])


class Bashnya(Scene):
    """Блок скользит, падает и срезается по краю: башня растёт, пока есть на что ставить."""
    BH, DEPTH = 62, 70

    def start(self):
        self.colors()
        self.cx = self.cy = 0
        self.level, self.cam, self.cut, self.balls = 0, 0.0, [], []
        self.tower = [{"x": W / 2 - 230, "w": 460.0}]
        self.combo, self.flash, self.end = 0, 0.0, 0.0
        self.throw()

    def throw(self):
        self.side = -self.side if hasattr(self, "side") else 1
        top = self.tower[-1]
        self.b = {"x": -top["w"] - 40 if self.side > 0 else W + 40, "w": top["w"], "v": self.side * min(1500, 820 + 14 * len(self.tower)), "drop": None}
        # чаще всего почти идеально, иногда заметный промах
        self.miss = 0 if self.rnd.random() < .45 else self.rnd.choice((-1, 1)) * self.rnd.uniform(8, 62)

    def tick(self, dt):
        self.flash *= math.exp(-dt * 4)
        for c in self.cut:
            c["vy"] += 2400 * dt
            c["y"] += c["vy"] * dt
            c["x"] += c["vx"] * dt
        self.cut = [c for c in self.cut if c["y"] < H + 900]
        self.cam += (max(0, len(self.tower) - 9) * self.BH - self.cam) * min(1, dt * 6)
        top, b = self.tower[-1], self.b
        if self.end:
            self.end += dt
            if self.end > 1.3:
                self.start()
            return
        if b["drop"] is None:
            b["x"] += b["v"] * dt
            goal = top["x"] + self.miss
            if (b["x"] - goal) * self.side >= 0:
                b["x"], b["drop"] = goal, 0.0
            return
        b["drop"] += dt * 9
        if b["drop"] < 1:
            return
        lo, hi = max(b["x"], top["x"]), min(b["x"] + b["w"], top["x"] + top["w"])
        y = self.y(len(self.tower))
        col = self.color(len(self.tower))
        if hi - lo < 46 or len(self.tower) > 60:
            self.cut.append({**b, "y": y, "vy": 0.0, "vx": 160 * np.sign(self.miss or 1), "col": col})
            self.end = .01
            for i in range(len(self.tower)):
                self.burst(self.tower[i]["x"] + self.tower[i]["w"] / 2, self.y(i), self.color(i), 14, 520)
            return
        if self.miss:
            self.combo = 0
            left = b["x"] < top["x"]
            self.cut.append({"x": b["x"] if left else hi, "w": b["w"] - (hi - lo), "y": y, "vy": 0.0, "vx": -220 if left else 220, "col": col})
        else:  # идеально: вспышка, а после трёх подряд блок подрастает
            self.combo += 1
            self.flash = 1.0
            for x in (lo, hi):
                self.burst(x, y + self.BH, WHITE, 12, 420)
            if self.combo >= 3:
                lo, hi = max(120, lo - 22), min(W - 120, hi + 22)
        self.tower.append({"x": lo, "w": hi - lo})
        self.throw()

    def y(self, i):
        return H - 150 - i * self.BH + self.cam

    def color(self, i):
        return bgr(self.hue((math.sin(i * .22) + 1) / 2))

    def block(self, img, x, y, w, col):
        d = self.DEPTH * .45
        poly(img, [(x, y), (x + w, y), (x + w - d, y - d * .8), (x + d, y - d * .8)], tuple(min(255, v + 50) for v in col))
        cv2.rectangle(img, (int(x), int(y)), (int(x + w), int(y + self.BH)), col, -1, cv2.LINE_AA)
        cv2.rectangle(img, (int(x), int(y + self.BH * .72)), (int(x + w), int(y + self.BH)), dim(col, .72), -1)

    def draw(self, img):
        if not self.end:
            for i, t in enumerate(self.tower):
                y = self.y(i)
                if -80 < y < H + 80:
                    self.block(img, t["x"], y, t["w"], self.color(i))
            n = len(self.tower)
            lift = 1 - min(1, self.b["drop"] or 0)
            self.block(img, self.b["x"], self.y(n) - 46 * lift, self.b["w"], self.color(n))
            if self.flash > .05:
                t = self.tower[-1]
                g = 26 * (1 - self.flash)
                cv2.rectangle(img, (int(t["x"] - g), int(self.y(n - 1) - g)), (int(t["x"] + t["w"] + g), int(self.y(n - 1) + self.BH + g)), dim(WHITE, self.flash), 4, cv2.LINE_AA)
        for c in self.cut:
            self.block(img, c["x"], c["y"], c["w"], dim(c["col"], .8))
        self.draw_common(img, [])


SCENES = {"begun": Begun, "zmeyka": Zmeyka, "bloki": Bloki, "pryzhki": Pryzhki, "bashnya": Bashnya}
