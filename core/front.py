"""Windows in front: over every other window, and with the keyboard.

Both belong together. A window can have the keyboard and still lie behind AutoKit's, so this module always looks at
both: GetForegroundWindow says who has the keyboard, and the order of the windows says which one you see.

Windows lets only the program that got your last click or key put a window in front. Microsoft Edge draws AutoKit's
window, so your click went to Edge, and not to AutoKit: a folder or a web page that AutoKit opened stayed behind. The
other program that may do it is the one that sent the last input. So AutoKit sends an empty mouse event (nothing moves
and nothing is clicked), and then it may put a window in front, and so may whatever it opens.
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
STAYS = 0.4           # it counts when it is still in front after this time


# -- what Windows says -------------------------------------------------------------------------------
def foreground() -> int:
    """The window that has the keyboard (0: none)."""
    return int(winutil.windll.user32.GetForegroundWindow() or 0) if IS_WINDOWS else 0


def shown_windows() -> list:
    """The windows that you can see or that are on the taskbar, the top one first (no small helper windows)."""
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
    u.EnumWindows(visit, 0)                                  # (from the top one to the bottom one)
    return out


def always_on_top(hwnd) -> bool:
    return bool(winutil.windll.user32.GetWindowLongW(hwnd, -20) & 0x8)         # WS_EX_TOPMOST


def owner_of(hwnd) -> int:
    """The window that this one belongs to: a question of a program belongs to its big window. (Else: itself.)"""
    import ctypes
    from ctypes import wintypes as w
    u = ctypes.WinDLL("user32")
    u.GetAncestor.restype, u.GetAncestor.argtypes = w.HWND, [w.HWND, w.UINT]
    return int(u.GetAncestor(hwnd, 3) or 0)                                    # GA_ROOTOWNER


def over_all(hwnd, windows=None) -> bool:
    """No other window lies over it. (Its own questions may, and windows that are always on top.)"""
    windows = shown_windows() if windows is None else windows
    if hwnd not in windows:                                  # (a small helper window: only the keyboard counts)
        return True
    for other in windows:
        if other == hwnd or owner_of(other) == hwnd:
            return True
        if not always_on_top(other):
            return False
    return False


def in_front(hwnd, windows=None) -> bool:
    """You see it, and it has the keyboard."""
    now = foreground()
    return bool(hwnd) and (now == hwnd or bool(now) and owner_of(now) == hwnd) and over_all(hwnd, windows)


# -- what changes it ---------------------------------------------------------------------------------
def allow() -> None:
    """From now on (until your next click or key) AutoKit may put windows in front, and so may what it opens."""
    if not IS_WINDOWS:
        return
    import ctypes
    from ctypes import wintypes as w

    class Mouse(ctypes.Structure):
        _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]

    class Input(ctypes.Structure):
        _fields_ = [("type", w.DWORD), ("mouse", Mouse)]
    u, nothing = ctypes.WinDLL("user32"), Input()            # (type 0 is the mouse. No move, no button: nothing happens)
    u.SendInput(1, ctypes.byref(nothing), ctypes.sizeof(nothing))
    inputs = sys.modules.get(__package__ + ".inputs")
    if inputs is not None:                                   # (AFK mode must not think that this was you)
        inputs.mark_own()
    u.AllowSetForegroundWindow(0xFFFFFFFF)                   # ASFW_ANY


def keyboard_to(hwnd) -> None:
    winutil.windll.user32.SetForegroundWindow(hwnd)


def lift(hwnd) -> None:
    """Over all others, without the keyboard: every program may do this. (Always on top for a moment, and back.)"""
    if not always_on_top(hwnd):
        for where in (-1, -2):               # HWND_TOPMOST, HWND_NOTOPMOST; no size, no move, no activate, do not wait for it
            winutil.windll.user32.SetWindowPos(hwnd, where, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x4000)


def bring(hwnd, patience: float = 0.3) -> bool:
    """Puts a window in front. First the normal way, then the stricter ones, until it is really there."""
    if not (IS_WINDOWS and hwnd):
        return False

    def there(seconds) -> bool:              # (the other program does it itself: that takes a moment)
        end = time.monotonic() + seconds
        while not in_front(hwnd):
            if time.monotonic() > end:
                return False
            time.sleep(0.01)
        return True
    if there(0):
        return True
    for strict in (False, True, True):
        allow()
        if strict:
            lift(hwnd)
        keyboard_to(hwnd)
        if there(patience):
            log.debug("%s is in front now (%s)", winutil.program_of(hwnd), "lifted" if strict else "the normal way")
            return True
    log.debug("%s is not in front: the keyboard is in %s, over all others: %s", winutil.program_of(hwnd), winutil.program_of(foreground()) or "nothing", over_all(hwnd))
    return False


def bring_soon(hwnd, after: float = 0.15) -> None:
    """For a window that is just being made: a moment later, when it can be seen, another thread brings it to the front."""
    if not IS_WINDOWS:
        return
    allow()
    keyboard_to(hwnd)

    def go():
        time.sleep(after)
        if winutil.windll.user32.IsWindow(hwnd):
            bring(hwnd)
    threading.Thread(target=go, name="bring-window", daemon=True).start()


# -- something opens ---------------------------------------------------------------------------------
def open_in_front(start, own=0, is_it=None, name: str = "", wait: float = 10.0) -> str:
    """start() opens something. This stays until its window is in front (or nothing came: `wait` seconds).
    own: AutoKit's window. is_it(hwnd): is this a window that it can open in (a browser that is open already)?
    name: what its title will have in it. Gives back "front", "raised" (AutoKit had to help), "only seen" (over
    AutoKit's, but without the keyboard), "behind" (it did not work) or "nothing" (no window came). Never on the app's
    thread: it waits."""
    return _follow(start, own, is_it, name, wait)()


def _follow(start, own, is_it, name, wait):
    """The two halves of open_in_front: which windows are there before (now), and the rest (the function it gives back)."""
    if not IS_WINDOWS:
        def simple() -> str:
            start()
            return "front"
        return simple
    own = int(own or 0) or next(iter(winutil.autokit_windows()), 0)
    before = {h: winutil.title_of(h) for h in shown_windows()}

    def rest() -> str:
        begun = time.monotonic()
        allow()
        start()
        how, hwnd = _wait_for_it(before, own, is_it, name, begun, wait)
        log.info("Opened: %s (%s, after %.1f s)", how, winutil.program_of(hwnd) or "no window", time.monotonic() - begun)
        return how
    return rest


def _wait_for_it(before, own, is_it, name, begun, wait) -> tuple:
    since, helped, last, good, how = {}, {}, 0, None, "front"
    while time.monotonic() - begun < wait:
        now, windows, keyboard = time.monotonic(), shown_windows(), foreground()
        others = [h for h in windows if h != own]
        # something else than AutoKit has the keyboard: that is it (or you clicked on something yourself: fine too)
        here = keyboard if keyboard in others else next((h for h in others if keyboard and keyboard != own and h == owner_of(keyboard)), 0)
        if here and over_all(here, windows):
            if good is None or good[0] != here:
                good = (here, now)
            elif now - good[1] >= STAYS:
                return how, here
            time.sleep(0.03)
            continue
        good = None
        # it came, and it is not in front: help it
        new = [h for h in others if h not in before]
        for h in new:
            since.setdefault(h, now)
        wanted = here or next((h for h in new if now - since[h] > ALONE), 0)
        if not wanted and not new and is_it is not None and now - begun > ALONE:
            same = {h: winutil.title_of(h) for h in others if is_it(h)}
            wanted = next((h for h in same if same[h] != before.get(h)), 0)                      # (a new tab: another title)
            if not wanted and same and now - begun > OLD:
                wanted = next((h for h in same if name and name in same[h]), 0) or next(iter(same))       # (the top one: you used it last)
        if wanted and helped.get(wanted, 0) < 4:
            helped[wanted] = helped.get(wanted, 0) + 1
            last, how = wanted, "raised"
            if winutil.windll.user32.IsIconic(wanted):
                winutil.windll.user32.ShowWindow(wanted, 9)                                      # SW_RESTORE
            bring(wanted)
        time.sleep(0.03)
    return ("nothing", 0) if not last else ("only seen" if over_all(last) else "behind", last)


def later(start, own=0, is_it=None, name: str = "", failed=None, wait: float = 10.0) -> threading.Thread:
    """open_in_front on a thread of its own. failed(text): it could not be opened."""
    def go():
        try:
            open_in_front(start, own, is_it, name, wait)
        except Exception as exc:
            log.exception("It could not be opened")
            if failed is not None:
                failed(str(exc))
    t = threading.Thread(target=go, name="open-in-front", daemon=True)
    t.start()
    return t


def watch(own=0, wait: float = 4.0) -> None:
    """Call this right before one of Windows' own windows ("Open", "Save as") opens on this thread: another thread
    looks after it, so that it comes to the front."""
    if IS_WINDOWS:
        rest = _follow(lambda: None, own, None, "", wait)
        allow()
        threading.Thread(target=rest, name="watch-window", daemon=True).start()


def is_folder_window(hwnd) -> bool:
    """A window of File Explorer."""
    import ctypes
    name = ctypes.create_unicode_buffer(60)
    ctypes.WinDLL("user32").GetClassNameW(ctypes.c_void_p(hwnd), name, 60)
    return name.value in ("CabinetWClass", "ExploreWClass")


def browser_window():
    """is_it(hwnd) for web pages: a window of the browser that opens them on this PC (not AutoKit's own)."""
    browser = default_browser()
    return lambda hwnd: bool(browser) and winutil.program_of(hwnd) == browser and not winutil.is_autokit_window(hwnd)


def default_browser() -> str:
    """The program that opens web pages, like "chrome.exe" ("" = Windows does not say)."""
    if not IS_WINDOWS:
        return ""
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
