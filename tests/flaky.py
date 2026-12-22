"""Сервер, который отдаёт файл частями и зависает на первых `stalls` запросах."""
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def serve(data: bytes, stalls: int, hang: float = 5):
    log = []

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_HEAD(self):
            self.reply(b"", len(data), 200)

        def reply(self, body, length, code, extra=()):
            self.send_response(code)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            a = int(m[1]) if m else 0
            b = int(m[2]) + 1 if m and m[2] else len(data)
            part = data[a:b]
            extra = [("Content-Range", f"bytes {a}-{a + len(part) - 1}/{len(data)}")] if m else []
            big = len(part) > 50_000
            log.append(a)
            try:
                if big and self.server.left > 0:
                    self.server.left -= 1
                    self.reply(part[: len(part) // 3], len(part), 206 if m else 200, extra)
                    self.wfile.flush()
                    time.sleep(hang)
                    self.close_connection = True
                    return
                self.reply(part, len(part), 206 if m else 200, extra)
            except OSError:
                pass

        def log_message(self, *_):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.daemon_threads = True
    s.left = stalls
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}/video.mp4", log
