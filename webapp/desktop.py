"""Small Windows helpers for the new window: the clipboard, minimizing our window, and
the full-screen layer for picking an area or a pixel.

The picking layer runs as its own small process (webapp/overlay.py). The page lives in
WebView2/Edge, so there is no Tk window to put a layer on; a separate process keeps
Tk completely away from the app's threads and is gone when the pick ends.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
import threading
import time

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
from core import paths  # noqa: E402
APP_DIR = str(paths.RES_DIR)          # the app's own files (inside the .exe: its unpacked folder)


def child_command(module: str, *args: str) -> list:
    """How to start one of the app's small helper processes (the picking layer, the screen
    overlays). From the source files: python -m module. As the .exe: the .exe again, with
    --child (it then shares the files the .exe already unpacked, so it starts at once)."""
    if paths.FROZEN:
        return [sys.executable, "--child", module, *args]
    return [sys.executable, "-m", module, *args]


# ---------------------------------------------------------------------------- clipboard
from core.winutil import get_clipboard, set_clipboard  # noqa: E402,F401  (kept here for the app)


# ---------------------------------------------------------------------------- our window
def minimize(hwnd) -> bool:
    if not (IS_WINDOWS and hwnd):
        return False
    import ctypes
    return bool(ctypes.windll.user32.ShowWindow(hwnd, 6))      # SW_MINIMIZE


def restore(hwnd) -> None:
    if not (IS_WINDOWS and hwnd):
        return
    import ctypes
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                              # SW_RESTORE
    user32.SetForegroundWindow(hwnd)


def close(hwnd) -> None:
    """Close our window like its X button (the app then saves and ends)."""
    if IS_WINDOWS and hwnd:
        import ctypes
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE


# ---------------------------------------------------------------------------- the picking layer
class Overlay:
    """pick(kind, done): kind is "area" or "pixel". done(value) is called once, on a
    background thread: (left, top, right, bottom) / (x, y), or None when cancelled."""

    def __init__(self):
        self._proc = None
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self._proc is not None

    def pick(self, kind: str, done) -> None:
        self.cancel()
        flags = 0x08000000 if IS_WINDOWS else 0                 # CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(child_command("webapp.overlay", kind), cwd=APP_DIR,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError:
            log.exception("The picking layer could not start")
            done(None)
            return
        with self._lock:
            self._proc = proc
        threading.Thread(target=self._wait, args=(proc, done), name="overlay", daemon=True).start()

    def _wait(self, proc, done) -> None:
        value = None
        try:
            out, _ = proc.communicate(timeout=600)
            line = out.decode("utf-8", "replace").strip().splitlines()
            value = parse_result(line[-1] if line else "")
        except subprocess.TimeoutExpired:
            proc.kill()
        except Exception:
            log.exception("The picking layer failed")
        with self._lock:
            if self._proc is proc:
                self._proc = None
        done(value)

    def cancel(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


def parse_result(line: str):
    """The layer prints one JSON line: [l, t, r, b], [x, y] or null."""
    try:
        value = json.loads(line)
    except ValueError:
        return None
    if isinstance(value, list) and len(value) in (2, 4) and all(isinstance(v, int) for v in value):
        return tuple(value)
    return None


# ---------------------------------------------------------------------------- screen overlays
class Hud:
    """The screen overlays (stopwatch, timer, clock, text ...) run in their own small process
    (webapp/hud.py), like the picking layer. Commands go in as JSON lines; it answers with
    events (an overlay was dragged) the same way."""

    def __init__(self, on_event):
        self.on_event = on_event
        self._proc = None
        self._lock = threading.Lock()
        self.moving = False
        self.sent: list = []          # the last commands (for the tests)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> bool:
        if self.alive:
            return True
        flags = 0x08000000 if IS_WINDOWS else 0                 # CREATE_NO_WINDOW
        try:
            self._proc = subprocess.Popen(child_command("webapp.hud"), cwd=APP_DIR, stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
        except OSError:
            log.exception("The overlay process could not start")
            self._proc = None
            return False
        threading.Thread(target=self._read, args=(self._proc,), name="hud", daemon=True).start()
        threading.Thread(target=self._errors, args=(self._proc,), name="hud-errors", daemon=True).start()
        return True

    @staticmethod
    def _errors(proc) -> None:
        """What the overlay process complains about goes into the app's log."""
        for line in proc.stderr:
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                log.warning("overlay: %s", text)

    def _read(self, proc) -> None:
        for line in proc.stdout:
            try:
                ev = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            try:
                self.on_event(ev)
            except Exception:
                log.exception("Overlay event failed")
        try:
            self.on_event({"ev": "gone"})
        except Exception:
            pass

    def send(self, cmd: dict) -> None:
        self.sent = (self.sent + [cmd])[-50:]
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return
            try:
                proc.stdin.write((json.dumps(cmd) + "\n").encode("utf-8"))
                proc.stdin.flush()
            except (OSError, ValueError):
                pass

    def stop(self) -> None:
        self.send({"op": "quit"})
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.wait(1.0)
            except subprocess.TimeoutExpired:
                proc.kill()


# ============================================================================ the taskbar
def app_id_for(where: str) -> str:
    """Our own group on the taskbar (not Microsoft Edge's): one for each place AutoKit runs
    from (each .exe, each source folder). Windows keeps a shortcut for every taskbar id it
    has seen. When all copies had the same id, the shortcut of a copy that was later moved
    or deleted took over every AutoKit button: a blank icon, and a pin that started nothing.
    Now an old copy's leftovers have another id, so they cannot."""
    import hashlib
    place = os.path.normcase(os.path.abspath(where))
    return "AutoKit.App." + hashlib.sha1(place.encode("utf-8")).hexdigest()[:12]


APP_ID = app_id_for(sys.executable if paths.FROZEN else str(paths.APP_DIR))
ICON_FILE = Path(APP_DIR) / "webui" / "icon.ico"
_PKEY_FMT = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"   # PKEY_AppUserModel_*
_PID = {"relaunch_command": 2, "relaunch_icon": 3, "relaunch_name": 4, "id": 5}


def relaunch_command() -> str:
    """How Windows starts AutoKit again (a pinned taskbar button): the .exe, or pythonw
    (no terminal) with main_web.py."""
    if paths.FROZEN:
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    return f'"{quiet if quiet.is_file() else exe}" "{Path(APP_DIR) / "main_web.py"}"'


def _property_store(hwnd):
    """The window's property store (what the taskbar reads), with its SetValue / GetValue."""
    import ctypes
    import uuid
    from ctypes import wintypes as wt

    class GUID(ctypes.Structure):
        _fields_ = [("b", ctypes.c_ubyte * 16)]

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]

    class PROPVARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                    ("r3", ctypes.c_ushort), ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]

    def guid(text):
        g = GUID()
        ctypes.memmove(g.b, uuid.UUID(text).bytes_le, 16)
        return g

    try:
        ctypes.OleDLL("ole32").CoInitializeEx(None, 2)       # this thread talks to COM
    except OSError:
        pass
    shell32 = ctypes.windll.shell32
    shell32.SHGetPropertyStoreForWindow.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long
    store = ctypes.c_void_p()
    hr = shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")),
                                             ctypes.byref(store))
    if hr != 0 or not store:
        return None
    vtbl = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE
    return {"store": store, "ct": ctypes, "PROPERTYKEY": PROPERTYKEY, "PROPVARIANT": PROPVARIANT, "guid": guid,
            "GetValue": fn(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(vtbl[5]),
            "SetValue": fn(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(vtbl[6]),
            "Commit": fn(ctypes.c_long, ctypes.c_void_p)(vtbl[7]),
            "Release": fn(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])}


def set_taskbar_identity(hwnd, name: str = "AutoKit") -> bool:
    """The taskbar shows this window as AutoKit with its icon (its own button, not Microsoft
    Edge's), and "Pin to taskbar" pins AutoKit. Works on our Edge app window too."""
    if not IS_WINDOWS or not hwnd:
        return False
    ps = _property_store(hwnd)
    if ps is None:
        return False
    ct, keep, results = ps["ct"], [], []
    values = [("relaunch_command", relaunch_command()), ("relaunch_name", name),
              ("relaunch_icon", f"{sys.executable if paths.FROZEN else ICON_FILE},0"), ("id", APP_ID)]     # the id last: the taskbar reacts to it
    try:
        for key, text in values:
            pk = ps["PROPERTYKEY"](ps["guid"](_PKEY_FMT), _PID[key])
            buf = ct.create_unicode_buffer(text)
            keep.append(buf)
            pv = ps["PROPVARIANT"]()
            pv.vt = 31                                                # VT_LPWSTR
            pv.p = ct.cast(buf, ct.c_void_p)
            results.append(ps["SetValue"](ps["store"], ct.byref(pk), ct.byref(pv)))
        results.append(ps["Commit"](ps["store"]))
    finally:
        ps["Release"](ps["store"])
    set_window_icon(hwnd)
    return all(r == 0 for r in results)


def taskbar_value(hwnd, key: str = "id"):
    """What the taskbar reads for this window (the self-test checks it)."""
    if not IS_WINDOWS or not hwnd:
        return None
    ps = _property_store(hwnd)
    if ps is None:
        return None
    ct = ps["ct"]
    try:
        pk = ps["PROPERTYKEY"](ps["guid"](_PKEY_FMT), _PID[key])
        pv = ps["PROPVARIANT"]()
        if ps["GetValue"](ps["store"], ct.byref(pk), ct.byref(pv)) != 0 or pv.vt != 31 or not pv.p:
            return None
        text = ct.wstring_at(pv.p)
        ct.OleDLL("ole32").PropVariantClear(ct.byref(pv))
        return text
    finally:
        ps["Release"](ps["store"])


def set_window_icon(hwnd) -> bool:
    """Our icon on the window (title bar, taskbar, Alt+Tab). The page's icon does it too
    once it has loaded; this is at once."""
    if not IS_WINDOWS or not hwnd or not ICON_FILE.is_file():
        return False
    import ctypes
    from ctypes import wintypes as wt
    u = ctypes.windll.user32
    u.LoadImageW.restype = wt.HANDLE
    u.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    u.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.c_void_p]
    done = False
    for which, metric in ((0, 49), (1, 11)):            # ICON_SMALL: SM_CXSMICON, ICON_BIG: SM_CXICON
        size = u.GetSystemMetrics(metric)
        icon = u.LoadImageW(None, str(ICON_FILE), 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
        if icon:
            u.SendMessageTimeoutW(hwnd, 0x0080, which, icon, 0x0002, 1000, None)   # WM_SETICON, SMTO_ABORTIFHUNG
            done = True
    return done
