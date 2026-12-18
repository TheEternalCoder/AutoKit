"""How long have YOU not touched the mouse or the keyboard?

Windows knows when the last input was, but it counts AutoKit's own clicks and keys too:
while the AutoClicker runs, somebody seems to be there all the time. `Activity` leaves
AutoKit's own input out of it. The Detector ("you are away", "you come back") and the AFK
mode ask it, about once a second.
"""
from __future__ import annotations

import sys
import time

from . import inputs
from .winapi import windll

IS_WINDOWS = sys.platform == "win32"
SLACK_MS = 40          # Windows' clock for inputs goes in steps of up to 16 ms


def _windows_state() -> tuple:
    """(now, last input of anybody) in Windows' own milliseconds."""
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    windll.user32.GetLastInputInfo(ctypes.byref(info))
    return windll.kernel32.GetTickCount() & 0xFFFFFFFF, int(info.dwTime)


def _cursor():
    import ctypes
    from ctypes import wintypes
    p = wintypes.POINT()
    windll.user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


class Activity:
    """idle(): seconds since your last real input (a key, a click, the mouse moving)."""

    def __init__(self, hotkeys=None, state=None, cursor=None, clock=time.monotonic):
        self.hotkeys = hotkeys              # it knows your last real key press
        self._state = state or (_windows_state if IS_WINDOWS else None)
        self._cursor = cursor or (_cursor if IS_WINDOWS else None)
        self._clock = clock
        self._real = None                   # when your last input was (as far as we know)
        self._pos = self._moves = None

    def idle_for_windows(self) -> float:
        """Seconds since ANY input, AutoKit's own too (what Windows says)."""
        if self._state is None:
            return 0.0
        tick, last = self._state()
        return ((tick - last) & 0xFFFFFFFF) / 1000.0

    def idle(self) -> float:
        now = self._clock()
        real = self._real
        if self._state is not None:
            tick, last = self._state()
            own = inputs.last_own_tick()
            after = (last - own + 0x80000000) % 0x100000000 - 0x80000000     # ms after AutoKit's own last input
            if not own or after > SLACK_MS:
                seen = now - ((tick - last) & 0xFFFFFFFF) / 1000.0
                real = seen if real is None else max(real, seen)
        if self._cursor is not None:
            # an input of yours can hide behind AutoKit's clicks, but the mouse gives you away
            pos, moves = self._cursor(), inputs.own_moves()
            if self._pos is not None and pos != self._pos and moves == self._moves:
                real = now
            self._pos, self._moves = pos, moves
        key = getattr(self.hotkeys, "last_real", 0.0) or 0.0
        if key:
            real = key if real is None else max(real, key)
        self._real = now if real is None else real          # nothing known yet: you were here just now
        return max(0.0, now - self._real)
