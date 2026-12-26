"""Runs one tool's work on a background thread.

The page snapshots its settings into a plain dict, then `ToolRunner.start` runs
`work(stop_event, report)` on a worker thread. The worker never touches a window:
it reports through the event bus, and the UI thread reacts to those events.
"""
from __future__ import annotations

import logging
import threading

from . import clock

log = logging.getLogger(__name__)

PROGRESS_GAP = 0.25  # seconds: the status text changes at most 4 times per second


class Reporter:
    """Lets the worker send progress to the UI, throttled.

    A `warn=` value is not throttled and not repeated: it is sent once, as its own
    "tool_warning" event, so the same warning does not pop up again with every update.
    """

    def __init__(self, bus, tool_id: str, run_id: int, min_gap: float = PROGRESS_GAP):
        self.bus, self.tool_id, self.run_id, self.min_gap = bus, tool_id, run_id, min_gap
        self._data: dict = {}
        self._last = -1e9
        self._dirty = False
        self._log: list = []
        self._log_last = -1e9
        self._log_dropped = 0
        self._log_lock = threading.Lock()   # a macro's background parts log from their own threads

    def progress(self, **data) -> None:
        warn = data.pop("warn", None)
        if warn:
            self.bus.post("tool_warning", self.tool_id, self.run_id, warn)
        if not data:
            return
        self._data.update(data)
        self._dirty = True
        now = clock.perf()
        if now - self._last >= self.min_gap:
            self._last = now
            self._dirty = False
            self.bus.post("tool_progress", self.tool_id, self.run_id, dict(self._data))

    # -- log lines and notices (used by the Macro) ----------------------------------------
    LOG_GAP = 0.1       # seconds: log lines are sent in batches, at most 10 times per second
    LOG_KEEP = 1000     # if a macro logs faster than the UI can show, keep only the newest

    def log(self, line: int, text: str) -> None:
        with self._log_lock:
            self._log.append((line, text))
            if len(self._log) > self.LOG_KEEP:
                drop = len(self._log) - self.LOG_KEEP
                del self._log[:drop]
                self._log_dropped += drop
        now = clock.perf()
        if now - self._log_last >= self.LOG_GAP:
            self._log_last = now
            self._send_log()

    def _send_log(self) -> None:
        with self._log_lock:
            if not self._log:
                return
            batch, dropped = self._log, self._log_dropped
            self._log, self._log_dropped = [], 0
        self.bus.post("tool_log", self.tool_id, self.run_id, batch, dropped)

    def pump(self, force: bool = False) -> None:
        """Send waiting log lines and the newest status (called before the macro waits, so
        none are held back)."""
        now = clock.perf()
        if self._log and (force or now - self._log_last >= self.LOG_GAP):
            self._log_last = now
            self._send_log()
        if self._dirty and now - self._last >= self.min_gap:
            self._last = now
            self._dirty = False
            self.bus.post("tool_progress", self.tool_id, self.run_id, dict(self._data))

    def notify(self, text: str) -> None:
        self.bus.post("tool_notice", self.tool_id, self.run_id, text)

    def flush(self) -> None:
        self._send_log()
        if self._dirty:
            self._dirty = False
            self.bus.post("tool_progress", self.tool_id, self.run_id, dict(self._data))


class ToolRunner:
    """UI thread only (except the worker function itself)."""

    def __init__(self, tool_id: str, appstate, bus):
        self.tool_id, self.appstate, self.bus = tool_id, appstate, bus
        self.on_done = None       # callback(error, result, manual)
        self._run_id = 0
        self._active = None       # run id of the run in progress, or None
        self._stop = None
        self._threads: list = []  # worker threads that may still be finishing
        bus.on("tool_finished", self._on_finished)
        appstate.register_stopper(tool_id, self.stop)

    @property
    def running(self) -> bool:
        return self._active is not None

    @property
    def active_run(self):
        return self._active

    def start(self, work) -> bool:
        if self._active is not None:
            return False
        self._run_id += 1
        run_id = self._run_id
        self._active = run_id
        self._stop = threading.Event()
        self.appstate.add_signal((self.tool_id, run_id), self._stop)
        clock.acquire_hires()  # exact short waits, only while this tool runs
        thread = threading.Thread(target=self._thread_main, args=(run_id, self._stop, work),
                                  name=f"tool-{self.tool_id}", daemon=True)
        self._threads = [t for t in self._threads if t.is_alive()] + [thread]
        self.appstate.set_running(self.tool_id, True)
        thread.start()
        return True

    def stop(self) -> None:
        if self._active is None:
            return
        self._stop.set()
        self._finish(None, None, manual=True)

    def join(self, timeout: float) -> None:
        """Wait (up to `timeout` seconds in total) for worker threads to end, so they can
        let go of any key or mouse button they still hold."""
        end = clock.perf() + timeout
        for thread in self._threads:
            left = end - clock.perf()
            if left <= 0:
                break
            thread.join(left)

    # -- worker thread --------------------------------------------------------------------
    def _thread_main(self, run_id: int, stop, work) -> None:
        report = Reporter(self.bus, self.tool_id, run_id)
        error, result = None, None
        try:
            result = work(stop, report)
        except Exception as exc:
            if getattr(exc, "user_error", False):  # a mistake in the user's macro, not a bug
                log.info("Tool %s stopped: %s", self.tool_id, exc)
            else:
                log.exception("Tool %s failed", self.tool_id)
            error = str(exc) or exc.__class__.__name__
        finally:
            report.flush()
            self.appstate.remove_signal((self.tool_id, run_id))
            self.bus.post("tool_finished", self.tool_id, run_id, error, result)

    # -- UI thread ------------------------------------------------------------------------
    def _on_finished(self, tool_id, run_id, error, result) -> None:
        if tool_id != self.tool_id or run_id != self._active:
            return  # an older run that was already stopped by hand
        self._finish(error, result, manual=False)

    def _finish(self, error, result, manual: bool) -> None:
        self._active = None
        clock.release_hires()
        self.appstate.set_running(self.tool_id, False)
        if self.on_done:
            try:
                self.on_done(error, result, manual)
            except Exception:
                log.exception("on_done failed for %s", self.tool_id)
