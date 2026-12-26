"""Screen helpers: Windows display scaling, monitors, window scale."""
from __future__ import annotations

import sys
import time

from .winapi import windll

IS_WINDOWS = sys.platform == "win32"


def enable_dpi_awareness() -> bool:
    """Make Windows report real pixels. Call this BEFORE creating any window.

    Without it, Windows display scaling (125%, 150%, ...) makes mouse and
    screen positions wrong in every tool.
    """
    if not IS_WINDOWS:
        return False
    try:
        windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
        return True
    except Exception:
        pass
    try:
        return bool(windll.user32.SetProcessDPIAware())
    except Exception:
        return False


def monitors() -> list:
    """List of {"left","top","right","bottom","scale","primary"} dicts."""
    if not IS_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes

    found: list = []
    proc_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, wintypes.HANDLE, wintypes.HANDLE,
        ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def scale_of(hmon) -> float:
        try:
            factor = ctypes.c_int(100)
            windll.shcore.GetScaleFactorForMonitor(hmon, ctypes.byref(factor))
            return factor.value / 100.0 if factor.value > 0 else 1.0
        except Exception:
            return 1.0

    def callback(hmon, _hdc, rect, _lparam):
        r = rect.contents
        found.append({"left": r.left, "top": r.top, "right": r.right,
                      "bottom": r.bottom, "scale": scale_of(hmon),
                      "primary": r.left <= 0 < r.right and r.top <= 0 < r.bottom})
        return 1

    try:
        windll.user32.EnumDisplayMonitors(None, None, proc_type(callback), 0)
    except Exception:
        return []
    return found


WHOLE_SCREEN = "main"     # what "the whole screen" is for a search with no area: "main" or "all" monitors


def virtual_screen():
    """(left, top, width, height) of all monitors together, or None."""
    if not IS_WINDOWS:
        return None
    try:
        get = windll.user32.GetSystemMetrics
        return get(76), get(77), get(78), get(79)
    except Exception:
        return None


def window_scale(widget) -> float:
    """Scale factor of the monitor the window is on (1.0 = 100%, 1.5 = 150%)."""
    scale = 1.0
    try:
        if IS_WINDOWS:
            hwnd = windll.user32.GetParent(widget.winfo_id()) or widget.winfo_id()
            dpi = windll.user32.GetDpiForWindow(hwnd)
            if dpi:
                scale = dpi / 96.0
        else:
            scale = float(widget.winfo_fpixels("1i")) / 96.0
    except Exception:
        scale = 1.0
    return scale if scale > 0 else 1.0


def get_pixel(x: int, y: int) -> tuple:
    """(r, g, b) of one pixel on the screen (Windows). Raises OSError if it cannot be read."""
    if not IS_WINDOWS:
        raise OSError("Reading a screen pixel is only supported on Windows")
    user32, gdi32 = windll.user32, windll.gdi32
    x, y = int(x), int(y)
    for wait in (0.002, 0.005, 0.015, 0):
        hdc = user32.GetDC(None)
        if hdc:
            try:
                color = gdi32.GetPixel(hdc, x, y)
            finally:
                user32.ReleaseDC(None, hdc)
            if color != 0xFFFFFFFF:          # CLR_INVALID
                return color & 0xFF, (color >> 8) & 0xFF, (color >> 16) & 0xFF
        if not _on_a_screen(x, y):
            raise OSError("That position is outside the screen")
        time.sleep(wait)                     # Windows says no for a moment now and then: ask again
    raise OSError("Windows did not let AutoKit read the screen")


def _on_a_screen(x: int, y: int) -> bool:
    return any(m["left"] <= x < m["right"] and m["top"] <= y < m["bottom"] for m in monitors())
