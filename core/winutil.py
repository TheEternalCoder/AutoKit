"""Windows and the clipboard, for the macro commands WindowActive, WindowExists,
FocusWindow, WaitForWindow, SetClipboard, GetClipboard and Window.Title.

`Desktop` is what the macro runtime calls; tests give it a fake. Window titles are matched
by "contains", without caring about upper/lower case: WindowActive("roblox") is true for
"Roblox - Adopt Me".
"""
from __future__ import annotations

import sys
import time

from .winapi import windll

IS_WINDOWS = sys.platform == "win32"


def _user32():
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsIconic.argtypes = [wintypes.HWND]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    return u


def _title(u, hwnd) -> str:
    import ctypes
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def title_of(hwnd) -> str:
    return _title(_user32(), hwnd) if IS_WINDOWS and hwnd else ""


def to_front(hwnd) -> bool:
    """Brings a window to the front, over all others and with the keyboard, also while you use another program."""
    from . import front
    return front.bring(hwnd, 0.2)


def front_window_box():
    """(left, top, right, bottom) of the window in front, without its invisible border, or None."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes
    hwnd = _user32().GetForegroundWindow()
    if not hwnd:
        return None
    r = wintypes.RECT()
    try:        # DWMWA_EXTENDED_FRAME_BOUNDS
        if windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            raise OSError
    except (OSError, AttributeError):
        if not windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
            return None
    return (r.left, r.top, r.right, r.bottom) if r.right > r.left and r.bottom > r.top else None


def own_boxes() -> list:
    """(left, top, right, bottom) of every AutoKit window that can be seen (not minimized, and not
    covered at its middle): the text finder does not read AutoKit's own text (V2.5.0)."""
    if not IS_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes
    out = []
    try:
        u = windll.user32
        u.WindowFromPoint.restype = wintypes.HWND
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        for hwnd in autokit_windows():
            h = wintypes.HWND(hwnd)
            if not u.IsWindowVisible(h) or u.IsIconic(h):
                continue
            r = wintypes.RECT()
            if not u.GetWindowRect(h, ctypes.byref(r)) or r.right <= r.left or r.bottom <= r.top:
                continue
            top = u.WindowFromPoint(wintypes.POINT((r.left + r.right) // 2, (r.top + r.bottom) // 2))
            if top and u.GetAncestor(top, 2) == hwnd:        # GA_ROOT: AutoKit itself is seen there
                out.append((r.left, r.top, r.right, r.bottom))
    except (OSError, AttributeError, ValueError):
        return []
    return out


def front_window() -> tuple:
    """(title, program) of the window in front, like ("Roblox", "robloxplayerbeta.exe")."""
    if not IS_WINDOWS:
        return "", ""
    u = _user32()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return "", ""
    return _title(u, hwnd), program_of(hwnd)


def open_windows(own=None) -> list:
    """[(title, program)] of the open windows, the one used last first. `own`: our own window."""
    if not IS_WINDOWS:
        return []
    out, seen = [], set()
    for hwnd, title in Desktop()._windows():
        title = " ".join(title.split())
        if hwnd == own or not title or title in ("Program Manager", "Windows Input Experience", "Settings Host") or _hidden(hwnd):
            continue
        program = program_of(hwnd)
        if (title, program) not in seen:
            seen.add((title, program))
            out.append((title, program))
    return out


def _hidden(hwnd) -> bool:
    """Windows keeps some store apps as "open" windows that nobody can see (they are "cloaked")."""
    import ctypes
    from ctypes import wintypes
    value = ctypes.c_int(0)
    try:        # DWMWA_CLOAKED
        windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(value), ctypes.sizeof(value))
    except (OSError, AttributeError):
        return False
    return value.value != 0


def is_autokit_window(hwnd, program_ok=("msedge.exe", "chrome.exe", "msedgewebview2.exe")) -> bool:
    """Is this (still) a window that shows AutoKit's page? Its title alone does not say it: a
    File Explorer window of a folder called AutoKit has the same title, and the setup window, too."""
    if not IS_WINDOWS or not hwnd:
        return False
    from ctypes import create_unicode_buffer, wintypes
    if not windll.user32.IsWindow(wintypes.HWND(hwnd)) or _title(_user32(), hwnd).strip() != "AutoKit":
        return False
    kind = create_unicode_buffer(40)
    windll.user32.GetClassNameW(wintypes.HWND(hwnd), kind, 40)
    if kind.value == "#32770":                       # (a window of Windows with a question: the setup, or a message)
        return False
    program = program_of(hwnd)
    return program in program_ok or program.startswith(("autokit", "python")) or not program


def autokit_windows() -> list:
    """Every open window that shows AutoKit's page (also one of another version)."""
    if not IS_WINDOWS:
        return []
    return [hwnd for hwnd, title in Desktop()._windows() if title.strip() == "AutoKit" and is_autokit_window(hwnd)]


def program_of(hwnd) -> str:
    """The name of the program a window belongs to, in small letters ("" if it cannot be read)."""
    if not IS_WINDOWS or not hwnd:
        return ""
    import ctypes
    from ctypes import wintypes
    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
    finally:
        k.CloseHandle(handle)


class Desktop:
    """The real Windows desktop."""

    def titles(self) -> list:
        """The titles of the open windows (each one once), in their order on the desktop."""
        out = []
        for _hwnd, title in self._windows():
            if title not in out:
                out.append(title)
        return out

    def active_title(self) -> str:
        if not IS_WINDOWS:
            return ""
        u = _user32()
        hwnd = u.GetForegroundWindow()
        return _title(u, hwnd) if hwnd else ""

    def _windows(self) -> list:
        """(hwnd, title) of every visible top-level window with a title."""
        if not IS_WINDOWS:
            return []
        import ctypes
        from ctypes import wintypes
        u = _user32()
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _lparam):
            if u.IsWindowVisible(hwnd):
                t = _title(u, hwnd)
                if t:
                    found.append((hwnd, t))
            return True
        u.EnumWindows(visit, 0)
        return found

    def find(self, text: str):
        text = text.lower()
        for hwnd, title in self._windows():
            if text in title.lower():
                return hwnd, title
        return None

    def exists(self, text: str) -> bool:
        return self.find(text) is not None

    def focus(self, text: str) -> bool:
        """Bring the first window whose title contains `text` to the front."""
        hit = self.find(text)
        if hit is None:
            return False
        hwnd = hit[0]
        u = _user32()
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)                    # SW_RESTORE
        return to_front(hwnd)

    # -- the clipboard -------------------------------------------------------------------
    def set_clipboard(self, text: str) -> None:
        set_clipboard(text)

    def get_clipboard(self) -> str:
        return get_clipboard()


def _open_clipboard(u):
    for _ in range(20):                      # another program may have it open for a moment
        if u.OpenClipboard(None):
            return
        time.sleep(0.02)
    raise OSError("The clipboard is busy")


def set_clipboard(text: str) -> None:
    """Put text on the Windows clipboard. Raises OSError if it cannot."""
    _to_clipboard(13, (str(text) + "\0").encode("utf-16-le"))           # CF_UNICODETEXT


def set_clipboard_files(paths: list) -> None:
    """Put files on the clipboard, like Ctrl+C in a folder: Ctrl+V then puts them into a chat, a mail, another folder."""
    names = "\0".join(str(p) for p in paths) + "\0\0"
    head = b"".join(v.to_bytes(4, "little") for v in (20, 0, 0, 0, 1))      # DROPFILES: the names begin at 20, they are Unicode
    _to_clipboard(15, head + names.encode("utf-16-le"))                  # CF_HDROP


def _to_clipboard(kind: int, data: bytes) -> None:
    if not IS_WINDOWS:
        raise OSError("The clipboard is only supported on Windows")
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _open_clipboard(user32)
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        if not handle:
            raise OSError("Out of memory")
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(kind, handle):
            kernel32.GlobalFree(handle)
            raise OSError("Could not copy")
    finally:
        user32.CloseClipboard()


def get_clipboard() -> str:
    """The text on the Windows clipboard ("" if there is no text)."""
    if not IS_WINDOWS:
        raise OSError("The clipboard is only supported on Windows")
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _open_clipboard(user32)
    try:
        handle = user32.GetClipboardData(13)              # CF_UNICODETEXT
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
