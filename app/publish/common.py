import threading
import time

import httpx

from .. import db

_locks: dict[str, threading.Lock] = {}


class PublishError(Exception):
    pass


def client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(60, read=300, write=300))


def fresh_token(account: dict, refresh) -> str:
    """Живой access_token; обновляет под замком: у TikTok refresh_token одноразовый."""
    with _locks.setdefault(account["id"], threading.Lock()):
        acc = db.get("accounts", account["id"])
        if not acc:
            raise PublishError("Аккаунт отключён")
        t = acc["tokens"]
        if t.get("expires_at") and t["expires_at"] < time.time() + 120:
            t = {**t, **refresh(t)}
            db.update("accounts", acc["id"], tokens=t)
        return t["access_token"]


def need_setting(*keys: str) -> list[str]:
    vals = [db.setting(k) for k in keys]
    if not all(vals):
        raise PublishError("Сначала заполни ключи приложения в разделе «Настройки»")
    return vals


def read_at(path, offset: int, size: int) -> bytes:
    with open(path, "rb") as f:
        f.seek(offset)
        return f.read(size)
