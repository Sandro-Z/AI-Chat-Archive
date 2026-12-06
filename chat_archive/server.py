from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .importer import Chat, ImportIssue, MAX_UPLOAD, Message, PROVIDERS, read_archive
from .library import Library
from .migration import chat_sections, generate_memory, write_bundle
from . import windows


STATIC = Path(__file__).resolve().parent / "static"
ASSETS = {
    "/markdown-it.min.js": ("markdown-it.min.js", "text/javascript; charset=utf-8"),
    "/message-format.js": ("message-format.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
CHAT_PATH = re.compile(r"/api/chat/([0-9a-f]{28})(/download)?")
SOURCES = {"all", *PROVIDERS}
MAX_MEMORY = 1024 * 1024
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
       "img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class ArchiveServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, library: Library, *, desktop=False, save_exports=False):
        self.token = secrets.token_urlsafe(32)
        self.library = library
        self.desktop = desktop
        self.save_exports = save_exports
        self.import_lock = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        # Request values and exception messages can contain imported material.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "ChatArchive"
    sys_version = ""

    def setup(self):
        self.request.settimeout(120)
        super().setup()

    def log_message(self, format, *args):
        pass

    def headers_for(self, status, media, size, filename=None):
        self.send_response_only(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()

    def bytes(self, data, media, *, status=HTTPStatus.OK, filename=None):
        self.headers_for(status, media, len(data), filename)
        self.wfile.write(data)

    def json(self, data, *, status=HTTPStatus.OK):
        return self.bytes(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                          status=status)

    def fail(self, text, status=HTTPStatus.BAD_REQUEST):
        return self.json({"error": text}, status=status)

    def send_error(self, code, message=None, explain=None):
        return self.fail("请求无法处理。", code)

    def approved(self, *, api=False):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site")
        if host != f"127.0.0.1:{self.server.server_port}" or origin not in (None, self.server.origin):
            self.fail("请使用应用提供的本机地址。", HTTPStatus.FORBIDDEN)
            return False
        if api and (site not in (None, "same-origin", "none") or not hmac.compare_digest(
            self.headers.get("X-Archive-Token", "").encode(), self.server.token.encode()
        )):
            self.fail("会话已结束，请刷新本机页面。", HTTPStatus.FORBIDDEN)
            return False
        return True

    def content_length(self, limit):
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            raise ImportIssue("请求缺少有效的文件长度。")
        raw_count = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,16}", raw_count):
            raise ImportIssue("请求缺少有效的文件长度。")
        count = int(raw_count)
        if count > limit:
            raise ImportIssue("文件超过当前请求的大小上限。")
        return count

    def selection(self):
        url = urlsplit(self.path)
        raw = parse_qs(url.query, max_num_fields=10)
        source = raw.get("source", ["all"])[0]
        if source not in SOURCES:
            raise ImportIssue("请选择有效的对话来源。")
        return url.path, raw, source

    def do_GET(self):
        try:
            path = self.path.partition("?")[0]
            if not self.approved(api=path.startswith("/api/")):
                return
            if path == "/":
                page = (STATIC / "index.html").read_text(encoding="utf-8")
                page = page.replace("ARCHIVE_TOKEN", self.server.token).replace(
                    "DESKTOP_MODE", "yes" if self.server.desktop else "no"
                ).replace("SAVE_EXPORTS", "yes" if self.server.save_exports else "no")
                self.bytes(page.encode(), "text/html; charset=utf-8")
            elif path in ASSETS:
                name, media = ASSETS[path]
                self.bytes((STATIC / name).read_bytes(), media)
            elif path.startswith("/api/"):
                self.get_api()
            else:
                self.fail("页面不存在。", HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except (ImportIssue, ValueError):
            self.fail("请求参数无效。")
        except Exception:
            self.fail("本地读取失败。请检查剩余存储空间并重试。", HTTPStatus.INTERNAL_SERVER_ERROR)

    def get_api(self):
        path, query, source = self.selection()
        library = self.server.library
        if path == "/api/list":
            offset = query.get("offset", ["0"])[0]
            if not re.fullmatch(r"[0-9]{1,8}", offset):
                raise ImportIssue("页码无效。")
            self.json(library.listing(query.get("q", [""])[0].strip()[:256], source, int(offset)))
        elif match := CHAT_PATH.fullmatch(path):
            self.get_chat(library, match[1], match[2])
        elif path == "/api/memory":
            self.json({"text": library.memory()})
        elif path == "/api/memory/candidates":
            self.json(generate_memory(library, source))
        elif path == "/api/bundle":
            with tempfile.TemporaryDirectory(prefix="ai-chat-archive-") as tempdir:
                target = Path(tempdir) / "migration.zip"
                write_bundle(library, source, target)
                self.headers_for(HTTPStatus.OK, "application/zip", target.stat().st_size,
                                 "AI-chat-migration.zip")
                with target.open("rb") as bundle:
                    shutil.copyfileobj(bundle, self.wfile)
        else:
            self.fail("页面不存在。", HTTPStatus.NOT_FOUND)

    def get_chat(self, library, chat_id, download, *, save=False):
        chat = library.chat(chat_id)
        if chat is None:
            return self.fail("这条对话不存在。", HTTPStatus.NOT_FOUND)
        if not download:
            return self.json(chat)
        document = Chat(chat_id, chat["source"], chat["title"], chat["date"],
                        [Message(**message) for message in chat["messages"]])
        body = "".join(chat_sections(document)).lstrip().encode()
        filename = f"chat-{chat_id}.md"
        if save:
            return self.save_export(filename, lambda target: target.write_bytes(body))
        return self.bytes(body, "text/markdown; charset=utf-8", filename=filename)

    def save_export(self, filename, write):
        folder = self.server.library.path.parent / "Exports"
        folder.mkdir(exist_ok=True, mode=0o700)
        original = Path(filename)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        destination = folder / f"{original.stem}-{stamp}-{secrets.token_hex(4)}{original.suffix}"
        with tempfile.TemporaryDirectory(prefix=".save-", dir=folder) as tempdir:
            staged = Path(tempdir) / filename
            write(staged)
            staged.replace(destination)
        return self.json({"path": str(destination.resolve())})

    def do_POST(self):
        try:
            if not self.approved(api=True):
                return
            path, _, source = self.selection()
            if path == "/api/import":
                self.import_file(source)
            elif path == "/api/memory":
                length = self.content_length(MAX_MEMORY)
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
                    raise ImportIssue("记忆文本格式无效。")
                self.server.library.save_memory(payload["text"])
                self.json({"saved": True})
            elif path == "/api/bundle" and self.server.save_exports:
                self.save_export("AI-chat-migration.zip",
                                 lambda target: write_bundle(self.server.library, source, target))
            elif self.server.save_exports and (match := CHAT_PATH.fullmatch(path)) and match[2]:
                self.get_chat(self.server.library, match[1], match[2], save=True)
            elif path == "/api/exit" and self.server.desktop:
                self.json({"closed": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.fail("页面不存在。", HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except ImportIssue as error:
            self.fail(str(error))
        except (ValueError, UnicodeError):
            self.fail("请求无法解析。")
        except Exception:
            self.fail("本地写入失败。请检查剩余存储空间并重试。", HTTPStatus.INTERNAL_SERVER_ERROR)

    def import_file(self, source):
        filename = unquote(self.headers.get("X-Archive-Filename", "")).replace("\\", "/").rsplit("/", 1)[-1]
        if Path(filename).suffix.casefold() not in (".zip", ".json", ".html", ".htm"):
            raise ImportIssue("请选择官方导出的 ZIP、JSON 或 HTML 文件。")
        count = self.content_length(MAX_UPLOAD)
        if not count:
            raise ImportIssue("文件为空。")
        if not self.server.import_lock.acquire(blocking=False):
            return self.fail("正在处理另一个导出文件，请稍候重试。", HTTPStatus.CONFLICT)
        try:
            with tempfile.TemporaryDirectory(prefix="ai-chat-archive-") as tempdir:
                export = Path(tempdir) / "original"
                with export.open("wb") as stream:
                    while count:
                        block = self.rfile.read(min(1024 * 1024, count))
                        if not block:
                            raise ImportIssue("文件传输中断。")
                        stream.write(block)
                        count -= len(block)
                parsed = read_archive(export, filename, "auto" if source == "all" else source)
                self.json(self.server.library.import_result(parsed))
        finally:
            self.server.import_lock.release()


def default_data_dir() -> Path:
    if os.name == "nt":
        return windows.documents_folder() / "AI-Chat-Archive"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "ai-chat-archive"


def edge_path() -> Path | None:
    for directory in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(directory)
        if base:
            path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.is_file():
                return path
    return None


def main():
    parser = argparse.ArgumentParser(description="Local AI Chat Archive")
    packaged = os.name == "nt" and getattr(sys, "frozen", False)
    parser.add_argument("--port", type=int, default=0 if packaged else 8765,
                        help="local port; use 0 for an available port")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--open", action="store_true", help="open the local page in the default browser")
    parser.add_argument("--desktop", action="store_true", default=packaged,
                        help="open a dedicated Edge window on Windows")
    parser.add_argument("--no-browser", action="store_true", help="run the local service without opening a window")
    options = parser.parse_args()
    if not 0 <= options.port <= 65535:
        parser.error("port must be between 0 and 65535")
    try:
        data_dir = options.data_dir or default_data_dir()
        if os.name == "nt":
            previous = windows.legacy_database() if options.data_dir is None else None
            windows.prepare_data_directory(data_dir, previous)
        library = Library(data_dir)
        server = ArchiveServer(options.port, library, desktop=options.desktop,
                               save_exports=options.desktop and os.name == "nt")
    except (OSError, ValueError, sqlite3.Error):
        if packaged and not options.no_browser:
            windows.show_startup_error()
        parser.exit(1, "Unable to open the local library or listen on the requested port.\n")
    if sys.stdout is not None:
        print(f"AI Chat Archive: {server.origin}", flush=True)

    def serve():
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

    edge = edge_path() if options.desktop and os.name == "nt" and not options.no_browser else None
    if edge:
        with tempfile.TemporaryDirectory(prefix="ai-archive-window-",
                                         ignore_cleanup_errors=True) as profile:
            try:
                with windows.system_dll_search():
                    process = subprocess.Popen([
                        str(edge), f"--app={server.origin}", f"--user-data-dir={profile}",
                        "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
                        "--disable-sync",
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                options.open = True
            else:
                worker = threading.Thread(target=serve, daemon=True)
                worker.start()
                try:
                    while worker.is_alive() and process.poll() is None:
                        worker.join(timeout=0.4)
                except KeyboardInterrupt:
                    pass
                finally:
                    if worker.is_alive():
                        server.shutdown()
                    worker.join()
                    if process.poll() is None:
                        try:
                            process.terminate()
                            process.wait(timeout=5)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                server.server_close()
                return 0
    def open_browser():
        with windows.system_dll_search():
            webbrowser.open(server.origin)

    if not options.no_browser and (options.open or options.desktop):
        threading.Timer(0.2, open_browser).start()
    serve()
    server.server_close()
    return 0
