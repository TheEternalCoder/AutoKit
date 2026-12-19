"""What AutoKit opens (a folder, a web page, another window) is in front afterwards and has the keyboard.

Windows lets only the program that you are using right now put a window in front. Microsoft Edge draws
AutoKit's window, so for Windows you are using Edge then, and not AutoKit: what AutoKit opened stayed behind
the window and only blinked on the taskbar. So AutoKit itself steps in front for a moment, with a window of
one pixel that nobody can see, and passes that right on to whatever opens.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

from . import winutil

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
ALONE = 0.35          # seconds: a new window may come to the front by itself first
OLD = 1.2             # ... and after this time it may have opened in a window that was there before (a new tab)


class Stage:
    """`with Stage(own) as me:` an invisible window of AutoKit itself is in front, over the window `own`: clicks go
    through it, and it has no button on the taskbar. me: its handle (0: Windows did not make one)."""

    def __init__(self, own=0):
        self.own, self.me = int(own or 0), 0

    def __enter__(self) -> int:
        if not IS_WINDOWS:
            return 0
        import ctypes
        from ctypes import wintypes as w
        u = self.u = ctypes.WinDLL("user32", use_last_error=True)
        u.CreateWindowExW.restype = w.HWND
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        u.SetLayeredWindowAttributes.argtypes = [w.HWND, w.COLORREF, ctypes.c_ubyte, w.DWORD]
        u.GetForegroundWindow.restype = w.HWND
        u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        for name in ("DestroyWindow", "IsIconic", "IsWindow"):
            getattr(u, name).argtypes = [w.HWND]
        u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        r = w.RECT(100, 100, 101, 101)
        if self.own and u.IsWindow(self.own) and not u.IsIconic(self.own):
            u.GetWindowRect(self.own, ctypes.byref(r))
        self.me = int(u.CreateWindowExW(0x00080000 | 0x80 | 0x20, "Static", "AutoKit - Open", 0x80000000, r.left, r.top, r.right - r.left, r.bottom - r.top,
                                        None, None, None, None) or 0)
        if self.me:
            u.SetLayeredWindowAttributes(self.me, 0, 0, 2)
            u.ShowWindow(self.me, 4)
            winutil.to_front(self.me)
            u.AllowSetForegroundWindow(0xFFFFFFFF)               # (whatever opens may come to the front now)
        return self.me

    def __exit__(self, *_exc) -> None:
        if self.me:
            self.u.DestroyWindow(self.me)
            self.me = 0

    def in_front(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def bring(self, hwnd) -> bool:
        if self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, 9)
        winutil.to_front(hwnd)
        return self.in_front() == hwnd


def open_in_front(start, own=0, is_it=None, wait: float = 8.0) -> str:
    """start() opens something. This stays until its window is in front (or nothing came: `wait` seconds).
    own: AutoKit's window. is_it(hwnd): is this a window that it can open in (a browser that is open already)?
    Gives back "front", "moved" (it needed help) or "nothing". Never on the app's thread: it waits."""
    if not IS_WINDOWS:
        start()
        return "front"
    import ctypes
    from ctypes import wintypes as w
    own, msg = int(own or 0), w.MSG()
    before = set(shown_windows())
    stage = Stage(own)

    def wait_for_it() -> tuple:
        begun, seen, tried = time.monotonic(), {}, {0}
        while time.monotonic() - begun < wait:
            while stage.u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                stage.u.TranslateMessage(ctypes.byref(msg))
                stage.u.DispatchMessageW(ctypes.byref(msg))
            now, windows, there = time.monotonic(), shown_windows(), stage.in_front()
            if there not in (0, stage.me, own) and there in windows:
                return "front", there                            # (or you clicked on something else: fine too)
            for hwnd in windows:
                if hwnd not in before and hwnd not in (stage.me, own) and hwnd not in tried and now - seen.setdefault(hwnd, now) > ALONE:
                    tried.add(hwnd)
                    if stage.bring(hwnd):
                        return "moved", hwnd
            if is_it is not None and now - begun > OLD:
                old = next((h for h in windows if h not in (stage.me, own) and h not in tried and is_it(h)), 0)
                tried.add(old)
                if old and stage.bring(old):
                    return "moved", old
            time.sleep(0.03)
        return "nothing", 0
    how, what = "nothing", 0
    try:
        with stage:
            start()
            how, what = wait_for_it()
        return how
    finally:
        time.sleep(0.15)
        if stage.in_front() in (0, own) and (what or own):       # (nothing opened: the keyboard goes back to AutoKit)
            stage.bring(what or own)


def later(start, own=0, is_it=None, failed=None, wait: float = 8.0) -> threading.Thread:
    """open_in_front on a thread of its own. failed(text): it could not be opened."""
    def go():
        try:
            log.info("Opened: %s", open_in_front(start, own, is_it, wait))
        except Exception as exc:
            log.exception("It could not be opened")
            if failed is not None:
                failed(str(exc))
    t = threading.Thread(target=go, name="open-in-front", daemon=True)
    t.start()
    return t


def shown_windows() -> list:
    """The windows that you can see or that are on the taskbar, the one in front first (no small helper windows)."""
    if not IS_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes as w
    u = ctypes.WinDLL("user32")
    u.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
    u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    u.GetWindowTextLengthW.argtypes = u.IsWindowVisible.argtypes = u.IsIconic.argtypes = [w.HWND]
    out, r = [], w.RECT()

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, _lparam):
        if u.IsWindowVisible(hwnd) and not u.GetWindowLongW(hwnd, -20) & 0x80 and u.GetWindowTextLengthW(hwnd):      # (WS_EX_TOOLWINDOW)
            u.GetWindowRect(hwnd, ctypes.byref(r))
            if (u.IsIconic(hwnd) or (r.right - r.left > 60 and r.bottom - r.top > 40)) and not winutil._hidden(hwnd):
                out.append(int(hwnd))
        return True
    u.EnumWindows(visit, 0)
    return out


def is_folder_window(hwnd) -> bool:
    """A window of File Explorer."""
    import ctypes
    name = ctypes.create_unicode_buffer(60)
    ctypes.WinDLL("user32").GetClassNameW(ctypes.c_void_p(hwnd), name, 60)
    return name.value in ("CabinetWClass", "ExploreWClass")


def is_browser_window(hwnd) -> bool:
    """A window of the browser that opens web pages on this PC (not AutoKit's own)."""
    browser = default_browser()
    return bool(browser) and winutil.program_of(hwnd) == browser and not winutil.is_autokit_window(hwnd)


def default_browser() -> str:
    """The program that opens web pages, like "chrome.exe" ("" = Windows does not say)."""
    import ctypes
    import os
    from ctypes import wintypes as w
    size = w.DWORD(1024)
    path = ctypes.create_unicode_buffer(1024)
    shell = ctypes.WinDLL("shlwapi")
    shell.AssocQueryStringW.argtypes = [w.DWORD, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    if shell.AssocQueryStringW(0, 2, "https", None, path, ctypes.byref(size)) != 0:       # ASSOCSTR_EXECUTABLE
        return ""
    return os.path.basename(path.value).lower()
