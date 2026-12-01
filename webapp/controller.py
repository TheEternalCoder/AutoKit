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

from core import keys, paths, profiles, tools
from core.events import EventBus
from core.hotkeys import HotkeyManager, normalize_combo, pretty_combo
from core.inputs import Inputs
from core.runner import ToolRunner
from core.settings import Settings
from core.state import AppState
from .loop import AppLoop

log = logging.getLogger(__name__)

# Tools whose page exists in the new window (all the tools that are built so far).
WEB_TOOLS = {"autoclicker", "macro", "autopress", "screenfinder", "screeninfo", "imagelibrary", "timing", "detector"}
_PICTURE_REFS = re.compile(r'(?:SearchForImage|WaitForImage)\(\s*("(?:[^"\\]|\\.)*"|\d+)', re.I)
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
        if self.runner.running:
            return {"ok": True, "message": ""}
        if data is not None:
            self.save(data)
        try:
            if self.ctl.pick_active:
                raise ValueError("Finish the pick first: press F9 (or Esc to cancel).")
            if self.ctl.recording:
                raise ValueError(f"Stop the recording first ({self.ctl.record_key_text()}).")
            cfg = self.read_config(self.load())
        except ValueError as exc:
            message = str(exc)
            m = _LINE_RE.match(message)
            self.ctl.push({"t": "status", "tool": self.id, "kind": "error", "text": message,
                           "line": int(m.group(1)) if m else None})
            return {"ok": False, "message": message}
        self.last, self.incoming = {}, {}
        self.started_at = time.perf_counter()
        self.runner.start(self.make_work(cfg))
        self.ctl.push({"t": "status", "tool": self.id, "kind": "running", "text": "Starting..."})
        return {"ok": True, "message": ""}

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
        self.ctl.push(msg)

    def _warning(self, tool_id, run_id, text) -> None:
        if tool_id == self.id:
            self.ctl.toast(f"{self.tool.name}: {text}", "warn", 6000)

    def _done(self, error, result, manual) -> None:
        if error:
            m = _LINE_RE.match(error)
            kind, text = "error", "Stopped: " + error
            self.ctl.push({"t": "done", "tool": self.id, "kind": kind, "text": text,
                           "error": error, "line": int(m.group(1)) if m else None})
            self.ctl.toast(f"{self.tool.name}: {error}", "error", 8000)
        elif manual:
            kind, text = "info", ("Stopped. " + self.summary(self.last)).strip()
            self.ctl.push({"t": "done", "tool": self.id, "kind": kind, "text": text})
        else:
            kind, text = "ok", ("Finished. " + self.summary(result or self.last)).strip()
            self.ctl.push({"t": "done", "tool": self.id, "kind": kind, "text": text})
        stats = getattr(self.ctl, "stats", None)
        if stats is not None and not getattr(self, "test_run", False):      # (a test run did nothing)
            try:
                stats.add(self.id, self.elapsed(), stats.count_of(self.id, result or self.last), text, kind)
            except Exception:
                log.exception("Could not count the run")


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
        self.ctl.push({"t": "paused", "tool": self.id, "line": line, "kind": "warn",
                       "text": f"Paused at line {line}" + (" (test run)" if self.test_run else ""),
                       "vars": self.debug.snapshot()})

    def _resumed(self) -> None:
        if self.runner.running:
            self.ctl.push({"t": "resumed", "tool": self.id})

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
        result = super().start(data)
        if result["ok"] and self._vars_wanted() and self._vars_job is None:
            self._vars_job = self.ctl.loop.after(self.VARS_EVERY, self._tick_vars)
        return result

    def _done(self, error, result, manual) -> None:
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
            except ValueError:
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
        text = f"{'Test run' if self.test_run else 'Running'}: line {data.get('line', 1)}"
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
        self.page_connected = False   # the page asked for its data: it can answer hotkeys
        self._hotkey_jobs: dict = {}
        self.window_hwnd = None       # our window (set by main_web once it is on screen)
        self.no_tour = False          # the self-test and the tests: no first-run tour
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
        self._record_job = None
        self._record_minimized = False
        from core.macro.recorder import pynput_mouse_listener
        self.mouse_listener_factory = pynput_mouse_listener
        from . import desktop
        self.clipboard = desktop.set_clipboard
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
                self.hotkeys.register(name, combo, self._app_key_calls[name])
        bus.on("record_hotkey", self._on_record_hotkey)
        bus.on("macro_pause_hotkey", lambda: self.tools["macro"].toggle_pause())
        self.timing.register_hotkeys()
        for tool in tools.TOOLS:
            if tool.runnable:
                self._register_tool_hotkey(tool)

    def start_hotkeys(self) -> None:
        """Called once the window is on screen."""
        if not self.hotkeys.start():
            self.toast("Hotkeys could not start. Check that pynput is installed.", "error", 8000)
        self.started = True
        self.timing.apply_overlays()          # the screen overlays that were on come back
        self.apply_tray()                     # the icon in the taskbar corner

    def shutdown(self) -> None:
        try:
            if self.tray is not None:
                self.tray.stop()
                self.tray = None
            self.stats.save()
            self.timing.shutdown()      # the stopwatch session is saved, the overlays close
            if self.overlay is not None:
                self.overlay.cancel()
            if self.recorder is not None:
                self.hotkeys.set_recorder(None)
                self.recorder.stop()
                self.recorder = None
            self.appstate.stop_all()
            for tool in self.tools.values():
                tool.runner.join(0.3)  # let the workers let go of keys and buttons
            self.inputs.release_everything()
            self.hotkeys.stop()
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
        self.push({"t": "toast", "kind": kind, "text": text, "ms": ms})

    def snapshot(self) -> dict:
        """Everything the page needs when it opens."""
        self.page_connected = True
        s = self.settings
        return {
            "version": paths.VERSION,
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
            "macro_words": macro_words(),
            "screen": list(self.screen),
            "settings": dict({tid: t.load() for tid, t in self.tools.items() if tid != "macro"},
                             timing=self.timing.load()),
            "timing": self.timing.state(),
            "detector_schema": _detector_schema(),
            "special_keys": list(keys.SPECIAL_KEYS),
            "key_labels": self.keys.labels(),
            "finder": finder_constants(),
            "finder_libs": _have_vision_libs(),
            "monitors": _monitors(),
            "pick_key": pretty_combo(self.combo_setting("pick", PICK_KEY)),
            "record_key": self.record_key_text(),
            "pause_key": pretty_combo(self.combo_setting("macro_pause", PAUSE_KEY)),
            "reference": _reference_data(),
            "macro_examples": _macro_examples(),
            "language_file": LANGUAGE_FILE,
            "stats": self.stats.state(),
            "tour": not s.get("ui.tour_done") and not self.no_tour,
            "tray": s.get("ui.tray") is not False,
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
        want = self.settings.get("ui.tray") is not False
        if want and self.tray is None and tray.AVAILABLE and self.window_hwnd is not None:
            self.tray = tray.Tray(self)
            if not self.tray.start():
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
                rows.append({"name": "tool:" + t.id, "group": "Tools", "label": f"{t.name}: start and stop",
                             "combo": self.combo_setting(t.id, t.hotkey), "default": t.hotkey})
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
            try:
                parts = keymod.keys_from_combo(combo)
            except ValueError as exc:
                return {"ok": False, "message": str(exc)[:1].upper() + str(exc)[1:] + "."}
            if all(p.group == "Modifiers" for p in parts):
                return {"ok": False, "message": "Use a key with it (like Ctrl+F6), not only Ctrl, Shift, Alt or Windows."}
            owners = [o for o in self.hotkeys.find_conflict(combo) if o != name]
            if owners:
                return {"ok": False, "message": f"{pretty_combo(combo)} is already used by {self.hotkey_label(owners[0])}."}
            if len(parts) == 1 and parts[0].group in ("Letters", "Digits") or combo in ("space", "enter", "tab", "backspace"):
                warn = f"Careful: {pretty_combo(combo)} is also pressed when you type text."
        if name in TIMING_KEYS:
            r = self.timing.set_hotkey(name, combo)
            if not r.get("ok"):
                return r
        else:
            key = name[5:] if name.startswith("tool:") else name
            self.settings.set("hotkeys." + key, combo or "none")
            self.hotkeys.unregister(name)
            if name.startswith("tool:"):
                self._register_tool_hotkey(tools.get(key))
            elif combo:
                self.hotkeys.register(name, combo, self._app_key_calls[name])
        self._hotkeys_changed()
        return {"ok": True, "message": warn, "table": self.hotkey_table()}

    def hotkeys_reset(self) -> dict:
        for r in self.hotkey_table():
            if r["combo"] != r["default"]:
                self.hotkey_set(r["name"], "")            # first free them all ...
        for r in self.hotkey_table():
            if r["default"] and r["combo"] != r["default"]:
                self.hotkey_set(r["name"], r["default"])  # ... then give each its own key back
        self._hotkeys_changed()
        return {"ok": True, "message": "", "table": self.hotkey_table()}

    def _hotkeys_changed(self) -> None:
        self.push({"t": "hotkeys", "table": self.hotkey_table(), "keys": self.key_texts()})

    def _register_tool_hotkey(self, tool) -> None:
        combo = self.combo_setting(tool.id, tool.hotkey or "")
        if not combo:
            return
        self.hotkeys.register(
            "tool:" + tool.id, combo,
            lambda t=tool.id: self.bus.post("tool_hotkey", t, "press"),
            lambda t=tool.id: self.bus.post("tool_hotkey", t, "release"))

    def _on_tool_hotkey(self, tool_id: str, phase: str) -> None:
        if self.recording:
            if phase == "press":
                self.toast(f"Recording: tool hotkeys are off. {self.record_key_text()} stops the recording.", "warn", 4000)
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
        if stopped:
            names = ", ".join(tools.get(t).name for t in stopped)
            self.toast(f"Emergency stop: stopped {names}.", "warn")
        else:
            self.toast("Emergency stop key works. Nothing was running.", "ok")

    # -- recording a macro ----------------------------------------------------------------------------
    @property
    def recording(self) -> bool:
        return self.recorder is not None

    def record_key_text(self) -> str:
        return pretty_combo(self.combo_setting("record", RECORD_KEY))

    def record_options(self) -> dict:
        from core.macro.recorder import DEFAULT_OPTIONS
        saved = self.tools["macro"].load().get("record")
        opts = dict(DEFAULT_OPTIONS, minimize=True)
        if isinstance(saved, dict):
            opts.update({k: bool(v) for k, v in saved.items() if k in opts})
        return opts

    def _hotkey_keys(self) -> set:
        """The keys the app uses as hotkeys: they are never recorded."""
        from .timing import HOTKEYS as TIMING_KEYS
        names = (["emergency_stop", "pick", "record", "macro_pause"] + [t.id for t in tools.TOOLS if t.runnable]
                 + list(TIMING_KEYS))
        defaults = {"emergency_stop": "esc", "pick": PICK_KEY, "record": RECORD_KEY, "macro_pause": PAUSE_KEY}
        defaults.update({n: d for n, (d, _w) in TIMING_KEYS.items()})
        out = set()
        for n in names:
            combo = self.combo_setting(n, defaults.get(n) or tools.get(n).hotkey or "")
            if combo and combo != "none":
                out.add(combo.split("+")[-1])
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
            return {"ok": False, "message": "Finish the pick first: press F9 (or Esc to cancel)."}
        from core.macro.recorder import Recorder
        rec = Recorder(ignore_keys=self._hotkey_keys(), own_window=getattr(self.inputs, "over_own_window", None))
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
        self.toast(f"Recording. {self.record_key_text()} (or Esc) stops it.", "info", 4000)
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
        from core.macro.recorder import recording_code
        pictures = self._save_record_pictures(rec)
        try:
            code, info = recording_code(events, self.record_options(), rec.seconds, time.strftime("%Y-%m-%d %H:%M"),
                                        rec.actions, pictures)
        except Exception as exc:
            log.exception("The recording could not be turned into code")
            code, info = "", {"actions": 0, "lines": 0, "error": str(exc)}
        log.info("Recording stopped: %d events -> %d lines", len(events), info.get("lines", 0))
        self.push({"t": "recording", "tool": "macro", "on": False, "seconds": round(rec.seconds, 1),
                   "actions": rec.actions})
        self.push({"t": "recorded", "tool": "macro", "code": code, "info": info, "events": len(events)})
        if code:   # (also replaces "Recording. F2 stops it" at the bottom)
            n = info.get("actions", 0)
            self.toast(f"Recorded {n} action{'s' if n != 1 else ''} in {rec.seconds:.1f} s.", "ok", 3000)
        else:
            self.toast("Nothing was recorded." if "error" not in info else
                       "The recording could not be turned into code: " + info["error"], "warn", 5000)
        return {"ok": True, "message": ""}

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
        if self.recorder is not None:
            self.record_stop()
            return
        result = self.record_start()
        if not result["ok"]:
            self.toast(result["message"], "error", 6000)

    def macro_reference_text(self) -> str:
        from core.macro.reference import reference_text
        return reference_text(paths.VERSION)

    # -- which page is on screen (Screen Info shows the mouse only while it is open) ---------------
    def page_shown(self, page_id) -> bool:
        self.visible_page = page_id if isinstance(page_id, str) else None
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
        self._pick = (str(page), str(purpose))
        key = pretty_combo(self.combo_setting("pick", PICK_KEY))
        self.toast(f"Move the mouse to the spot, then press {key}. Esc cancels.", "info", 120000)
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
    def copy_text(self, text) -> dict:
        text = str(text)
        try:
            self.clipboard(text)
        except OSError as exc:
            return {"ok": False, "message": str(exc)}
        self.toast(f"Copied: {text}", "ok")
        return {"ok": True}

    def open_place(self, which: str) -> dict:
        """Settings > About: open the data folder, the project page or the license (only
        these three; the page cannot open anything else)."""
        places = {"data": str(paths.data_dir()), "project": paths.PROJECT_URL, "license": paths.LICENSE_URL}
        target = places.get(str(which))
        if target is None:
            return {"ok": False}
        self.opened = target                     # (for the tests)
        if not getattr(self, "no_open", False):
            try:
                if which == "data" and hasattr(os, "startfile"):
                    os.startfile(target)          # noqa: S606  (a folder in Explorer)
                else:
                    import webbrowser
                    webbrowser.open(target)
            except OSError as exc:
                return {"ok": False, "message": str(exc)}
        return {"ok": True}

    def set_window(self, hwnd) -> None:
        self.window_hwnd = hwnd

    def window_minimize(self) -> bool:
        from . import desktop
        return desktop.minimize(self.window_hwnd)

    def window_restore(self) -> None:
        from . import desktop
        desktop.restore(self.window_hwnd)

    # -- the Image Library -------------------------------------------------------------------------------
    def library_light(self) -> list:
        return [{"id": i["id"], "name": i["name"], "w": i["w"], "h": i["h"]} for i in self.library.items()]

    def library_changed(self) -> None:
        self.push({"t": "library", "items": self.library_light()})

    def library_list(self) -> list:
        """For the Image Library page: every picture with a small preview."""
        out = []
        for i in self.library.items():
            out.append(dict(i, preview=self.library.data_url(i)))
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
            self._rewrite_macro(lambda code: rename_code(code, old, new))
            self.push({"t": "library_renamed", "tool": "macro", "old": old, "new": new})
        return r

    def library_delete(self, image_id) -> dict:
        r = self._library_call(self.library.delete, int(image_id))
        changes = r.get("result")
        if r["ok"] and changes:
            from core.imagelib import renumber_code
            self._rewrite_macro(lambda code: renumber_code(code, changes))
            self.push({"t": "library_renumbered", "tool": "macro",
                       "changes": {str(k): v for k, v in changes.items()}})
        return r

    def _rewrite_macro(self, change) -> None:
        """Keep the saved macro code in step with the library (the page does the same to
        what is on screen, so nothing is lost if the Macro page was never opened)."""
        data = self.settings.get("tools.macro")
        if isinstance(data, dict) and isinstance(data.get("code"), str):
            code = change(data["code"])
            if code != data["code"]:
                self.settings.set("tools.macro", dict(data, code=code))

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
        minimized = self.window_minimize()

        def work():
            out = {"t": "library_test", "tool": "imagelibrary", "id": item["id"], "found": False}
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
        if isinstance(data, dict):
            own_keys = self.keys.export_for({k: v for k, v in data.items() if k != "pictures"})
            if own_keys:
                data = dict(data, own_keys=own_keys)   # the user's own keys it uses go with it
        if tool_id == "macro" and isinstance(data, dict):
            keys = [k.strip('"') if k.startswith('"') else int(k) for k in _PICTURE_REFS.findall(str(data.get("code", "")))]
            pictures = self.library.export(keys)
            if pictures:
                data = dict(data, pictures=pictures)   # the pictures are saved inside the profile
        try:
            saved = profiles.save_profile(tool_id, name, data)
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
        return data

    def profile_delete(self, tool_id: str, name: str) -> list:
        profiles.delete_profile(tool_id, name)
        return profiles.list_profiles(tool_id)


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
        import ctypes
        user32 = ctypes.windll.user32
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080
