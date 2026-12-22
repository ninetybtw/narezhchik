"""Сообщения в Telegram через бота пользователя."""
import json
import logging
import re
import threading
import time

import httpx

from . import db

log = logging.getLogger("narezchik")


class NotifyError(Exception):
    pass


def client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(15, read=300, write=300))


def _call(token: str, method: str, **data) -> dict:
    if not re.fullmatch(r"\d+:[\w-]{20,}", token):
        raise NotifyError("Токен бота выглядит так: 123456:ABC... Его выдаёт @BotFather")
    try:
        with client() as c:
            j = c.post(f"https://api.telegram.org/bot{token}/{method}", json=data).json()
    except (httpx.HTTPError, ValueError) as e:
        raise NotifyError("Telegram не отвечает") from e  # без адреса: в нём токен
    if not j.get("ok"):
        raise NotifyError(f"Telegram: {j.get('description')}")
    return j["result"]


def connect() -> str:
    """Находит чат: пользователь должен был написать боту любое сообщение."""
    token = db.setting("tg_token", "")
    with _line:
        got = _call(token, "getUpdates")
    for chat in [*((u.get("message") or {}).get("chat") for u in reversed(got)), _seen.pop("chat", None)]:
        if chat:
            db.set_setting("tg_chat", chat["id"])
            _call(token, "sendMessage", chat_id=chat["id"], text="Нарезчик подключён. Сюда придут готовые ролики автопилота, сильные моменты эфира, сроки сдачи и ошибки. Пришли ссылку на видео, и я сделаю из него ролики.")
            return chat.get("username") or chat.get("title") or chat.get("first_name") or str(chat["id"])
    raise NotifyError("Напиши своему боту любое сообщение и нажми ещё раз")


def send(text: str) -> bool:
    """Молча пропускает, если Telegram не подключён: уведомление не должно ломать работу."""
    token, chat = db.setting("tg_token"), db.setting("tg_chat")
    if not token or not chat:
        return False
    try:
        _call(token, "sendMessage", chat_id=chat, text=text[:3500])
        return True
    except NotifyError as e:
        log.warning("Уведомление не ушло: %s", e)
        return False


MAX_FILE = 49_000_000  # бот может отправить до 50 МБ
_seen: dict = {}  # кто писал боту, пока программа слушала
_line = threading.Lock()


def video(path, caption: str, buttons: list[tuple[str, str]]) -> int | None:
    """Ролик с кнопками. → номер сообщения или None."""
    token, chat = db.setting("tg_token"), db.setting("tg_chat")
    if not token or not chat:
        return None
    keys = json.dumps({"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]})
    try:
        with client() as c, open(path, "rb") as f:
            j = c.post(f"https://api.telegram.org/bot{token}/sendVideo", data={"chat_id": str(chat), "caption": caption[:1000], "supports_streaming": "true", "width": "1080", "height": "1920",
                                                                               "reply_markup": keys}, files={"video": ("clip.mp4", f, "video/mp4")}).json()
        if not j.get("ok"):
            raise NotifyError(f"Telegram: {j.get('description')}")
        return j["result"]["message_id"]
    except (httpx.HTTPError, ValueError, KeyError, NotifyError) as e:
        log.warning("Видео не ушло в Telegram: %s", type(e).__name__ if isinstance(e, httpx.HTTPError) else e)
        return None


def poll(on_button, on_message, wait: int = 20) -> int:
    """Один заход за новостями: нажатые кнопки и сообщения. Слушаем только чат хозяина."""
    token, chat = db.setting("tg_token"), db.setting("tg_chat")
    if not token or not chat:
        return 0
    with _line:
        got = _call(token, "getUpdates", offset=db.setting("tg_offset", 0) or 0, timeout=wait, allowed_updates=["message", "callback_query"])
    for u in got:
        db.set_setting("tg_offset", u["update_id"] + 1)  # сначала запоминаем: одно нажатие не выложит ролик дважды
        q, m = u.get("callback_query"), u.get("message") or {}
        try:
            if q:
                msg = q.get("message") or {}
                if (msg.get("chat") or {}).get("id") != chat:
                    continue
                text = on_button(str(q.get("data") or ""))
                _call(token, "answerCallbackQuery", callback_query_id=q["id"], text=text[:190])
                if not text.startswith("Ролик сейчас"):  # решено: убираем кнопки и пишем, чем кончилось
                    _call(token, "editMessageCaption", chat_id=chat, message_id=msg["message_id"], caption=f"{(msg.get('caption') or '')[:800]}\n\n→ {text}"[:1000])
            elif (m.get("chat") or {}).get("id") == chat:
                _call(token, "sendMessage", chat_id=chat, text=on_message(str(m.get("text") or ""))[:3500])
            elif m.get("chat"):
                _seen["chat"] = m["chat"]
        except Exception as e:  # noqa: BLE001 — одно сообщение не должно оглушить бота
            log.exception("Сообщение из Telegram")
            if (m.get("chat") or {}).get("id") == chat:
                send(f"Не получилось: {e}" if isinstance(e, ValueError) or hasattr(e, "kind") else "Не получилось, подробности в окне программы")
    return len(got)


def listen(on_button, on_message) -> None:
    while True:
        try:
            if not (db.setting("tg_token") and db.setting("tg_chat")):
                time.sleep(5)
                continue
            poll(on_button, on_message)
        except NotifyError as e:
            log.warning("Telegram: %s", e)
            time.sleep(15)
        except Exception:  # noqa: BLE001
            log.exception("Telegram")
            time.sleep(30)
