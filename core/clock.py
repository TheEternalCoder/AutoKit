"""Precise waiting.

Python 3.11+ on Windows sleeps with a high-resolution timer (about 0.5 ms late). Older
Pythons, and Event waits, follow the Windows timer (up to 15.6 ms late) unless a finer
timer is requested, so tools still request one while they run (see `hires`).
`precise_sleep` and `wait_or_stop` sleep almost all of the time and spin only for the
final fraction of a millisecond.
"""
from __future__ import annotations

import collections
import sys
import threading
import time
from contextlib import contextmanager

from .winapi import windll

perf = time.perf_counter

_lock = threading.Lock()
_users = 0
_winmm = None


def _lib():
    global _winmm
    if _winmm is None and sys.platform == "win32":
        _winmm = windll.winmm
    return _winmm


def acquire_hires() -> None:
    global _users
    with _lock:
        _users += 1
        if _users == 1 and _lib():
            _lib().timeBeginPeriod(1)


def release_hires() -> None:
    global _users
    with _lock:
        if _users <= 0:
            return
        _users -= 1
        if _users == 0 and _lib():
            _lib().timeEndPeriod(1)


@contextmanager
def hires():
    acquire_hires()
    try:
        yield
    finally:
        release_hires()


# How long to spin at the very end of a wait. time.sleep on Windows (Python 3.11+) ends
# about 0.5 ms late; we spin only for that last fraction, learned from real sleeps.
_margin = 0.0012
_MIN_MARGIN = 0.0003
_MAX_MARGIN = 0.004       # a rare late wake-up is accepted rather than burning CPU
_samples = collections.deque(maxlen=64)
_samples_lock = threading.Lock()
_sample_count = 0
_COARSE_LEFT = 0.03       # the last 30 ms are done with an exact sleep, not an Event wait


def _learn(overshoot: float) -> None:
    """Remember how late time.sleep was. The margin is the 90th percentile of the last
    64 overshoots: one hiccup (a 15 ms preemption) cannot make every wait spin for long."""
    global _margin, _sample_count
    with _samples_lock:
        _samples.append(max(0.0, overshoot))
        _sample_count += 1
        if _sample_count % 8 and len(_samples) >= 8:
            return
        ordered = sorted(_samples)
    p90 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))]
    _margin = min(_MAX_MARGIN, max(_MIN_MARGIN, p90 + 0.00025))


def _sleep_learning(seconds: float) -> None:
    t0 = perf()
    time.sleep(seconds)
    _learn(perf() - t0 - seconds)


def precise_sleep(seconds: float) -> None:
    """Wait exactly `seconds`: sleep almost all of it (no CPU), spin only the last fraction."""
    if seconds <= 0:
        return
    end = perf() + seconds
    left = seconds - _margin
    if left > 0:
        _sleep_learning(left)
    while perf() < end:
        pass


def measure(targets_ms=(1, 2, 5, 10), samples: int = 20) -> list:
    """How far off are waits? Returns rows with (average error, worst error) in ms."""
    rows = [{"target": t} for t in targets_ms]
    for row in rows:  # the normal wait, with no special timer
        errors = []
        for _ in range(samples):
            start = perf()
            time.sleep(row["target"] / 1000.0)
            errors.append((perf() - start) * 1000.0 - row["target"])
        row["normal"] = (sum(errors) / len(errors), max(errors))
    with hires():  # the precise wait the tools will use
        for row in rows:
            errors = []
            for _ in range(samples):
                start = perf()
                precise_sleep(row["target"] / 1000.0)
                errors.append((perf() - start) * 1000.0 - row["target"])
            row["precise"] = (sum(errors) / len(errors), max(errors))
    return rows


class LinkedStop:
    """A stop flag of its own that is also set when its parent is: one part of a run can be
    stopped alone, and Esc still stops everything at once."""

    def __init__(self, parent):
        self._parent, self._own = parent, threading.Event()

    def set(self) -> None:
        self._own.set()

    def clear(self) -> None:
        """Lowers its own flag (the parent's stays as it is)."""
        self._own.clear()

    def is_set(self) -> bool:
        return self._own.is_set() or self._parent.is_set()

    def wait(self, timeout=None) -> bool:
        end = None if timeout is None else perf() + timeout
        while not self.is_set():
            left = 0.05 if end is None else min(0.05, end - perf())
            if left <= 0:
                return False
            self._parent.wait(left)
        return True


def wait_or_stop(stop_event, seconds: float) -> bool:
    """Wait `seconds`, but wake up at once if `stop_event` is set. Returns True if a stop
    was requested.

    Long waits use the stop event itself (no CPU, wakes the moment Stop is pressed). The
    last 30 ms use one exact sleep, and only the final fraction of a millisecond spins,
    so even a 1 ms interval stays exact without burning a whole CPU core.
    """
    if seconds <= 0:
        return stop_event.is_set()
    end = perf() + seconds
    if seconds > _COARSE_LEFT + 0.02:
        if stop_event.wait(seconds - _COARSE_LEFT):
            return True
    left = end - perf() - _margin
    if left > 0:
        _sleep_learning(left)
        if stop_event.is_set():
            return True
    while perf() < end:
        if stop_event.is_set():
            return True
    return stop_event.is_set()
