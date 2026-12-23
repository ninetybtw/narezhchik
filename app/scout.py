"""Длинная запись: слушаем её целиком, а картинку в хорошем качестве качаем только для сильных мест.

Пятичасовой стрим в 1080p60 — это 15 ГБ и больше часа распознавания. Звук того же стрима — 300 МБ.
Сильные места склеиваются в один короткий исходник, и дальше он ничем не отличается от обычного видео.
"""
import json
import logging
import shutil
import subprocess
from pathlib import Path

import numpy as np

from . import chat, config, db, jobs, llm, media, sounds, tasks, transcribe

log = logging.getLogger("narezchik")
LONG = 2400  # с сорока минут записи это уже выгодно
BEFORE, AFTER, NEAR, TOTAL = 25, 20, 20, 2400  # запас вокруг момента, что склеивать вместе и сколько качать всего, секунд
FAST = "base"  # для разведки точность слов не важна, начисто речь распознаётся потом
RATE = 8000


def worth(url: str) -> bool:
    """Длинная ли запись и отдаёт ли сайт звук отдельно от тяжёлой картинки."""
    import yt_dlp

    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": tasks.SOCKET_TIMEOUT, "extractor_retries": 3, **tasks.js_runtime()}) as y:
            i = y.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError:
        return False  # внятную ошибку покажет обычная загрузка
    fs = i.get("formats") or []
    return (i.get("duration") or 0) >= LONG and i.get("live_status") != "is_live" and any(f.get("vcodec") == "none" and f.get("acodec") != "none" for f in fs) and any(f.get("vcodec") not in (None, "none") for f in fs)


def ear(folder: Path) -> Path | None:
    return next((p for p in sorted((folder / "ear").glob("source.*")) if p.suffix not in (".part", ".ytdl")), None)


def plan(moments: list[dict], duration: float, count: int) -> list[tuple[float, float]]:
    """Какие куски качать: лучшие моменты с запасом, соседние вместе."""
    out: list[list[float]] = []
    for m in sorted(moments, key=lambda m: -m.get("local", m["score"]))[:count]:
        a, b = max(0.0, m["start"] - BEFORE), min(duration, m["end"] + AFTER)
        if sum(y - x for x, y in out) + b - a > TOTAL:
            break
        out.append([a, b])
    out.sort()
    glued: list[list[float]] = []
    for a, b in out:
        if glued and a - glued[-1][1] < NEAR:
            glued[-1][1] = max(b, glued[-1][1])
        else:
            glued.append([a, b])
    return [(round(a, 1), round(b, 1)) for a, b in glued]


def pcm(path: Path, start: float = 0, sec: float | None = None) -> np.ndarray:
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-nostdin", "-ss", f"{max(0, start):.3f}", *(["-t", f"{sec:.3f}"] if sec else []), "-i", str(path), "-map", "0:a:0", *media.IN_TIME, "-ac", "1",
                          "-ar", str(RATE), "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def locate(whole: Path, piece: Path, at: float, guess: float, sec: float = 12, around: float = 45) -> float | None:
    """Какой секунде записи соответствует секунда at файла piece. Сайты режут видео неточно, поэтому сверяем сам звук."""
    x, lo = pcm(piece, at, sec), max(0.0, guess - around)
    y = pcm(whole, lo, sec + 2 * around)
    if len(x) < RATE * 3 or len(y) <= len(x) or x.std() < 1e-4:
        return None
    n = 1 << int(np.ceil(np.log2(len(x) + len(y))))
    c = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x - x.mean(), n)), n)[: len(y) - len(x) + 1]
    e = np.cumsum(np.insert(y.astype(np.float64) ** 2, 0, 0))
    c = c / (np.sqrt(np.maximum(e[len(x):] - e[: -len(x)], 1e-6)) * np.sqrt(float((x**2).sum())))
    k = int(c.argmax())
    return lo + k / RATE if c[k] > 0.4 else None


def shift(items: list[dict], spans: list[dict], *keys: str) -> list[dict]:
    """Время записи → время склейки. Что не попало в куски целиком началом, пропадает."""
    out = []
    for x in items:
        for g in spans:
            if g["start"] <= x[keys[0]] < g["start"] + g["t1"] - g["t0"]:
                y = dict(x)
                for k in keys:
                    y[k] = round(min(g["t1"], g["t0"] + x[k] - g["start"]), 2)
                out.append(y)
                break
    return out


def origin(s: dict | None, t: float) -> float:
    """Время склейки → секунда настоящей записи."""
    for g in (s or {}).get("map") or []:
        if g["t0"] <= t <= g["t1"]:
            return g["start"] + t - g["t0"]
    return t + ((s or {}).get("cut_from") or 0)


@jobs.handler("scout", "cpu", tasks._src_error)
def listen(job: dict, ctx: jobs.Ctx) -> None:
    """Слушает всю запись и решает, что скачивать. Сделанное не повторяет: после сбоя продолжит с того же места."""
    s = db.get("sources", job["ref"])
    if not s:
        return
    id, folder = s["id"], tasks.src_dir(s["id"])
    path = ear(folder)
    if not path:
        raise media.MediaError("Звук записи потерялся. Нажми «Повторить»")
    db.update("sources", id, status="listening", error=None)
    dur = media.length(path)
    db.update("sources", id, duration=dur, has_audio=True)
    if not (folder / "loudness.npy").exists():
        ctx.progress(0.01, "Слушаю запись")
        np.save(folder / "loudness.npy", media.loudness(path, ctx.cancelled))
    if not (folder / "sounds.npy").exists():
        ctx.progress(0.05, "Ищу смех и крики")
        try:
            np.save(folder / "sounds.npy", sounds.listen(path, ctx.cancelled))
        except media.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("Смех и крики не проверены: %s", e)
    if not (folder / "words.json").exists():
        ctx.progress(0.1, "Быстро распознаю речь")
        mine = db.setting("whisper_model", "small")
        words = transcribe.words(path, dur, FAST if mine != "tiny" else mine, tasks.lang_choice(s), lambda p: ctx.progress(0.1 + 0.8 * p, "Быстро распознаю речь"), ctx.cancelled,
                                 " ".join(tasks.streamer_of(s).get("words") or []), lambda x: db.update("sources", id, heard=x), fast=True)
        (folder / "words.json").write_text(json.dumps(words, ensure_ascii=False), "utf-8")
    s = db.get("sources", id)
    film = s.get("kind") == "film"
    count = max(8, min(16, 2 * int((db.setting("pilot") or {}).get("count") or 5) + 2))
    found = tasks.find(id, dur, count, *((25, 60) if film else (20, 45)))
    s = db.update("sources", id, moments=found)
    if llm.line("poisk"):
        ctx.progress(0.92, "Читаю весь стрим")
        who = tasks.streamer_of(s)
        rule = "\n".join(filter(None, (db.setting("judge_rules", ""), who.get("ne_brat"))))
        found = tasks.by_meaning(s, who, rule, ctx)
    spans = plan(found, dur, count)
    if not spans:
        raise media.MediaError("В записи не нашлось ни одного живого места")
    db.update("sources", id, moments=found, want=spans)
    jobs.add("fetch", id, s["title"], transcribe=job["params"].get("transcribe"))


class Part:
    """Прогресс одного куска внутри общей полосы."""

    def __init__(self, ctx, k, n):
        self.ctx, self.k, self.n = ctx, k, n

    def cancelled(self):
        return self.ctx.cancelled()

    def progress(self, value, message=None):
        self.ctx.progress(0.9 * (self.k + value) / self.n, f"Скачиваю сильное место {self.k + 1} из {self.n}")


@jobs.handler("fetch", "net", tasks._src_error)
def fetch(job: dict, ctx: jobs.Ctx) -> None:
    s = db.get("sources", job["ref"])
    if not s:
        return
    id, folder = s["id"], tasks.src_dir(s["id"])
    db.update("sources", id, status="fetching", error=None)
    files, spans, whole = [], s["want"], ear(folder)
    for k, (a, b) in enumerate(spans):
        box = folder / f"part{k:02}"
        got = [p for p in box.glob("source.*") if p.suffix not in (".part", ".ytdl")] if (box / "ok").exists() else []
        if not got:
            shutil.rmtree(box, ignore_errors=True)
            box.mkdir()
            got = [tasks.download(s["url"], box, Part(ctx, k, len(spans)), a, b)[0]]
            (box / "ok").touch()
        files.append(got[0])
    ctx.progress(0.92, "Склеиваю сильные места")
    out = folder / "source.mp4"
    glue(files, out, ctx)
    marks, t = [], 0.0
    for f, (a, _) in zip(files, spans):
        n = media.probe(f)["duration"]
        at = min(4.0, n / 4)
        real = locate(whole, out, t + at, a + at)
        marks.append({"t0": round(t, 3), "t1": round(t + n, 3), "start": round((a + at if real is None else real) - at, 3)})
        t += n
    keep = lambda items, *k: shift(items, marks, *k)  # noqa: E731
    found = [{**m, "peak": round(min(m["end"], max(m["start"], m.get("peak", m["start"]))), 1)} for m in keep([m for m in s["moments"]], "start", "end", "peak") if m["end"] - m["start"] >= 6]
    if msgs := tasks.chat_of(id):
        k = chat.heat(msgs, tasks.loudness_of(id), media.HOP, s["duration"])[1]
        db.update("sources", id, chat=len(msgs), lag=k)
        tasks.save_chat(id, keep(msgs, "t"))
    hot = [{"start_time": p["start_time"], "end_time": p["end_time"], "value": p["value"]} for p in tasks.replay_of(id)]
    if hot:
        (folder / "replay.json").write_text(json.dumps([{**p, "end_time": p["start_time"] + w} for p, w in ((x, x["end_time"] - x["start_time"]) for x in keep(hot, "start_time"))]), "utf-8")
    (folder / "rough.json").write_text(json.dumps(keep(tasks.words_of(id), "s", "e"), ensure_ascii=False), "utf-8")  # пригодится, когда будем править субтитры
    for n in ("words.json", "loudness.npy", "sounds.npy"):  # считаем заново уже по склейке
        (folder / n).unlink(missing_ok=True)
    for f in files:
        shutil.rmtree(f.parent, ignore_errors=True)
    shutil.rmtree(folder / "ear", ignore_errors=True)
    db.update("sources", id, file=out.name, map=marks, full=s["duration"], found=found, moments=found, want=None)
    jobs.add("analyze", id, s["title"], transcribe=job["params"].get("transcribe"))


def glue(files: list[Path], out: Path, ctx) -> None:
    """Картинка одного качества склеивается без пересжатия, звук выравниваем по меткам времени."""
    part, note = out.with_name("glue.mp4"), out.with_name("glue.txt")
    note.write_text("".join("file '%s'\n" % str(f).replace("\\", "/").replace("'", "'\\''") for f in files), "utf-8")
    kinds = {tuple(media.probe(f)[k] for k in ("width", "height", "vcodec", "acodec", "pix_fmt")) for f in files}
    how = ["-c:v", "copy", *media.IN_TIME, "-c:a", "aac", "-b:a", "192k"] if len(kinds) == 1 else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:-1:-1,setsar=1",
                                                 *media.IN_TIME, "-c:a", "aac", "-b:a", "192k"]
    try:
        media.run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(note), "-map", "0:v:0", "-map", "0:a:0", *how, "-movflags", "+faststart", str(part)],
                         sum(media.probe(f)["duration"] for f in files), None, ctx.cancelled)
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
        note.unlink(missing_ok=True)

