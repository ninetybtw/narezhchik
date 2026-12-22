"""Запись прямого эфира: Streamlink качает, ffmpeg режет на части, чат Twitch читается параллельно.

Обрыв связи начинает новую часть, а не теряет эфир. После конца части склеиваются в обычный исходник.
"""
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import chat, config, db, jobs, media, notify, sounds

PART = 600  # секунд в одной части
STOP_GB, WARN_GB = 20, 50
GONE = 180  # столько секунд ждём возвращения эфира
IRC = ("irc.chat.twitch.tv", 6697)
_stop: set[str] = set()


def free_gb() -> float:
    return shutil.disk_usage(config.DATA).free / 1e9


def tool(*args: str) -> list[str]:
    return [sys.executable, "-m", "streamlink", "--no-config", *args]


def is_live(url: str) -> bool:
    try:
        r = subprocess.run(tool("--json", url), capture_output=True, text=True, timeout=60)
        return bool(json.loads(r.stdout or "{}").get("streams"))
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return False


def twitch_login(url: str) -> str | None:
    m = re.search(r"twitch\.tv/(\w+)/?(?:[?#].*)?$", url or "")
    return m[1].lower() if m and m[1] not in ("videos", "directory") else None


class TwitchChat(threading.Thread):
    """Читает чат канала без входа в аккаунт. Время — секунды от начала записи."""

    def __init__(self, login: str, out: Path, started: float, address=IRC, tls: bool = True):
        super().__init__(daemon=True)
        self.login, self.out, self.started, self.address, self.tls = login, out, started, address, tls
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.is_set():
            try:
                self._read()
            except OSError:
                pass
            self.done.wait(5)

    def _read(self) -> None:
        raw = socket.create_connection(self.address, timeout=15)
        with (ssl.create_default_context().wrap_socket(raw, server_hostname=self.address[0]) if self.tls else raw) as s:
            s.sendall(f"NICK justinfan{int(time.time()) % 90000 + 1000}\r\nJOIN #{self.login}\r\n".encode())
            s.settimeout(5)
            buf, quiet = b"", time.time()
            while not self.done.is_set():
                try:
                    data = s.recv(8192)
                except TimeoutError:
                    if time.time() - quiet > 400:  # Twitch шлёт PING раз в пять минут: молчит дольше — связь умерла
                        return
                    continue
                if not data:
                    return
                quiet = time.time()
                *lines, buf = (buf + data).split(b"\r\n")
                for line in lines:
                    if line.startswith(b"PING"):
                        s.sendall(b"PONG" + line[4:] + b"\r\n")
                    elif m := re.match(rb":(\w+)!\S+ PRIVMSG #\w+ :(.*)", line):
                        self._save(m[1].decode(), m[2].decode("utf-8", "replace"))

    def _save(self, user: str, text: str) -> None:
        with open(self.out, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time() - self.started, 2), "user": user, "text": text[:300]}, ensure_ascii=False) + "\n")


def read_chat(path: Path) -> list[dict]:
    out = []
    for line in path.read_text("utf-8").splitlines() if path.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue  # недописанная строка после аварийного выключения
    return out


def stop(id: str) -> None:
    _stop.add(id)


def record(s: dict, folder: Path, ctx: jobs.Ctx) -> None:
    """Пишет эфир, пока он идёт. Части лежат в folder/live/<номер подхода>_<номер части>.ts"""
    parts = folder / "live"
    parts.mkdir(parents=True, exist_ok=True)
    if free_gb() < STOP_GB:
        raise media.MediaError(f"На диске меньше {STOP_GB} ГБ, запись не начата. Освободи место")
    started = s.get("live_started") or time.time()
    db.update("sources", s["id"], live_started=started, status="live")
    login = twitch_login(s["url"])
    reader = TwitchChat(login, folder / "chat.jsonl", started) if login else None
    if reader:
        reader.start()
    watch = Watcher(s, folder, started)
    run, lost, warned = len({p.name.split("_")[0] for p in parts.glob("*.ts")}), None, False
    try:
        while s["id"] not in _stop and not ctx.cancelled():
            began = time.time()
            db.update("sources", s["id"], live_runs={**(db.get("sources", s["id"]).get("live_runs") or {}), str(run): round(began - started, 2)})
            wrote = _one_run(s, parts, run, ctx, watch)
            if s["id"] in _stop or ctx.cancelled():
                break
            if free_gb() < STOP_GB:
                notify.send(f"Запись «{s['title']}» остановлена: на диске меньше {STOP_GB} ГБ")
                break
            if free_gb() < WARN_GB and not warned:
                warned = notify.send(f"На диске осталось {free_gb():.0f} ГБ, запись «{s['title']}» продолжается")
            if wrote:
                run, lost = run + 1, None
            lost = lost or time.time()
            if time.time() - lost > GONE:
                break
            ctx.progress(0, "Эфир прервался, жду возвращения")
            for _ in range(10):
                if s["id"] in _stop or ctx.cancelled():
                    break
                time.sleep(1)
    finally:
        _stop.discard(s["id"])
        if reader:
            reader.done.set()
    if ctx.cancelled():
        raise media.Cancelled()


def _one_run(s: dict, parts: Path, run: int, ctx: jobs.Ctx, watch: "Watcher") -> bool:
    """Одно непрерывное подключение. True, если что-то записалось."""
    sl = subprocess.Popen(tool("--stdout", "--loglevel", "none", "--stream-segment-attempts", "5", s["url"], "1080p60,1080p,best"),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    ff = subprocess.Popen([config.ffmpeg(), "-v", "error", "-nostdin", "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-f", "segment",
                           "-segment_time", str(PART), "-segment_format", "mpegts", "-reset_timestamps", "1", str(parts / f"{run:03}_%04d.ts")],
                          stdin=sl.stdout, stderr=subprocess.DEVNULL)
    sl.stdout.close()
    tick = 0
    try:
        while ff.poll() is None:
            if s["id"] in _stop or ctx.cancelled() or free_gb() < STOP_GB:
                break
            time.sleep(1)
            tick += 1
            size = sum(p.stat().st_size for p in parts.glob("*.ts"))
            ctx.progress(0, f"Идёт запись: {clock(time.time() - watch.started)}, {size / 1e9:.1f} ГБ")
            if tick % 30 == 0:
                watch.look()
    finally:
        sl.terminate()  # ffmpeg дочитает остаток и сам закроет файл
        try:
            sl.wait(10)
            ff.wait(20)
        except subprocess.TimeoutExpired:
            for p in (sl, ff):
                p.kill()
                p.wait()
    return any(p.stat().st_size > 50_000 for p in parts.glob(f"{run:03}_*.ts"))


def clock(sec: float) -> str:
    return f"{int(sec) // 3600}:{int(sec) // 60 % 60:02}:{int(sec) % 60:02}"


class Watcher:
    """Пока эфир идёт, замечает всплески чата и смех с криком и пишет в Telegram."""

    def __init__(self, s: dict, folder: Path, started: float):
        self.s, self.folder, self.started, self.told, self.heard = s, folder, started, -1e9, set()

    def look(self) -> None:
        try:
            for t, why in self._bursts() + self._shouts():
                if t - self.told > 120:
                    self.told = t
                    notify.send(f"Сильный момент в эфире «{self.s['title']}»: {why}, {clock(t)} от начала записи")
        except Exception as e:  # noqa: BLE001 — подсказка не должна оборвать запись
            jobs.log.warning("Слежение за эфиром: %s", e)

    def _bursts(self) -> list[tuple[float, str]]:
        msgs = read_chat(self.folder / "chat.jsonl")
        now = time.time() - self.started
        if now < 120 or not msgs:
            return []
        z = chat.robust_z(chat.series(msgs, now), chat.AROUND // chat.WIN)
        i = len(z) - 8 + int(np.argmax(z[-8:-1])) if len(z) > 8 else 0
        return [(max(0, i * chat.WIN - chat.DEFAULT_LAG), "взрыв чата")] if z[i] >= 7 else []

    def _shouts(self) -> list[tuple[float, str]]:
        out = []
        runs = db.get("sources", self.s["id"]).get("live_runs") or {}
        files = sorted((self.folder / "live").glob("*.ts"))
        for p in files[:-1]:  # последняя часть ещё пишется
            if p.name in self.heard:
                continue
            self.heard.add(p.name)
            q = sounds.listen(p)
            if len(q) and q.max() > 0.7:
                run, k = p.stem.split("_")
                i, kind = np.unravel_index(q.argmax(), q.shape)
                out.append((runs.get(str(int(run)), 0) + int(k) * PART + i * sounds.STEP, "крик" if kind else "смех"))
        return out


def finish(s: dict, folder: Path, ctx: jobs.Ctx) -> Path:
    """Склеивает части в один файл и сводит время чата: во время обрывов видео нет, а чат шёл."""
    files = [p for p in sorted((folder / "live").glob("*.ts")) if p.stat().st_size > 50_000]
    if not files:
        raise media.MediaError("Эфир не записался: канал не в эфире или ссылка неверная")
    ctx.progress(0.1, "Склеиваю запись")
    lst = folder / "live" / "list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in files), "utf-8")
    out = folder / "source.mp4"
    media.run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-bsf:a", "aac_adtstoasc",
                      "-movflags", "+faststart", str(out)])
    runs, spans, t = (db.get("sources", s["id"]) or s).get("live_runs") or {}, [], 0.0
    for run in sorted({p.stem.split("_")[0] for p in files}):
        dur = sum(media.probe(p)["duration"] for p in files if p.stem.startswith(run + "_"))
        spans.append((float(runs.get(str(int(run)), t)), dur, t))  # когда началось, сколько длилось, где в склейке
        t += dur
    msgs = [{**m, "t": round(at + m["t"] - a, 2)} for m in read_chat(folder / "chat.jsonl") for a, d, at in spans if a <= m["t"] < a + d]
    if msgs:
        (folder / "chat.json").write_text(json.dumps(msgs, ensure_ascii=False), "utf-8")
        db.update("sources", s["id"], chat=len(msgs))
    shutil.rmtree(folder / "live", ignore_errors=True)
    (folder / "chat.jsonl").unlink(missing_ok=True)
    return out
