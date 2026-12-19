"""One AutoKit at a time for each data folder.

Two of them would write the same settings file (the last one to close wins, and the changes
of the other one are lost), and both would react to the same hotkeys. So a second start only
shows the window that is already open.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sys
import time

from core import paths, storage

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
FILE = "instance.json"          # which window belongs to this data folder
OPEN = "open.json"              # a file that was double-clicked while AutoKit was open already
WAIT = 6.0                      # seconds: an AutoKit that is just closing gets this long


class OnlyOne:
    """take() -> True: we are the only one. False: another one has this data folder."""

    def __init__(self, folder=None):
        self.folder = folder or paths.data_dir()
        self._handle = None

    def take(self) -> bool:
        if self._handle is not None:
            return True
        return self._take_windows() if IS_WINDOWS else self._take_file()

    def _take_windows(self) -> bool:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        key = hashlib.sha1(os.path.normcase(os.path.abspath(str(self.folder))).encode("utf-8", "replace")).hexdigest()[:20]
        handle = k.CreateMutexW(None, False, f"Local\\AutoKit-{key}")
        if not handle:
            return True                       # (Windows refuses: rather start than not)
        if ctypes.get_last_error() == 183:    # ERROR_ALREADY_EXISTS
            k.CloseHandle(handle)
            return False
        self._handle = handle                 # Windows frees it when this program ends, however it ends
        return True

    def _take_file(self) -> bool:
        import fcntl
        f = open(os.path.join(str(self.folder), "instance.lock"), "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._handle = f
        return True

    # -- which window is it? ----------------------------------------------------------------------
    def window_is(self, hwnd, waiting: bool = False) -> None:
        """Called by the one that runs, once its window is there. waiting: it has none yet, it waits next to the clock."""
        try:
            storage.write_json_atomic(os.path.join(str(self.folder), FILE), {"pid": os.getpid(), "window": int(hwnd or 0), **({"waiting": True} if waiting else {})})
        except OSError:
            log.warning("Could not write %s", FILE)

    def hand_over(self, file: str, show: bool = False) -> None:
        """A file that was double-clicked: the AutoKit that is open takes it (controller.look_for_file).
        show: the one that waits next to the clock opens its window."""
        if file or show:
            storage.write_json_atomic(os.path.join(str(self.folder), OPEN), {"file": os.path.abspath(file) if file else "", "show": show, "time": time.time()})

    def wake_other(self, file: str) -> bool:
        """Does the other AutoKit wait next to the clock, without a window? Then it opens it now."""
        data = storage.read_json(os.path.join(str(self.folder), FILE), {})
        if not (isinstance(data, dict) and data.get("waiting")):
            return False
        self.hand_over(file, show=True)
        if IS_WINDOWS:
            import ctypes
            ctypes.WinDLL("user32").AllowSetForegroundWindow(int(data.get("pid") or 0))       # (you started this one: its window may be in front)
        return True

    def show_other(self) -> bool:
        """Brings the window of the other AutoKit to the front. False if it has none (yet)."""
        data = storage.read_json(os.path.join(str(self.folder), FILE), {})
        hwnd = data.get("window") if isinstance(data, dict) else 0
        if not (IS_WINDOWS and isinstance(hwnd, int) and hwnd):
            return False
        from core import winutil
        if not winutil.is_autokit_window(hwnd):
            return False
        from . import desktop
        desktop.show(hwnd)
        return True


def only_one(ask=None, file: str = "", sleep=time.sleep, quiet: bool = False, again: bool = False) -> OnlyOne | None:
    """The lock when this start may go on, or None when it must end (the other window is
    shown, and it takes the `file` that was double-clicked). `ask(text)` -> True: start anyway
    (the other one does not answer). quiet: Windows started this one, so it shows nothing.
    again: AutoKit starts itself again, the other one is just ending."""
    one = OnlyOne()
    end = time.monotonic() + (25 if again else WAIT)
    while not one.take():
        if quiet:
            return None
        if not again and one.wake_other(file):
            log.info("AutoKit waited next to the clock: it opens its window")
            return None
        if not again and one.show_other():
            one.hand_over(file)
            log.info("AutoKit is open already: its window was shown")
            return None
        if time.monotonic() > end:
            log.warning("Another AutoKit runs, but it has no window")
            if ask is None or not ask("AutoKit is already running, but its window did not answer.\n\n"
                                      "If it is frozen, end it in the Task Manager first.\n\nStart another one anyway?"):
                return None
            return one
        sleep(0.2)
    return one
