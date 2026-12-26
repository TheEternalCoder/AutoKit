"""The app's logic for the new window. Everything here runs on the app thread (loop.py).

The page never touches Python objects directly: it calls the functions in bridge.Api,
which run the matching method here on the app thread, and this side sends events back
to the page through the Pusher (progress, log lines, toasts, running state).
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from pathlib import Path

from core import keys, paths, profiles, tools
from core.events import EventBus
from core.hotkeys import HotkeyManager, normalize_combo, pretty_combo
from core.inputs import Inputs
from core.runner import ToolRunner
from core.settings import Settings
from core.state import AppState
from core.versions import newer, numbers
from core.winapi import windll
from . import share
from .loop import AppLoop

log = logging.getLogger(__name__)

# Tools whose page exists in the new window (all the tools that are built so far).
WEB_TOOLS = {"autoclicker", "macro", "autopress", "screenfinder", "screeninfo", "imagelibrary", "timing", "detector", "web"}
PICK_KEY = "f9"       # confirms a picked mouse position (same as v1)
RECORD_KEY = "f2"     # starts and stops recording a macro
PAUSE_KEY = "f10"     # pauses and continues a running macro
LANGUAGE_FILE = "AutoKit macro language.txt"      # the name the Save button suggests
APP_KEYS = {          # the app's own hotkeys: name -> (what it does, its default key)
    "emergency_stop": ("Emergency stop: stops everything", "esc"),
    "pick": ("Pick a spot or a color (and Screen Info: save)", PICK_KEY),
    "record": ("Record a macro (start and stop)", RECORD_KEY),
    "macro_pause": ("Pause a macro, then go on", PAUSE_KEY),
}
WATCH_MS = 70         # Screen Info / picking: about 14 mouse updates per second
PAGES = ("home", "settings", "autoclicker", "macro", "autopress", "screenfinder", "screeninfo", "detector", "timing", "web", "imagelibrary")
SETTABLE = re.compile(r"^(appearance\.(theme|accent)|cards\.[a-z_]+|ui\.[a-z_.]+)$")
_LINE_RE = re.compile(r"^Line (\d+): (.*)$", re.S)


class ToolController:
    """One tool: its settings, its runner, its hotkey, its status text."""

    def __init__(self, ctl, tool):
        self.ctl, self.tool, self.id = ctl, tool, tool.id
        self.runner = ToolRunner(tool.id, ctl.appstate, ctl.bus)
        self.runner.on_done = self._done
        self.last: dict = {}
        self.incoming: dict = {}
        self.started_at = 0.0
        ctl.bus.on("tool_progress", self._progress)
        ctl.bus.on("tool_warning", self._warning)

    # -- settings -----------------------------------------------------------------------------
    def load(self) -> dict:
        data = self.ctl.settings.get("tools." + self.id)
        return data if isinstance(data, dict) else self.defaults()

    def defaults(self) -> dict:
        return {}

    def save(self, data: dict) -> None:
        if isinstance(data, dict):
            self.ctl.settings.set("tools." + self.id, data)

    # -- what each tool provides ------------------------------------------------------------------
    def read_config(self, data: dict) -> dict:
        raise NotImplementedError

    def make_work(self, cfg: dict):
        raise NotImplementedError

    def progress_text(self, data: dict) -> str:
        return "Running"

    def summary(self, data: dict) -> str:
        return ""

    def hotkey_mode(self) -> str:
        return "toggle"

    def elapsed(self) -> float:
        return time.perf_counter() - self.started_at

    # -- start / stop -------------------------------------------------------------------------------
    def start(self, data: dict | None = None) -> dict:
        if self.runner.running or self.ctl.closing:
            return {"ok": True, "message": ""}
        if data is not None:
            self.save(data)
        try:
            if self.ctl.pick_active:
                keys_now = self.ctl.key_texts()
                raise ValueError(f"Finish the pick first: press {keys_now['pick_key']} (or {keys_now['emergency']} to cancel).")
            if self.ctl.recording:
                raise ValueError(f"Stop the recording first: press {self.ctl.stop_record_text()}.")
            blocked = self.ctl.blocked_game()
            if blocked:
                raise ValueError(f"{blocked} is in front, and it is on your list of games where AutoKit stays off.")
            cfg = self.read_config(self.run_data())
        except ValueError as exc:
            message = str(exc)
            m = _LINE_RE.match(message)
            self.push({"t": "status", "tool": self.id, "kind": "error", "text": message,
                       "line": int(m.group(1)) if m else None})
            return {"ok": False, "message": message}
        self.last, self.incoming = {}, {}
        self.started_at = time.perf_counter()
        self.runner.start(self.make_work(cfg))
        self.push({"t": "status", "tool": self.id, "kind": "running", "text": "Starting..."})
        return {"ok": True, "message": ""}

    def run_data(self) -> dict:
        """The settings that the next run uses."""
        return self.load()

    def push(self, message: dict) -> None:
        self.ctl.push(message)

    def stop(self) -> None:
        self.runner.stop()

    def toggle(self) -> dict:
        if self.runner.running:
            self.stop()
            return {"ok": True, "message": ""}
        return self.start()

    # -- events from the worker -----------------------------------------------------------------------
    def _progress(self, tool_id, run_id, data) -> None:
        if tool_id != self.id or run_id != self.runner.active_run:
            return
        self.incoming = data
        self.last.update(data)
        msg = {"t": "status", "tool": self.id, "kind": "running", "text": self.progress_text(data)}
        if "line" in data:
            msg["line"] = data["line"]
        self.push(msg)

    def _warning(self, tool_id, run_id, text) -> None:
        if tool_id == self.id:
            self.ctl.toast(f"{self.tool.name}: {text}", "warn", 6000)

    def _done(self, error, result, manual) -> None:
        if error:
            m = _LINE_RE.match(error)
            kind, text = "error", "Stopped: " + error
            self.push({"t": "done", "tool": self.id, "kind": kind, "text": text,
                       "error": error, "line": int(m.group(1)) if m else None})
            self.ctl.toast(f"{self.name()}: {error}", "error", 8000)
        elif manual:
            kind, text = "info", ("Stopped. " + self.summary(self.last)).strip()
            self.push({"t": "done", "tool": self.id, "kind": kind, "text": text})
        else:
            kind, text = "ok", ("Finished. " + self.summary(result or self.last)).strip()
            self.push({"t": "done", "tool": self.id, "kind": kind, "text": text})
        stats = getattr(self.ctl, "stats", None)
        if stats is not None and not getattr(self, "test_run", False):      # (a test run did nothing)
            try:
                stats.add(self.id, self.elapsed(), stats.count_of(self.id, result or self.last), self.history_text(text), kind)
            except Exception:
                log.exception("Could not count the run")

    def name(self) -> str:
        return self.tool.name

    def history_text(self, text: str) -> str:
        """The line in Home > Recent runs."""
        return text


class MacroTool(ToolController):
    """The Macro, with Pause / Continue / Next line, the live Variables list and the test mode."""
    VARS_EVERY = 250        # ms between two Variables updates while it runs (at most)

    def __init__(self, ctl, tool):
        super().__init__(ctl, tool)
        from core.macro.debug import Debugger
        self.debug = Debugger()
        self.debug.on_pause = lambda line: ctl.loop.call(self._paused, line)
        self.debug.on_resume = lambda: ctl.loop.call(self._resumed)
        self.watching = False   # the page shows the Variables tab
        self._vars_job = None
        self._vars_last = None
        self.test_run = False
        self.run_id = None      # which macro runs (or ran last), see webapp/macros.py
        self._next_id = None    # ... and the one that the next start is for (None = the open one)
        self.last_error: dict = {}      # macro id -> the error of its last run ("Copy for AI")

    def save(self, data: dict) -> None:
        if isinstance(data, dict):
            rest = self.ctl.shelf.saved(data)
            if rest:
                self.ctl.settings.set("tools.macro", rest)

    def name(self) -> str:
        label = self.ctl.shelf.label(self.run_id)
        return f'Macro "{label}"' if label else self.tool.name

    def history_text(self, text: str) -> str:
        label = self.ctl.shelf.label(self.run_id)
        return f"{label}: {text}" if label else text

    def push(self, message: dict) -> None:
        self.ctl.push(dict(message, macro=self.run_id, macro_name=self.ctl.shelf.label(self.run_id)))

    def run_data(self) -> dict:
        self.run_id = self._next_id or self.ctl.shelf.current
        return self.ctl.shelf.data(self.run_id)

    def start_one(self, mid) -> dict:
        """Start one of the macros (not only the one that is open)."""
        self._next_id = mid
        try:
            return self.start()
        finally:
            self._next_id = None

    def defaults(self) -> dict:
        return {"code": DEFAULT_CODE, "repeat": "Once", "count": "10", "test": False}

    # -- Pause / Continue / Next line ------------------------------------------------------------
    def pause(self) -> dict:
        if not self.runner.running:
            return {"ok": False, "message": "The macro is not running."}
        self.debug.pause()
        return {"ok": True, "message": ""}

    def resume(self) -> dict:
        self.debug.resume()
        return {"ok": True, "message": ""}

    def step(self) -> dict:
        if not self.runner.running or not self.debug.active:
            return {"ok": False, "message": "Pause the macro first."}
        self.debug.step()
        return {"ok": True, "message": ""}

    def toggle_pause(self) -> None:
        """The pause hotkey."""
        if not self.runner.running:
            self.ctl.toast("The macro is not running: nothing to pause.", "info", 3000)
        elif self.debug.active:
            self.resume()
        else:
            self.pause()

    def _paused(self, line: int) -> None:
        if not self.runner.running:
            return
        self.push({"t": "paused", "tool": self.id, "line": line, "kind": "warn",
                   "text": f"Paused at line {line}" + (" (test run)" if self.test_run else ""),
                   "vars": self.debug.snapshot()})

    def _resumed(self) -> None:
        if self.runner.running:
            self.push({"t": "resumed", "tool": self.id})

    # -- the Variables list ------------------------------------------------------------------------
    def watch(self, on) -> bool:
        self.watching = bool(on)
        if self.watching:
            self._vars_last = None
            self._push_vars(force=True)
            if self.runner.running:
                self._tick_vars()
        return True

    def _push_vars(self, force=False) -> None:
        rows = self.debug.snapshot()
        if force or rows != self._vars_last:
            self._vars_last = rows
            if self.watching:
                self.ctl.push({"t": "vars", "tool": self.id, "rows": rows, "running": self.runner.running})
            self.ctl.timing.push_vars(rows)       # a screen overlay may show a variable

    def _vars_wanted(self) -> bool:
        return self.watching or self.ctl.timing.wants_vars()

    def _tick_vars(self) -> None:
        self._vars_job = None
        if not (self._vars_wanted() and self.runner.running):
            return
        self._push_vars()
        self._vars_job = self.ctl.loop.after(self.VARS_EVERY, self._tick_vars)

    def start(self, data: dict | None = None) -> dict:
        running = self.runner.running
        result = super().start(data)
        if result["ok"] and not running:
            self.last_error.pop(self.run_id, None)
            self.ctl.shelf.keep(self.run_id, "Started")
        if result["ok"] and self._vars_wanted() and self._vars_job is None:
            self._vars_job = self.ctl.loop.after(self.VARS_EVERY, self._tick_vars)
        return result

    def _done(self, error, result, manual) -> None:
        if error:
            self.last_error[self.run_id] = error
        super()._done(error, result, manual)
        if self._vars_wanted():
            self._push_vars(force=True)     # the values at the end stay on screen

    def load(self) -> dict:
        data = super().load()
        if not isinstance(data.get("code"), str):
            data = dict(data, code=DEFAULT_CODE)
        return data

    def read_config(self, data: dict) -> dict:
        from core.macro.checker import check
        source = data.get("code") or ""
        if not source.strip():
            raise ValueError("The code is empty. Write some steps first.")
        errors = [p for p in check(source, self.ctl.screen, self.ctl.library.names(), tips=False) if p.level == "error"]
        if errors:
            more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
            raise ValueError(f"Line {errors[0].line}: {errors[0].text}{more}")
        mode = str(data.get("repeat", "Once")).lower()
        if mode not in ("once", "times", "loop"):
            mode = "once"
        cfg = {"source": source, "repeat": mode, "screen": self.ctl.screen, "images": self.ctl.library.paths_by_key(),
               "test": bool(data.get("test")), "debug": self.debug}
        if mode == "times":
            try:
                count = int(float(str(data.get("count", "")).strip()))
            except (ValueError, OverflowError):
                raise ValueError("Times: write a whole number, like 10.") from None
            if not 1 <= count <= 1_000_000:
                raise ValueError("Times must be between 1 and 1,000,000.")
            cfg["count"] = count
        return cfg

    def make_work(self, cfg: dict):
        from core.macro.runtime import run_macro
        self.debug.reset()
        self.test_run = bool(cfg.get("test"))
        io = self.ctl.inputs.session()  # this run's own keys and buttons
        if self.ctl.picture_grabber is not None:   # tests: a fake screen
            cfg = dict(cfg, screen_io=self.ctl.picture_grabber())
        from .macrolink import MacroLink

        def work(stop, report):
            return run_macro(dict(cfg, app=MacroLink(self.ctl)), stop, io, report)   # the Timing and Detector commands
        return work

    def progress_text(self, data: dict) -> str:
        label = self.ctl.shelf.label(self.run_id)
        text = f"{'Test run' if self.test_run else 'Running'}{f' {label}' if label else ''}: line {data.get('line', 1)}"
        total, run = data.get("total"), data.get("run", 1)
        if total and total > 1:
            text += f", run {run:,} of {total:,}"
        elif total is None and run > 1:
            text += f", run {run:,}"
        return text

    def summary(self, data: dict) -> str:
        if "runs" in data:
            runs = data["runs"]
            text = f"Ran {runs:,} time{'s' if runs != 1 else ''} in {data.get('elapsed', 0):.1f} s."
            if "test_actions" in data:
                n = data["test_actions"]
                text += f" Test run: {n:,} action{'s' if n != 1 else ''} written in the Log, nothing really done."
            return text
        line, run = data.get("line"), data.get("run", 1)
        return (f"Line {line}" + (f", run {run:,}." if run > 1 else ".")) if line else ""


DEFAULT_CODE = '''# My first macro. Press F4 to run it, and F4 (or Esc) to stop.
# Lines starting with # are notes; they do nothing.

Count = 0
repeat 5:
    MoveMouse(Jitter(750x550, 3), 900)   # move there at 900 pixels per second
    LeftClick()
    Count = Count + 1
    Wait(Random(200, 400))               # wait 200-400 ms
end
Log("Clicked", Count, "times")
'''


class AppController:
    _timing_ready = False
    def __init__(self, pusher, t0: float | None = None, settings=None, inputs=None, hotkeys=None):
        self.t0 = t0 or time.perf_counter()
        self.pusher = pusher
        self.settings = settings or Settings()
        self.loop = AppLoop()
        self.bus = EventBus()
        self.appstate = AppState(self.bus)
        self.hotkeys = hotkeys or HotkeyManager()
        self.inputs = inputs or Inputs()
        self.screen = (1920, 1080)
        self.tools: dict = {}
        self._flush_job = None
        self.started = False
        self.closing = False          # the app is ending
        self.page_connected = False   # the page asked for its data: it can answer hotkeys
        self._hotkey_jobs: dict = {}
        self.window_hwnd = None       # our window (set by main_web once it is on screen)
        self.waiting = False          # Windows started AutoKit: no window yet, only the small icon next to the clock
        self.wake = threading.Event()           # ... and now it opens its window (or ends: quit)
        self.quit = False
        self.again = False            # AutoKit closes and opens again (a backup was loaded)
        self.loaded = None            # a backup was loaded just now (webapp/backup.py: finish)
        self.updated = False          # the first start of this version
        self._backup_file = None      # the backup that you chose, until you say yes
        self._choosing = threading.Lock()       # one "Open" or "Save as" window at a time
        self.ask_open = self.ask_save = None    # tests: pretend windows
        self.no_tour = False          # the self-test and the tests: no first-run tour
        self._file_waiting = ""       # a file that was double-clicked, until the page is there
        self._page_ready = False
        self.tray = None              # the icon in the taskbar corner (Windows)
        self.visible_page = None      # the page that is on screen (None = window hidden)
        self._pick = None             # (page, purpose) while waiting for F9
        self._capture_for = None      # the page waiting for "press a key"
        self._watch_job = None
        self._watch_last = None
        self.overlay = None           # the picking layer (desktop.Overlay), made when needed
        self.recorder = None          # the macro recording in progress (core.macro.recorder)
        self.picture_grabber = None   # tests: a fake screen for smart recording
        from core.imagelib import ImageLibrary
        self.library = ImageLibrary()
        from .keyservice import KeyService
        self.keys = KeyService(self)
        from .timing import TimingService
        self.timing = TimingService(self)
        self.apply_whole_screen()
        from .stats import StatsService
        self.stats = StatsService(self)          # history and stats (Home page)
        self._timing_ready = True
        from .macros import MacroShelf
        self.shelf = MacroShelf(self)            # the macros (tabs), their hotkeys and versions
        from .guard import GameGuard
        self.guard = GameGuard(self)             # games where AutoKit stays off
        from .update import UpdateCheck
        self.updates = UpdateCheck(self)         # is there a newer AutoKit?
        self._record_job = None
        self._record_minimized = False
        from core.macro.recorder import pynput_mouse_listener
        self.mouse_listener_factory = pynput_mouse_listener
        from . import desktop
        self.clipboard = desktop.set_clipboard
        self.clipboard_files = None   # tests: a pretend clipboard for files
        self._share = None            # Windows' Share window (desktop.ShareWindow), made when needed
        self.discord_send = None      # tests: a pretend Discord
        self.discord_reply = None     # tests: a pretend answer of the bot
        from core import discordbot, private
        self.discord_bot = discordbot.Bot(lambda: private.get("discord_bot"), own_webhook=self._own_webhook)
        self.discord_bot.on_change = lambda: self.push({"t": "discord_bot", "state": self.discord_bot_state()})
        from core import hiddenweb
        self.web = hiddenweb.Web()                    # the hidden web browser (it starts when something needs it)
        self.web.on_change = lambda: self.push({"t": "web_state", "open": self.web.is_open()})
        from core import winutil
        self.front_title = winutil.Desktop().active_title      # () -> the title of the window in front
        self.read_pixel = _read_pixel

    # -- start and stop -------------------------------------------------------------------------
    def start(self) -> None:
        self.loop.start()
        self.loop.call(self._setup)

    def _setup(self) -> None:
        self.bus.attach(self.loop)
        self.settings.on_dirty = self._schedule_flush
        self.screen = _main_screen_size()
        self.keys.load()                  # the user's own keys, before anything reads a key name
        from .tools import AutoClickerTool, AutoPressTool, DetectorTool, ScreenFinderTool
        self.tools = {"autoclicker": AutoClickerTool(self, tools.get("autoclicker")),
                      "macro": MacroTool(self, tools.get("macro")),
                      "autopress": AutoPressTool(self, tools.get("autopress")),
                      "screenfinder": ScreenFinderTool(self, tools.get("screenfinder")),
                      "detector": DetectorTool(self, tools.get("detector"))}
        bus = self.bus
        bus.on("running_changed", lambda tool_id, value: self.push(
            {"t": "running", "tool": tool_id, "value": bool(value)}))
        bus.on("running_changed", lambda tool_id, value: self.app_event(
            "a tool starts" if value else "a tool stops", tool_id))
        bus.on("running_changed", lambda tool_id, value: self.tray and self.tray.update())
        bus.on("running_changed", self._sound)
        bus.on("emergency_stop", self.emergency_stop)
        bus.on("tool_hotkey", self._on_tool_hotkey)
        bus.on("tool_log", lambda tool_id, run_id, rows, dropped: self.push(
            {"t": "log", "tool": tool_id, "rows": [[line, text] for line, text in rows], "dropped": dropped}))
        bus.on("tool_notice", lambda tool_id, run_id, text: self.toast(text, "info", 5000))
        bus.on("pick_confirm", self._on_pick_key)
        bus.on("hotkey_captured", self._on_captured)
        bus.on("key_watch", self.keys.on_watch)
        # the app's own hotkeys (Settings > Hotkeys can change them)
        self._app_key_calls = {
            "emergency_stop": self._emergency_from_hook,
            "pick": lambda: self.bus.post("pick_confirm"),
            "record": lambda: self.bus.post("record_hotkey"),
            "macro_pause": lambda: self.bus.post("macro_pause_hotkey"),
        }
        for name, (_label, default) in APP_KEYS.items():
            combo = self.combo_setting(name, default)
            if combo:
                self.hotkeys.register(name, combo, self._app_key_calls[name], loose=self._loose_for(name))
        bus.on("record_hotkey", self._on_record_hotkey)
        bus.on("macro_pause_hotkey", lambda: self.tools["macro"].toggle_pause())
        bus.on("macro_hotkey", self._on_macro_hotkey)
        self.shelf.register_hotkeys()
        self.timing.register_hotkeys()
        for tool in tools.TOOLS:
            if tool.runnable:
                self._register_tool_hotkey(tool)

        self.updated = self._new_version()

    def _new_version(self) -> bool:
        """Is this the first start after an update? (Not the first start of all, and nobody knows it when the settings were damaged.)"""
        saved = self.settings.get("updates")
        seen = saved.get("seen") if isinstance(saved, dict) else None
        if seen != paths.VERSION:
            self.settings.set("updates.seen", paths.VERSION)
        return newer(paths.VERSION, seen) if isinstance(seen, str) and numbers(seen) else not (self.settings.first or self.settings.recovered)

    def _sound(self, tool_id: str, on: bool) -> None:
        """A short sound when a tool starts or stops (a switch in Settings, off at first)."""
        tool = self.tools.get(tool_id)
        if self.settings.get("ui.sounds") is True and not (tool is not None and tool.hotkey_mode() == "hold"):       # (you feel your finger on the key)
            from core import blip
            blip.play("start" if on else "stop")

    def start_hotkeys(self) -> None:
        """Called once the window is on screen (or AutoKit waits next to the clock)."""
        if not self.hotkeys.start():
            self.toast("Hotkeys could not start. Check that pynput is installed.", "error", 8000)
        self.started = True
        self.timing.apply_overlays()          # the screen overlays that were on come back
        self.apply_tray()                     # the icon in the taskbar corner

    def shutdown(self) -> None:
        try:
            self.closing = True        # nothing starts any more
            if self.tray is not None:
                self.tray.stop()
                self.tray = None
            if self.overlay is not None:
                self.overlay.cancel()
            if self._share is not None:
                self._share.stop()
            if self.recorder is not None:
                self.hotkeys.set_recorder(None)
                self.recorder.stop()
                self.recorder = None
            self.appstate.stop_all()
            for tool in self.tools.values():
                tool.runner.join(0.3)  # let the workers let go of keys and buttons
            self.inputs.release_everything()
            self.hotkeys.stop()
            self.bus.flush()           # the runs that ended just now are counted too
            self.stats.save()
            self.timing.shutdown()     # the stopwatch session is saved, the overlays close
            self.discord_bot.close()
            self.web.shutdown()                         # the hidden browser closes and forgets everything
        finally:
            self.settings.flush()

    def _schedule_flush(self) -> None:
        if self._flush_job is None:
            self._flush_job = self.loop.after(600, self._flush)

    def _flush(self) -> None:
        self._flush_job = None
        self.settings.flush()

    # -- talking to the page ------------------------------------------------------------------------
    def push(self, message: dict) -> None:
        self.pusher.push(message)
        if message.get("t") in ("status", "running") and self._timing_ready:
            self.timing.tool_message(message)      # the screen overlays follow the tools

    def toast(self, text: str, kind: str = "info", ms: int = 3500) -> None:
        if self.waiting:                             # there is no window that could show it
            if self.tray is not None and kind in ("warn", "error"):
                self.tray.say(text)
            return
        self.push({"t": "toast", "kind": kind, "text": text, "ms": ms})

    def wait_hidden(self, on: bool) -> None:
        """No window yet, only the small icon next to the clock (main_web.wait_next_to_the_clock)."""
        self.waiting = on
        self.pusher.sleeping = on                    # (nobody reads the messages: the page gets everything when it opens)

    def _notice(self) -> str:
        """Something the user must know at the start (once): the settings file was damaged."""
        text, self.settings.recovered = self.settings.recovered, ""
        return text

    def snapshot(self) -> dict:
        """Everything the page needs when it opens."""
        self.page_connected = True
        s = self.settings
        return {
            "version": paths.VERSION,
            "seq": getattr(self.pusher, "count", 0),     # messages up to this one are in here already
            "about": {"author": paths.AUTHOR, "project": paths.PROJECT_URL, "license": paths.LICENSE_NAME,
                      "data_dir": str(paths.data_dir()), "exe": paths.FROZEN},
            "theme": s.get("appearance.theme", "dark"),
            "accent": s.get("appearance.accent", "turquoise"),
            "cards": {k: v for k, v in (s.get("cards") or {}).items() if isinstance(v, dict)},
            "emergency": pretty_combo(self.combo_setting("emergency_stop", "esc")),
            "tools": [{
                "id": t.id, "name": t.name, "stage": t.stage, "summary": t.summary,
                "features": list(t.features), "runnable": t.runnable, "home": t.home,
                "available": tools.available(t), "web": t.id in WEB_TOOLS,
                "hotkey": pretty_combo(self.combo_setting(t.id, t.hotkey or "")) if t.runnable else "",
                "running": self.appstate.is_running(t.id),
            } for t in tools.TOOLS],
            "macro": self.tools["macro"].load(),
            "macros": self.shelf.state(),
            "macro_words": macro_words(),
            "macro_view": "blocks" if s.get("ui.macro_view") == "blocks" else "code",
            "macro_out": _macro_out(s.get("ui.macro_out")),
            "screen": list(self.screen),
            "settings": dict({tid: t.load() for tid, t in self.tools.items() if tid != "macro"},
                             timing=self.timing.load(), web=self.settings.get("tools.web") or {}),
            "timing": self.timing.state(),
            "detector_schema": _detector_schema(),
            "discord": self.discord_state(),
            "discord_bot": self.discord_bot_state(),
            "blocked_games": self.guard.games(),
            "update": self.updates.state(),
            "updated": self.updated and not self.loaded,
            "loaded": self.loaded,
            "undo_until": self._undo_until(),
            "notice": self._notice(),
            "special_keys": list(keys.SPECIAL_KEYS),
            "key_labels": self.keys.labels(),
            "finder": finder_constants(),
            "finder_libs": _have_vision_libs(),
            "monitors": _monitors(),
            **{k: v for k, v in self.key_texts().items() if k in ("pick_key", "record_key", "pause_key")},
            "reference": _reference_data(),
            "macro_examples": _macro_examples(),
            "language_file": LANGUAGE_FILE,
            "stats": self.stats.state(),
            "tour": not s.get("ui.tour_done") and not self.no_tour,
            "tray": s.get("ui.tray") is not False,
            "sounds": s.get("ui.sounds") is True,
            "start_with_windows": self.start_state(),
            "page": s.get("ui.page") if s.get("ui.page") in PAGES else "home",
            "sidebar": s.get("ui.sidebar") if s.get("ui.sidebar") in ("icons", "names") else "",
            "whole_screen": "all" if s.get("ui.whole_screen") == "all" else "main",
            "hotkey_table": self.hotkey_table(),
            "recording": self.recording,
            "library": self.library_light(),
        }

    def set_setting(self, key: str, value) -> bool:
        if not SETTABLE.match(key):
            return False
        self.settings.set(key, value)
        if key == "ui.tray":
            self.apply_tray()
        if key == "ui.sounds" and value is True:
            from core import blip
            blip.play("start")                       # (so you know how it sounds)
        if key == "ui.whole_screen":
            self.apply_whole_screen()
        return True

    def apply_whole_screen(self) -> None:
        """Settings > Screens: a search with no area looks at the main monitor or at all of them."""
        from core import display
        display.WHOLE_SCREEN = "all" if self.settings.get("ui.whole_screen") == "all" else "main"

    # -- the icon in the taskbar corner (tray) ---------------------------------------------------------
    def apply_tray(self) -> None:
        from . import tray
        want = self.settings.get("ui.tray") is not False or self.waiting
        if want and self.tray is None and tray.AVAILABLE and (self.window_hwnd is not None or self.waiting):
            self.tray = tray.Tray(self)
            if not self.tray.start() and not self.waiting:       # (while Windows starts, the taskbar may not be there yet)
                log.warning("The tray icon could not start")
                self.tray = None
        elif not want and self.tray is not None:
            self.tray.stop()
            self.tray = None

    # -- tools ----------------------------------------------------------------------------------------
    def app_event(self, kind: str, tool=None) -> None:
        """Something happened in the app itself (a Detector can watch for it)."""
        det = self.tools.get("detector") if hasattr(self, "tools") else None
        if det is not None and det.env is not None and tool != "detector":
            det.env.app_event(kind, tool)

    def tool(self, tool_id: str):
        if tool_id == "timing":
            return self.timing
        tool = self.tools.get(tool_id)
        if tool is None:
            raise ValueError(f"Unknown tool: {tool_id}")
        return tool

    def blocked_game(self) -> str:
        """The game in front that is on the list "AutoKit stays off" ("" = none)."""
        return self.guard.hit()

    def set_tool_running(self, tool_id: str, value: bool) -> dict:
        info = tools.get(tool_id)
        if tool_id not in self.tools:
            msg = (f"{info.name} is not built yet (planned for Stage {info.stage})."
                   if not tools.available(info) else f"{info.name} cannot be started from here.")
            return {"ok": False, "message": msg}
        tool = self.tools[tool_id]
        if value:
            return tool.start()
        tool.stop()
        return {"ok": True, "message": ""}

    def combo_setting(self, name: str, default: str) -> str:
        value = self.settings.get("hotkeys." + name)
        if value == "none" and name != "emergency_stop":
            return ""                       # no key (Settings > Hotkeys)
        return value if isinstance(value, str) and normalize_combo(value) else default

    # -- Settings > Hotkeys: every hotkey of the app in one list ---------------------------------------
    def hotkey_table(self) -> list:
        from .timing import HOTKEYS as TIMING_KEYS
        rows = []
        for t in tools.TOOLS:
            if t.runnable and t.hotkey:
                label = "The macro that is open: start and stop" if t.id == "macro" else f"{t.name}: start and stop"
                rows.append({"name": "tool:" + t.id, "group": "Tools", "label": label,
                             "combo": self.combo_setting(t.id, t.hotkey), "default": t.hotkey})
        rows += self.shelf.rows()
        for name, (label, default) in APP_KEYS.items():
            rows.append({"name": name, "group": "The app", "label": label,
                         "combo": self.combo_setting(name, default), "default": default})
        nice = {"sw_toggle": "Stopwatch: start and pause", "sw_lap": "Stopwatch: write a lap",
                "sw_reset": "Stopwatch: reset", "timer_toggle": "Timer: start and pause"}
        for name, (default, label) in TIMING_KEYS.items():
            combo = self.timing.hotkey_combo(name)
            rows.append({"name": name, "group": "Timing", "label": nice.get(name, label[:1].upper() + label[1:]),
                         "combo": combo, "default": "" if default == "none" else default})
        for r in rows:
            r["text"] = pretty_combo(r["combo"]) if r["combo"] else ""
            r["default_text"] = pretty_combo(r["default"]) if r["default"] else "no key"
            r["can_clear"] = r["name"] != "emergency_stop"
        return rows

    def key_texts(self) -> dict:
        """The key names the pages show on buttons and in hints."""
        return {"pick_key": pretty_combo(self.combo_setting("pick", PICK_KEY)) or "no key",
                "record_key": self.record_key_text() or "no key",
                "pause_key": pretty_combo(self.combo_setting("macro_pause", PAUSE_KEY)) or "no key",
                "emergency": pretty_combo(self.combo_setting("emergency_stop", "esc")),
                "tool_keys": {t.id: pretty_combo(self.combo_setting(t.id, t.hotkey or "")) if t.runnable else ""
                              for t in tools.TOOLS}}

    def hotkey_set(self, name: str, combo) -> dict:
        """A new key for one hotkey ("" or "none" = no key)."""
        from core import keys as keymod
        from .timing import HOTKEYS as TIMING_KEYS
        name = str(name)
        rows = {r["name"]: r for r in self.hotkey_table()}
        if name not in rows:
            return {"ok": False, "message": "Unknown hotkey."}
        combo = "" if combo in (None, "", "none") else normalize_combo(str(combo))
        if not combo and name == "emergency_stop":
            return {"ok": False, "message": "The emergency stop always needs a key."}
        warn = ""
        if combo:
            problem = self.hotkey_problem(combo)
            if problem:
                return {"ok": False, "message": problem}
            parts = keymod.keys_from_combo(combo)
            owners = [o for o in self.hotkeys.find_conflict(combo) if o != name]
            if owners:
                return {"ok": False, "message": f"{pretty_combo(combo)} is already used by {self.hotkey_label(owners[0])}."}
            if len(parts) == 1 and parts[0].group in ("Letters", "Numbers", "Symbols") or combo in ("space", "enter", "tab", "backspace"):
                warn = f"Careful: {pretty_combo(combo)} is also pressed when you type text."
        if name in TIMING_KEYS:
            r = self.timing.set_hotkey(name, combo)
            if not r.get("ok"):
                return r
        elif name.startswith("macro:"):
            self.shelf.set_hotkey(name[6:], combo)
        else:
            key = name[5:] if name.startswith("tool:") else name
            if name == "pick":
                self.pick_cancel()              # the button asks for the old key
            self.settings.set("hotkeys." + key, combo or "none")
            self.hotkeys.unregister(name)
            if name.startswith("tool:"):
                self._register_tool_hotkey(tools.get(key))
            elif combo:
                self.hotkeys.register(name, combo, self._app_key_calls[name], loose=self._loose_for(name))
        self.hotkeys_changed()
        return {"ok": True, "message": warn, "table": self.hotkey_table()}

    @staticmethod
    def hotkey_problem(combo: str) -> str:
        """Why this cannot be a hotkey ("" = it can)."""
        try:
            parts = keys.keys_from_combo(combo)
        except ValueError as exc:
            return str(exc)[:1].upper() + str(exc)[1:] + "."
        if all(p.group == "Modifiers" for p in parts):
            return "Use a key with it (like Ctrl+F6), not only Ctrl, Shift, Alt or Windows."
        return ""

    def hotkeys_reset(self) -> dict:
        """Every hotkey gets its first key back. The keys of your macros stay, except one that
        another hotkey needs back."""
        rows = [r for r in self.hotkey_table() if not r["name"].startswith("macro:")]
        first = {normalize_combo(r["default"]) for r in rows if r["default"]}
        gone = []
        for r in self.shelf.rows():
            if r["combo"] and normalize_combo(r["combo"]) in first:
                self.hotkey_set(r["name"], "")
                gone.append(r["label"].rsplit(":", 1)[0])
        for r in rows:
            if r["combo"] != r["default"]:
                self.hotkey_set(r["name"], "")            # first free them all (Esc's always needs one) ...
        for r in sorted(rows, key=lambda r: r["name"] != "emergency_stop"):
            if r["default"]:
                self.hotkey_set(r["name"], r["default"])  # ... then give each its own key back
        self.hotkeys_changed()
        text = f"The macro {' and '.join(gone)} has no hotkey now: another hotkey got that key back." if gone else ""
        return {"ok": True, "message": text, "table": self.hotkey_table()}

    def hotkeys_changed(self) -> None:
        self.push({"t": "hotkeys", "table": self.hotkey_table(), "keys": self.key_texts()})

    def _register_tool_hotkey(self, tool) -> None:
        combo = self.combo_setting(tool.id, tool.hotkey or "")
        if not combo:
            return
        self.hotkeys.register(
            "tool:" + tool.id, combo,
            lambda t=tool.id: self.bus.post("tool_hotkey", t, "press"),
            lambda t=tool.id: self.bus.post("tool_hotkey", t, "release"),
            loose=self._loose_for("tool:" + tool.id))

    def _loose_for(self, name: str):
        """May this hotkey also work while other modifiers are held (HotkeyManager.register)?
        Esc always stops everything, also with Shift or Ctrl held. A tool's key also works
        with Shift held (you run in a game), and with anything held when it stops the tool.
        (Not Ctrl or Alt for a start: Alt+F4 closes a window, it must not start a macro.)
        Runs inside the keyboard hook: only quick looks."""
        if name == "emergency_stop":
            return lambda extra: True
        if name == "pick":
            return lambda extra: self._pick is not None
        if name == "record":
            return lambda extra: self.recorder is not None
        if name == "macro_pause":
            return lambda extra: self.tools["macro"].runner.running
        tool_id = name.split(":", 1)[1] if name.startswith("tool:") else "macro" if name.startswith("macro:") else ""

        def tool_loose(extra):
            tool = self.tools.get(tool_id)
            return extra == {"shift"} or (tool is not None and tool.runner.running)
        return tool_loose

    def _on_tool_hotkey(self, tool_id: str, phase: str) -> None:
        if self.recording:
            if phase == "press":
                self.toast(f"Recording: tool hotkeys are off. {self.stop_record_text()} stops the recording.", "warn", 4000)
            return
        tool = self.tools.get(tool_id)
        if tool is not None and tool.hotkey_mode() == "hold":
            # Hold mode: it runs only while the hotkey is held down
            if phase == "press":
                self._start_or_tell(tool)
            elif tool.runner.running:
                tool.stop()
            return
        if phase != "press":
            return
        if tool is not None:
            if tool.runner.running:
                tool.stop()
                return
            if not self.page_connected:
                self._start_or_tell(tool)
                return
            # Ask the page to start it: then the code that is on screen right now runs,
            # even if it was typed a moment ago and not saved yet. If the page does not
            # answer quickly, start with the saved settings.
            self._cancel_hotkey(tool_id)
            self._hotkey_jobs[tool_id] = self.loop.after(800, self._hotkey_fallback, tool_id)
            self.push({"t": "hotkey_start", "tool": tool_id})
            return
        result = self.set_tool_running(tool_id, True)
        if not result["ok"]:
            self.toast(result["message"], "info", 5000)

    def _on_macro_hotkey(self, mid: str) -> None:
        """A macro's own hotkey: starts it, or stops it. If another macro runs, that one ends first."""
        if self.recording:
            self.toast(f"Recording: tool hotkeys are off. {self.stop_record_text()} stops the recording.", "warn", 4000)
            return
        tool = self.tools["macro"]
        if tool.runner.running:
            same = tool.run_id == mid
            tool.stop()
            if not same:
                self.loop.after(20, self._macro_after, mid, time.monotonic() + 3)
            return
        self.macro_run(mid)

    def _macro_after(self, mid: str, until: float) -> None:
        if self.tools["macro"].runner.running:
            if time.monotonic() < until:
                self.loop.after(20, self._macro_after, mid, until)
            return
        self.macro_run(mid)

    def macro_run(self, mid: str) -> dict:
        """Start this macro (one at a time). The open one starts through the page, like with F4:
        then the code that is on screen right now runs."""
        if mid == self.shelf.current and self.page_connected:
            self._cancel_hotkey("macro")
            self._hotkey_jobs["macro"] = self.loop.after(800, self._hotkey_fallback, "macro")
            self.push({"t": "hotkey_start", "tool": "macro"})
            return {"ok": True, "message": ""}
        tool = self.tools["macro"]
        result = tool.start_one(mid)
        if not result["ok"]:
            self.toast(f"{tool.name()}: {result['message']}", "error", 6000)
        return result

    def _cancel_hotkey(self, tool_id: str) -> None:
        job = self._hotkey_jobs.pop(tool_id, None)
        if job is not None:
            self.loop.after_cancel(job)

    def _hotkey_fallback(self, tool_id: str) -> None:
        self._hotkey_jobs.pop(tool_id, None)
        tool = self.tools[tool_id]
        if not tool.runner.running:
            self._start_or_tell(tool)

    def _start_or_tell(self, tool, data=None) -> dict:
        """Start from a hotkey: a problem is also shown at the bottom (any page may be open)."""
        result = tool.start(data)
        if not result["ok"]:
            self.toast(f"{tool.tool.name}: {result['message']}", "error", 6000)
        return result

    def page_start(self, tool_id: str, data=None) -> dict:
        """The page starts a tool (button, switch, or answering a hotkey)."""
        self._cancel_hotkey(tool_id)
        if tool_id in self.tools:
            return self.tools[tool_id].start(data)
        return self.set_tool_running(tool_id, True)

    # -- the emergency stop -------------------------------------------------------------------------
    # -- hotkey names ---------------------------------------------------------------------------
    def hotkey_label(self, name: str) -> str:
        if name == "emergency_stop":
            return "the emergency stop key"
        if name == "pick":
            return "the pick key"
        if name == "record":
            return "the record key"
        if name == "macro_pause":
            return "the macro pause key"
        from .timing import HOTKEYS as TIMING_KEYS
        if name in TIMING_KEYS:
            return TIMING_KEYS[name][1]
        if name.startswith("tool:"):
            return tools.get(name[5:]).name
        if name.startswith("macro:"):
            m = self.shelf.find(name[6:])
            return f'the macro "{m["name"]}"' if m else "a macro"
        return name

    def reserved_owner(self, combo: str):
        """Who already uses this key combo as a hotkey (a readable name), or None."""
        names = self.hotkeys.find_conflict(normalize_combo(combo))
        return self.hotkey_label(names[0]) if names else None

    def _emergency_from_hook(self) -> None:
        """Runs inside the keyboard hook: set every stop flag at once (never waits)."""
        self.appstate.signal_stop_all()
        self.bus.post("emergency_stop")

    def emergency_stop(self) -> None:
        if self.recording:
            self.record_stop()         # Esc ends a recording too (what was recorded is kept)
        self.pick_cancel()
        self.key_capture_cancel()
        self.keys.cancel_send()
        if self.overlay is not None:
            self.overlay.cancel()
        stopped = self.appstate.stop_all()
        self.inputs.release_everything()
        timer = self.timing.emergency()
        if stopped:
            names = ", ".join(tools.get(t).name for t in stopped)
            self.toast(f"Emergency stop: stopped {names}. {timer}".strip(), "warn")
        elif timer:
            self.toast("Emergency stop: " + timer, "warn")
        else:
            self.toast("Emergency stop key works. Nothing was running.", "ok")

    # -- recording a macro ----------------------------------------------------------------------------
    @property
    def recording(self) -> bool:
        return self.recorder is not None

    def record_key_text(self) -> str:
        return pretty_combo(self.combo_setting("record", RECORD_KEY))

    def stop_record_text(self) -> str:
        """The keys that end a recording: "F8 (or Esc)", or only "Esc" when the recorder has no key."""
        emergency = pretty_combo(self.combo_setting("emergency_stop", "esc"))
        return f"{self.record_key_text()} (or {emergency})" if self.combo_setting("record", RECORD_KEY) else emergency

    def record_options(self) -> dict:
        from core.macro.recorder import DEFAULT_OPTIONS
        saved = self.tools["macro"].load().get("record")
        opts = dict(DEFAULT_OPTIONS, minimize=True)
        if isinstance(saved, dict):
            opts.update({k: bool(v) for k, v in saved.items() if k in opts})
        return opts

    def _hotkey_combos(self) -> set:
        """AutoKit's hotkeys, like "f6" and "ctrl+shift+s": they are never recorded. (A hotkey
        that is a plain letter is: the tools' hotkeys are off during a recording. Only the keys
        that stop the recording are never part of it.)"""
        from .timing import HOTKEYS as TIMING_KEYS
        names = (["emergency_stop", "pick", "record", "macro_pause"] + [t.id for t in tools.TOOLS if t.runnable]
                 + list(TIMING_KEYS))
        defaults = {"emergency_stop": "esc", "pick": PICK_KEY, "record": RECORD_KEY, "macro_pause": PAUSE_KEY}
        defaults.update({n: d for n, (d, _w) in TIMING_KEYS.items()})
        out = set()
        for n in names:
            combo = self.combo_setting(n, defaults.get(n) or tools.get(n).hotkey or "")
            if combo and combo != "none" and (len(combo) > 1 or n in ("emergency_stop", "record")):
                out.add(normalize_combo(combo))
        return out

    def record_start(self, data=None) -> dict:
        if self.recorder is not None:
            return {"ok": True, "message": ""}
        if data is not None:
            self.tools["macro"].save(data)
        running = self.appstate.running_tools()
        if running:
            names = ", ".join(tools.get(t).name for t in running)
            return {"ok": False, "message": f"Stop {names} first: a recording must not record a tool."}
        if self.pick_active:
            keys_now = self.key_texts()
            return {"ok": False, "message": f"Finish the pick first: press {keys_now['pick_key']} (or {keys_now['emergency']} to cancel)."}
        from core.macro.recorder import Recorder
        from core.keys import typed_text
        rec = Recorder(ignore_keys=self._hotkey_combos(), own_window=getattr(self.inputs, "over_own_window", None),
                       typed=typed_text)
        try:
            rec.start_mouse(self.mouse_listener_factory)
        except Exception as exc:
            log.exception("The mouse hook for recording could not start")
            return {"ok": False, "message": f"Recording could not start: {exc}"}
        if self.record_options().get("pictures"):
            from webapp.tools import have_vision_libs
            if self.picture_grabber is None and not have_vision_libs():
                self.toast("Pictures of clicks need: pip install opencv-python numpy mss. Recording without them.",
                           "warn", 7000)
            else:
                from core.macro.recorder import PictureTaker
                rec.pictures = PictureTaker(self.picture_grabber)
        self.recorder = rec
        self.hotkeys.set_recorder(rec.on_key)
        self._record_minimized = bool(self.record_options().get("minimize")) and self.window_minimize()
        self.toast(f"Recording. {self.stop_record_text()} stops it.", "info", 4000)
        self._record_tick()
        log.info("Recording started")
        return {"ok": True, "message": ""}

    def _record_tick(self) -> None:
        self._record_job = None
        rec = self.recorder
        if rec is None:
            return
        self.push({"t": "recording", "tool": "macro", "on": True, "seconds": round(rec.seconds, 1),
                   "actions": rec.actions})
        self._record_job = self.loop.after(500, self._record_tick)

    def record_stop(self) -> dict:
        rec, self.recorder = self.recorder, None
        if rec is None:
            return {"ok": False, "message": "Not recording."}
        self.hotkeys.set_recorder(None)
        events = rec.stop()
        if self._record_job is not None:
            self.loop.after_cancel(self._record_job)
            self._record_job = None
        if self._record_minimized:
            self._record_minimized = False
            self.window_restore()
        self.push({"t": "recording", "tool": "macro", "on": False, "seconds": round(rec.seconds, 1),
                   "actions": rec.actions})
        pictures, options = self._save_record_pictures(rec), self.record_options()
        when = time.strftime("%Y-%m-%d %H:%M")

        def make():          # (a long recording takes a few seconds: the app goes on meanwhile)
            from core.macro.recorder import recording_code
            try:
                code, info = recording_code(events, options, rec.seconds, when, rec.actions, pictures)
            except Exception as exc:
                log.exception("The recording could not be turned into code")
                code, info = "", {"actions": 0, "lines": 0, "error": str(exc)}
            self.loop.call(self._recorded, rec, code, info, len(events))
        if len(events) > 50_000:
            self.toast("Writing the code of this long recording...", "info", 3000)
        threading.Thread(target=make, name="record-code", daemon=True).start()
        return {"ok": True, "message": ""}

    def _recorded(self, rec, code: str, info: dict, events: int) -> None:
        log.info("Recording stopped: %d events -> %d lines", events, info.get("lines", 0))
        self.push({"t": "recorded", "tool": "macro", "code": code, "info": info, "events": events})
        if code:   # (also replaces "Recording. F2 stops it" at the bottom)
            n = info.get("actions", 0)
            self.toast(f"Recorded {n} action{'s' if n != 1 else ''} in {rec.seconds:.1f} s.", "ok", 3000)
        else:
            self.toast("Nothing was recorded." if "error" not in info else
                       "The recording could not be turned into code: " + info["error"], "warn", 5000)

    def _save_record_pictures(self, rec) -> dict:
        """Smart recording: each click's picture goes into the Image Library."""
        if rec.pictures is None:
            return {}
        out = {}
        stamp = time.strftime("%H.%M")
        try:
            for n, (t, _x, _y, pic, offset) in enumerate(rec.pictures.detailed(), start=1):
                item = self.library.add_array(f"Click {stamp} {n}", pic)
                out[t] = (item["name"], offset)
        except Exception:
            log.exception("The pictures of the recording could not be saved")
        if out:
            self.library_changed()
        return out

    def _on_record_hotkey(self) -> None:
        if self.waiting:
            self.toast("Open AutoKit's window before you record: click its icon next to the clock.", "warn")
            return
        if self.recorder is not None:
            self.record_stop()
            return
        result = self.record_start()
        if not result["ok"]:
            self.toast(result["message"], "error", 6000)

    def macro_for_ai(self, code) -> dict:
        """The "Copy for AI" button: the code, what is wrong with it and the whole language."""
        from core.macro.checker import check
        from .macros import for_ai
        code = str(code or "")
        problems = check(code, self.screen, self.library.names(), tips=False) if code.strip() else []
        mid = self.shelf.current
        text = for_ai(code, self.shelf.label(mid), problems, self.tools["macro"].last_error.get(mid, ""))
        return {"text": text, "problems": len(problems)}

    def macro_reference_text(self) -> str:
        from core.macro.reference import reference_text
        return reference_text(paths.VERSION)

    # -- which page is on screen (Screen Info shows the mouse only while it is open) ---------------
    def page_shown(self, page_id) -> bool:
        self.visible_page = page_id if isinstance(page_id, str) else None
        if self.visible_page in PAGES:
            self.settings.set("ui.page", self.visible_page)        # AutoKit opens there the next time
        if self._pick is not None and self.visible_page not in (None, self._pick[0]):
            self.pick_cancel()                 # you went to another page: F9 is not for the old one any more
        self._watch_update()
        if self.keys.watching != (self.visible_page == "settings"):
            self.keys.watch(self.visible_page == "settings")   # the key test light, only while it is seen
        return True

    def _watch_update(self) -> None:
        needed = self.visible_page == "screeninfo" or self._pick is not None
        if needed and self._watch_job is None:
            self._watch_last = None
            self._watch_tick()
        elif not needed and self._watch_job is not None:
            self.loop.after_cancel(self._watch_job)
            self._watch_job = None

    def _watch_tick(self) -> None:
        self._watch_job = None
        try:
            x, y = self.inputs.position()
            color = self.read_pixel(x, y) if self.visible_page == "screeninfo" else None
            if (x, y, color) != self._watch_last:
                self._watch_last = (x, y, color)
                self.push({"t": "mouse", "x": x, "y": y, "color": color})
        except Exception:
            log.debug("Could not read the mouse", exc_info=True)
        if self.visible_page == "screeninfo" or self._pick is not None:
            self._watch_job = self.loop.after(WATCH_MS, self._watch_tick)

    # -- picking a spot with F9 ---------------------------------------------------------------------
    @property
    def pick_active(self) -> bool:
        return self._pick is not None

    def pick_start(self, page: str, purpose: str = "") -> bool:
        self.pick_cancel()
        if not self.combo_setting("pick", PICK_KEY):       # its key was taken away
            self.push({"t": "picked", "tool": str(page), "for": str(purpose), "pos": None})
            self.toast('First choose a key for "Pick a spot" in Settings > Hotkeys.', "error", 6000)
            return False
        self._pick = (str(page), str(purpose))
        k = self.key_texts()
        self.toast(f"Move the mouse to the spot, then press {k['pick_key']}. {k['emergency']} cancels.", "info", 120000)
        self._watch_update()
        return True

    def pick_cancel(self) -> bool:
        pick, self._pick = self._pick, None
        if pick:
            self.push({"t": "picked", "tool": pick[0], "for": pick[1], "pos": None})
            self.toast("", "info", 1)
            self._watch_update()
        return True

    def _on_pick_key(self) -> None:
        pick, self._pick = self._pick, None
        if pick is None:
            if self.visible_page == "screeninfo":   # Screen Info uses F9 for itself
                self._screeninfo_save()
            return
        self._watch_update()
        try:
            x, y = self.inputs.position()
        except Exception:
            log.exception("Could not read the mouse position")
            self.toast("Could not read the mouse position.", "error")
            self.push({"t": "picked", "tool": pick[0], "for": pick[1], "pos": None})
            return
        self.toast(f"Picked ({x}, {y}).", "ok", 2000)
        self.push({"t": "picked", "tool": pick[0], "for": pick[1], "pos": [int(x), int(y)]})

    def _screeninfo_save(self) -> None:
        from core import macrofmt
        x, y = self.inputs.position()
        color = self.read_pixel(x, y)
        self.push({"t": "saved", "tool": "screeninfo", "x": x, "y": y, "color": color})
        self.copy_text(macrofmt.position(x, y))

    # -- "press a key" (AutoPress) ----------------------------------------------------------------------
    def key_capture(self, page: str) -> bool:
        self.key_capture_cancel()
        self._capture_for = str(page)
        self.hotkeys.capture(lambda combo: self.bus.post("hotkey_captured", combo))
        return True

    def key_capture_cancel(self) -> bool:
        page, self._capture_for = self._capture_for, None
        if page:
            self.hotkeys.cancel_capture()
            self.push({"t": "captured", "tool": page, "combo": None, "problem": ""})
        return True

    def _on_captured(self, combo: str) -> None:
        page, self._capture_for = self._capture_for, None
        if page:
            from core import keys as keymod
            raw = getattr(self.hotkeys, "last_raw", None)
            msg = {"t": "captured", "tool": page, "combo": None, "problem": "",
                   "raw": list(raw) if raw else None}
            part = combo.split("+")[-1] if combo else ""
            if keymod._RAW.match(part) and keymod.REGISTRY.info(part) is None:
                # a key the app has no name for: the page asks for one (Configure keys)
                vk, scan, ext = raw if raw else (int(part[2:]) if part.startswith("vk") else 0, 0, False)
                msg["unknown"] = {"vk": vk, "scan": scan, "ext": bool(ext), "name": part}
                msg["combo"] = combo
            else:
                result = self.key_check(combo)
                msg.update(combo=result.get("combo"), problem=result.get("message", ""),
                           known=result.get("label", ""))
            self.push(msg)

    def key_check(self, combo) -> dict:
        """Can this key be pressed by a tool? (not a hotkey of the app, not blocked, a real key)"""
        from core import keys as keymod
        combo = normalize_combo(str(combo or ""))
        if not combo:
            return {"ok": False, "combo": None, "message": "No key."}
        owner = self.reserved_owner(combo)
        if owner:
            return {"ok": False, "combo": combo, "message": f"{pretty_combo(combo)} is used by {owner}. "
                                                         "Choose another key."}
        try:
            keymod.keys_from_combo(combo)
        except ValueError as exc:
            return {"ok": False, "combo": combo, "message": str(exc)[:1].upper() + str(exc)[1:] + "."}
        return {"ok": True, "combo": combo, "label": pretty_combo(combo), "message": ""}

    def key_labels(self, combos) -> list:
        return [pretty_combo(str(c)) for c in (combos or [])]

    # -- the full-screen picking layer (an area, or a pixel's color) ---------------------------------------
    def overlay_pick(self, page: str, kind: str, purpose: str = "") -> bool:
        if kind not in ("area", "pixel"):
            return False
        self.pick_cancel()
        if self.overlay is None:
            from .desktop import Overlay
            self.overlay = Overlay()
        self.overlay.pick(kind, lambda value: self.loop.after(0, self._overlay_done, str(page), kind,
                                                              str(purpose), value))
        return True

    def _overlay_done(self, page, kind, purpose, value) -> None:
        msg = {"t": "overlay", "tool": page, "kind": kind, "for": purpose, "value": None, "color": None}
        if value is None:
            self.push(msg)
            return
        msg["value"] = list(value)
        if kind == "area":
            self.push(msg)
            return

        def sample():   # a moment later: the layer is gone from the screen by then
            msg["color"] = self.read_pixel(*value)
            if msg["color"] is None:
                self.toast("Could not read that pixel.", "error")
            self.push(msg)
        self.loop.after(150, sample)

    # -- clipboard and our window -----------------------------------------------------------------------
    def copy_text(self, text, quiet=False) -> dict:
        text = str(text)
        try:
            self.clipboard(text)
        except OSError as exc:
            return {"ok": False, "message": str(exc)}
        if not quiet:
            shown = " ".join(text.split())
            self.toast(f"Copied: {shown if len(shown) <= 80 else shown[:79] + '…'}", "ok")
        return {"ok": True}

    def open_place(self, which: str) -> dict:
        """Opens the data folder, the project page, the page of the newest version, the page of this version or
        the license (only these; the page cannot open anything else). Its window comes to the front."""
        from core import front

        from .update import PAGE
        from core import discordbot, private
        places = {"data": str(paths.data_dir()), "project": paths.PROJECT_URL, "license": paths.LICENSE_URL, "release": PAGE,
                  "this": f"{paths.PROJECT_URL}/releases/tag/{paths.VERSION.lower()}", "discord_portal": discordbot.PORTAL,
                  "discord_invite": discordbot.invite_link(private.get("discord_bot_id")) or None}
        target = places.get(str(which))
        if target is None:
            return {"ok": False}
        self.opened = target                     # (for the tests)

        def start():
            if hasattr(os, "startfile"):
                os.startfile(target)             # noqa: S606  (the folder in Explorer, the page in your browser)
            else:
                import webbrowser
                webbrowser.open(target)
        if not getattr(self, "no_open", False):
            if which == "data":
                self.open_in_front(start, front.is_folder_window, paths.data_dir().name)
            else:
                self.open_in_front(start, front.browser_window(), paths.APP_NAME)
        return {"ok": True}

    def open_in_front(self, start, is_it=None, name=""):
        """Something opens outside of AutoKit: its window comes to the front, over AutoKit's."""
        from core import front
        return front.later(start, self.window_hwnd, is_it, name, lambda text: self.toast(f"It could not be opened: {text}", "error", 7000))

    def set_window(self, hwnd) -> None:
        self.window_hwnd = hwnd

    def window_minimize(self) -> bool:
        from . import desktop
        return desktop.minimize(self.window_hwnd)

    def window_restore(self) -> None:
        from . import desktop
        desktop.restore(self.window_hwnd)

    def window_show(self) -> None:
        """The icon next to the clock: the window, in front."""
        from . import desktop
        if self.waiting:
            self.wake.set()
        else:
            desktop.show(self.window_hwnd)

    def window_close(self) -> None:
        """Ends AutoKit, like the X of its window."""
        from . import desktop
        if self.waiting:
            self.quit = True
            self.wake.set()
        else:
            desktop.close(self.window_hwnd)

    # -- Start with Windows ----------------------------------------------------------------------------
    def start_state(self) -> dict:
        """{"can": only the installed AutoKit can do it, "on"}"""
        from core import installed
        can = installed.is_installed_copy()
        return {"can": can, "on": can and installed.starts_with_windows()}

    def start_with_windows(self, on: bool) -> dict:
        from core import installed
        ok = False
        if self.start_state()["can"]:
            try:
                ok = installed.set_start_with_windows(bool(on))
            except OSError:
                log.exception("Start with Windows")
        return dict(self.start_state(), ok=ok, message="" if ok else "Windows did not let AutoKit change that.")

    # -- backups (webapp/backup.py) ---------------------------------------------------------------------
    def _choose(self, ask):
        """One of Windows' own windows, in front and over AutoKit's (which waits for it). ask(AutoKit's window) -> what
        you chose. Never on the app's thread."""
        from core import front
        if not self._choosing.acquire(blocking=False):
            return None
        try:
            front.watch(self.window_hwnd)
            return ask(self.window_hwnd)
        finally:
            self._choosing.release()
            if self.window_hwnd:
                from core import winutil
                winutil.to_front(self.window_hwnd)

    def backup_save(self) -> dict:
        """Everything in one .zip file, where you choose. (It waits for you: never on the app's thread.)"""
        from core import installed

        from . import backup, desktop
        try:
            path = self._choose(lambda me: (self.ask_save or desktop.ask_where_to_save)(
                me, f"AutoKit backup {time.strftime('%Y-%m-%d')}.zip", "AutoKit backup", ".zip", installed.known_folder("documents")))
            if path is None:
                return {"ok": False, "cancelled": True, "message": ""}
            self.loop.call(self._flush)
            self.loop.call(self.stats.save)
            backup.export(self, path, True)
            info = backup.look(path)
        except (OSError, ValueError) as exc:
            log.exception("The backup could not be saved")
            return {"ok": False, "message": f"The backup could not be saved: {getattr(exc, 'strerror', None) or exc}"}
        log.info("A backup was saved")
        return {"ok": True, **{k: info[k] for k in ("name", "words", "size")}}

    def backup_open(self) -> dict:
        """You choose a backup: what is in it? Nothing is changed. (It waits for you, too.)"""
        from core import installed

        from . import backup, desktop
        self._backup_file = None
        try:
            path = self._choose(lambda me: (self.ask_open or desktop.ask_which_file)(me, "AutoKit backup", ".zip", installed.known_folder("documents")))
            if path is None:
                return {"ok": False, "cancelled": True, "message": ""}
            info = backup.look(path)
        except (OSError, ValueError) as exc:
            return {"ok": False, "message": str(exc)}
        self._backup_file = path
        return {"ok": True, **{k: info[k] for k in ("name", "words", "size", "day", "version", "all")}, "now": backup.now_there(),
                "newer": newer(info["version"], paths.VERSION), "bin": backup.has_bin(path)}

    def backup_load(self, delete: bool) -> dict:
        """You said yes: AutoKit takes everything from it and opens again. (A backup with only macros and profiles: they are added.)"""
        from . import backup
        path, self._backup_file = self._backup_file, None
        if not path:
            return {"ok": False, "message": "Choose the backup again."}
        try:
            info = backup.look(path)
            if info["all"]:
                self.loop.call(self.emergency_stop)
                backup.load(path, delete)
                self._start_again()
                return {"ok": True, "again": True}
            count, problems = backup.add_files(self, path, info["files"])
        except (OSError, ValueError) as exc:
            return {"ok": False, "message": str(exc)}
        done = backup.delete_zip(path) if delete and count and not problems else "not deleted" if delete else ""
        self.loop.call(self.library_changed)
        return {"ok": True, "again": False, "count": count, "problems": problems, "zip": done}

    def backup_undo(self) -> dict:
        from . import backup
        try:
            if not backup.undo():
                return {"ok": False, "message": "What was there before is not there any more."}
        except OSError as exc:
            log.exception("Undo")
            return {"ok": False, "message": f"It did not work: {exc}"}
        self._start_again()
        return {"ok": True}

    def backup_seen(self) -> bool:
        """The note about the loaded backup was closed. (Settings > Backup still has Undo.)"""
        self.loaded = None
        return True

    def _undo_until(self) -> int:
        from . import backup
        return backup.undo_until()

    def _start_again(self) -> None:
        self.again = True
        self.loop.after(250, self.window_close)                 # (first the page gets its answer)

    def uninstall(self) -> dict:
        """Settings > About: the uninstall window (the same one that Windows' Settings > Apps opens)."""
        from core import installed
        if not installed.is_installed_copy():
            return {"ok": False, "folder": str(paths.APP_DIR), "data": str(paths.data_dir())}
        import tempfile
        self.open_in_front(lambda: installed.start_program([str(paths.APP_DIR / installed.UNINSTALL_EXE)], tempfile.gettempdir()))
        return {"ok": True}

    def window_full(self, on: bool) -> bool:
        """The Macro page in full size: our window as big as the screen, and back (only if it was not before)."""
        from . import desktop
        if on:
            self._made_big = desktop.maximize(self.window_hwnd) or getattr(self, "_made_big", False)
        elif getattr(self, "_made_big", False):
            self._made_big = False
            desktop.unmaximize(self.window_hwnd)
        return True

    def windows_list(self) -> list:
        """The open windows, for the "Choose..." buttons: [{title, program}] (not AutoKit itself)."""
        from core import winutil
        return [{"title": title, "program": program} for title, program in winutil.open_windows(self.window_hwnd)][:60]

    # -- Discord (the Detector's "Send a Discord message") --------------------------------------------------
    def discord_link(self) -> str:
        from core import private
        return private.get("discord_webhook")

    def discord_state(self) -> dict:
        """For the page: it never gets the link itself."""
        from core import discord
        link = self.discord_link()
        return {"set": bool(link), "hidden": discord.hidden(link), "how": discord.HOW}

    def discord_set(self, link) -> dict:
        from core import discord, private
        link = str(link or "").strip()
        if link:
            try:
                link = discord.clean_link(link)
            except discord.DiscordError as exc:
                return {"ok": False, "message": str(exc)}
        if not private.put("discord_webhook", link):
            return {"ok": False, "message": "The link could not be saved."}
        return {"ok": True, "state": self.discord_state(),
                "message": "The Discord link is saved. Send a test to check it." if link else "AutoKit forgot the Discord link."}

    def discord_test(self) -> dict:
        link = self.discord_link()
        if not link:
            return {"ok": False, "message": "Put in the Discord link first."}

        def go():
            from core import discord
            try:
                (self.discord_send or discord.send)(link, "Hello from AutoKit: the Discord messages work.", None)
                self.toast("The test message is in your Discord channel.", "ok", 5000)
            except discord.DiscordError as exc:
                self.toast(str(exc), "warn", 8000)
            except Exception as exc:
                log.warning("The Discord test failed (%s)", type(exc).__name__)      # (never the text: it may hold the link)
                self.toast("The test message could not be sent.", "warn", 6000)
        threading.Thread(target=go, name="discord-test", daemon=True).start()
        return {"ok": True, "message": "Sending a test message..."}

    # -- the Discord bot (the Detector's "A Discord message arrives", DiscordReply ...) ----------------------
    def _own_webhook(self) -> str:
        """The ID of AutoKit's own webhook: its messages never make a detector fire."""
        import re
        m = re.search(r"/webhooks/(\d+)/", self.discord_link() or "")
        return m.group(1) if m else ""

    def discord_bot_state(self) -> dict:
        """For the page: the bot's name and how it is, never the token."""
        from core import discordbot, private
        st = self.discord_bot.state()
        st.update(set=bool(private.get("discord_bot")), name=st["name"] or private.get("discord_bot_name"),
                  invite=bool(discordbot.invite_link(private.get("discord_bot_id"))), how=discordbot.HOW)
        return st

    def discord_bot_set(self, token) -> dict:
        """A new token ("" forgets it). It asks Discord who the bot is first (on the page's thread, not the app's)."""
        from core import discordbot, private
        token = str(token or "").strip()
        name = bot_id = ""
        if token:
            try:
                token = discordbot.clean_token(token)
                me = (getattr(self, "discord_whoami", None) or discordbot.whoami)(token)
                name, bot_id = me["name"], me["id"] or discordbot.bot_id(token)
            except discordbot.BotError as exc:
                return {"ok": False, "message": str(exc)}
        saved = all(private.put(k, v) for k, v in (("discord_bot", token), ("discord_bot_name", name), ("discord_bot_id", bot_id)))
        if not saved:
            return {"ok": False, "message": "The token could not be saved."}
        self.discord_bot.token_changed()
        state = self.discord_bot_state()
        self.push({"t": "discord_bot", "state": state})
        if not token:
            return {"ok": True, "state": state, "message": "AutoKit forgot the bot."}
        return {"ok": True, "state": state, "message": f'The bot "{name}" is set up. Now add it to your server, if it is not there yet.'}

    def discord_bot_servers(self) -> dict:
        from core import discordbot, private
        token = private.get("discord_bot")
        if not token:
            return {"ok": False, "message": "Set up the bot first."}
        try:
            return {"ok": True, "servers": (getattr(self, "discord_list", None) or discordbot.servers)(token)}
        except discordbot.BotError as exc:
            return {"ok": False, "message": str(exc)}

    def discord_bot_channels(self, server: str) -> dict:
        """The channels of one server (by its name or ID)."""
        from core import discordbot, private
        token = private.get("discord_bot")
        if not token:
            return {"ok": False, "message": "Set up the bot first."}
        try:
            server = str(server or "").strip()
            if not server.isdigit():
                found = [s for s in (getattr(self, "discord_list", None) or discordbot.servers)(token) if s["name"].lower() == server.lower()]
                if not found:
                    return {"ok": False, "message": f'The bot is not in a server named "{server}". Choose the server first.'
                            if server else "Choose the server first."}
                server = found[0]["id"]
            return {"ok": True, "channels": (getattr(self, "discord_channel_list", None) or discordbot.channels)(token, server)}
        except discordbot.BotError as exc:
            return {"ok": False, "message": str(exc)}

    # -- the hidden web browser (the Web page) ------------------------------------------------------------
    def _web(self, fn) -> dict:
        """Runs fn on the page's thread (not the app's: a website can take its time)."""
        from core.hiddenweb import WebError
        try:
            return dict({"ok": True}, **(fn() or {}))
        except WebError as exc:
            return {"ok": False, "message": str(exc)}

    def web_open(self, url) -> dict:
        def go():
            tab = self.web.tab("main")
            tab.open(url)
            where, title = tab.where()
            self.loop.after_idle(self.settings.set, "tools.web", {"url": where})
            return {"url": where, "title": title}
        return self._web(go)

    def web_view(self) -> dict:
        """A picture of the hidden page, for the Web page (about once a second while it shows)."""
        import base64
        if not self.web.has("main"):
            return {"ok": True, "open": False}

        def look():
            tab = self.web.tab("main")
            where, title = tab.where()
            data = base64.b64encode(tab.picture("jpeg", 65)).decode("ascii")
            return {"open": True, "url": where, "title": title, "image": "data:image/jpeg;base64," + data}
        return self._web(look)

    def web_do(self, what: str, value=None) -> dict:
        """The Web page's clicks, keys and buttons: only inside the hidden page."""
        def do():
            if what == "close":
                return {"all": self.web.close_page("main")}
            if not self.web.has("main"):
                return {"ok": False, "message": "Open a website first."}
            tab = self.web.tab("main")
            if what == "click":
                tab.click_at(float(value[0]), float(value[1]))
            elif what == "scroll":
                tab.scroll(max(-5000.0, min(5000.0, float(value))))
            elif what == "key":
                tab.press(str(value))
            elif what == "type":
                tab.insert(str(value)[:10000])
            elif what == "back":
                return {"back": tab.back()}
            elif what == "reload":
                tab.reload()
            elif what == "text":
                return {"text": tab.text()[:500000]}
            else:
                return {"ok": False, "message": "Unknown."}
            return {}
        return self._web(do)

    # -- the Image Library -------------------------------------------------------------------------------
    def library_light(self) -> list:
        return [{"id": i["id"], "name": i["name"], "w": i["w"], "h": i["h"]} for i in self.library.items()]

    def library_changed(self) -> None:
        self.push({"t": "library", "items": self.library_light()})

    def library_list(self) -> list:
        """For the Image Library page: every picture with a small preview, and what uses it."""
        out, used = [], self.library_used()
        for i in self.library.items():
            out.append(dict(i, preview=self.library.data_url(i), used=used.get(i["name"].lower(), [])))
        return out

    def _library_call(self, func, *args) -> dict:
        from core.imagelib import LibraryError
        try:
            result = func(*args)
        except LibraryError as exc:
            return {"ok": False, "message": str(exc)}
        self.library_changed()
        return {"ok": True, "result": result}

    def library_add_file(self, name, data_url, filename="") -> dict:
        return self._library_call(self.library.add_data_url, name or None, data_url, str(filename or ""))

    def library_rename(self, image_id, name) -> dict:
        r = self._library_call(self.library.rename, int(image_id), name)
        if r["ok"]:
            from core.imagelib import rename_code
            old, new = r["result"]["old"], r["result"]["item"]["name"]
            self._rewrite_code(lambda code: rename_code(code, old, new), {old.lower(): new})
            self.push({"t": "library_renamed", "tool": "macro", "old": old, "new": new})
        return r

    def library_delete(self, image_id) -> dict:
        r = self._library_call(self.library.delete, int(image_id))
        changes = r.get("result")
        if r["ok"] and changes:
            from core.imagelib import renumber_code
            self._rewrite_code(lambda code: renumber_code(code, changes))
            self.push({"t": "library_renumbered", "tool": "macro",
                       "changes": {str(k): v for k, v in changes.items()}})
        return r

    def _rewrite_code(self, change, names=None) -> None:
        """Keep the saved code in step with the library: every macro, and every detector (the
        picture it looks for, and its macro code). The Macro page does the same to what is on
        screen. `names`: {old picture name: new name}."""
        data = self.settings.get("tools.macro")
        if isinstance(data, dict) and isinstance(data.get("code"), str):
            code = change(data["code"])
            if code != data["code"]:
                self.settings.set("tools.macro", dict(data, code=code))
        self.shelf.rewrite(change)
        self.tools["detector"].rewrite(change, names or {})

    def library_used(self) -> dict:
        """picture name (small letters) -> where it is used, in words (for the Image Library page)."""
        out: dict = {}
        items = {str(i["id"]): i["name"] for i in self.library.items()}

        def note(key, where):
            key = str(key).strip('"')
            name = items.get(key, key).lower()
            if where not in out.setdefault(name, []):
                out[name].append(where)
        for m in self.shelf.list:
            label = self.shelf.label(m["id"])
            for ref in share.PICTURE_REFS.findall(m["code"]):
                note(ref, f'the macro "{label}"' if label else "the macro")
        for r in self.tools["detector"].load().get("rules") or []:
            if not isinstance(r, dict):
                continue
            where = f'the detector "{r.get("name") or "Detector"}"'
            trigger = r.get("trigger") if isinstance(r.get("trigger"), dict) else {}
            if trigger.get("type") == "image" and trigger.get("image"):
                note(trigger["image"], where)
            for a in r.get("actions") or []:
                if isinstance(a, dict) and a.get("type") == "macro":
                    for ref in share.PICTURE_REFS.findall(str(a.get("code") or "")):
                        note(ref, where)
        return out

    def library_capture(self, page, purpose="") -> bool:
        """Pick an area with the see-through layer, then keep that part of the screen."""
        self.pick_cancel()
        if self.overlay is None:
            from .desktop import Overlay
            self.overlay = Overlay()
        self.overlay.pick("area", lambda box: self.loop.after(150, self._capture_area, str(page), str(purpose), box))
        return True

    def _capture_area(self, page, purpose, box) -> None:
        msg = {"t": "captured_image", "tool": page, "for": purpose, "item": None, "message": ""}
        if box is None:
            self.push(msg)
            return
        left, top, right, bottom = box
        try:
            pic = self.grab_area(left, top, right - left, bottom - top)
            item = self.library.add_array(None, pic)
        except Exception as exc:
            from webapp.tools import NEEDS_LIBS
            msg["message"] = NEEDS_LIBS if isinstance(exc, ImportError) else f"Could not take the picture: {exc}"
            self.push(msg)
            return
        self.library_changed()
        msg["item"] = item
        self.push(msg)

    def grab_area(self, left, top, width, height):
        """A part of the screen as a picture (on a short-lived thread: mss belongs to one thread)."""
        box = {"left": int(left), "top": int(top), "width": max(2, int(width)), "height": max(2, int(height))}
        if self.picture_grabber is not None:
            return self.picture_grabber().grab(box)
        result: dict = {}

        def work():
            try:
                from core import vision
                with vision.ScreenGrabber() as g:
                    result["pic"] = g.grab(box)
            except BaseException as exc:
                result["error"] = exc
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(5)
        if "error" in result:
            raise result["error"]
        if "pic" not in result:
            raise OSError("the screen could not be read")
        return result["pic"]

    def library_test(self, image_id) -> bool:
        """Look for a picture on the screen now (the window steps aside first)."""
        item = self.library.resolve(int(image_id))
        if item is None:
            return False
        path = self.library.path(item)
        minimized = self.window_minimize()       # (False when it was minimized already)

        def work():
            out = {"t": "library_test", "tool": "imagelibrary", "id": item["id"], "file": item["file"], "found": False}
            try:
                time.sleep(0.35 if minimized else 0)
                from core import vision
                bgr, alpha = vision.load_template(path)
                variants = vision.make_variants(bgr, alpha, [100.0], [0.0], 100_000, 100_000)
                t0 = time.perf_counter()
                if self.picture_grabber is not None:
                    g = self.picture_grabber()
                    box = g.screen_box() if hasattr(g, "screen_box") else g.main_box()
                    shot = g.grab(box)
                else:
                    with vision.ScreenGrabber() as g:
                        box = g.screen_box()
                        shot = g.grab(box)
                hit = vision.find_image(shot, variants, 0.85, threading.Event())
                out["ms"] = round((time.perf_counter() - t0) * 1000)
                if hit:
                    out.update(found=True, x=box["left"] + hit[0], y=box["top"] + hit[1], score=round(hit[2] * 100))
            except ImportError:
                from webapp.tools import NEEDS_LIBS
                out["message"] = NEEDS_LIBS
            except Exception as exc:
                out["message"] = str(exc)
            if minimized:
                self.loop.after(0, self.window_restore)
            self.push(out)
        threading.Thread(target=work, name="library-test", daemon=True).start()
        return True

    # -- Screen Finder's image ---------------------------------------------------------------------------
    def finder_image_save(self, name, data) -> dict:
        return self.tools["screenfinder"].save_image(name, data)

    def finder_image_info(self, path) -> dict:
        return self.tools["screenfinder"].image_info(path)

    # -- profiles -----------------------------------------------------------------------------------
    def profile_list(self, tool_id: str) -> list:
        return profiles.list_profiles(tool_id)

    def profile_save(self, tool_id: str, name: str, data: dict) -> dict:
        if not isinstance(data, dict):
            return {"ok": False, "message": "There is nothing to save."}
        try:       # (with the pictures, sounds and own keys it uses)
            saved = profiles.save_profile(tool_id, name, share.complete(self, tool_id, data))
        except (ValueError, OSError) as exc:
            return {"ok": False, "message": str(exc)}
        return {"ok": True, "name": saved, "list": profiles.list_profiles(tool_id)}

    def profile_load(self, tool_id: str, name: str):
        data = profiles.load_profile(tool_id, name)
        if isinstance(data, dict) and data.get("own_keys"):
            added = self.keys.import_missing(data["own_keys"])
            if added:
                self.toast(f"Added from the profile to Configure keys: {', '.join(added[:5])}"
                           + ("..." if len(added) > 5 else ""), "ok", 5000)
            data = {k: v for k, v in data.items() if k != "own_keys"}
        if isinstance(data, dict) and data.get("pictures"):
            added = self.library.import_missing(data["pictures"])
            if added:
                self.library_changed()
                self.toast(f"Added {len(added)} picture{'s' if len(added) != 1 else ''} from the profile to the Image Library.",
                           "ok", 5000)
            data = {k: v for k, v in data.items() if k != "pictures"}
        if isinstance(data, dict) and data.get("sounds"):
            share.add_sounds(data["sounds"], only_missing=True)
            data = {k: v for k, v in data.items() if k != "sounds"}
        return data

    # -- Share and Import (webapp/share.py) ------------------------------------------------------------
    def profile_share(self, tool_id: str, name: str, data: dict, code_only: bool = False) -> dict:
        """The file for Save as and Share: a profile, or only the code of a macro."""
        try:
            return {"ok": True, **share.pack(self, tool_id, name, data, bool(code_only))}
        except (ValueError, OSError) as exc:
            return {"ok": False, "message": str(exc)}

    def share_window(self, name: str, text: str) -> dict:
        """Windows' own Share window for a file. (It waits for Windows: never on the app's thread.)"""
        from . import desktop
        if self._share is None:
            self._share = desktop.ShareWindow(self._share_event)
        try:
            path = desktop.share_file(name, text)
        except OSError as exc:
            return {"ok": False, "message": str(exc)}
        return self._share.show(path, path.stem, self.window_hwnd)

    def _share_event(self, ev: dict) -> None:
        if ev.get("ev") == "app":
            log.info("The file goes to another app")
        self.push({"t": "share", "ev": str(ev.get("ev")), "app": str(ev.get("name") or "")[:60]})

    def copy_file(self, name: str, text: str) -> dict:
        """The file on the clipboard: Ctrl+V puts it into a chat."""
        from core import winutil

        from . import desktop
        try:
            path = desktop.share_file(name, text)
            (self.clipboard_files or winutil.set_clipboard_files)([str(path)])
        except OSError as exc:
            return {"ok": False, "message": f"It could not be copied: {exc}"}
        return {"ok": True, "name": path.name}

    # -- files that were double-clicked (Windows opens Name.aka, Name.akc ... with AutoKit)
    def open_later(self, file: str) -> None:
        """The file this start is for: the page gets it once it is there."""
        self._file_waiting = str(file or "")

    def page_ready(self) -> None:
        file, self._file_waiting = self._file_waiting, ""
        self._page_ready = True
        if file:
            self.open_file(file)

    def look_for_file(self) -> None:
        """Twice a second: was a file double-clicked while this AutoKit is open? (Its start left the name here.)"""
        from .instance import OPEN
        path = paths.data_dir() / OPEN
        if not (self._page_ready or self.waiting) or not path.exists():
            return
        from core import storage
        data = storage.read_json(path, {})
        try:
            path.unlink()
        except OSError:
            return
        if not isinstance(data, dict) or abs(time.time() - float(data.get("time") or 0)) > 60:
            return
        if self.waiting:                             # (AutoKit was started by hand, or a setup wants it to end)
            self.quit = bool(data.get("quit"))
            self._file_waiting = str(data.get("file") or "")
            self.wake.set()
        elif data.get("file"):
            self.open_file(str(data["file"]))

    def open_file(self, file: str) -> bool:
        """The page looks into the file and asks what to do with it (like Import). Nothing starts."""
        path = Path(file)
        try:
            if not share.is_file_name(path.name):
                raise share.ShareError(f"AutoKit cannot open {path.name}.")
            if path.stat().st_size > share.MAX_TEXT:
                raise share.ShareError(f"{path.name} is too big.")
            text = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError) as exc:
            self.toast(str(exc) if isinstance(exc, share.ShareError) else f"{path.name} could not be read.", "error", 7000)
            return False
        log.info("A %s file was opened", path.suffix.lower())
        self.push({"t": "open_file", "name": path.name, "text": text})
        return True

    def share_look(self, text, filename: str = "") -> dict:
        """What is in a shared file, before anything is taken from it."""
        try:
            return {"ok": True, **share.look(text, filename)}
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}

    def share_add(self, text, filename: str = "") -> dict:
        """Import, after the OK: it becomes a profile (code: a new macro). Nothing starts."""
        try:
            r = share.add(self, text, filename)
        except (ValueError, OSError) as exc:
            return {"ok": False, "message": str(exc)}
        self.library_changed()
        log.info("Imported a %s for %s", r["kind"], r["tool"])
        return {"ok": True, **r}

    def profile_delete(self, tool_id: str, name: str) -> list:
        profiles.delete_profile(tool_id, name)
        return profiles.list_profiles(tool_id)


def _macro_out(value) -> dict:
    """The panel below the code: {"tab": which one is open ("" = none), "h": its height (0 = the usual one)}."""
    value = value if isinstance(value, dict) else {}
    tab, h = value.get("tab"), value.get("h")
    return {"tab": tab if tab in ("Problems", "Variables", "Log") else "",
            "h": int(h) if isinstance(h, (int, float)) and not isinstance(h, bool) and 60 <= h <= 2000 else 0}


def macro_words() -> dict:
    """The words the editor colors (from the language itself, so they never differ)."""
    from core.macro.commands import BUILTINS, COMMANDS, LATER_COMMANDS
    from core.macro.lexer import KEYWORDS
    return {"keywords": sorted(KEYWORDS | {"once", "interrupt"}), "commands": sorted(set(COMMANDS) | set(LATER_COMMANDS)),
            "builtins": sorted(BUILTINS)}


def _macro_examples() -> list:
    from core.macro.examples import EXAMPLES
    return EXAMPLES


def _reference_data() -> dict:
    from core.macro.reference import reference_data
    return reference_data()


def finder_constants() -> dict:
    from .tools import finder_constants as consts
    return consts()


def _have_vision_libs() -> bool:
    from .tools import have_vision_libs
    return have_vision_libs()


def _monitors() -> list:
    from core import display
    try:
        return display.monitors()
    except Exception:
        return []


def _detector_schema() -> dict:
    from core.engines.detector import schema
    return schema()


def _read_pixel(x: int, y: int):
    """'#RRGGBB' of a screen pixel, or None."""
    from core import display, macrofmt
    try:
        return macrofmt.color(*display.get_pixel(x, y))
    except OSError:
        return None


def _main_screen_size() -> tuple:
    try:
        user32 = windll.user32
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080
