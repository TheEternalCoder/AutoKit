"""One thread for the app logic.

Tk used to provide the "UI thread": the event bus, the tool runners and the settings
were only touched from there, so they never needed locks. The new window runs its own
loop in Chromium, so this small loop takes over that job. It offers the same three
calls the event bus uses from Tk (after, after_idle, after_cancel), plus `call`, which
runs a function on the app thread and waits for its result (used by the page's calls).

When nothing is due, the thread sleeps on a condition: no CPU at all.
"""
from __future__ import annotations

import heapq
import itertools
import logging
import threading
import time

log = logging.getLogger(__name__)


class AppLoop:
    def __init__(self, name: str = "app-loop"):
        self._heap: list = []
        self._cancelled: set = set()
        self._ids = itertools.count(1)
        self._cond = threading.Condition()
        self._running = False
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.ident = None

    # -- the three Tk-style calls --------------------------------------------------------
    def after(self, ms, func=None, *args):
        job = next(self._ids)
        due = time.monotonic() + max(0, ms) / 1000.0
        with self._cond:
            heapq.heappush(self._heap, (due, job, func, args))
            self._cond.notify()
        return job

    def after_idle(self, func, *args):
        return self.after(0, func, *args)

    def after_cancel(self, job) -> None:
        with self._cond:
            self._cancelled.add(job)

    # -- running a function on the app thread ----------------------------------------------
    def in_loop(self) -> bool:
        return threading.get_ident() == self.ident

    def call(self, func, *args, timeout: float = 10.0):
        """Run func(*args) on the app thread and return its result (or raise its error)."""
        if self.in_loop() or not self._running:
            return func(*args)
        done = threading.Event()
        box: dict = {}

        def job():
            try:
                box["result"] = func(*args)
            except BaseException as exc:  # handed back to the caller
                box["error"] = exc
            finally:
                done.set()

        self.after(0, job)
        if not done.wait(timeout):
            raise TimeoutError(f"The app did not answer within {timeout:.0f} s")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    # -- lifetime -----------------------------------------------------------------------------
    def start(self) -> None:
        self._running = True
        self._thread.start()
        while self.ident is None:
            time.sleep(0.001)

    def stop(self, timeout: float = 2.0) -> None:
        with self._cond:
            self._running = False
            self._cond.notify()
        if not self.in_loop():
            self._thread.join(timeout)

    def _run(self) -> None:
        self.ident = threading.get_ident()
        while True:
            with self._cond:
                while self._running and (not self._heap or self._heap[0][0] > time.monotonic()):
                    wait = None if not self._heap else self._heap[0][0] - time.monotonic()
                    self._cond.wait(wait)
                if not self._running:
                    return
                _due, job, func, args = heapq.heappop(self._heap)
                if job in self._cancelled:
                    self._cancelled.discard(job)
                    continue
            try:
                func(*args)
            except Exception:
                log.exception("Error in the app loop")
