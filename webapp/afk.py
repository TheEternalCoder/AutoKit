"""The AFK mode of the AutoClicker and AutoPress: for when you leave the computer.

  * It works only while the window you chose is in front (your game). When something else
    comes to the front (a message, an update), it waits until the game is back.
  * The computer and its screen stay awake while it runs.
  * When you are back (you move the mouse or press a key), it tells you how long you were
    away and what it did.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

from core import clock
from core.activity import Activity
from core.winapi import windll

log = logging.getLogger(__name__)
AWAY = 60.0           # seconds without your mouse and keyboard: you are away
BACK = 1.5            # seconds: an input this fresh means that you are back


def read_afk(d) -> dict | None:
    """The settings of a tool's AFK card (None = off)."""
    if not isinstance(d, dict) or not d.get("on"):
        return None
    return {"window": str(d.get("window") or "").strip(), "awake": d.get("awake") is not False, "tell": d.get("tell") is not False}


def span(seconds: float) -> str:
    """45 s, 12 min, 3 h 20 min"""
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    m = int(round(s / 60))
    return f"{m} min" if m < 60 else f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")


def _stay_awake(on: bool) -> None:
    """Asks Windows not to switch off the screen and not to sleep. It counts as long as the
    thread that asks is alive."""
    if sys.platform == "win32":
        import ctypes
        # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000003 if on else 0x80000000))


class AfkRun:
    """One run of a tool in AFK mode: `with AfkRun(...) as afk: work(gate=afk.gate)`"""

    def __init__(self, ctl, cfg: dict, name: str, what, report, activity=None):
        """what(data) -> "48,000 clicks" for the numbers the engine reports."""
        self.ctl, self.cfg, self.name, self.what, self.report = ctl, cfg, name, what, report
        self.data: dict = {}
        self.activity = activity or Activity(getattr(ctl, "hotkeys", None))
        self.title = ctl.front_title            # () -> the title of the window in front
        self._open = (-1e9, True)
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._watch, name=f"afk-{name}", daemon=True)
        self.poll = 0.5

    # -- between the engine and the app: it only remembers the newest numbers ---------------------
    def progress(self, **d) -> None:
        self.data.update(d)
        self.report.progress(**d)

    def __getattr__(self, name):
        return getattr(self.report, name)

    def gate(self) -> bool:
        """May it click now? (The window is asked 10 times a second at most.)"""
        now = clock.perf()
        if now - self._open[0] > 0.1:
            self._open = (now, self.cfg["window"].lower() in (self.title() or "").lower())
        return self._open[1]

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._end.set()

    # -- its own thread: awake, and "you are back" --------------------------------------------------
    def _watch(self) -> None:
        if self.cfg["awake"]:
            _stay_awake(True)
        away_from = None
        then: dict = {}
        ended = 0.0
        try:
            while True:
                if self._end.wait(self.poll) and not ended:
                    ended = time.monotonic()
                    if self.cfg["awake"]:
                        _stay_awake(False)
                    if away_from is None or not self.cfg["tell"]:
                        return
                if ended:                              # it is over, but you are still away: wait for you
                    time.sleep(self.poll)
                    if self.ctl.closing or time.monotonic() - ended > 86_400:
                        return
                idle = self.activity.idle()
                now = time.monotonic()
                if away_from is None:
                    if idle >= AWAY:
                        away_from, then = now - idle, dict(self.data)
                elif idle < BACK:
                    if self.cfg["tell"]:
                        self._tell(now - away_from, then, now - ended if ended else 0.0)
                    if ended:
                        return
                    away_from = None
        except Exception:
            log.exception("The AFK mode could not watch")
        finally:
            if self.cfg["awake"]:
                _stay_awake(False)

    def _tell(self, away: float, then: dict, since_end: float) -> None:
        """What happened while you were away (`then`: the numbers when you left)."""
        new = {k: v - (then.get(k) or 0) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
               for k, v in self.data.items()}
        text = f"Welcome back! You were away for {span(away)}. {self.name}: {self.what(new)}"
        if new.get("skipped", 0) > 0:
            text += f", {new['skipped']:,} skipped (the mouse was over AutoKit)"
        if new.get("waited", 0) >= 1:
            text += f", {span(new['waited'])} waiting for \"{self.cfg['window']}\""
        text += "." if not since_end else f". It ended {span(since_end)} ago."

        def show():
            self.ctl.toast(text, "ok", 15_000)
            self.ctl.timing.hud_flash(text, 7000)
        self.ctl.loop.call(show)
        log.info("AFK mode: %s was away %.0f s", self.name, away)
