"""Screen helpers: Windows display scaling, monitors, window scale."""
from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"


def enable_dpi_awareness() -> bool:
    """Make Windows report real pixels. Call this BEFORE creating any window.

    Without it, Windows display scaling (125%, 150%, ...) makes mouse and
    screen positions wrong in every tool.
    """
    if not IS_WINDOWS:
        return False
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
        return True
    except Exception:
        pass
    try:
        return bool(ctypes.windll.user32.SetProcessDPIAware())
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
            ctypes.windll.shcore.GetScaleFactorForMonitor(hmon, ctypes.byref(factor))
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
        ctypes.windll.user32.EnumDisplayMonitors(None, None, proc_type(callback), 0)
    except Exception:
        return []
    return found


WHOLE_SCREEN = "main"     # what "the whole screen" is for a search with no area: "main" or "all" monitors


def virtual_screen():
    """(left, top, width, height) of all monitors together, or None."""
    if not IS_WINDOWS:
        return None
    import ctypes
    try:
        get = ctypes.windll.user32.GetSystemMetrics
        return get(76), get(77), get(78), get(79)
    except Exception:
        return None


def window_scale(widget) -> float:
    """Scale factor of the monitor the window is on (1.0 = 100%, 1.5 = 150%)."""
    scale = 1.0
    try:
        if IS_WINDOWS:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(widget.winfo_id()) or widget.winfo_id()
            dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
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
    import ctypes
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    hdc = user32.GetDC(0)
    try:
        color = gdi32.GetPixel(hdc, int(x), int(y)) & 0xFFFFFFFF
    finally:
        user32.ReleaseDC(0, hdc)
    if color == 0xFFFFFFFF:
        raise OSError("That position is outside the screen")
    return color & 0xFF, (color >> 8) & 0xFF, (color >> 16) & 0xFF
