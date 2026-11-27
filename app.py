"""Local HTTP entry point for the lesson editor."""

import argparse
import errno
import json
import logging
import mimetypes
import re
import socket
import tempfile
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

from studio import BASE, Jobs
from uploads import multipart

MIMES = {"pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "html": "text/html; charset=utf-8"}
JOB_PATH = re.compile(r"/api/jobs/([0-9a-f]{32})(?:/(export|reselect|asset)/?(.*))?")
DEFAULT_PORT = 8765
ADDRESS_IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}


class StudioServer(ThreadingHTTPServer):
    jobs: Jobs
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, content, kind, **headers):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_json(self, status, data):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def read_json(self, limit):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Ожидалось тело запроса в формате JSON.")
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= limit:
            raise ValueError("Некорректный размер запроса.")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError("Ожидался объект JSON.")  # noqa: TRY004 -- invalid HTTP payload
        return data

    def serve_file(self, path):
        size = path.stat().st_size
        first, last = 0, size - 1
        ranged = self.headers.get("Range")
        if ranged:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", ranged)
            if not match or not any(match.groups()):
                return self.reply(416, b"", "text/plain", **{"Content-Range": f"bytes */{size}"})
            left, right = match.groups()
            first = int(left) if left else max(0, size - int(right))
            last = min(last, int(right)) if left and right else last
            if first > last:
                return self.reply(416, b"", "text/plain", **{"Content-Range": f"bytes */{size}"})
        self.send_response(206 if ranged else 200)
        self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(last - first + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if ranged:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as file:
            file.seek(first)
            remaining = last - first + 1
            while remaining:
                chunk = file.read(min(remaining, 256 * 1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def dispatch(self):
        server = cast(StudioServer, self.server)
        port = server.server_port
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return self.send_json(403, {"error": "Допустимо только локальное подключение."})
        if self.command == "POST" and self.headers.get("Origin", f"http://{host}") != f"http://{host}":
            return self.send_json(403, {"error": "Откройте приложение по его локальному адресу."})
        path = unquote(urlsplit(self.path).path)
        jobs = server.jobs
        if self.command == "POST" and path == "/api/jobs":
            with multipart(self.rfile, self.headers.get("Content-Type", ""),
                           int(self.headers.get("Content-Length", 0))) as fields:
                key = jobs.submit(fields)
            return self.send_json(202, {"id": key})
        job = JOB_PATH.fullmatch(path)
        if job:
            key, op, resource = job.groups()
            if self.command == "POST" and op == "reselect" and not resource:
                return self.send_json(200, jobs.reselect(key, self.read_json(4096)))
            if self.command == "POST" and op == "export" and not resource:
                fmt, content = jobs.export(key, self.read_json(2 * 1024 * 1024))
                return self.reply(200, content, MIMES[fmt], **{"Content-Disposition": f'attachment; filename="lesson.{fmt}"'})
            if self.command in {"GET", "HEAD"}:
                if op is None:
                    return self.send_json(200, jobs.snapshot(key))
                if op == "asset":
                    return self.serve_file(jobs.asset(key, resource))
        static = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/styles.css": "styles.css"}
        if path in static and self.command in {"GET", "HEAD"}:
            return self.serve_file(BASE / "web" / static[path])
        self.send_json(404, {"error": "Такой страницы нет."})

    def handle_request(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except (ValueError, UnicodeError) as exc:
            self.send_json(400, {"error": str(exc)})
        except (KeyError, FileNotFoundError):
            self.send_json(404, {"error": "Файл или задача не найдены."})
        except Exception:
            logging.getLogger(__name__).exception("Local editor error")
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Не удалось выполнить операцию. Подробности в журнале запуска."})

    do_GET = do_HEAD = do_POST = handle_request


def main():
    parser = argparse.ArgumentParser(description="Редактор видеоуроков")
    parser.add_argument("--port", type=int, help=f"Локальный порт. По умолчанию {DEFAULT_PORT} или свободный порт")
    parser.add_argument("--model", type=Path, help="JSON обученной модели отбора")
    parser.add_argument("--open-browser", action="store_true", help="Открыть редактор в браузере")
    args = parser.parse_args()
    model = json.loads(args.model.read_text(encoding="utf-8")) if args.model else None
    with tempfile.TemporaryDirectory(prefix="lesson-studio-") as storage:
        port = DEFAULT_PORT if args.port is None else args.port
        try:
            server = StudioServer(("127.0.0.1", port), Handler)
        except OSError as exc:
            if exc.errno not in ADDRESS_IN_USE:
                raise
            if args.port is not None:
                parser.exit(1, f"Порт {port} уже занят. Укажите другой порт или запустите редактор без --port.\n")
            server = StudioServer(("127.0.0.1", 0), Handler)
        with server:
            jobs = Jobs(storage, model=model)
            server.jobs = jobs
            url = f"http://127.0.0.1:{server.server_port}"
            print(url, flush=True)
            try:
                if args.open_browser:
                    try:
                        opened = webbrowser.open(url)
                    except (OSError, webbrowser.Error):
                        opened = False
                    if not opened:
                        logging.getLogger(__name__).warning("Откройте редактор вручную по адресу %s", url)
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                jobs.pool.shutdown(wait=True)


if __name__ == "__main__":
    main()
