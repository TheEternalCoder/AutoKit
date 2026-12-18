"""What a running macro can reach in the app (Stage 11): the Timing page (stopwatch, timer,
flash message, overlays) and the Detector (start / stop, switch detectors, how often they
fired) plus the Detector's checks (the sound, idle time, programs, CPU, keys held ...).

One MacroLink per macro run (closed at its end). The macro runs on its own thread: what
changes the app goes through the app's thread (ctl.loop.call); questions are read directly.
"""
from __future__ import annotations

import sys
import threading

from core.winapi import windll

IS_WINDOWS = sys.platform == "win32"


class MacroLink:
    def __init__(self, ctl):
        self.ctl = ctl
        self._env = None              # a DetectorEnv for the computer checks (made when first needed)
        self._meter = None            # the computer's sound level
        self._listeners: dict = {}    # recorded sound name -> Listener
        self._lock = threading.Lock()
        self._presses: list = []      # key combos pressed since WaitForKey first listened
        self._forgotten = 0           # ... and how many old ones were dropped from the list
        self._listening = False

    def _call(self, fn, *args):
        return self.ctl.loop.call(fn, *args)

    # =============================================================== the Timing page
    def stopwatch(self, do: str) -> None:
        self._call(self._stopwatch, do)

    def _stopwatch(self, do: str) -> None:
        t = self.ctl.timing
        if (do == "start" and not t.sw_running) or (do == "pause" and t.sw_running):
            t.sw_toggle()
        elif do == "lap" and t.sw_started is not None:
            t.sw_lap()
        elif do == "reset":
            t.sw_reset()

    def stopwatch_ms(self) -> float:
        return self.ctl.timing.sw_elapsed()

    def timer(self, do: str, ms=None):
        return self._call(self._timer, do, ms)

    def _timer(self, do: str, ms):
        t = self.ctl.timing
        if do == "start":
            if ms:
                t.timer_set(ms)
            elif not t.tm_running:
                if t.tm_left <= 0 and t._timer_total() <= 0:
                    return False, "the timer has no time yet. Give one, like TimerStart(5m), or set it on the Timing page."
                t.timer_toggle()
        elif do == "pause" and t.tm_running:
            t.timer_toggle()
        elif do == "reset":
            t.timer_reset()
        return True, ""

    def timer_left(self) -> float:
        return self.ctl.timing.tm_remaining()

    def timer_running(self) -> bool:
        return bool(self.ctl.timing.tm_running)

    def timer_ends(self) -> int:
        return self.ctl.timing.tm_ends

    def flash(self, text: str, ms: int) -> None:
        self._call(self.ctl.timing.hud_flash, text, ms)

    def overlay_exists(self, name: str) -> bool:
        return self.ctl.timing.overlay_find(name) is not None

    def overlay(self, name: str, on: bool):
        return self._call(self.ctl.timing.overlay_switch, name, on)

    # =============================================================== the Detector page
    def _detector_tool(self):
        return self.ctl.tools["detector"]

    def detector(self, do: str):
        return self._call(self._detector, do)

    def _detector(self, do: str):
        tool = self._detector_tool()
        if do == "start":
            if tool.runner.running:
                return True, ""
            result = tool.start()
            return bool(result.get("ok")), result.get("message", "")
        if tool.runner.running:
            tool.stop()
        return True, ""

    def detector_exists(self, name: str) -> bool:
        return self._detector_tool().has_rule(name)

    def detector_rule(self, name: str, on: bool) -> bool:
        return self._call(self._detector_tool().switch_rule, name, on)

    def detector_fired(self, name: str) -> int:
        return self._detector_tool().fired_count(name)

    # =============================================================== the Detector's checks
    def _computer(self):
        if self._env is None:
            from .detectorenv import DetectorEnv
            self._env = DetectorEnv(self.ctl, threading.Event())
        return self._env

    def sound_level(self) -> float:
        from core import sound
        with self._lock:
            if self._meter is None:
                self._meter = sound.OutputMeter()        # SoundError: the command says why
            meter = self._meter
        return meter.peak() * 100

    def sound_listener(self, name: str):
        import numpy as np
        from core import paths, sound
        key = name.strip().lower()
        with self._lock:
            if key in self._listeners:
                return self._listeners[key]
            path = paths.sub_dir("sounds") / f"{name.strip()}.npy"
            if not path.is_file():
                raise sound.SoundError(f'there is no recorded sound "{name}". Record it on the Detector page '
                                       '(a detector "A sound you recorded plays again" > Record).')
            listener = sound.Listener(np.load(path))
            self._listeners[key] = listener
            return listener

    def idle_seconds(self) -> float:
        return self._computer().idle_seconds()

    def process_names(self) -> set:
        return self._computer().process_names()

    def cpu_percent(self) -> float:
        return self._computer().cpu_percent()

    def battery(self):
        return self._computer().battery()

    def online(self):
        """True / False, or None while it is being checked."""
        return self._computer().online_known()

    def key_down(self, combo: str) -> bool:
        """Every key of the combo is held down right now (any window, games too)."""
        if not IS_WINDOWS:
            return False
        from core.keys import keys_from_combo
        user32 = windll.user32
        for info in keys_from_combo(combo):
            vk = info.vk
            if not vk and info.scan:
                vk = user32.MapVirtualKeyW(info.scan | (0xE000 if info.ext else 0), 3)   # MAPVK_VSC_TO_VK_EX
            if not vk or not user32.GetAsyncKeyState(int(vk)) & 0x8000:
                return False
        return True

    # -- WaitForKey: every key press from the keyboard hook (even a very short tap) --------------
    def key_mark(self) -> int:
        """Starts listening (once per run); gives back how many presses were seen so far."""
        with self._lock:
            if not self._listening:
                hk = self.ctl.hotkeys
                if hasattr(hk, "add_observer"):
                    hk.add_observer(self._on_press)
                    self._listening = True
            return self._forgotten + len(self._presses)

    def _on_press(self, combo: str) -> None:        # the keyboard hook's thread: be quick
        with self._lock:
            self._presses.append(combo)
            if len(self._presses) > 500:
                del self._presses[:250]
                self._forgotten += 250

    def key_pressed_since(self, mark: int, combo: str) -> bool:
        """A press of this combo since `mark` (other keys held with it, like Shift, do not matter)."""
        from core.keys import canonical
        want = canonical(combo).split("+")
        with self._lock:
            seen = self._presses[max(0, mark - self._forgotten):]
        for c in seen:
            parts = c.split("+")
            if parts[-1] == want[-1] and set(want) <= set(parts):
                return True
        return False

    # ===============================================================
    def close(self) -> None:
        if self._listening:
            try:
                self.ctl.hotkeys.remove_observer(self._on_press)
            except Exception:
                pass
            self._listening = False
        with self._lock:
            meter, self._meter = self._meter, None
            listeners, self._listeners = list(self._listeners.values()), {}
        for obj in [meter] + listeners:
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        if self._env is not None:
            self._env.finished()
            self._env = None
