"""Что делают фоновые задачи: импорт, расшифровка, рендер, публикация."""
import json
import math
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from . import brand, banners, brain, captions, chat, config, covers, db, faces, film, fon, jobs, learn, live, llm, media, music, notify, render, rules, senses, sounds, story, tight, transcribe
from .publish import PLATFORMS, PublishError

MISSED_AFTER = 2 * 3600
SOCKET_TIMEOUT = 30  # сколько ждать молчащий сервер видео
RETRIES = 20
NETWORK = re.compile(r"timed out|timeout|connection|getaddrinfo|resolve|10054|10060|reset by peer|incomplete|"
                     r"unreachable|more expected", re.I)


# ---------- файлы ----------
def src_dir(id: str) -> Path:
    return config.SOURCES / id


def src_file(s: dict) -> Path:
    return src_dir(s["id"]) / s["file"]


def banner_file(b: dict) -> Path:
    return config.BANNERS / b["file"]


def clip_file(id: str, clean: bool = False) -> Path:
    return config.CLIPS / f"{id}{'.clean' if clean else ''}.mp4"


def cues_of(st: dict, punches_: list[float]) -> list[dict]:
    """Все звуки ролика с путями к файлам: расставленные руками и на приближениях."""
    want = [*st["cues"], *({"id": st["sfx"]["id"], "at": t, "volume": st["sfx"]["volume"]} for t in punches_[:2] if st["sfx"]["id"])]
    out = []
    for q in want:
        f = db.get("sfx", q["id"] or "")
        if f and (config.SFX / f["file"]).exists():
            out.append({"path": config.SFX / f["file"], "at": float(q["at"]), "volume": q.get("volume", 1), "gain": f.get("gain"), "lead": f.get("lead")})
    return out


def fon_file(f: dict) -> Path:
    return config.FONS / f["file"]


def streamer_of(s: dict | None) -> dict:
    """Карточка стримера, к которому привязана запись. У истории — та же, что у исходника."""
    if s and s.get("parent"):
        s = db.get("sources", s["parent"]) or s
    return db.get("streamers", s["streamer"]) or {} if s and s.get("streamer") else {}


def lang_of(s: dict | None) -> str:
    """Язык записи: что услышали, иначе что выбрали у видео, у стримера или в настройках."""
    if s and s.get("parent"):
        s = db.get("sources", s["parent"]) or s
    s = s or {}
    return s.get("heard") or s.get("lang") or streamer_of(s).get("lang") or db.setting("language", "ru") or "ru"


def lang_choice(s: dict) -> str | None:
    """Что сказать распознаванию. None — пусть определит само."""
    for x in (s.get("lang"), streamer_of(s).get("lang"), db.setting("language", "ru")):
        if x is not None:
            return x or None
    return None


def sounds_of(id: str) -> np.ndarray:
    p = src_dir(id) / "sounds.npy"
    return np.load(p) if p.exists() else np.zeros((0, 2), np.float32)


def song_of(settings: dict) -> dict | None:
    id = (settings.get("music") or {}).get("id")
    m = db.get("music", id) if id else None
    return m if m and (config.MUSIC / m["file"]).exists() else None


def kept(clip: dict) -> list[dict] | None:
    """Куски, которые останутся без пауз. None — вырезать нечего или не просили."""
    st = render.merge(render.DEFAULTS, clip["settings"])
    if not st["tight"]:
        return None
    segs = tight.segments(words_of(clip["source_id"]), clip["start"], clip["end"], loudness_of(clip["source_id"]), 60 if int(st["fps"]) == 60 else 30)
    return segs if segs[-1]["t1"] < clip["end"] - clip["start"] - 0.3 else None


def zooms_of(clip: dict, segs: list[dict] | None, pause: tuple | None) -> list[float]:
    """Приближения во времени ролика, из которого уже вырезаны паузы."""
    if not segs:
        return punches(clip, pause)
    st, song = render.merge(render.DEFAULTS, clip["settings"]), song_of(clip["settings"])
    if song and song.get("beats") and st["music"]["beat"]:  # толчки идут за музыкой, а не за записью
        return punches(tight.clip_of(clip, segs), pause)
    speed = render.clamp(st["speed"], 0.5, 2)
    got = [round(t / speed, 2) for t in (tight.place(clip["start"] + x * speed, segs) for x in _sharp(clip)) if t is not None]
    return music.on_beat(got, song["beats"], st["music"]["start"]) if song and song.get("beats") else got


def cuts_of(id: str) -> list[float]:
    p = src_dir(id) / "cuts.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else []


def seen_through(id: str) -> bool:
    return (src_dir(id) / "cuts.json").exists()


def replay_of(id: str) -> list[dict]:
    p = src_dir(id) / "replay.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else []


def loud_peak(clip: dict) -> float:
    """Самое громкое место ролика, секунды от его начала: сюда просится сильная доля музыки."""
    x = loudness_of(clip["source_id"])[int(clip["start"] / media.HOP): int(clip["end"] / media.HOP)]
    speed = render.clamp(clip["settings"].get("speed", 1), 0.5, 2)
    return round(float(np.convolve(x, np.ones(5) / 5, "same").argmax()) * media.HOP / speed, 2) if len(x) > 10 else 0.0


def punches(clip: dict, pause: tuple | None = None) -> list[float]:
    """Где приблизить, во времени ролика без баннера-паузы: резкие места или доли музыки."""
    st = render.merge(render.DEFAULTS, clip["settings"])
    song = song_of(st)
    if song and song.get("beats"):
        base = render.out_duration(clip)
        if st["music"]["beat"]:
            at, d = pause or (1e9, 0)
            got = music.pulses(song["beats"], st["music"]["start"], base + d)
            return [round(t if t < at else t - d, 2) for t in got if not at <= t < at + d]
        return [t for t in music.on_beat(_sharp(clip), song["beats"], st["music"]["start"]) if t < base - 1]
    return _sharp(clip)


def _sharp(clip: dict) -> list[float]:
    """До трёх самых резких мест."""
    a, b = clip["start"], clip["end"]
    loud = loudness_of(clip["source_id"])[int(a / media.HOP): int(b / media.HOP)]
    if len(loud) < 40:
        return []
    x = np.clip(np.convolve(loud, np.ones(5) / 5, "same") - np.median(loud) - 6, 0, 30) / 30
    x = x + 0.6 * sounds.heat(sounds_of(clip["source_id"]), media.HOP, b)[int(a / media.HOP):][: len(x)]
    speed, out = render.clamp(clip["settings"].get("speed", 1), 0.5, 2), []
    for i in np.argsort(-x, kind="stable"):
        t = i * media.HOP / speed
        if x[i] < 0.25 or len(out) >= 3:
            break
        if 0.5 < t < (b - a) / speed - 2 and all(abs(t - o) > 4 for o in out):
            out.append(round(float(max(0, t - 0.2)), 2))
    return sorted(out)


def voice_model(s: dict) -> str:
    """Для коротких кусков, скачанных разведкой, хватает терпения на лучшую модель. Самые лёгкие — значит, просили скорость."""
    mine = db.setting("whisper_model", "small")
    return transcribe.BEST if s.get("map") and mine not in ("tiny", "base") else mine


def refine(id: str, start: float, end: float, ctx: jobs.Ctx | None = None) -> None:
    """Распознаёт кусок записи заново лучшей моделью и вставляет слова на место прежних."""
    s = db.get("sources", id)
    a, b = max(0.0, start - 3), min(s["duration"], end + 3)
    tmp = src_dir(id) / f"refine{int(a * 10)}.wav"
    try:
        media.run_ffmpeg(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(src_file(s)), "-map", "0:a:0", *media.IN_TIME, "-ac", "1", "-ar", "16000", str(tmp)])
        got = transcribe.words(tmp, b - a, transcribe.BEST, lang_of(s), None, ctx.cancelled if ctx else None, " ".join(streamer_of(s).get("words") or []))
    finally:
        tmp.unlink(missing_ok=True)
    got = [{**w, "s": round(w["s"] + a, 2), "e": round(w["e"] + a, 2)} for w in got]
    old = words_of(id)
    inside = [w for w in old if a <= w["s"] < b]
    if not got:
        return
    new = transcribe.fill(got, inside, a, b)
    (src_dir(id) / "words.json").write_text(json.dumps([w for w in old if w["s"] < a] + new + [w for w in old if w["s"] >= b], ensure_ascii=False), "utf-8")


def bad_words() -> tuple[str, ...]:
    """Слова, которые пользователь добавил к словарю мата."""
    return tuple(w.strip().lower() for w in re.split(r"[,\n]", db.setting("bad_words", "")) if len(w.strip()) > 1)


def chat_of(id: str) -> list[dict]:
    p = src_dir(id) / "chat.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else []


def save_chat(id: str, msgs: list[dict]) -> None:
    (src_dir(id) / "chat.json").write_text(json.dumps(msgs, ensure_ascii=False), "utf-8")


def solid_of(b: dict | None, settings: dict) -> tuple[float, float]:
    """Доля непрозрачных точек баннера с учётом вырезанного фона."""
    p = banner_file(b).with_suffix(".rgba.npy") if b else None
    s = render.merge(render.DEFAULTS, settings)["banner"]
    round_ = 1 - (4 - math.pi) * banners.corner(s, b["width"], b["height"]) ** 2 / (b["width"] * b["height"]) if b else 1.0  # срезанные углы
    if not p or not p.exists():
        return round_, 1.0
    whole, mid = banners.solidity(np.load(p), s["chroma_color"] if s["chroma"] else None, s["chroma_sim"])
    return whole * round_, mid


def save_solid(path: Path, b: dict) -> None:
    """Уменьшенный кадр из середины баннера: по нему считаем реальную площадь."""
    w = 96
    h = max(1, round(w * b["height"] / b["width"]))
    seek = ["-ss", f"{b['duration'] / 2:.2f}"] if b["duration"] > 0.3 else []
    dec = ["-c:v", "libvpx-vp9"] if b["alpha"] and b["vcodec"] in ("vp9", "libvpx-vp9") else []
    raw = subprocess.run([config.ffmpeg(), "-v", "error", "-nostdin", *seek, *dec, "-i", str(path), "-frames:v", "1", "-vf", f"scale={w}:{h}",
                          "-f", "rawvideo", "-pix_fmt", "rgba", "-"], capture_output=True).stdout
    if len(raw) == w * h * 4:
        np.save(path.with_suffix(".rgba.npy"), np.frombuffer(raw, np.uint8).reshape(h, w, 4))


def words_of(id: str) -> list[dict]:
    p = src_dir(id) / "words.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else []


def loudness_of(id: str) -> np.ndarray:
    p = src_dir(id) / "loudness.npy"
    return np.load(p) if p.exists() else np.zeros(0)


def clip_chunks(clip: dict) -> list[dict]:
    """Строки субтитров: исправленные вручную или собранные из расшифровки."""
    saved = clip["settings"].get("captions", {}).get("chunks")
    if saved is not None:
        return saved
    inside = [w for w in words_of(clip["source_id"]) if w["e"] > clip["start"] and w["s"] < clip["end"] and not w.get("x")]
    return captions.group(inside)


# ---------- импорт ----------
def _src_error(job, text, cancelled):
    if db.get("sources", job["ref"]):
        db.update("sources", job["ref"], status="error", error=text)


def sorting(res: int) -> list[str]:
    """Порядок выбора дорожек. res — меньшая сторона кадра, поэтому вертикальные видео не ужимаются."""
    return [f"res:{res}", "fps", *(["vcodec:h264", "acodec:m4a"] if res <= 1080 else [])]


def js_runtime() -> dict:
    try:
        import deno

        return {"js_runtimes": {"deno": {"path": deno.find_deno_bin()}}}
    except (ImportError, FileNotFoundError):
        return {}


def download(url: str, folder: Path, ctx: jobs.Ctx, start=None, end=None, ear: bool = False) -> tuple[Path, str]:
    import yt_dlp

    done = 0.0

    def hook(d):
        nonlocal done
        if ctx.cancelled():
            raise media.Cancelled()
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if total:
            done = min(0.99, d.get("downloaded_bytes", 0) / total)
            ctx.progress(done, "Скачиваю видео")

    def pause(n):
        """Вызывается перед каждым повтором: ждём всё дольше, но не больше 30 секунд."""
        if ctx.cancelled():
            raise media.Cancelled()
        ctx.progress(done, "Связь прервалась, продолжаю с того же места")
        return min(2 ** n, 30)

    ctx.progress(0, "Скачиваю видео")

    opts = {"outtmpl": str(folder / "source.%(ext)s"), "noplaylist": True, "quiet": True, "no_warnings": True,
            "noprogress": True, "progress_hooks": [hook], "merge_output_format": "mp4", "ffmpeg_location": config.ffmpeg(),
            # из кода yt-dlp по умолчанию не повторяет вообще: одна заминка сети — и загрузка падает
            "socket_timeout": SOCKET_TIMEOUT, "retries": RETRIES, "fragment_retries": RETRIES, "extractor_retries": 5,
            "retry_sleep_functions": {"http": pause, "fragment": pause},
            # куски качает сам ffmpeg, у него свои настройки повторов
            "external_downloader_args": {"ffmpeg_i": [
                "-rw_timeout", str(SOCKET_TIMEOUT * 1_000_000), "-reconnect", "1", "-reconnect_streamed", "1",
                "-reconnect_on_network_error", "1", "-reconnect_delay_max", "30"]},
            "concurrent_fragment_downloads": 6, "format": "bv*+ba/b", "format_sort": sorting(db.setting("source_res", 1080))}
    opts |= js_runtime()
    if ear:  # один звук: для разведки длинной записи
        opts |= {"format": "ba[abr>=60]/ba", "format_sort": ["+abr"]}
    if start is not None or end is not None:
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(start or 0, end or float("inf"))])
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url)
        a, b = start or 0, end or 1e9
        hot = [{"start_time": p["start_time"] - a, "end_time": p["end_time"] - a, "value": p["value"]} for p in info.get("heatmap") or []
               if p["end_time"] > a and p["start_time"] < b]
        if hot:  # что зрители пересматривают чаще всего
            (folder / "replay.json").write_text(json.dumps(hot), "utf-8")
    except yt_dlp.utils.DownloadError as e:
        text = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).removeprefix("ERROR: ")
        if "not a bot" in text:
            raise media.MediaError("YouTube просит подтвердить, что ты не робот. Обычно так бывает из-за VPN или многих "
                                   "загрузок подряд. Подожди или смени сеть и нажми «Повторить»") from e
        if NETWORK.search(text):
            raise media.MediaError("Сервер видео не отвечает, связь обрывается. Нажми «Повторить». Если не поможет, смени "
                                   f"сеть или скачай видео сам и перетащи файл сюда. ({text[:160]})") from e
        raise media.MediaError(f"Не удалось скачать: {text[:400]}") from e
    files = [p for p in folder.glob("source.*") if p.suffix not in (".part", ".ytdl")]
    if not files:
        raise media.MediaError("По ссылке не нашлось видео")
    best = max(files, key=lambda p: p.stat().st_size)
    if best.stat().st_size < 2000:
        best.unlink()  # иначе при повторе yt-dlp решит, что всё уже скачано
        raise media.MediaError("Этот сайт не отдаёт видео по частям. Скачай его целиком, без времени начала и конца")
    return best, info.get("title") or url


def _import(job: dict, ctx: jobs.Ctx) -> None:
    id = job["ref"]
    s = db.get("sources", id)
    if not s:
        return
    folder = src_dir(id)
    if s.get("url") and not s.get("file"):
        db.update("sources", id, status="downloading")
        if s.get("lean") and s.get("cut_from") is None and s.get("cut_to") is None:
            from . import scout

            if scout.ear(folder) or scout.worth(s["url"]):
                if not scout.ear(folder):
                    (folder / "ear").mkdir(exist_ok=True)
                    _, title = download(s["url"], folder / "ear", ctx, ear=True)
                    if (folder / "ear" / "replay.json").exists():
                        (folder / "ear" / "replay.json").replace(folder / "replay.json")
                    db.update("sources", id, title=title)
                    if job["params"].get("chat") and (msgs := download_chat(s["url"], folder, None, None)):
                        save_chat(id, msgs)
                        db.update("sources", id, chat=len(msgs))
                jobs.add("scout", id, db.get("sources", id)["title"], transcribe=True)
                return
        path, title = download(s["url"], folder, ctx, s.get("cut_from"), s.get("cut_to"))
        db.update("sources", id, file=path.name, title=title)
        if job["params"].get("chat"):
            ctx.progress(0, "Скачиваю чат")
            msgs = download_chat(s["url"], folder, s.get("cut_from"), s.get("cut_to"))
            if msgs:
                save_chat(id, msgs)
            db.update("sources", id, chat=len(msgs))
    jobs.add("analyze", id, db.get("sources", id)["title"], transcribe=job["params"].get("transcribe"))


def channel_videos(url: str, count: int = 30) -> list[dict]:
    import yt_dlp

    url = url.rstrip("/")
    if re.fullmatch(r"https?://(www\.)?twitch\.tv/\w+", url):
        url += "/videos?filter=archives&sort=time"
    elif re.fullmatch(r"https?://(www\.)?youtube\.com/(@[^/]+|channel/[^/]+|c/[^/]+)", url):
        url += "/streams"
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "playlistend": count,
                               "socket_timeout": SOCKET_TIMEOUT}) as y:
            try:
                info = y.extract_info(url, download=False)
            except yt_dlp.utils.DownloadError:
                if not url.endswith("/streams"):
                    raise
                info = y.extract_info(url[: -len("streams")] + "videos", download=False)  # у канала нет вкладки эфиров
    except yt_dlp.utils.DownloadError as e:
        raise media.MediaError("Не удалось прочитать список записей. Проверь ссылку на канал: " + re.sub(r"\x1b\[[0-9;]*m", "", str(e))[:200]) from e
    out = []
    for v in info.get("entries") or []:
        link = v.get("url") or v.get("webpage_url")
        if link and v.get("live_status") not in ("is_live", "is_upcoming"):
            out.append({"url": link, "title": v.get("title") or link, "duration": v.get("duration"), "date": v.get("timestamp") or v.get("release_timestamp")})
    return out


def twitch_tool() -> str | None:
    """TwitchDownloaderCLI: из PATH или из папки data/bin, куда его положил пользователь."""
    return shutil.which("TwitchDownloaderCLI") or shutil.which("TwitchDownloaderCLI", path=str(config.DATA / "bin"))


def download_chat(url: str, folder: Path, start=None, end=None) -> list[dict]:
    """Чат записи: YouTube — через yt-dlp, Twitch — через TwitchDownloader. Без чата обходимся, это не ошибка."""
    try:
        if m := re.search(r"twitch\.tv/videos/(\d+)", url):
            tool, out = twitch_tool(), folder / "chat_raw.json"
            if not tool:
                return []
            args = [tool, "chatdownload", "--id", m[1], "-o", str(out)]
            args += ["-b", f"{int(start)}s"] if start else []
            args += ["-e", f"{int(end)}s"] if end else []
            subprocess.run(args, capture_output=True, timeout=3600, check=True)
        elif re.search(r"youtube\.com|youtu\.be", url):
            import yt_dlp

            opts = {"skip_download": True, "writesubtitles": True, "subtitleslangs": ["live_chat"], "outtmpl": str(folder / "chat.%(ext)s"),
                    "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "retries": RETRIES, "fragment_retries": RETRIES}
            with yt_dlp.YoutubeDL(opts) as y:
                y.extract_info(url)
            out = next(folder.glob("chat*.live_chat.json"), None)
        else:
            return []
        if not out or not out.exists():
            return []
        msgs = chat.parse(out.read_bytes())
        out.unlink()
        a = start or 0
        return [{**m, "t": round(m["t"] - a, 2)} for m in msgs if m["t"] >= a and (not end or m["t"] <= end)]
    except Exception as e:  # noqa: BLE001 — нет чата, значит ищем моменты по звуку
        jobs.log.warning("Чат не скачался: %s", e)
        return []


jobs.handler("download", "net", _src_error)(_import)


@jobs.handler("analyze", "cpu", _src_error)
def analyze(job: dict, ctx: jobs.Ctx) -> None:
    id = job["ref"]
    s = db.get("sources", id)
    if not s:
        return
    db.update("sources", id, status="analyzing", error=None)
    path, folder = src_file(s), src_dir(id)
    ctx.progress(0.02, "Читаю файл")
    info = media.probe(path)
    if info["duration"] < 1:
        raise media.MediaError("Видео короче секунды или длительность не читается")
    media.poster(path, folder / "poster.jpg", min(info["duration"] * 0.2, 60))
    w, h = media.image_size(folder / "poster.jpg")
    ctx.progress(0.05, "Готовлю просмотр")
    prev = media.make_preview(path, info, folder / "preview.mp4", lambda p: ctx.progress(0.05 + p * 0.55), ctx.cancelled)
    ctx.progress(0.6, "Слушаю звук")
    if info["acodec"]:
        np.save(folder / "loudness.npy", media.loudness(path, ctx.cancelled))
        ctx.progress(0.8, "Ищу смех и крики")
        try:
            np.save(folder / "sounds.npy", sounds.listen(path, ctx.cancelled))
        except media.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 — без модели звуков моменты находятся по громкости
            jobs.log.warning("Смех и крики не проверены: %s", e)
    if s.get("kind") == "film":
        look_through(id, path, info["duration"], ctx, 0.85)
    if not db.update("sources", id, status="ready", duration=info["duration"], width=w, height=h, fps=info["fps"],
                     has_audio=bool(info["acodec"]), preview=prev.name,
                     moments=s.get("found") or find(id, info["duration"], *((12, 25, 60) if s.get("kind") == "film" else ()))):
        shutil.rmtree(folder, ignore_errors=True)  # источник удалили, пока шёл разбор
        return
    if job["params"].get("transcribe") and info["acodec"]:
        db.update("sources", id, transcript="running")
        jobs.add("transcribe", id, s["title"])


def look_through(id: str, path: Path, duration: float, ctx: jobs.Ctx, base: float) -> None:
    """Для фильма: монтажные склейки и чёрные полосы."""
    ctx.progress(base, "Ищу склейки сцен")
    cut = film.cuts(path, duration, lambda p: ctx.progress(base + p * (0.98 - base), "Ищу склейки сцен"), ctx.cancelled)
    (src_dir(id) / "cuts.json").write_text(json.dumps(cut), "utf-8")
    db.update("sources", id, inner=film.bars(path, duration))


def _film_error(job, text, cancelled):
    db.update("sources", job["ref"], status="ready", kind="stream")


@jobs.handler("film", "cpu", _film_error)
def film_job(job: dict, ctx: jobs.Ctx) -> None:
    """Запись объявили фильмом уже после разбора."""
    s = db.get("sources", job["ref"])
    if s:
        look_through(s["id"], src_file(s), s["duration"], ctx, 0.0)
        db.update("sources", s["id"], status="ready", moments=find(s["id"], s["duration"], 12, 25, 60))


def find(id: str, duration: float, count=10, min_len=20, max_len=45) -> list[dict]:
    s = db.get("sources", id) or {}
    loud, msgs, who = loudness_of(id), chat_of(id), streamer_of(s)
    again = senses.replay_heat(replay_of(id), media.HOP, duration)
    if s.get("kind") == "film":
        return film.moments(duration, cuts_of(id), [w for w in words_of(id) if not w.get("x")], loud,
                            again + 0.4 * sounds.heat(sounds_of(id), media.HOP, duration), count, min_len, max_len)
    talk = chat.heat(msgs, loud, media.HOP, duration, who.get("ignore_chat") or ())[0] if msgs else np.zeros(max(1, int(duration / media.HOP)))
    p = sounds_of(id)
    known = learn.effects()
    out = media.find_moments(loud, duration, [w for w in words_of(id) if not w.get("x")], who.get("per_stream") or count, min_len, max_len,
                             talk + 0.5 * sounds.heat(p, media.HOP, duration) + 0.8 * again)
    for m in out:
        a, b = int(m["start"] / media.HOP), int(m["end"] / media.HOP) + 1
        q = p[int(m["start"] / sounds.STEP): int(m["end"] / sounds.STEP) + 1]
        m["why"] = [w for w, on in (("чат", talk[a:b].max(initial=0) > 0.35), ("смех", len(q) and q[:, 0].max() > 0.4),
                                    ("крик", len(q) and q[:, 1].max() > 0.4), ("пересматривают", again[a:b].max(initial=0) > 0.6)) if on]
        if k := learn.bonus(m, s, known):  # похожее на этом канале уже заходило или проваливалось
            m["taste"], m["score"] = k, max(1, min(100, m["score"] + k))
    return sorted(out, key=lambda m: -m["score"])


def _tr_error(job, text, cancelled):
    db.update("sources", job["ref"], transcript="error", transcript_error=text)


@jobs.handler("transcribe", "cpu", _tr_error)
def transcribe_job(job: dict, ctx: jobs.Ctx) -> None:
    id = job["ref"]
    s = db.get("sources", id)
    if not s:
        return
    if not s.get("has_audio"):
        raise media.MediaError("В видео нет звука")
    db.update("sources", id, transcript="running", transcript_error=None)
    ctx.progress(0, "Загружаю модель речи (первый раз — из интернета)")
    words = transcribe.words(src_file(s), s["duration"], voice_model(s), lang_choice(s),
                             lambda p: ctx.progress(p, "Распознаю речь"), ctx.cancelled, " ".join(streamer_of(s).get("words") or []),
                             lambda x: db.update("sources", id, heard=x))
    if not db.get("sources", id):
        return
    rough = src_dir(id) / "rough.json"
    if rough.exists() and llm.line("pravka"):  # лучшая модель пропускает тихое, например озвучку донатов. Мусор потом уберёт правка
        words = transcribe.fill(words, json.loads(rough.read_text("utf-8")), 0, s["duration"])
    (src_dir(id) / "words.json").write_text(json.dumps(words, ensure_ascii=False), "utf-8")
    if s.get("found"):  # моменты нашла разведка, меняем только текст: теперь он точный
        out = [{**m, "text": " ".join(w["w"] for w in words if m["start"] <= w["s"] < m["end"])[:160]} for m in db.get("sources", id)["moments"]]
    else:
        out = find(id, s["duration"], *((12, 25, 60) if s.get("kind") == "film" else ()))
    db.update("sources", id, transcript="ready", moments=out)


# ---------- рендер ----------
def _render_error(job, text, cancelled):
    if db.get("clips", job["ref"]):
        db.update("clips", job["ref"], status="draft" if cancelled else "error", error=None if cancelled else text)


@jobs.handler("render", "cpu", _render_error)
def render_job(job: dict, ctx: jobs.Ctx) -> None:
    clip = db.get("clips", job["ref"])
    if not clip:
        return
    source = db.get("sources", clip["source_id"])
    if not source:
        raise media.MediaError("Исходник удалён")
    st = render.merge(render.DEFAULTS, clip["settings"])
    bid = st["banner"]["id"]
    banner = db.get("banners", bid) if bid else None
    if bid and not banner:
        raise media.MediaError("Баннер удалён из библиотеки. Выбери другой")
    back = db.get("fons", st["fon"]["id"]) if st["layout"] == "fon" and st["fon"]["id"] else None
    if st["layout"] == "fon" and (not back or back["status"] != "ready"):
        raise media.MediaError("Залипалка не выбрана или ещё не готова")
    song = song_of(st)
    if st["music"]["id"] and not song:
        raise media.MediaError("Трек удалён из материалов. Выбери другой или убери музыку")
    logo = brand.logo_file(st["logo"]["id"])
    if st["logo"]["id"] and not logo:
        raise media.MediaError("Логотип удалён. Выбери другой или убери его")
    db.update("clips", clip["id"], status="rendering", error=None)
    ctx.progress(0, "Собираю ролик")
    words, lines, path, segs, glued = words_of(source["id"]), clip_chunks(clip), src_file(source), kept(clip), None
    real, origin_, cover = clip, source, covers.of(clip) if st["cover"]["embed"] else None
    if segs:
        glued = config.CLIPS / f"{clip['id']}.tight.mp4"
        story.cut(path, [{**g, "kind": "part"} for g in segs], (source["width"], source["height"]), source.get("has_audio"), glued,
                  on_progress=lambda p: ctx.progress(0.35 * p, "Вырезаю паузы"), cancelled=ctx.cancelled, fps=60 if int(st["fps"]) == 60 else 30)
        clip, source, path = tight.clip_of(clip, segs), {**tight.source_of(source, segs), "has_audio": True}, glued
        words, lines = tight.spans(words, segs), tight.spans(lines, segs)
    zooms = zooms_of(real, segs, render.timeline(clip, banner, words, source)[1]) if st["punch"]["on"] else []
    try:
        clean = render.render(clip, source, path, banner, banner_file(banner) if banner else None, lines, clip_file(clip["id"]),
                              lambda p: ctx.progress(0.35 + 0.65 * p if segs else p, "Собираю ролик"), ctx.cancelled, words, fon_file(back) if back else None, bad_words(),
                              bool(back and back["kind"] == "gen"), zooms, None, config.MUSIC / song["file"] if song else None, logo, db.setting("quality") == "best", cover, cues_of(st, zooms))
    finally:
        if glued:
            glued.unlink(missing_ok=True)
    clip, source = real, origin_
    size = clip_file(clip["id"]).stat().st_size
    if not db.update("clips", clip["id"], status="done", rendered_at=time.time(), size=size, clean=clean):
        clip_file(clip["id"]).unlink(missing_ok=True)
        clip_file(clip["id"], True).unlink(missing_ok=True)


# ---------- прямой эфир ----------
@jobs.handler("live", "live", _src_error)
def live_job(job: dict, ctx: jobs.Ctx) -> None:
    s = db.get("sources", job["ref"])
    if not s:
        return
    folder = src_dir(s["id"])
    folder.mkdir(parents=True, exist_ok=True)
    live.record(s, folder, ctx)
    path = live.finish(s, folder, ctx)
    db.update("sources", s["id"], status="queued", file=path.name)
    notify.send(f"Запись «{s['title']}» готова, ищу моменты")
    jobs.add("analyze", s["id"], s["title"], transcribe=job["params"].get("transcribe"))


def start_live(url: str, title: str, streamer: str | None = None, text: bool = True, more: dict | None = None) -> dict:
    s = db.insert("sources", {"title": title, "url": url, "status": "live", "live": True, "streamer": streamer, "want_text": text, **(more or {})})
    src_dir(s["id"]).mkdir(parents=True)
    jobs.add("live", s["id"], f"Эфир: {title}", transcribe=text)
    return s


def watch_streams() -> None:
    """Раз в минуту смотрит, не начался ли эфир у стримеров, за которыми просили следить."""
    busy = {s.get("streamer") for s in db.all("sources") if s["status"] == "live"}
    for w in db.all("streamers"):
        if not w.get("watch") or not w.get("url") or w["id"] in busy:
            continue
        if not live.is_live(w["url"]):
            if w.get("hold"):
                db.update("streamers", w["id"], hold=False)
        elif not w.get("hold") and live.free_gb() >= live.STOP_GB:  # hold — этот эфир остановили руками
            start_live(w["url"], f"{w['name']}, эфир {time.strftime('%d.%m %H:%M')}", w["id"], more={"auto": "on"} if w.get("auto") else None)
            notify.send(f"{w['name']} вышел в эфир, записываю")


def remind_deadlines() -> None:
    cards = {c["id"]: c for c in rules.cards()}
    for p in db.all("posts"):
        c = cards.get(p.get("profile")) or {}
        since = p.get("live_at") or p.get("published_at")
        if not c.get("submit_days") or not since or p.get("payout") or p.get("reminded") or p["status"] not in ("published", "draft_sent"):
            continue
        left = since + c["submit_days"] * 86400 - time.time()
        if 0 < left < 86400:
            db.update("posts", p["id"], reminded=True)
            notify.send(f"Завтра последний день, чтобы сдать «{p.get('title')}» для {c['name']}. {c['contact']}")


def forget_old(days: int) -> int:
    """Стирает старые записи с диска. Готовые ролики остаются. Возвращает, сколько записей стёрто."""
    if days < 1:
        return 0
    n, busy = 0, {j["ref"] for j in db.all("jobs") if j["status"] in ("queued", "running")}
    parents = {s.get("parent") for s in db.all("sources") if s["id"] in busy}
    for s in db.all("sources"):
        clips = db.all("clips", source_id=s["id"])
        if (s["status"] != "ready" or time.time() - s["created"] < days * 86400 or s["id"] in busy | parents
                or any(c["status"] in ("queued", "rendering") for c in clips)):
            continue
        for p in src_dir(s["id"]).glob("*.mp4"):
            p.unlink(missing_ok=True)
        if src_file(s).exists():
            src_file(s).unlink()
        db.update("sources", s["id"], status="archived")
        n += 1
    return n


def slow_tick() -> None:
    for job in (watch_streams, remind_deadlines, learn.collect, set_covers, lambda: forget_old(int(db.setting("keep_days", 0) or 0))):
        try:
            job()
        except Exception:  # noqa: BLE001
            jobs.log.exception("Фоновая проверка")


# ---------- истории ----------
@jobs.handler("story", "cpu", _src_error)
def story_job(job: dict, ctx: jobs.Ctx) -> None:
    """Склеивает куски в новый исходник: дальше он оформляется как обычное видео."""
    id = job["ref"]
    s = db.get("sources", id)
    if not s:
        return
    parent = db.get("sources", s["parent"])
    if not parent:
        raise media.MediaError("Исходное видео удалено, историю уже не пересобрать")
    db.update("sources", id, status="analyzing", error=None)
    spec, folder = s["story"], src_dir(id)
    peak = spec["peak"] or loudest(parent["id"], spec["parts"][-1])
    segs = story.plan(spec["parts"], peak, spec)
    ctx.progress(0.02, "Склеиваю историю")
    tmp = folder / "new.mp4"
    try:
        story.cut(src_file(parent), segs, (parent["width"], parent["height"]), parent["has_audio"], tmp, spec.get("cam"), spec.get("ads") or [],
                  lambda p: ctx.progress(0.02 + p * 0.9, "Склеиваю историю"), ctx.cancelled)
        tmp.replace(folder / "source.mp4")
    finally:
        tmp.unlink(missing_ok=True)
    path, total = folder / "source.mp4", segs[-1]["t1"]
    info = media.probe(path)
    media.poster(path, folder / "poster.jpg", total * 0.5)
    np.save(folder / "loudness.npy", media.loudness(path, ctx.cancelled))
    (folder / "words.json").write_text(json.dumps(story.words(words_of(parent["id"]), segs), ensure_ascii=False), "utf-8")
    ev = story.events(segs, spec, lagged_chat(parent), bad_words())
    if not db.update("sources", id, status="ready", file="source.mp4", preview="source.mp4", duration=info["duration"], width=info["width"],
                     height=info["height"], fps=info["fps"], has_audio=True, transcript=parent.get("transcript"), moments=[], overlays=ev,
                     joints=[g["t0"] for i, g in enumerate(segs) if i and segs[i - 1]["kind"] not in ("card", "teaser")]):
        shutil.rmtree(folder, ignore_errors=True)
        return
    end = round(min(total, info["duration"]), 3)
    mine = db.all("clips", source_id=id)
    if mine:
        for c in mine:
            st = render.merge(render.DEFAULTS, c["settings"])
            st["captions"]["chunks"] = None
            db.update("clips", c["id"], start=0.0, end=end, settings=st, status="draft", error=None)
    else:
        st = render.merge(render.DEFAULTS, s.get("base"))
        st["captions"]["chunks"], st["ads"] = None, []  # чужую рекламу закрыли при склейке
        st["speed"] = 1.0
        st = render.merge(st, brand.default())
        if st["layout"] == "crop" and len(ev):
            st["layout"] = "blur"
        db.insert("clips", {"source_id": id, "title": s["title"], "start": 0.0, "end": end, "settings": st, "status": "draft", "description": ""})


def loudest(id: str, part: dict, length: float = 1.5) -> dict | None:
    """Самые громкие полторы секунды куска: ими начинается и заканчивается история."""
    x = loudness_of(id)[int(part["start"] / media.HOP): int(part["end"] / media.HOP)]
    k = int(length / media.HOP)
    if len(x) < k:
        return None
    c = np.convolve(x, np.ones(k), "valid")
    a = part["start"] + int(c.argmax()) * media.HOP
    return {"start": round(a, 2), "end": round(min(part["end"], a + length), 2)}


def lagged_chat(s: dict) -> list[dict]:
    """Сообщения чата, сдвинутые к моменту в эфире."""
    msgs = chat_of(s["id"])
    if not msgs:
        return []
    lag = chat.heat(msgs, loudness_of(s["id"]), media.HOP, s["duration"], streamer_of(s).get("ignore_chat") or ())[1]
    return [{**m, "t": m["t"] - lag} for m in msgs if m["t"] >= lag]


# ---------- Claude ----------
def _judge_error(job, text, cancelled):
    db.update("sources", job["ref"], judging=False, judge_error=None if cancelled else text)


LONG = 600  # с какой длины запись читаем целиком: в коротком ролике всё и так на виду


def by_meaning(s: dict, who: dict, rule: str, ctx: jobs.Ctx) -> list[dict]:
    """К моментам, найденным на слух, добавляет найденные по смыслу: на спокойном стриме сильное место не громкое."""
    ctx.progress(0.01, "Читаю весь стрим")
    loud, msgs = loudness_of(s["id"]), chat_of(s["id"])
    talk = chat.heat(msgs, loud, media.HOP, s["duration"], who.get("ignore_chat") or ())[0] if msgs else None
    try:
        got = brain.scan(words_of(s["id"]), s["duration"], who.get("name") or s["title"], s.get("kind") or "stream", lang_of(s), rule, loud, media.HOP, talk,
                         lambda p: ctx.progress(0.01 + 0.1 * p, "Читаю весь стрим"))
    except brain.BrainError as e:
        jobs.log.warning("Поиск по смыслу: %s", e)
        return s["moments"]
    # балл громкости относительный: самое громкое место всегда 100, даже если это грохот игры
    out = [{**m, "local": round(0.6 * m["score"])} for m in s["moments"]]
    words = words_of(s["id"])
    for g in got[:20]:
        same = next((m for m in out if min(m["end"], g["end"]) - max(m["start"], g["start"]) > 0.5 * min(m["end"] - m["start"], g["end"] - g["start"])), None)
        if same:  # нашли оба способа: верный признак
            same.update(hint=g["hint"], local=max(same["score"], g["score"]), why=[*(same.get("why") or []), "по смыслу"])
        else:
            a, b = int(g["start"] / media.HOP), int(g["end"] / media.HOP)
            peak = g["start"] + (int(loud[a:b].argmax()) * media.HOP if len(loud[a:b]) else (g["end"] - g["start"]) / 2)
            out.append({**g, "local": g["score"], "peak": round(peak, 1), "why": ["по смыслу"], "text": " ".join(w["w"] for w in words if g["start"] <= w["s"] < g["end"])[:160]})
    return out


def sense(s: dict, moments: list[dict], ctx: jobs.Ctx | None = None) -> list[dict]:
    """Глаза и уши: для каждого момента лист кадров, события звука, интонация, пересмотры."""
    path, words, loud = src_file(s), [w for w in words_of(s["id"]) if not w.get("x")], loudness_of(s["id"])
    again, eyes, ears = replay_of(s["id"]), db.setting("ai_eyes", True), db.setting("ai_ears", False)
    face, normal = None, {}
    if eyes and s.get("kind") != "film" and path.exists():
        face = streamer_of(s).get("face") or faces.find(path, s["duration"])
    if s.get("has_audio") and path.exists():
        normal = senses.normal_voice(path, s["duration"], words, loud)
    heat = senses.replay_heat(again, media.HOP, s["duration"]) if again else None
    out = []
    for i, m in enumerate(moments):
        if ctx:
            if ctx.cancelled():
                raise media.Cancelled()
            ctx.progress(0.01 + 0.28 * i / len(moments), "Смотрю и слушаю моменты")
        d: dict = {}
        if path.exists():
            if eyes:
                d["sheet"] = senses.frames(path, m, face, s["duration"])
            if s.get("has_audio"):
                x = senses.pcm(path, m["start"], m["end"])
                try:
                    d["sounds"] = senses.events(x, m["start"])
                except Exception as e:  # noqa: BLE001 — нет модели звуков, обойдёмся интонацией
                    jobs.log.warning("События звука: %s", e)
                d["voice"] = senses.voice(m, words, loud, x, normal)
                if ears:
                    d["audio"] = senses.mp3(path, m["start"], m["end"])
        if heat is not None:
            d["replayed"] = bool(heat[int(m["start"] / media.HOP): int(m["end"] / media.HOP) + 1].max(initial=0) > 0.6)
        out.append({k: v for k, v in d.items() if v is not None})
    return out


@jobs.handler("judge", "net", _judge_error)
def judge_job(job: dict, ctx: jobs.Ctx) -> None:
    s = db.get("sources", job["ref"])
    if not s:
        return
    who = streamer_of(s)
    rule = "\n".join(filter(None, (db.setting("judge_rules", ""), who.get("ne_brat"))))
    found = by_meaning(s, who, rule, ctx) if s["duration"] >= LONG and not s.get("map") else s["moments"]
    feel = sense(s, found, ctx)
    ctx.progress(0.3, "Нейросети оценивают моменты")
    out = brain.judge(found, words_of(s["id"]), lagged_chat(s), s["duration"], who.get("name") or s["title"], rule,
                      lambda p: ctx.progress(0.3 + 0.7 * p, "Нейросети оценивают моменты"), feel, s.get("kind") or "stream", lang_of(s), learn.taste())
    db.update("sources", s["id"], moments=out, judging=False, judge_error=None)


# ---------- ролики и посты ----------
def from_url(url: str, **more) -> dict:
    """Ставит ссылку на скачивание."""
    s = db.insert("sources", {"title": url, "url": url, "status": "queued", "want_text": True, "want_chat": False, **more})
    src_dir(s["id"]).mkdir(parents=True)
    jobs.add("download", s["id"], url, transcribe=s["want_text"], chat=s["want_chat"])
    return s


def new_clips(s: dict, moments: list[dict], settings: dict | None = None, vary: bool = False, decide: bool = True) -> list[dict]:
    """Ролики из моментов записи: шаблон стримера, фирменный стиль, у каждого свой кусок залипалки."""
    from . import desk

    who = streamer_of(s)
    settings = desk.dress(render.merge(render.DEFAULTS, settings), who)
    settings["captions"]["chunks"] = None
    back = db.get("fons", settings["fon"]["id"]) if settings["fon"]["id"] else None
    n, out = len(db.all("clips", source_id=s["id"])), []
    for i, m in enumerate(moments):
        a, b = round(max(0.0, float(m["start"])), 3), round(min(float(s["duration"]), float(m["end"])), 3)
        st = render.merge(settings, {"hook": {"text": m["card"]}} if m.get("card") else {})
        if back and back.get("duration"):
            st["fon"]["start"] = round(random.uniform(0, max(0, back["duration"] - (b - a))), 1)
        if vary:
            st = desk.vary(st, [c["settings"] for c in out[-3:]])
        st = render.merge(st, brand.default())
        known = next((k for k in s.get("moments") or [] if abs(k["start"] - float(m.get("was") or m["start"])) < 0.01), None)
        if known and decide:
            desk.decide(s["id"], known, True)
        out.append(db.insert("clips", {"source_id": s["id"], "title": f"Ролик {n + i + 1}", "start": a, "end": b, "settings": st, "status": "draft",
                                       "description": who.get("description") or "",
                                       **({"moment": {k: known[k] for k in ("why", "score", "marks", "by") if known.get(k)}} if known else {})}))
    return out


def new_post(clip: dict, acc: dict, title, description, privacy: str | None, paid: bool, when: float | None) -> dict:
    speech = lang_of(db.get("sources", clip["source_id"]))
    # YouTube сам выпустит ролик по расписанию, поэтому публичный отправляем сразу
    remote = acc["platform"] == "yt" and when and privacy == "public"
    p = db.insert("posts", {
        "clip_id": clip["id"], "account_id": acc["id"], "platform": acc["platform"], "account_name": acc["name"],
        "title": str(title or "")[:300], "description": str(description or "")[:5000], "privacy": privacy, "paid": paid, "scheduled_at": when,
        "live_at": when if remote else None, "profile": clip["settings"].get("profile"), "status": "scheduled",
        "speech": speech, "lang": clip.get("lang") or speech})
    if remote or not when:
        enqueue_post(p)
    return p


def set_covers() -> None:
    """Обложки на YouTube ставятся, только когда он закончил обрабатывать ролик."""
    for p in db.all("posts", status="published"):
        if p["platform"] != "yt" or p.get("cover") or not p.get("remote_id") or time.time() - p["created"] > 7 * 86400 or time.time() - (p.get("cover_try") or 0) < 300:
            continue
        pic, acc = covers.of(db.get("clips", p["clip_id"])), db.get("accounts", p.get("account_id") or "")
        if not pic or not acc:
            continue
        db.update("posts", p["id"], cover_try=time.time())
        try:
            if PLATFORMS["yt"].set_cover(acc, p["remote_id"], pic.read_bytes()):
                db.update("posts", p["id"], cover="set")
        except PublishError as e:
            db.update("posts", p["id"], cover="failed", cover_error=str(e)[:300])


# ---------- тексты роликов ----------
def ideas(c: dict) -> dict:
    """Три надписи, текст обложки, подпись к посту и хештеги."""
    s = db.get("sources", c["source_id"])
    words = [w for w in words_of(s["id"]) if not w.get("x")]
    inside = [w for w in words if w["e"] > c["start"] and w["s"] < c["end"]]
    if not inside:
        raise media.MediaError("Сначала распознай речь: историю ищем по словам")
    before = " ".join(w["w"] for w in words if c["start"] - 60 <= w["s"] < c["start"])
    msgs = [m for m in lagged_chat(s) if c["start"] <= m["t"] <= c["end"] + 5]
    who, sheet = streamer_of(s), None
    if db.setting("ai_eyes", True) and src_file(s).exists():
        sheet = senses.frames(src_file(s), {**c, "peak": c["start"] + loud_peak(c)}, who.get("face"), s["duration"])
    return brain.titles(inside, before, msgs, who.get("name") or s["title"], sheet, s.get("kind") or "stream", c.get("lang") or lang_of(s), learn.taste())


def make_covers(id: str, text: str, place: str = "middle", count: int = 4) -> list[dict]:
    """Варианты обложки из самых удачных кадров ролика."""
    c = db.get("clips", id)
    s, st = db.get("sources", c["source_id"]), render.merge(render.DEFAULTS, c["settings"])
    if not src_file(s).exists():
        raise media.MediaError("Исходник стёрт с диска, кадры взять неоткуда")
    back = db.get("fons", st["fon"]["id"]) if st["layout"] == "fon" and st["fon"]["id"] else None
    if st["layout"] == "fon" and (not back or back["status"] != "ready"):
        raise media.MediaError("Залипалка не выбрана или ещё не готова")
    speed = render.clamp(st["speed"], 0.5, 2)
    times = covers.moments(src_file(s), c, c["start"] + loud_peak(c) * speed, count)
    return covers.make(c, s, src_file(s), times, text[:60], place, (fon_file(back), back["kind"] == "gen") if back else None)


def tidy_clip(id: str) -> list[dict]:
    """Просит нейросеть исправить ошибки распознавания в субтитрах ролика."""
    c = db.get("clips", id)
    s = db.get("sources", c["source_id"])
    lines = captions.phrases([x for x in clip_chunks(c) if x["text"] and x["e"] > c["start"] and x["s"] < c["end"]])
    if not lines:
        raise media.MediaError("В этом куске речи не нашлось")
    p, who = src_dir(s["id"]) / "rough.json", streamer_of(s)
    rough = " ".join(w["w"] for w in (json.loads(p.read_text("utf-8")) if p.exists() else []) if c["start"] - 2 <= w["s"] < c["end"] + 2)
    got = brain.tidy([x["text"] for x in lines], rough, who.get("name") or s["title"], c.get("lang") or lang_of(s), who.get("words") or [])
    st = render.merge(render.DEFAULTS, c["settings"])
    st["captions"]["chunks"] = [x for a, t in zip(lines, got) for x in captions.refit(a, t)]
    db.update("clips", id, settings=st, **({"status": "draft"} if c["status"] == "done" else {}))
    return st["captions"]["chunks"]


def translate_clip(id: str, to: str) -> dict:
    """Копия ролика на другом языке: субтитры, надпись, концовка, название и описание."""
    c = db.get("clips", id)
    s = db.get("sources", c["source_id"])
    st = render.merge(render.DEFAULTS, c["settings"])
    lines = captions.phrases([x for x in clip_chunks(c) if x["text"] and x["e"] > c["start"] and x["s"] < c["end"]])
    r = brain.translate(transcribe.LANGS[to], streamer_of(s).get("name") or s["title"], [x["text"] for x in lines],
                        {"hook": st["hook"]["text"], "outro": st["outro"]["text"], "title": c["title"], "description": c.get("description") or ""})
    st["captions"]["chunks"] = [x for p, t in zip(lines, r["lines"]) for x in captions.spread(p, t)]
    st["captions"]["on"] = bool(lines)
    st["hook"]["text"], st["outro"]["text"] = r["hook"], r["outro"]
    return db.insert("clips", {"source_id": c["source_id"], "title": r["title"] or f"{c['title']}, {to.upper()}", "start": c["start"], "end": c["end"],
                               "settings": st, "status": "draft", "description": r["description"], "lang": to, "from": id,
                               **{k: c[k] for k in ("moment", "auto") if c.get(k)}})


# ---------- фоны под вебку ----------
def _fon_error(job, text, cancelled):
    if cancelled:
        db.delete("fons", job["ref"])
    else:
        db.update("fons", job["ref"], status="error", error=text)


@jobs.handler("fon", "cpu", _fon_error)
def fon_job(job: dict, ctx: jobs.Ctx) -> None:
    f = db.get("fons", job["ref"])
    if not f:
        return
    out = config.FONS / f"{f['id']}.mp4"
    part = config.FONS / f"{f['id']}.part.mp4"
    try:
        if f["kind"] == "gen":
            ctx.progress(0, "Рисую залипалку")
            fon.make(f["mode"], f["seed"], f["duration"], part, f.get("palette"), lambda p: ctx.progress(p, "Рисую залипалку"), ctx.cancelled)
        else:  # своё видео приводим к нужному виду: без звука, проиграет любой браузер
            ctx.progress(0, "Готовлю залипалку")
            src = config.FONS / f["raw"]
            media.run_ffmpeg(["-i", str(src), "-t", "600", "-an", "-vf", "scale='min(1920,iw)':-2,fps=30", "-c:v", "libx264", "-preset", "veryfast",
                              "-crf", "21", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(part)],
                             min(600, f["duration"]), lambda p: ctx.progress(p, "Готовлю залипалку"), ctx.cancelled)
            src.unlink(missing_ok=True)
        part.replace(out)
        info = media.probe(out)
        media.poster(out, config.FONS / f"{f['id']}.jpg", info["duration"] / 2)
    finally:
        part.unlink(missing_ok=True)
    db.update("fons", f["id"], status="ready", file=out.name, duration=info["duration"], width=info["width"], height=info["height"])


# ---------- публикация ----------
def _publish_error(job, text, cancelled):
    p = db.update("posts", job["ref"], status="cancelled" if cancelled else "error", error=text)
    if p and not cancelled:
        notify.send(f"Не опубликовал «{p.get('title')}» в {p.get('account_name')}: {text}")


@jobs.handler("publish", "net", _publish_error)
def publish_job(job: dict, ctx: jobs.Ctx) -> None:
    post = db.get("posts", job["ref"])
    if not post or not db.claim("posts", post["id"], "queued", "publishing"):
        return
    acc, clip = db.get("accounts", post["account_id"]), db.get("clips", post["clip_id"])
    if not acc:
        raise media.MediaError("Аккаунт отключён")
    path = clip_file(post["clip_id"], bool(clip and clip.get("clean") and acc["platform"] == "yt"))  # на YouTube — без мата
    if not clip or clip["status"] != "done" or not path.exists():
        raise media.MediaError("Готового файла нет. Собери ролик заново")
    ctx.progress(0, "Отправляю")
    if acc["platform"] == "ig" and clip.get("cover"):
        post = {**post, "cover_ms": covers.moment_ms(clip, path)}
    result = PLATFORMS[acc["platform"]].publish(acc, path, post, lambda p: ctx.progress(p, "Отправляю"))
    db.update("posts", post["id"], published_at=time.time(), error=None, **result)


def enqueue_post(post: dict) -> None:
    if db.claim("posts", post["id"], "scheduled", "queued"):
        clip = db.get("clips", post["clip_id"]) or {}
        jobs.add("publish", post["id"], post.get("title") or clip.get("title") or "Публикация")


def scheduler() -> None:
    now = time.time()
    for p in db.all("posts", status="scheduled"):
        if p["scheduled_at"] > now:
            continue
        if now - p["scheduled_at"] > MISSED_AFTER:  # компьютер был выключен — не вываливаем всё разом
            db.update("posts", p["id"], status="missed", error="Программа была закрыта в назначенное время")
        else:
            enqueue_post(p)
