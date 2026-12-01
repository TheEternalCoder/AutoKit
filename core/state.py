"""Which tools are running right now."""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)


class AppState:
    """UI thread only, except `signal_stop_all`, which any thread may call.

    Tool threads call `bus.post("set_running", id, bool)`.
    """

    def __init__(self, bus):
        self.bus = bus
        self.startup_ms: float | None = None
        self._running: dict = {}   # tool id -> start time, in start order
        self._stoppers: dict = {}  # tool id -> function that stops the tool (UI thread)
        self._signals: dict = {}   # (tool id, run id) -> threading.Event of a run in progress
        self._signals_lock = threading.Lock()
        bus.on("set_running", self.set_running)

    def is_running(self, tool_id: str) -> bool:
        return tool_id in self._running

    def running_tools(self) -> list:
        return list(self._running)

    def set_running(self, tool_id: str, value: bool) -> None:
        value = bool(value)
        if value == (tool_id in self._running):
            return
        if value:
            self._running[tool_id] = time.monotonic()
        else:
            del self._running[tool_id]
        self.bus.emit("running_changed", tool_id, value)

    def register_stopper(self, tool_id: str, stop_function) -> None:
        self._stoppers[tool_id] = stop_function

    # -- the fast, thread-safe part of the emergency stop ----------------------------------
    def add_signal(self, key, event) -> None:
        with self._signals_lock:
            self._signals[key] = event

    def remove_signal(self, key) -> None:
        with self._signals_lock:
            self._signals.pop(key, None)

    def signal_stop_all(self) -> None:
        """Tell every running tool to stop, at once, from ANY thread (even the keyboard
        hook). It only sets flags, so it never waits; the window catches up afterwards."""
        with self._signals_lock:
            events = list(self._signals.values())
        for event in events:
            event.set()

    def stop_all(self) -> list:
        """Stop every running tool (UI thread). Returns the ids that were running."""
        self.signal_stop_all()
        stopped = list(self._running)
        for tool_id in stopped:
            stopper = self._stoppers.get(tool_id)
            if stopper:
                try:
                    stopper()
                except Exception:
                    log.exception("Could not stop %s cleanly", tool_id)
            self.set_running(tool_id, False)
        return stopped
