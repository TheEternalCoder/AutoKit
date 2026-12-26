"""A small WebSocket client (RFC 6455): only what AutoKit needs (text frames, ping/pong, close),
over TLS with the computer's own certificates. The Discord bot (core/discordbot.py) and the hidden
web browser (core/hiddenweb.py) use it. No library needed."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse

MAX_FRAME = 16 * 1024 * 1024


class WebSocket:
    """A small WebSocket client (RFC 6455): only what the Gateway needs (text frames, ping/pong,
    close), over TLS with the computer's own certificates. Not thread-safe for reading; sending
    has a lock."""
    _GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    def __init__(self, url: str, timeout: float = 20.0, connect=None, user_agent: str = "AutoKit"):
        u = urllib.parse.urlsplit(url)
        host = u.hostname or ""
        port = u.port or (443 if u.scheme == "wss" else 80)
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        sock = (connect or socket.create_connection)((host, port), timeout)
        if u.scheme == "wss":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        self.sock = sock
        self.buf = bytearray()
        self._lock = threading.Lock()
        self._parts: list = []
        sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: {user_agent}\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("the connection closed during the handshake")
            head += chunk
            if len(head) > 65536:
                raise ConnectionError("a wrong answer to the handshake")
        head, rest = head.split(b"\r\n\r\n", 1)
        self.buf = bytearray(rest)
        lines = head.decode("latin-1").split("\r\n")
        if not re.match(r"HTTP/1\.[01] 101\b", lines[0]):
            raise ConnectionError(f"the server answered: {lines[0][:60]}")
        fields = {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines[1:] if ":" in ln)}
        want = base64.b64encode(hashlib.sha1((key + self._GUID).encode()).digest()).decode()
        if fields.get("sec-websocket-accept") != want:
            raise ConnectionError("a wrong answer to the handshake")

    def _frame(self):
        b = self.buf
        if len(b) < 2:
            return None
        fin, op, masked, n, i = bool(b[0] & 0x80), b[0] & 0x0F, bool(b[1] & 0x80), b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, i = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, i = struct.unpack(">Q", b[2:10])[0], 10
        if n > MAX_FRAME:
            raise ConnectionError("a message too big")
        mask = b""
        if masked:
            if len(b) < i + 4:
                return None
            mask, i = b[i:i + 4], i + 4
        if len(b) < i + n:
            return None
        data = bytes(b[i:i + n])
        if masked:
            data = bytes(x ^ mask[j % 4] for j, x in enumerate(data))
        del self.buf[:i + n]
        return fin, op, data

    def recv(self, timeout: float):
        """The next message: ("text", str), ("binary", bytes) or ("close", code, reason). None if
        nothing complete came within `timeout` seconds."""
        end = time.monotonic() + max(0.0, timeout)
        while True:
            frame = self._frame()
            if frame is not None:
                fin, op, data = frame
                if op == 9:                                    # ping -> pong
                    self.send(10, data)
                    continue
                if op == 10:
                    continue
                if op == 8:
                    code = struct.unpack(">H", data[:2])[0] if len(data) >= 2 else 1005
                    try:
                        self.send(8, data[:2])
                    except OSError:
                        pass
                    return ("close", code, data[2:].decode("utf-8", "replace"))
                if op in (1, 2):
                    self._parts = [op, data]
                elif op == 0 and self._parts:
                    self._parts[1] += data
                else:
                    continue
                if fin:
                    kind, whole = self._parts
                    self._parts = []
                    return ("text", whole.decode("utf-8", "replace")) if kind == 1 else ("binary", whole)
                continue
            left = end - time.monotonic()
            if left <= 0:
                return None
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, TimeoutError):
                return None
            except ssl.SSLWantReadError:
                continue
            if not chunk:
                return ("close", 1006, "")
            self.buf += chunk

    def send(self, op: int, data: bytes) -> None:
        head = bytearray([0x80 | op])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        body = bytes(x ^ mask[i % 4] for i, x in enumerate(data))
        with self._lock:
            self.sock.settimeout(15)
            self.sock.sendall(bytes(head) + body)

    def send_text(self, text: str) -> None:
        self.send(1, text.encode("utf-8"))

    def close(self, code: int = 1000) -> None:
        try:
            self.send(8, struct.pack(">H", code))
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
