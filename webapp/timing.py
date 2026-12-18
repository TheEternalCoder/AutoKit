"""The Timing page: the stopwatch (laps, and a history that is saved at every pause), the
timer (countdown, with things to do when it ends) and the screen overlays.

Times are kept as numbers here and sent to the page and to the overlays only when
something changes (start, pause, lap ...): they count on their own from there, so a
running stopwatch costs nothing.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

from core import paths, storage, timefmt

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

# hotkey name -> (default key, what it is called in messages)
HOTKEYS = {
    "sw_toggle": ("f8", "the stopwatch start / pause key"),
    "sw_lap": ("shift+f8", "the stopwatch lap key"),
    "sw_reset": ("ctrl+f8", "the stopwatch reset key"),
    "timer_toggle": ("none", "the timer start / pause key"),
}
MAX_LAPS = 500
MAX_HISTORY = 1000
MAX_OVERLAYS = 6
SOUNDS = ("None", "Beep", "Chime", "Alarm")
TOOL_ACTIONS = ("Nothing", "Start", "Stop", "Start or stop")


def _defaults() -> dict:
    return {"timer": {"h": "0", "m": "5", "s": "0", "sound": "Chime", "flash": True, "tool": "autoclicker",
                      "action": "Nothing", "repeat": "1"},
            "format": "full", "overlays": []}


def _whole(value, default: int = 0) -> int:
    """A whole number from a saved file, or the default if the file was damaged."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) > 1e15:
        return default
    return int(value)


def _session(s):
    """One line of the stopwatch history, or None if it is damaged."""
    if not isinstance(s, dict) or _whole(s.get("n"), 0) < 1:
        return None
    start, end = s.get("start"), s.get("end")
    if not all(isinstance(t, (int, float)) and not isinstance(t, bool) and 0 <= t < 4e9 for t in (start, end)):
        return None
    return {"n": _whole(s["n"]), "start": start, "end": end, "ms": max(0, _whole(s.get("ms"))),
            "laps": max(0, _whole(s.get("laps")))}


def new_overlay(n: int) -> dict:
    """A new overlay: like the old stopwatch window (a grey square, top right)."""
    return {"id": f"o{int(time.time() * 1000) % 10_000_000}{n}", "name": f"Overlay {n}", "on": True,
            "items": [{"kind": "stopwatch", "label": False}, {"kind": "status", "label": False}],
            "anchor": "top-right", "x": 0, "y": 0, "margin": 12,
            "font": "Consolas", "size": 18, "bold": True, "color": "#FFFFFF", "bg": "#3A3A3A", "bg_on": True,
            "opacity": 80, "radius": 14, "pad": 14, "align": "center", "click_through": True, "window": ""}


class TimingService:
    """The page "timing". It also answers like a tool for loading and saving its settings."""
    id = "timing"

    def __init__(self, ctl, perf=time.perf_counter, wall=time.time):
        self.ctl = ctl
        self.perf, self.wall = perf, wall
        # stopwatch
        self.tm_ends = 0                # how many times the timer has ended (since the app started)
        self.sw_running = False
        self.sw_banked = 0.0            # ms counted before the current run
        self.sw_t0 = 0.0
        self.sw_started = None          # wall time of the session's first start
        self.sw_entry = None            # its number in the history
        self.laps: list = []            # [{n, lap_ms, total_ms}]
        self.sw_deleted = None          # you deleted this session's line: the time it had then
        # history
        self.history_path = paths.sub_dir("timing") / "history.json"
        self.history = []
        self.next_entry = 1
        self._load_history()
        # timer
        self.tm_total = 0.0             # ms of one round
        self.tm_left = 0.0              # ms left when it was paused (or not started)
        self.tm_running = False
        self.tm_t0 = 0.0
        self.tm_job = None
        self.tm_round = 0               # rounds finished in this run
        self.sounds_played: list = []   # for the tests (no sound outside Windows)
        self.hud = None
        self._tools_shown: dict = {}

    # =================================================================== settings (like a tool)
    def load(self) -> dict:
        data = self.ctl.settings.get("tools.timing")
        out = _defaults()
        if isinstance(data, dict):
            for k, v in data.items():
                if k == "timer" and isinstance(v, dict):
                    out["timer"].update(v)
                elif k in out:
                    out[k] = v
        return out

    def save(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        self.ctl.settings.set("tools.timing", data)
        if not self.tm_running and self.tm_round == 0:
            total = self._timer_total(data)
            if total != self.tm_total or self.tm_left == 0:
                self.tm_total = self.tm_left = total
                self._changed()
        self.apply_overlays()

    def _timer_total(self, data=None) -> float:
        t = (data or self.load()).get("timer") or {}
        try:
            total = (int(float(t.get("h") or 0)) * 3600 + int(float(t.get("m") or 0)) * 60
                     + float(t.get("s") or 0)) * 1000
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return max(0.0, min(total, 100 * 3600 * 1000))

    # =================================================================== hotkeys
    def register_hotkeys(self) -> None:
        self.tm_total = self.tm_left = self._timer_total()
        for name, (default, _what) in HOTKEYS.items():
            combo = self.ctl.combo_setting(name, default)
            if combo and combo != "none":
                self.ctl.hotkeys.register(name, combo, lambda n=name: self.ctl.bus.post("timing_hotkey", n))
        self.ctl.bus.on("timing_hotkey", self.on_hotkey)

    def hotkey_combo(self, name: str) -> str:
        combo = self.ctl.combo_setting(name, HOTKEYS[name][0])
        return "" if not combo or combo == "none" else combo

    def hotkey_texts(self) -> dict:
        from core.hotkeys import pretty_combo
        out = {}
        for name, (default, _what) in HOTKEYS.items():
            combo = self.ctl.combo_setting(name, default)
            out[name] = "" if not combo or combo == "none" else pretty_combo(combo)
        return out

    def set_hotkey(self, name: str, combo) -> dict:
        """A new key for one of the timing hotkeys ("" = no key)."""
        from core.hotkeys import normalize_combo, pretty_combo
        if name not in HOTKEYS:
            return {"ok": False, "message": "Unknown hotkey."}
        combo = normalize_combo(str(combo or "")) if combo else ""
        if combo:
            problem = self.ctl.hotkey_problem(combo)
            if problem:
                return {"ok": False, "message": problem}
            owner = self.ctl.hotkeys.find_conflict(combo)
            owner = [o for o in owner if o != name]
            if owner:
                return {"ok": False, "message": f"{pretty_combo(combo)} is already {self.ctl.hotkey_label(owner[0])}."}
            self.ctl.hotkeys.register(name, combo, lambda n=name: self.ctl.bus.post("timing_hotkey", n))
        else:
            self.ctl.hotkeys.unregister(name)
        self.ctl.settings.set("hotkeys." + name, combo or "none")
        self._changed()
        changed = getattr(self.ctl, "hotkeys_changed", None)
        if changed:
            changed()                    # Settings > Hotkeys shows it too
        return {"ok": True, "message": "", "keys": self.hotkey_texts()}

    def on_hotkey(self, name: str) -> None:
        if name == "sw_toggle":
            self.sw_toggle()
        elif name == "sw_lap":
            self.sw_lap()
        elif name == "sw_reset":
            self.sw_reset()
        elif name == "timer_toggle":
            self.timer_toggle()

    # =================================================================== stopwatch
    def sw_elapsed(self) -> float:
        return self.sw_banked + ((self.perf() - self.sw_t0) * 1000 if self.sw_running else 0)

    def sw_toggle(self) -> dict:
        if self.sw_running:
            self.sw_banked = self.sw_elapsed()
            self.sw_running = False
            self._save_session()
            self.ctl.app_event("the stopwatch pauses")
        else:
            self.ctl.app_event("the stopwatch starts")
            if self.sw_started is None:
                self.sw_started = self.wall()
            self.sw_t0 = self.perf()
            self.sw_running = True
        self._changed()
        return self.state()

    def sw_lap(self) -> dict:
        if self.sw_started is None:
            return self.state()
        total = self.sw_elapsed()
        before = self.laps[-1]["total_ms"] if self.laps else 0
        self.laps.append({"n": (self.laps[-1]["n"] if self.laps else 0) + 1, "lap_ms": round(total - before), "total_ms": round(total)})
        del self.laps[:-MAX_LAPS]
        self._changed()
        return self.state()

    def sw_reset(self) -> dict:
        if self.sw_running:
            self.sw_banked = self.sw_elapsed()
            self.sw_running = False
        self._save_session()
        self.sw_banked, self.sw_started, self.sw_entry, self.sw_deleted, self.laps = 0.0, None, None, None, []
        self._changed()
        return self.state()

    def sw_status(self) -> str:
        return "Running" if self.sw_running else ("Paused" if self.sw_started is not None else "Idle")

    # =================================================================== history
    def _load_history(self) -> None:
        data = storage.read_json(self.history_path, {})
        sessions = data.get("sessions") if isinstance(data, dict) else None
        self.history = [s for s in (_session(x) for x in sessions) if s][-MAX_HISTORY:] \
            if isinstance(sessions, list) else []
        self.next_entry = max([_whole(data.get("next"), 1) if isinstance(data, dict) else 1] +
                              [s["n"] + 1 for s in self.history])

    def _write_history(self) -> None:
        try:
            storage.write_json_atomic(self.history_path, {"next": self.next_entry, "sessions": self.history})
        except OSError:
            log.exception("Could not save the stopwatch history")

    def _save_session(self) -> None:
        """Writes (or updates) the line of the session in progress: at every pause, at a
        reset and when the app closes - so pausing twice edits the same line."""
        if self.sw_started is None:
            return
        total = self.sw_elapsed()
        if total <= 0:
            return
        if self.sw_deleted is not None:      # you deleted its line: it only comes back if time was added since
            if total - self.sw_deleted < 1:
                return
            self.sw_deleted = None
        if self.sw_entry is None:
            self.sw_entry = self.next_entry
            self.next_entry += 1
        line = {"n": self.sw_entry, "start": round(self.sw_started, 3), "end": round(self.wall(), 3),
                "ms": round(total), "laps": self.lap_count()}
        for i, s in enumerate(self.history):
            if s["n"] == self.sw_entry:
                self.history[i] = line
                break
        else:
            self.history.append(line)
            del self.history[:-MAX_HISTORY]
        self._write_history()

    def history_rows(self) -> list:
        return [dict(s, start_text=timefmt.stamp(s["start"]), end_text=timefmt.stamp(s["end"]),
                     duration=timefmt.duration(s["ms"])) for s in reversed(self.history)]

    def lap_count(self) -> int:
        return self.laps[-1]["n"] if self.laps else 0

    def _forget_session(self) -> None:
        if self.sw_entry is not None:
            self.sw_deleted, self.sw_entry = self.sw_elapsed(), None

    def history_clear(self) -> dict:
        self._forget_session()
        self.history = []
        self._write_history()
        self._changed()
        return self.state()

    def history_delete(self, n) -> dict:
        if self.sw_entry == int(n):
            self._forget_session()
        self.history = [s for s in self.history if s["n"] != int(n)]
        self._write_history()
        self._changed()
        return self.state()

    def history_text(self) -> str:
        """Like the old stopwatch's history.txt: one line per session."""
        return "".join(f"#{s['n']} | Start: {timefmt.stamp(s['start'])} | End: {timefmt.stamp(s['end'])} | "
                       f"Duration: {timefmt.duration(s['ms'])} | Laps: {s.get('laps', 0)}\n" for s in self.history)

    # =================================================================== timer
    def tm_remaining(self) -> float:
        if self.tm_running:
            return max(0.0, self.tm_left - (self.perf() - self.tm_t0) * 1000)
        return self.tm_left

    def timer_toggle(self) -> dict:
        if self.tm_running:
            self.tm_left = self.tm_remaining()
            self.tm_running = False
            self._cancel_job()
        else:
            if self.tm_left <= 0:
                self.tm_total = self.tm_left = self._timer_total()
                self.tm_round = 0
            if self.tm_left <= 0:
                self.ctl.toast("Set the timer first (hours, minutes, seconds).", "warn", 4000)
                return self.state()
            self.tm_t0 = self.perf()
            self.tm_running = True
            self._schedule_end()
        self._changed()
        return self.state()

    def emergency(self) -> str:
        """Esc: a timer that would start a tool in a moment is paused too. Returns what to tell."""
        t = self.load()["timer"]
        if not self.tm_running or t.get("action") not in ("Start", "Start or stop"):
            return ""
        self.timer_toggle()
        return "The timer is paused too (it starts a tool)."

    def timer_reset(self) -> dict:
        self._cancel_job()
        self.tm_running = False
        self.tm_total = self.tm_left = self._timer_total()
        self.tm_round = 0
        self._changed()
        return self.state()

    def timer_set(self, ms) -> dict:
        """A quick choice (30 s, 1 min, 5 min ...): it is set and started."""
        ms = max(1000, min(float(ms), 100 * 3600 * 1000))
        data = self.load()
        total_s = int(ms // 1000)
        data["timer"].update(h=str(total_s // 3600), m=str(total_s % 3600 // 60), s=str(total_s % 60))
        self.ctl.settings.set("tools.timing", data)
        self._cancel_job()
        self.tm_running, self.tm_round = False, 0
        self.tm_total = self.tm_left = ms
        self.timer_toggle()
        self.ctl.push({"t": "timing_settings", "data": data})
        return self.state()

    def _schedule_end(self) -> None:
        self._cancel_job()
        self.tm_job = self.ctl.loop.after(max(1, int(self.tm_left)), self._timer_tick)

    def _cancel_job(self) -> None:
        if self.tm_job is not None:
            self.ctl.loop.after_cancel(self.tm_job)
            self.tm_job = None

    def _timer_tick(self) -> None:
        self.tm_job = None
        if not self.tm_running:
            return
        left = self.tm_remaining()
        if left > 1:                     # woke up a little early
            self.tm_job = self.ctl.loop.after(max(1, int(left)), self._timer_tick)
            return
        self.tm_running = False
        self.tm_left = 0.0
        self.tm_round += 1
        self.tm_ends += 1                # (a macro's WaitForTimer watches this)
        self._timer_finished()

    def _timer_finished(self) -> None:
        t = self.load()["timer"]
        try:
            repeat = max(0, int(float(t.get("repeat") or 1)))
        except (TypeError, ValueError):
            repeat = 1
        more = repeat == 0 or self.tm_round < repeat
        what = f"Timer finished ({self.tm_round} of {repeat})" if repeat > 1 else (
            f"Timer finished ({self.tm_round})" if repeat == 0 else "Timer finished")
        self.ctl.toast("⏰ " + what + ".", "ok", 6000)
        self.ctl.app_event("the timer ends")
        self.play(t.get("sound", "Chime"))
        if t.get("flash"):
            self.hud_flash("⏰ " + what)
        self._tool_action(t.get("tool"), t.get("action", "Nothing"))
        if more:
            self.tm_left = self.tm_total
            self.tm_t0 = self.perf()
            self.tm_running = True
            self._schedule_end()
        else:
            self.tm_round = 0
            self.tm_total = self.tm_left = self._timer_total()
        self._changed(event="timer_done")

    def _tool_action(self, tool_id, action: str) -> None:
        if action not in ("Start", "Stop", "Start or stop") or tool_id not in self.ctl.tools:
            return
        tool = self.ctl.tools[tool_id]
        running = tool.runner.running
        if action == "Stop" or (action == "Start or stop" and running):
            if running:
                tool.stop()
            return
        if not running:
            result = tool.start()
            if not result.get("ok"):
                self.ctl.toast(f"Timer: {tool.tool.name} could not start: {result.get('message')}", "error", 6000)

    def play(self, sound: str) -> None:
        """A sound, on its own thread (it never holds the app up)."""
        if sound not in SOUNDS or sound == "None":
            return
        self.sounds_played.append(sound)
        if not IS_WINDOWS:
            return

        def go():
            try:
                import winsound
                if sound == "Beep":
                    winsound.Beep(880, 250)
                elif sound == "Chime":
                    winsound.MessageBeep(0x40)          # MB_ICONASTERISK
                else:
                    for _ in range(3):
                        winsound.Beep(1046, 180)
                        winsound.Beep(1318, 180)
                        time.sleep(0.15)
            except Exception:
                log.exception("Could not play the sound")
        threading.Thread(target=go, name="timing-sound", daemon=True).start()

    # =================================================================== the page and the overlays
    def state(self) -> dict:
        return {
            "sw": {"ms": round(self.sw_elapsed()), "running": self.sw_running, "status": self.sw_status(),
                   "laps": self.laps[-100:][::-1], "lap_count": self.lap_count(),
                   "since": timefmt.stamp(self.sw_started) if self.sw_started else ""},
            "timer": {"left": round(self.tm_remaining()), "total": round(self.tm_total), "running": self.tm_running,
                      "round": self.tm_round},
            "history": self.history_rows()[:200], "history_count": len(self.history),
            "keys": self.hotkey_texts(),
            "hud": bool(self.hud is not None and self.hud.alive),
        }

    def _changed(self, event: str = "") -> None:
        st = self.state()
        msg = {"t": "timing", "state": st}
        if event:
            msg["event"] = event
        self.ctl.push(msg)
        if self.hud is not None:
            self.hud.send({"op": "state", "sw": {"ms": st["sw"]["ms"], "running": self.sw_running,
                                                 "status": st["sw"]["status"],
                                                 "lap": self.laps[-1]["lap_ms"] if self.laps else None},
                           "timer": {"left": st["timer"]["left"], "running": self.tm_running,
                                     "total": st["timer"]["total"]}})

    # -- overlays ------------------------------------------------------------------------------------
    def overlays(self) -> list:
        items = self.load().get("overlays")
        return [o for o in items if isinstance(o, dict) and o.get("id")][:MAX_OVERLAYS] if isinstance(items, list) else []

    def apply_overlays(self) -> None:
        """Starts, updates or ends the overlay process to match the settings."""
        shown = [o for o in self.overlays() if o.get("on")]
        if not shown:
            if self.hud is not None and self.hud.alive and not self.hud.moving:
                self.hud.send({"op": "config", "overlays": []})
            return
        if self.hud is None or not self.hud.alive:
            from .desktop import Hud
            self.hud = self.hud or Hud(self._on_hud_event)
            if not self.hud.start():
                self.ctl.toast("The screen overlay could not start (Tk is needed).", "error", 6000)
                return
            self._changed()
            self.push_tools()
        self.hud.send({"op": "config", "overlays": shown, "screen": list(self.ctl.screen)})

    def overlay_find(self, name: str):
        name = str(name).strip().lower()
        return next((o for o in self.overlays() if str(o.get("name", "")).strip().lower() == name), None)

    def overlay_switch(self, name: str, on: bool):
        """A macro's ShowOverlay / HideOverlay: True, or None if there is no overlay of that name."""
        data = self.load()
        hit = None
        for o in data.get("overlays") or []:
            if isinstance(o, dict) and str(o.get("name", "")).strip().lower() == str(name).strip().lower():
                o["on"] = bool(on)
                hit = o
        if hit is None:
            return None
        self.ctl.settings.set("tools.timing", data)
        self.ctl.push({"t": "timing_settings", "data": data})
        self.apply_overlays()
        return True

    def overlay_move(self, on: bool) -> dict:
        """Move mode: the overlays can be dragged (even click-through ones) until Done."""
        if on and not [o for o in self.overlays() if o.get("on")]:
            return {"ok": False, "message": "Turn on an overlay first."}
        self.apply_overlays()
        if self.hud is not None and self.hud.alive:
            self.hud.moving = bool(on)
            self.hud.send({"op": "move", "on": bool(on)})
        return {"ok": True, "message": ""}

    def _on_hud_event(self, ev: dict) -> None:
        """From the overlay process (its own thread): go to the app's thread."""
        self.ctl.loop.call(self._hud_event, ev)

    def _hud_event(self, ev: dict) -> None:
        if ev.get("ev") == "moved":
            data = self.load()
            for o in data.get("overlays") or []:
                if isinstance(o, dict) and o.get("id") == ev.get("id"):
                    o.update(anchor="free", x=int(ev.get("x", 0)), y=int(ev.get("y", 0)))
            self.ctl.settings.set("tools.timing", data)
            self.ctl.push({"t": "timing_settings", "data": data})
        elif ev.get("ev") == "gone":
            self._changed()

    def _hud_ready(self) -> bool:
        from .desktop import Hud
        if self.hud is None or not self.hud.alive:
            self.hud = self.hud or Hud(self._on_hud_event)
            if not self.hud.start():
                return False
            self.hud.send({"op": "config", "overlays": [o for o in self.overlays() if o.get("on")],
                           "screen": list(self.ctl.screen)})
        return True

    def hud_flash(self, text: str, ms: int = 3000) -> None:
        """A big message on the screen for a moment (over games too)."""
        if self._hud_ready():
            self.hud.send({"op": "flash", "text": text, "ms": int(ms)})

    def hud_box(self, rect, text: str = "", good: bool = True, ms: int = 2200) -> None:
        """A frame around a spot of the screen for a moment."""
        if self._hud_ready():
            self.hud.send({"op": "box", "rect": [int(v) for v in rect], "text": text, "good": bool(good), "ms": int(ms)})

    def push_tools(self) -> None:
        """What the overlays show about the tools (which one runs, its counter)."""
        if self.hud is None or not self.hud.alive:
            return
        self.hud.send({"op": "tools", "tools": {k: dict(v) for k, v in self._tools_shown.items()}})

    def tool_message(self, m: dict) -> None:
        """Every status message of a tool passes here (cheap): the overlays follow them."""
        tid = m.get("tool")
        if not tid or tid not in self.ctl.tools:
            return
        if m.get("t") == "running":
            if not m.get("value"):
                self._tools_shown.pop(tid, None)
            else:
                self._tools_shown[tid] = {"name": self.ctl.tools[tid].tool.name, "text": ""}
        elif m.get("t") == "status" and tid in self._tools_shown:
            self._tools_shown[tid]["text"] = str(m.get("text") or "")[:60]
        else:
            return
        self.push_tools()

    def push_vars(self, rows) -> None:
        if self.hud is not None and self.hud.alive:
            self.hud.send({"op": "vars", "vars": {r["name"].lower(): r["value"] for r in rows}})

    def wants_vars(self) -> bool:
        return any(it.get("kind") == "var" for o in self.overlays() if o.get("on")
                   for it in (o.get("items") or []) if isinstance(it, dict))

    def shutdown(self) -> None:
        if self.sw_running:
            self.sw_banked = self.sw_elapsed()
            self.sw_running = False
        self._save_session()
        if self.hud is not None:
            self.hud.stop()
