"""How times are written: the stopwatch, the timer, the clock (the page has the same rules
in timing.js, the overlays use these)."""
from __future__ import annotations

import time


def stopwatch(ms: float, style: str = "full") -> str:
    """full: 00:01:05.250   short: 1:05.2 (no hours when 0, tenths)"""
    total = max(0, int(ms))
    h, rest = divmod(total, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, msec = divmod(rest, 1000)
    if style == "short":
        return (f"{h}:{m:02d}:{s:02d}.{msec // 100}" if h else f"{m}:{s:02d}.{msec // 100}")
    return f"{h:02d}:{m:02d}:{s:02d}.{msec:03d}"


def duration(ms: float) -> str:
    """00:05:00 (whole seconds, for history lines)."""
    total = max(0, int(ms)) // 1000
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def timer(ms_left: float) -> str:
    """A countdown: 05:00, 1:00:00; the last 10 seconds with tenths (9.4)."""
    ms_left = max(0, int(ms_left))
    if 0 < ms_left < 10_000:
        return f"{ms_left / 1000:.1f}"
    total = (ms_left + 999) // 1000          # 4.2 s left shows 5 (like every countdown)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def clock(t: float | None = None, seconds: bool = True) -> str:
    return time.strftime("%H:%M:%S" if seconds else "%H:%M", time.localtime(t))


def date(t: float | None = None) -> str:
    return time.strftime("%a %d %b", time.localtime(t))


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
