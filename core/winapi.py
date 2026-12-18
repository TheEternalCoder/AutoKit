"""AutoKit's own copies of the Windows functions.

ctypes.windll is one object for the whole program. Who sets the argument types of a function there
sets them for everybody: the keyboard library (pynput) does that, and when AutoKit did it too, with
another type, that library could not start and no hotkey worked. So AutoKit never touches
ctypes.windll: it takes every Windows function from here.

The functions that take or give back a handle (a window, a device context, a screen) have their
types set here, once: a handle has 64 bits, and without its type ctypes cuts it to 32.
"""
import sys


def _set_types(lib) -> None:
    import ctypes
    from ctypes import wintypes as w
    i, u, p = ctypes.c_int, w.UINT, ctypes.c_void_p
    for dll, name, result, *args in (
            ("user32", "GetForegroundWindow", w.HWND),
            ("user32", "SetForegroundWindow", w.BOOL, w.HWND),
            ("user32", "BringWindowToTop", w.BOOL, w.HWND),
            ("user32", "IsWindow", w.BOOL, w.HWND),
            ("user32", "IsWindowVisible", w.BOOL, w.HWND),
            ("user32", "IsIconic", w.BOOL, w.HWND),
            ("user32", "IsZoomed", w.BOOL, w.HWND),
            ("user32", "ShowWindow", w.BOOL, w.HWND, i),
            ("user32", "SetWindowPos", w.BOOL, w.HWND, w.HWND, i, i, i, i, u),
            ("user32", "GetWindowRect", w.BOOL, w.HWND, p),
            ("user32", "GetWindowTextW", i, w.HWND, w.LPWSTR, i),
            ("user32", "GetWindowLongW", w.LONG, w.HWND, i),
            ("user32", "SetWindowLongW", w.LONG, w.HWND, i, w.LONG),
            ("user32", "GetParent", w.HWND, w.HWND),
            ("user32", "GetDpiForWindow", u, w.HWND),
            ("user32", "GetClientRect", w.BOOL, w.HWND, p),
            ("user32", "ClientToScreen", w.BOOL, w.HWND, p),
            ("user32", "PostMessageW", w.BOOL, w.HWND, u, w.WPARAM, w.LPARAM),
            ("user32", "SendMessageTimeoutW", w.LPARAM, w.HWND, u, w.WPARAM, w.LPARAM, u, u, p),
            ("user32", "GetDC", w.HDC, w.HWND),
            ("user32", "ReleaseDC", i, w.HWND, w.HDC),
            ("gdi32", "GetPixel", w.COLORREF, w.HDC, i, i),
            ("dwmapi", "DwmGetWindowAttribute", ctypes.c_long, w.HWND, w.DWORD, p, w.DWORD),
            ("shcore", "GetScaleFactorForMonitor", ctypes.c_long, w.HMONITOR, p)):
        try:
            fn = getattr(getattr(lib, dll), name)
            fn.restype, fn.argtypes = result, args
        except (AttributeError, OSError):
            pass                             # (not on this version of Windows)


if sys.platform == "win32":
    import ctypes
    windll = ctypes.LibraryLoader(ctypes.WinDLL)
    _set_types(windll)
else:
    windll = None
