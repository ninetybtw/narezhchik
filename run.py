"""Запуск: python run.py"""
import sys
import threading
import webbrowser

import uvicorn

from app import config

if __name__ == "__main__":
    url = f"http://127.0.0.1:{config.PORT}"
    print(f"\n  Нарезчик открыт: {url}\n  Не закрывай это окно, пока работаешь.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, log_level="warning")
