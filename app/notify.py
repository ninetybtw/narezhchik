"""Сообщения в Telegram через бота пользователя."""
import logging
import re

import httpx

from . import db

log = logging.getLogger("narezchik")


class NotifyError(Exception):
    pass


def client() -> httpx.Client:
    return httpx.Client(timeout=15)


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
    for u in reversed(_call(token, "getUpdates")):
        chat = (u.get("message") or {}).get("chat")
        if chat:
            db.set_setting("tg_chat", chat["id"])
            _call(token, "sendMessage", chat_id=chat["id"], text="Нарезчик подключён. Сюда придут сильные моменты эфира, сроки сдачи и ошибки публикации.")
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
