"""The new window without pythonnet: a private local server + Microsoft Edge in app mode.

pywebview needs pythonnet on Windows. If pythonnet does not work (it failed on Python
3.14 on one PC), the app opens the same page in Edge's "app mode" instead: a normal
window with no address bar or tabs, drawn by the same Chromium engine.

The page and Python then talk over a local connection that only this computer can reach
(127.0.0.1) and only with a secret key made at every start:
    GET  /            the page (webui/)
    POST /api/<name>  call Api.<name>(*args)    (key in the X-BAT-Key header)
    GET  /events      Python -> page events, as a stream (Server-Sent Events)
When the window closes, the event stream ends; if the page does not come back within a
few seconds (a reload takes less than one), the app shuts down.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MAX_BODY = 24 * 1024 * 1024  # a call from the page (an image is the biggest)
log = logging.getLogger(__name__)
from core.paths import RES_DIR  # noqa: E402  (inside the .exe: its unpacked files)
WEBUI = RES_DIR / "webui"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".woff2": "font/woff2"}
GONE_AFTER = 3.0  # seconds without the page before the app closes (a reload takes < 1 s)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        """A page that closes while a reply is on its way is normal: no traceback for that."""
        exc = sys.exc_info()[1]
        if isinstance(exc, ConnectionError):
            return
        logging.getLogger(__name__).exception("A request from the page failed")


class LocalServer:
    def __init__(self, api, pusher, on_gone=None):
        """api: what the page may call. None: it comes later, and the page's calls wait for it."""
        self._api, self.pusher, self.on_gone = api, pusher, on_gone
        self._ready = threading.Event()
        if api is not None:
            self._ready.set()
        self.key = secrets.token_urlsafe(18)
        self._events: queue.Queue = queue.Queue()     # of the page that is connected now
        self._clients = 0
        self._ever = False
        self._lock = threading.Lock()
        self.httpd = _Server(("127.0.0.1", 0), _handler(self))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="local-server", daemon=True)
        self.first_client = threading.Event()

    @property
    def api(self):
        self._ready.wait(30)
        return self._api

    @api.setter
    def api(self, value) -> None:
        self._api = value
        self._ready.set()

    @property
    def connected(self) -> bool:
        """Is the page there (right now)?"""
        return self._clients > 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?k={self.key}"

    def start(self) -> None:
        self._thread.start()
        threading.Thread(target=self._watch, name="page-watch", daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()

    # -- the event stream -------------------------------------------------------------------
    def _send(self, data: str) -> None:
        with self._lock:
            self._events.put(data)

    def _new_page(self) -> queue.Queue:
        """A page connected (the first one, or after a reload): it gets its own queue with
        everything that is still waiting. The old connection may take a second to notice
        that its page is gone; it must not swallow the messages meanwhile."""
        with self._lock:
            old, self._events = self._events, queue.Queue()
            while True:
                try:
                    waiting = old.get_nowait()
                    if waiting is not None:
                        self._events.put(waiting)
                except queue.Empty:
                    return self._events

    def _client(self, delta: int) -> None:
        with self._lock:
            self._clients += delta
            if self._clients > 0:
                self._ever = True
                self._gone_since = None
                self.pusher.connect(self._send, raw=True)
                self.first_client.set()
            else:
                self._gone_since = time.monotonic()
                self.pusher.disconnect()

    def _watch(self) -> None:
        self._gone_since = None
        while True:
            time.sleep(0.5)
            with self._lock:
                gone = self._ever and self._clients == 0 and self._gone_since is not None \
                    and time.monotonic() - self._gone_since > GONE_AFTER
            if gone:
                log.info("The window was closed")
                if self.on_gone:
                    self.on_gone()
                return


def _handler(server: LocalServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # no console noise
            pass

        def _ok_key(self, query=None) -> bool:
            key = self.headers.get("X-BAT-Key") or (query or {}).get("k", [""])[0]
            return secrets.compare_digest(str(key), server.key)

        def _reply(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except ConnectionError:      # the page went away (closed or reloaded) meanwhile: fine
                pass

        def do_GET(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path == "/events":
                return self._events(query)
            name = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
            path = (WEBUI / name).resolve()
            if WEBUI not in path.parents or not path.is_file() or path.suffix not in TYPES:
                return self._reply(404, b"not found", "text/plain")
            self._reply(200, path.read_bytes(), TYPES[path.suffix])

        def do_POST(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if not self._ok_key(query):
                self.close_connection = True
                return self._reply(403, b'{"ok": false, "error": "no key"}')
            name = url.path.rsplit("/", 1)[-1]
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                self.close_connection = True         # (the rest of it is not read)
                return self._reply(413, b'{"ok": false, "error": "too big"}')
            try:
                args = json.loads(self.rfile.read(length) or b"[]")
                func = getattr(server.api, name, None)
                if name.startswith("_") or not callable(func) or not isinstance(args, list):
                    raise ValueError(f"No such function: {name}")
                result = {"ok": True, "result": func(*args)}
            except ValueError as exc:
                log.warning("Page call %s refused: %s", name, exc)
                result = {"ok": False, "error": str(exc)}
            except Exception as exc:
                log.exception("Page call %s failed", name)
                result = {"ok": False, "error": str(exc) or exc.__class__.__name__}
            self._reply(200, json.dumps(result).encode())

        def _events(self, query):
            if not self._ok_key(query):
                return self._reply(403, b"no key", "text/plain")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            mine = server._new_page()
            server._client(+1)

            def until_it_goes():
                """The page never sends anything here: when this ends, the page (or its window) is gone."""
                try:
                    self.connection.recv(1)
                except OSError:
                    pass
                mine.put(None)
            threading.Thread(target=until_it_goes, name="page-gone", daemon=True).start()
            try:
                self.wfile.write(b": hello\n\n")
                self.wfile.flush()
                while mine is server._events:            # (a newer page took over: this one ends)
                    try:
                        data = mine.get(timeout=1)
                        if data is None:
                            break
                        self.wfile.write(b"data: " + data.encode() + b"\n\n")
                    except queue.Empty:
                        self.wfile.write(b": still here\n\n")  # once a second: notices a closed window
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionError, OSError):
                pass
            finally:
                server._client(-1)
                self.close_connection = True

    return Handler


# ------------------------------------------------------------------------------ Edge
def find_browser():
    """Microsoft Edge (part of Windows 11), or Chrome."""
    candidates = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
    return next((str(p) for p in candidates if p.is_file()), None)


def open_app_window(url: str, profile_dir: Path, place=("--window-size=1180,780",)):
    """Start Edge in app mode with its own profile folder (so it is a separate window
    that closes on its own, and never mixes with your normal browser)."""
    exe = find_browser()
    if not exe:
        raise RuntimeError("Microsoft Edge was not found.")
    profile_dir.mkdir(parents=True, exist_ok=True)
    args = [exe, f"--app={url}", f"--user-data-dir={profile_dir}", *place,
            "--no-first-run", "--no-default-browser-check", "--disable-sync",
            "--disable-features=Translate,msEdgeSidebarV2,msHubApps"]
    from core import installed
    if sys.platform != "win32":
        return subprocess.Popen(args, env=installed.child_env())
    import ctypes
    proc = subprocess.Popen(args, env=installed.child_env(), creationflags=subprocess.CREATE_NO_WINDOW)     # (see child_env)
    ctypes.WinDLL("user32").AllowSetForegroundWindow(proc.pid)        # (you started AutoKit, so its window may be in front)
    return proc
