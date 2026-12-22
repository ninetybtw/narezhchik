"""Очередь фоновых задач: тяжёлые идут по одной, сетевые — по две."""
import logging
import queue
import threading
import time

from . import db, media

log = logging.getLogger("narezchik")
_queues = {"cpu": queue.Queue(), "net": queue.Queue(), "live": queue.Queue()}
_live: dict[str, dict] = {}  # прогресс держим в памяти, чтобы не дёргать диск
_cancel: set[str] = set()
_handlers: dict[str, tuple] = {}
_started = False
hooks: list = []  # что позвать, когда задача закончилась


class Ctx:
    def __init__(self, id: str):
        self.id = id

    def progress(self, value: float, message: str | None = None) -> None:
        cur = _live.setdefault(self.id, {})
        cur["progress"] = round(float(value), 3)
        if message is not None:
            cur["message"] = message

    def cancelled(self) -> bool:
        return self.id in _cancel


def handler(kind: str, lane: str, on_error=None):
    """on_error(job, текст, отменено) приводит запись в порядок, если задача не удалась."""
    def deco(fn):
        _handlers[kind] = (fn, lane, on_error)
        return fn
    return deco


def add(kind: str, ref: str, title: str, **params) -> dict:
    job = db.insert("jobs", {"kind": kind, "ref": ref, "title": title, "params": params, "status": "queued"})
    _queues[_handlers[kind][1]].put(job["id"])
    return job


def cancel(id: str) -> None:
    job = db.get("jobs", id)
    if not job:
        return
    _cancel.add(id)
    if db.claim("jobs", id, "queued", "cancelled"):
        _fail(job, "Отменено", True)


def cancel_ref(ref: str) -> None:
    for j in db.all("jobs", ref=ref):
        if j["status"] in ("queued", "running"):
            cancel(j["id"])


def _fail(job: dict, text: str, cancelled: bool) -> None:
    on_error = _handlers[job["kind"]][2]
    if on_error:
        on_error(job, text, cancelled)


def settle(job: dict) -> None:
    for fn in hooks:
        try:
            fn(job)
        except Exception:  # noqa: BLE001
            log.exception("После задачи %s", job["kind"])


def listing() -> list[dict]:
    jobs = db.all("jobs")
    active = [j for j in jobs if j["status"] in ("queued", "running")]
    recent = [j for j in jobs if j["status"] not in ("queued", "running")][-15:]
    return [{**{k: j.get(k) for k in ("id", "kind", "ref", "title", "status", "error", "created")}, **_live.get(j["id"], {})}
            for j in active + recent[::-1]]


def _run(lane: str) -> None:
    while True:
        id = _queues[lane].get()
        if not db.claim("jobs", id, "queued", "running"):
            continue
        job = db.get("jobs", id)
        try:
            _handlers[job["kind"]][0](job, Ctx(id))
            db.update("jobs", id, status="done")
        except media.Cancelled:
            db.update("jobs", id, status="cancelled")
            _fail(job, "Отменено", True)
        except Exception as e:  # noqa: BLE001 — задача не должна уронить очередь
            log.exception("Задача %s", job["kind"])
            text = str(e).strip() or type(e).__name__
            db.update("jobs", id, status="error", error=text[:1000])
            _fail(job, text[:1000], False)
        finally:
            _live.pop(id, None)
            _cancel.discard(id)
        settle(job)


def recover() -> None:
    """После перезапуска: прерванное ставим заново, кроме публикаций — чтобы не выложить дважды."""
    for j in db.all("jobs"):
        if j["status"] not in ("queued", "running"):
            if time.time() - j["created"] > 14 * 86400:
                db.delete("jobs", j["id"])
        elif j["kind"] == "publish" and j["status"] == "running":
            text = "Программа закрылась во время отправки. Проверь аккаунт: ролик мог успеть выйти."
            db.update("jobs", j["id"], status="error", error=text)
            _fail(j, text, False)
        else:
            db.update("jobs", j["id"], status="queued")
            _queues[_handlers[j["kind"]][1]].put(j["id"])


def start(scheduler=None, slow=None) -> bool:
    """→ True, если это первый запуск."""
    global _started
    if _started:
        return False
    _started = True
    recover()
    for lane in ("cpu", "net", "net", "live", "live"):
        threading.Thread(target=_run, args=(lane,), daemon=True).start()
    if scheduler:
        def tick():
            while True:
                try:
                    scheduler()
                except Exception:  # noqa: BLE001
                    log.exception("Планировщик")
                time.sleep(10)
        threading.Thread(target=tick, daemon=True).start()
    if slow:
        def crawl():
            while True:
                time.sleep(60)
                slow()
        threading.Thread(target=crawl, daemon=True).start()
    return True
