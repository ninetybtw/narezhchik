"""Маленькое хранилище на SQLite: у каждой записи id и JSON-документ."""
import json
import os
import sqlite3
import threading
import time
import uuid

from . import config

TABLES = ("sources", "clips", "banners", "fons", "sfx", "music", "logos", "fonts", "brands", "streamers", "decisions", "templates", "advertisers", "accounts", "posts", "jobs",
          "settings")
_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def connect() -> None:
    global _conn
    config.ensure_dirs()
    path = config.DATA / "narezchik.db"
    with _lock:
        if _conn:
            _conn.close()
        _conn = sqlite3.connect(path, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        for t in TABLES:
            _conn.execute(f"CREATE TABLE IF NOT EXISTS {t} (id TEXT PRIMARY KEY, created REAL, doc TEXT)")
        _conn.commit()
    if os.name == "posix":
        os.chmod(path, 0o600)  # внутри токены соцсетей


def _check(table: str) -> str:
    if table not in TABLES:
        raise ValueError(table)
    return table


def _row(r) -> dict:
    return {**json.loads(r[2]), "id": r[0], "created": r[1]}


def insert(table: str, doc: dict, id: str | None = None) -> dict:
    id = id or uuid.uuid4().hex[:12]
    now = time.time()
    with _lock:
        _conn.execute(f"INSERT INTO {_check(table)} VALUES (?,?,?)", (id, now, json.dumps(doc, ensure_ascii=False)))
        _conn.commit()
    return {**doc, "id": id, "created": now}


def get(table: str, id: str) -> dict | None:
    with _lock:
        r = _conn.execute(f"SELECT * FROM {_check(table)} WHERE id=?", (id,)).fetchone()
    return _row(r) if r else None


def all(table: str, **match) -> list[dict]:
    with _lock:
        rows = _conn.execute(f"SELECT * FROM {_check(table)} ORDER BY created, rowid").fetchall()
    docs = [_row(r) for r in rows]
    return [d for d in docs if _every(d.get(k) == v for k, v in match.items())]


def _every(it) -> bool:
    return next((False for x in it if not x), True)


def update(table: str, id: str, **changes) -> dict | None:
    """Меняет только указанные поля, атомарно."""
    with _lock:
        cur = get(table, id)
        if not cur:
            return None
        cur.update(changes)
        doc = {k: v for k, v in cur.items() if k not in ("id", "created")}
        _conn.execute(f"UPDATE {table} SET doc=? WHERE id=?", (json.dumps(doc, ensure_ascii=False), id))
        _conn.commit()
        return cur


def claim(table: str, id: str, frm: str, to: str) -> bool:
    """Переводит status frm → to; True только у того, кто успел первым."""
    with _lock:
        cur = get(table, id)
        if not cur or cur.get("status") != frm:
            return False
        update(table, id, status=to)
        return True


def delete(table: str, id: str) -> None:
    with _lock:
        _conn.execute(f"DELETE FROM {_check(table)} WHERE id=?", (id,))
        _conn.commit()


def setting(key: str, default=None):
    r = get("settings", key)
    return r["value"] if r else default


def set_setting(key: str, value) -> None:
    with _lock:
        if get("settings", key):
            update("settings", key, value=value)
        else:
            insert("settings", {"value": value}, id=key)
