"""Windows and the clipboard, for the macro commands WindowActive, WindowExists,
FocusWindow, WaitForWindow, SetClipboard, GetClipboard and Window.Title.

`Desktop` is what the macro runtime calls; tests give it a fake. Window titles are matched
by "contains", without caring about upper/lower case: WindowActive("roblox") is true for
"Roblox - Adopt Me".
"""
from __future__ import annotations

import sys
import time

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
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    return u


def _title(u, hwnd) -> str:
    import ctypes
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


class Desktop:
    """The real Windows desktop."""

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
        import ctypes
        u = _user32()
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)                    # SW_RESTORE
        if u.SetForegroundWindow(hwnd):
            return True
        # Windows only lets the program the user is using take the front. The usual way
        # around it: join that program's input for a moment, then ask again.
        kernel32 = ctypes.windll.kernel32
        fg = u.GetForegroundWindow()
        mine = kernel32.GetCurrentThreadId()
        theirs = u.GetWindowThreadProcessId(fg, None) if fg else 0
        if theirs and theirs != mine:
            u.AttachThreadInput(mine, theirs, True)
            try:
                u.BringWindowToTop(hwnd)
                u.SetForegroundWindow(hwnd)
            finally:
                u.AttachThreadInput(mine, theirs, False)
        time.sleep(0.05)
        return u.GetForegroundWindow() == hwnd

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
    data = (str(text) + "\0").encode("utf-16-le")
    _open_clipboard(user32)
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        if not handle:
            raise OSError("Out of memory")
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(13, handle):       # CF_UNICODETEXT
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
