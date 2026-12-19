"""Windows' own question window (a "task dialog"): a headline, a text, choices, a check box, your own
buttons, a progress bar. The setup and the uninstall window use it: it is there at once, and it looks
and works like the windows of Windows itself (the keyboard, big letters, screen readers).

One window shows one Page after the other: the question, then the progress, then how it ended.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as w

WM = 0x0400
OK, CANCEL = 1, 2               # what the normal buttons give back (your own buttons: 100, 101 ...)


class Page:
    """buttons: the texts of your own buttons (they give back 100, 101 ...). radios: the choices (0, 1 ...).
    progress: None, "busy" (it only moves) or a number 0-100. close: what the last button is called
    ("Cancel", "Close" or "" = the window cannot be closed now)."""

    def __init__(self, headline: str, text: str = "", buttons=(), radios=(), radio: int = 0, check: str = "", checked: bool = False,
                 progress=None, foot: str = "", close: str = "Cancel", default: int = 100, on_button=None, on_open=None, on_tick=None):
        self.headline, self.text, self.buttons, self.radios, self.radio = headline, text, list(buttons), list(radios), radio
        self.check, self.checked, self.progress, self.foot, self.close, self.default = check, checked, progress, foot, close, default
        self.on_button = on_button          # (dialog, button) -> True: close the window, False: it stays
        self.on_open = on_open              # (dialog): the page is on the screen
        self.on_tick = on_tick              # (dialog): five times a second


class _Button(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("id", ctypes.c_int), ("text", w.LPCWSTR)]


class _Config(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("size", w.UINT), ("parent", w.HWND), ("instance", w.HINSTANCE), ("flags", ctypes.c_int), ("common", ctypes.c_int),
                ("title", w.LPCWSTR), ("icon", w.HANDLE), ("headline", w.LPCWSTR), ("text", w.LPCWSTR),
                ("n_buttons", w.UINT), ("buttons", ctypes.c_void_p), ("default", ctypes.c_int),
                ("n_radios", w.UINT), ("radios", ctypes.c_void_p), ("radio", ctypes.c_int),
                ("check", w.LPCWSTR), ("more", w.LPCWSTR), ("more_on", w.LPCWSTR), ("more_off", w.LPCWSTR),
                ("foot_icon", w.HANDLE), ("foot", w.LPCWSTR), ("callback", ctypes.c_void_p), ("data", ctypes.c_ssize_t), ("width", w.UINT)]


class Dialog:
    def __init__(self, title: str, icon_file: str = ""):
        self.title = title
        self.hwnd = None
        self.page = None
        self.checked = False
        self.radio = 0
        self._keep: list = []
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._user.SendMessageW.restype = ctypes.c_ssize_t
        self._user.SendMessageW.argtypes = [w.HWND, w.UINT, ctypes.c_size_t, ctypes.c_void_p]
        self._user.LoadImageW.restype = w.HANDLE
        self._user.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
        self._icon = self._user.LoadImageW(None, icon_file, 1, 0, 0, 0x10 | 0x40) if icon_file else None       # (from a file, the usual size)
        self._show = ctypes.WinDLL("comctl32").TaskDialogIndirect                  # AttributeError: a very old Windows
        self._show.restype = ctypes.c_long
        self._proc_type = ctypes.WINFUNCTYPE(ctypes.c_long, w.HWND, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_ssize_t)
        self._proc = self._proc_type(self._callback)

    # -- showing -------------------------------------------------------------------------------------
    def run(self, page: Page) -> int:
        """Shows the window until it is closed. Gives back the button that closed it."""
        pressed = ctypes.c_int()
        self.page = page
        result = self._show(ctypes.byref(self._config(page)), ctypes.byref(pressed), None, None)
        self.hwnd = None
        if result != 0:
            raise OSError(f"TaskDialogIndirect 0x{result & 0xFFFFFFFF:08X}")
        return pressed.value

    def go(self, page: Page) -> None:
        """Another page in the same window."""
        self.page = page
        self._send(101, 0, ctypes.byref(self._config(page)))                        # TDM_NAVIGATE_PAGE

    def set_progress(self, percent: float) -> None:
        self._send(106, int(max(0, min(100, percent))))                             # TDM_SET_PROGRESS_BAR_POS

    def set_text(self, text: str) -> None:
        buf = ctypes.create_unicode_buffer(text)
        self._send(108, 0, buf)                                                     # TDM_SET_ELEMENT_TEXT: the text

    def press(self, button: int) -> None:
        self._send(102, button)                                                     # TDM_CLICK_BUTTON

    def _send(self, message: int, wp: int = 0, lp=None) -> None:
        if self.hwnd:
            self._user.SendMessageW(self.hwnd, WM + message, wp, lp)

    def _config(self, p: Page) -> _Config:
        buttons = (_Button * max(1, len(p.buttons)))(*[_Button(100 + i, t) for i, t in enumerate(p.buttons)])
        radios = (_Button * max(1, len(p.radios)))(*[_Button(200 + i, t) for i, t in enumerate(p.radios)])
        flags = 0x0800 | 0x01000000 | 0x8000                                        # a timer, as wide as its text, it can be minimized
        flags |= 0x2 if self._icon else 0
        flags |= 0x100 if p.check and p.checked else 0
        flags |= {None: 0, "busy": 0x400}.get(p.progress, 0x200)
        flags |= 0x8 if p.close else 0                                              # (Esc and the X work)
        common = {"Cancel": 8, "Close": 0x20, "": 0}[p.close]
        self.checked, self.radio = bool(p.check and p.checked), p.radio
        c = _Config(size=ctypes.sizeof(_Config), flags=flags, common=common, title=self.title, icon=self._icon, headline=p.headline, text=p.text,
                    n_buttons=len(p.buttons), buttons=ctypes.cast(buttons, ctypes.c_void_p) if p.buttons else None, default=p.default if p.buttons else 0,
                    n_radios=len(p.radios), radios=ctypes.cast(radios, ctypes.c_void_p) if p.radios else None, radio=200 + p.radio if p.radios else 0,
                    check=p.check or None, foot=p.foot or None, callback=ctypes.cast(self._proc, ctypes.c_void_p))
        self._keep = self._keep[-4:] + [(buttons, radios, c)]                       # (Windows reads them while the page is there)
        return c

    # -- what happens in it --------------------------------------------------------------------------
    def _callback(self, hwnd, message, wp, lp, _data) -> int:
        try:
            return self._event(hwnd, message, wp)
        except Exception:      # noqa: BLE001  (an exception cannot go through Windows)
            import traceback
            traceback.print_exc()
            return 0

    def _event(self, hwnd, message: int, wp: int) -> int:
        self.hwnd = hwnd
        page = self.page
        if message in (0, 1):                                                       # created, another page
            if message == 0:
                for size in (0, 1):
                    if self._icon:
                        self._user.SendMessageW(hwnd, 0x0080, size, self._icon)     # WM_SETICON: for the taskbar
                from .winutil import to_front
                to_front(hwnd)                                                      # (it may have been started from AutoKit's window)
            if page.progress == "busy":
                self._send(107, 1)                                                  # TDM_SET_PROGRESS_BAR_MARQUEE
            elif page.progress is not None:
                self.set_progress(page.progress)
            if page.on_open:
                page.on_open(self)
        elif message == 2 and page.on_button:                                       # a button
            return 0 if page.on_button(self, int(wp)) else 1                        # (S_FALSE: the window stays)
        elif message == 4 and page.on_tick:                                         # the timer
            page.on_tick(self)
        elif message == 6:
            self.radio = int(wp) - 200
        elif message == 8:
            self.checked = bool(wp)
        return 0


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return hasattr(ctypes.WinDLL("comctl32"), "TaskDialogIndirect")
    except OSError:
        return False


def message(title: str, text: str, kind: int = 0x40) -> int:
    """The plain message window, when there is no task dialog (0x40 = information, 0x10 = error, 0x23 = Yes, No, Cancel)."""
    return ctypes.WinDLL("user32").MessageBoxW(None, text, title, kind | 0x10000)
