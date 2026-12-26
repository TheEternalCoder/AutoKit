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

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
from core import paths  # noqa: E402
from core.winapi import windll  # noqa: E402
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


# ---------------------------------------------------------------------------- "Save as" and "Open"
def ask_where_to_save(hwnd, name: str, about: str, ext: str, folder=None):
    """Windows' own "Save as" window. The place you choose, or None when you cancel.
    folder: where it opens (without it: where you saved the last time)."""
    import re
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", str(name)).strip(" .")[:150] or "AutoKit"
    # the modern window, asks before it replaces a file, no "read only" box ...
    return _file_window("GetSaveFileNameW", '"Save as"', hwnd, name, about, ext, folder, 0x00080000 | 0x2 | 0x4 | 0x8 | 0x800)


def ask_which_file(hwnd, about: str, ext: str, folder=None):
    """Windows' own "Open" window: the file you choose, or None when you cancel."""
    return _file_window("GetOpenFileNameW", '"Open"', hwnd, "", about, ext, folder, 0x00080000 | 0x4 | 0x8 | 0x800 | 0x1000)      # (only a file that is there)


def _file_window(which: str, called: str, hwnd, name: str, about: str, ext: str, folder, flags: int):
    import ctypes
    from ctypes import wintypes as w

    class OPENFILENAME(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("owner", w.HWND), ("instance", w.HINSTANCE), ("filter", w.LPCWSTR), ("custom_filter", w.LPWSTR),
                    ("custom_filter_max", w.DWORD), ("filter_index", w.DWORD), ("file", w.LPWSTR), ("file_max", w.DWORD), ("file_title", w.LPWSTR),
                    ("file_title_max", w.DWORD), ("folder", w.LPCWSTR), ("title", w.LPCWSTR), ("flags", w.DWORD), ("file_offset", w.WORD),
                    ("file_extension", w.WORD), ("default_ext", w.LPCWSTR), ("cust_data", w.LPARAM), ("hook", ctypes.c_void_p),
                    ("template", w.LPCWSTR), ("reserved1", ctypes.c_void_p), ("reserved2", w.DWORD), ("flags_ex", w.DWORD)]
    try:
        ctypes.OleDLL("ole32").CoInitializeEx(None, 2)        # (the folders in that window need it on this thread)
    except OSError:
        pass
    path = ctypes.create_unicode_buffer(name, 4096)
    kinds = ctypes.create_unicode_buffer(f"{about} (*{ext})\0*{ext}\0All files (*.*)\0*.*\0\0")
    ask = OPENFILENAME(size=ctypes.sizeof(OPENFILENAME), owner=hwnd, filter=ctypes.cast(kinds, w.LPCWSTR), file=ctypes.cast(path, w.LPWSTR),
                       file_max=4096, default_ext=ext.lstrip("."), folder=str(folder) if folder else None, flags=flags)
    dialogs = windll.comdlg32
    show = getattr(dialogs, which)
    show.argtypes = [ctypes.c_void_p]
    if show(ctypes.byref(ask)):
        return path.value
    problem = dialogs.CommDlgExtendedError()
    if problem:
        raise OSError(f"Windows could not show its {called} window (error {problem})")
    return None


# ---------------------------------------------------------------------------- our window
def _command(hwnd, what: int) -> None:
    """The window does it itself, like with the buttons of its title bar (WM_SYSCOMMAND). When
    AutoKit does it from outside (ShowWindow), Windows loses the picture of pywebview's browser part
    now and then: the window comes back black."""
    import ctypes
    windll.user32.SendMessageTimeoutW(hwnd, 0x0112, what, 0, 0x0002, 1500, ctypes.byref(ctypes.c_size_t()))     # (not for ever)


def minimize(hwnd) -> bool:
    """Steps aside. True if it did: then (and only then) `restore` brings it back. False when
    the window was minimized already: it must not jump to the front later."""
    if not (IS_WINDOWS and hwnd):
        return False
    user32 = windll.user32
    if user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
        return False
    _command(hwnd, 0xF020)                                      # SC_MINIMIZE
    if not user32.IsIconic(hwnd):                               # (it did not listen)
        user32.ShowWindow(hwnd, 6)
    return True


def restore(hwnd) -> None:
    """Back again after `minimize` (nothing happens if you brought it back yourself)."""
    if not (IS_WINDOWS and hwnd):
        return
    if windll.user32.IsIconic(hwnd):
        show(hwnd)


def maximize(hwnd) -> bool:
    """As big as the screen. True if it was not before (then `unmaximize` makes it smaller again)."""
    if not (IS_WINDOWS and hwnd) or windll.user32.IsZoomed(hwnd):
        return False
    _command(hwnd, 0xF030)                                      # SC_MAXIMIZE
    return bool(windll.user32.IsZoomed(hwnd))


def unmaximize(hwnd) -> None:
    if IS_WINDOWS and hwnd and windll.user32.IsZoomed(hwnd):
        _command(hwnd, 0xF120)                                  # SC_RESTORE


def show(hwnd) -> None:
    """Our window in front of all others, whatever it was doing."""
    if not (IS_WINDOWS and hwnd):
        return
    user32 = windll.user32
    if user32.IsIconic(hwnd):
        _command(hwnd, 0xF120)                                  # SC_RESTORE
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
    from core import winutil
    winutil.to_front(hwnd)


def in_front(hwnd) -> bool:
    return bool(IS_WINDOWS and hwnd and windll.user32.GetForegroundWindow() == hwnd)


# ---------------------------------------------------------------------------- its place
def exists(hwnd) -> bool:
    return bool(IS_WINDOWS and hwnd and windll.user32.IsWindow(hwnd))


def placement(hwnd):
    """{"rect": [left, top, right, bottom] of the window when it is not maximized,
    "maximized": bool, "minimized": bool} in real pixels, or None."""
    if not (IS_WINDOWS and hwnd):
        return None
    import ctypes
    from ctypes import wintypes
    u = windll.user32
    if not u.IsWindow(wintypes.HWND(hwnd)):
        return None
    minimized, maximized = bool(u.IsIconic(wintypes.HWND(hwnd))), bool(u.IsZoomed(wintypes.HWND(hwnd)))
    r = wintypes.RECT()
    u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return {"rect": [r.left, r.top, r.right, r.bottom], "maximized": maximized, "minimized": minimized}


def inside(hwnd):
    """[left, top, right, bottom] of the part of the window that shows the page (real pixels)."""
    import ctypes
    from ctypes import wintypes
    r, p = wintypes.RECT(), wintypes.POINT(0, 0)
    windll.user32.GetClientRect(hwnd, ctypes.byref(r))
    windll.user32.ClientToScreen(hwnd, ctypes.byref(p))
    return [p.x, p.y, p.x + r.right, p.y + r.bottom]


def move_window(hwnd, rect) -> None:
    """Puts our window at [left, top, right, bottom] (real pixels), without taking the focus."""
    if IS_WINDOWS and hwnd:
        from ctypes import wintypes
        left, top, right, bottom = (int(v) for v in rect)
        windll.user32.SetWindowPos(wintypes.HWND(hwnd), None, left, top, right - left, bottom - top, 0x0014)


def window_scale(hwnd) -> float:
    """1.25 on a screen that Windows shows at 125%."""
    if not (IS_WINDOWS and hwnd):
        return 1.0
    from ctypes import wintypes
    try:
        return max(0.5, windll.user32.GetDpiForWindow(wintypes.HWND(hwnd)) / 96.0)
    except AttributeError:
        return 1.0


def close(hwnd) -> None:
    """Close our window like its X button (the app then saves and ends)."""
    if IS_WINDOWS and hwnd:
        windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE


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


# ---------------------------------------------------------------------------- sharing a file
def share_file(name: str, text: str) -> Path:
    """Writes a file that is going to be shared: in a folder of its own in the temporary folder, so it
    keeps its name. The files of a few days ago go away."""
    import shutil
    import tempfile
    import time
    base = Path(tempfile.gettempdir()) / SHARE_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    for old in base.iterdir():
        try:
            if time.time() - old.stat().st_mtime > 3 * 86400:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    path = Path(tempfile.mkdtemp(prefix="", dir=base)) / os.path.basename(str(name))
    path.write_text(str(text), encoding="utf-8", newline="")
    return path


SHARE_FOLDER = "AutoKit share"


class ShareWindow:
    """Windows' own Share window, in its own small process (webapp/sharesheet.py).
    on_event gets what happens in it: {"ev": "app", "name"}, {"ev": "done"}, {"ev": "cancelled"}."""

    def __init__(self, on_event):
        self.on_event = on_event
        self._proc = None

    def show(self, path, title: str, hwnd=None, wait: float = 12.0) -> dict:
        """{"ok": True} once it is on the screen; {"ok": False, "message", "need"} when Windows cannot show it."""
        self.stop()
        flags = 0x08000000 if IS_WINDOWS else 0                 # CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(child_command("webapp.sharesheet", str(path), title, str(int(hwnd or 0))), cwd=APP_DIR,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as exc:
            return {"ok": False, "message": str(exc)}
        self._proc = proc
        first: dict = {}
        there = threading.Event()

        def read():
            for line in proc.stdout:
                try:
                    ev = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not there.is_set():
                    first.update(ev)
                    there.set()
                else:
                    self.on_event(ev)
            there.set()
        threading.Thread(target=read, name="share-window", daemon=True).start()
        there.wait(wait)
        if first.get("ev") == "shown":
            return {"ok": True}
        self.stop()
        log.warning("Windows' Share window did not open: %s", first.get("text") or "no answer")
        return {"ok": False, "message": str(first.get("text") or "Windows did not answer."), "need": str(first.get("need") or "")}

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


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


def start_again() -> None:
    """AutoKit closes and opens again (a backup was loaded: webapp/backup.py). This is the last thing the old one does."""
    from core import installed
    if paths.FROZEN:
        command = [sys.executable, "--again"]
    else:
        exe = Path(sys.executable)
        quiet = exe.with_name("pythonw.exe")
        command = [str(quiet if quiet.is_file() else exe), str(Path(APP_DIR) / "main_web.py"), "--again"]
    installed.start_program(command, str(paths.APP_DIR))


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
    shell32 = windll.shell32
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
    u = windll.user32
    u.LoadImageW.restype = wt.HANDLE
    u.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    done = False
    for which, metric in ((0, 49), (1, 11)):            # ICON_SMALL: SM_CXSMICON, ICON_BIG: SM_CXICON
        size = u.GetSystemMetrics(metric)
        icon = u.LoadImageW(None, str(ICON_FILE), 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
        if icon:
            u.SendMessageTimeoutW(hwnd, 0x0080, which, icon, 0x0002, 1000, None)   # WM_SETICON, SMTO_ABORTIFHUNG
            done = True
    return done
