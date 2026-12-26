"""A tiny event bus.

Tools and the UI talk through named events instead of calling each other.
Any thread may `post`; the handlers always run on the UI thread.

Important: `post` NEVER calls into Tk from another thread. The global keyboard hook
calls `post` from inside a Windows low-level hook; if that waited for a busy window,
the keyboard of the WHOLE computer would lag, and Windows silently removes hooks
that keep timing out (then no hotkey works any more, not even the emergency stop).
So other threads only append to a queue, and the UI thread empties it with a light
poll: every 30 ms when idle, every 8 ms for a second after something happened.
That costs well under 0.1% of one CPU core.
"""
from __future__ import annotations

import collections
import logging
import threading
import time

log = logging.getLogger(__name__)

IDLE_MS = 30      # poll interval when nothing is happening
ACTIVE_MS = 8     # poll interval right after events
ACTIVE_FOR = 1.0  # seconds to stay quick after the last event


class EventBus:
    def __init__(self):
        self._subs: dict = {}
        self._queue = collections.deque()
        self._root = None
        self._main_ident = None
        self._job = None
        self._idle_pending = False
        self._last_activity = 0.0

    # -- lifetime -----------------------------------------------------------------------
    def attach(self, root) -> None:
        """Call on the UI thread, once the root window exists."""
        self._root = root
        self._main_ident = threading.get_ident()
        self._job = root.after(IDLE_MS, self._poll)

    def detach(self) -> None:
        root, self._root = self._root, None
        if root is not None and self._job is not None:
            try:
                root.after_cancel(self._job)
            except Exception:
                pass
        self._job = None

    # -- subscribing --------------------------------------------------------------------
    def on(self, name: str, callback):
        """Subscribe. Returns a function that unsubscribes."""
        self._subs.setdefault(name, []).append(callback)
        return lambda: self.off(name, callback)

    def off(self, name: str, callback) -> None:
        try:
            self._subs.get(name, []).remove(callback)
        except ValueError:
            pass

    # -- sending ------------------------------------------------------------------------
    def emit(self, name: str, *args) -> None:
        """Run handlers now. UI thread only."""
        for callback in list(self._subs.get(name, ())):
            try:
                callback(*args)
            except Exception:
                log.exception("Error in handler for event %r", name)

    def post(self, name: str, *args) -> None:
        """Queue an event from any thread; handlers run on the UI thread soon after.
        Never blocks and never touches Tk from a foreign thread."""
        self._queue.append((name, args))
        root = self._root
        if root is not None and threading.get_ident() == self._main_ident and not self._idle_pending:
            self._idle_pending = True
            try:
                root.after_idle(self._idle_flush)
            except Exception:
                self._idle_pending = False

    def flush(self, _event=None) -> int:
        """Run every queued event now (UI thread). Returns how many ran."""
        count = 0
        while True:
            try:
                name, args = self._queue.popleft()
            except IndexError:
                break
            count += 1
            self.emit(name, *args)
        if count:
            self._last_activity = time.monotonic()
        return count

    # -- the UI-thread side -------------------------------------------------------------
    def _idle_flush(self) -> None:
        self._idle_pending = False
        self.flush()

    def _poll(self) -> None:
        self._job = None
        if self._root is None:
            return
        try:
            self.flush()
        finally:
            root = self._root
            if root is not None:
                quick = time.monotonic() - self._last_activity < ACTIVE_FOR
                try:
                    self._job = root.after(ACTIVE_MS if quick else IDLE_MS, self._poll)
                except Exception:
                    self._job = None
