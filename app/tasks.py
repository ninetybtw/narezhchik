"""Что делают фоновые задачи: импорт, расшифровка, рендер, публикация."""
import json
import re
import shutil
import time
from pathlib import Path

import numpy as np

from . import captions, config, db, jobs, media, render, transcribe
from .publish import PLATFORMS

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


def clip_file(id: str) -> Path:
    return config.CLIPS / f"{id}.mp4"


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
    inside = [w for w in words_of(clip["source_id"]) if w["e"] > clip["start"] and w["s"] < clip["end"]]
    return captions.group(inside)


# ---------- импорт ----------
def _src_error(job, text, cancelled):
    if db.get("sources", job["ref"]):
        db.update("sources", job["ref"], status="error", error=text)


def download(url: str, folder: Path, ctx: jobs.Ctx, start=None, end=None) -> tuple[Path, str]:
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
            "format": "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"}
    try:
        import deno

        opts["js_runtimes"] = {"deno": {"path": deno.find_deno_bin()}}
    except (ImportError, FileNotFoundError):
        pass
    if start is not None or end is not None:
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(start or 0, end or float("inf"))])
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url)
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
        path, title = download(s["url"], folder, ctx, s.get("cut_from"), s.get("cut_to"))
        db.update("sources", id, file=path.name, title=title)
    jobs.add("analyze", id, db.get("sources", id)["title"], transcribe=job["params"].get("transcribe"))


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
    if not db.update("sources", id, status="ready", duration=info["duration"], width=w, height=h, fps=info["fps"],
                     has_audio=bool(info["acodec"]), preview=prev.name, moments=find(id, info["duration"])):
        shutil.rmtree(folder, ignore_errors=True)  # источник удалили, пока шёл разбор
        return
    if job["params"].get("transcribe") and info["acodec"]:
        jobs.add("transcribe", id, s["title"])


def find(id: str, duration: float, count=10, min_len=20, max_len=45) -> list[dict]:
    return media.find_moments(loudness_of(id), duration, words_of(id), count, min_len, max_len)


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
    words = transcribe.words(src_file(s), s["duration"], db.setting("whisper_model", "small"), db.setting("language", "ru"),
                             lambda p: ctx.progress(p, "Распознаю речь"), ctx.cancelled)
    if not db.get("sources", id):
        return
    (src_dir(id) / "words.json").write_text(json.dumps(words, ensure_ascii=False), "utf-8")
    db.update("sources", id, transcript="ready", moments=find(id, s["duration"]))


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
    bid = render.merge(render.DEFAULTS, clip["settings"])["banner"]["id"]
    banner = db.get("banners", bid) if bid else None
    if bid and not banner:
        raise media.MediaError("Баннер удалён из библиотеки. Выбери другой")
    db.update("clips", clip["id"], status="rendering", error=None)
    ctx.progress(0, "Собираю ролик")
    render.render(clip, source, src_file(source), banner, banner_file(banner) if banner else None, clip_chunks(clip),
                  clip_file(clip["id"]), lambda p: ctx.progress(p, "Собираю ролик"), ctx.cancelled)
    size = clip_file(clip["id"]).stat().st_size
    if not db.update("clips", clip["id"], status="done", rendered_at=time.time(), size=size):
        clip_file(clip["id"]).unlink(missing_ok=True)


# ---------- публикация ----------
def _publish_error(job, text, cancelled):
    db.update("posts", job["ref"], status="cancelled" if cancelled else "error", error=text)


@jobs.handler("publish", "net", _publish_error)
def publish_job(job: dict, ctx: jobs.Ctx) -> None:
    post = db.get("posts", job["ref"])
    if not post or not db.claim("posts", post["id"], "queued", "publishing"):
        return
    acc, clip = db.get("accounts", post["account_id"]), db.get("clips", post["clip_id"])
    if not acc:
        raise media.MediaError("Аккаунт отключён")
    path = clip_file(post["clip_id"])
    if not clip or clip["status"] != "done" or not path.exists():
        raise media.MediaError("Готового файла нет. Собери ролик заново")
    ctx.progress(0, "Отправляю")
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
