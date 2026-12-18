"""Everything the Detector engine needs from the outside world: the screen, sounds,
windows, the computer, and the actions (tools, stopwatch, keys, clicks, macros ...).
The engine (core/engines/detector.py) runs on its own thread; actions that touch the app
(tools, the stopwatch, messages) are handed to the app's thread."""
from __future__ import annotations

import socket
import sys
import threading
import time

from core import paths
from core.activity import Activity
from core.engines.detector import ACTIONS, RuleError
from core.winapi import windll

IS_WINDOWS = sys.platform == "win32"
NEEDS_LIBS = "Watching the screen needs: pip install opencv-python numpy mss"
TOOL_NAMES = {"autoclicker": "AutoClicker", "autopress": "AutoPress", "macro": "Macro", "screenfinder": "Screen Finder"}


class _Nothing:
    """Stands for a sound meter or listener while the rules are only checked."""
    def close(self):
        pass


class _KeyWatch:
    """One detector that waits for a key: it counts the presses until the detector looks.
    (Two detectors with the same key each have their own.)"""
    def __init__(self, combo: str):
        self.combo, self.presses = combo, 0


class DetectorEnv:
    def __init__(self, ctl, stop_event, checking: bool = False):
        self.ctl = ctl
        self.stop = stop_event
        self.checking = checking         # only checking the rules before the start: open nothing
        self._grabber = None
        self._watches: list = []           # _KeyWatch of every detector that waits for a key
        self._key_lock = threading.Lock()
        self._hands = threading.Lock()     # one detector at a time types or clicks (see run_actions)
        self._activity = Activity(getattr(ctl, "hotkeys", None))
        self._front = (-1e9, "")           # (when it was read, the title of the window in front)
        self._app_queues: list = []
        self._cpu_last = None
        self._online = (-1e9, True)        # (when it was checked, online?) - see online()
        self._net_busy = False
        self._desk = None
        self.fired: dict = {}              # detector name (small letters) -> how often it fired
        self._listening = False

    # -- start / end ---------------------------------------------------------------------------
    def rules_changed(self, rules) -> None:
        """The detectors that watch now (at the start, and after each change)."""
        want = bool(self._watches) and not self.checking
        if want != self._listening:
            self._listening = want
            if want:
                self.ctl.hotkeys.add_observer(self._on_combo)
            else:
                self.ctl.hotkeys.remove_observer(self._on_combo)

    def count(self, name: str) -> None:
        key = name.strip().lower()
        self.fired[key] = self.fired.get(key, 0) + 1

    def new_io(self, _io):
        """Each detector's actions have their own keys and buttons (they run at the same time)."""
        return self.ctl.inputs.session()

    def finished(self) -> None:
        if self._listening:
            self._listening = False
            self.ctl.hotkeys.remove_observer(self._on_combo)
        if self._grabber is not None:
            try:
                self._grabber.__exit__(None, None, None)
            except Exception:
                pass
            self._grabber = None

    def wall(self) -> float:
        return time.time()

    # -- the screen ----------------------------------------------------------------------------
    def _vision(self):
        try:
            from core import vision
            return vision
        except ImportError:
            raise RuleError(NEEDS_LIBS) from None

    def picture(self, key, rule):
        vision = self._vision()
        item = self.ctl.library.resolve(key)
        if item is None:
            raise RuleError(f'"{rule}": the picture "{key}" is not in the Image Library.')
        try:
            bgr, alpha = vision.load_template(self.ctl.library.path(item))
            return vision.make_variants(bgr, alpha, [100.0], [0.0], 100_000, 100_000)
        except ValueError as exc:
            raise RuleError(f'"{rule}": the picture "{item["name"]}" cannot be used: {exc}') from None

    def _grab_obj(self):
        if self._grabber is None:
            vision = self._vision()
            self._grabber = vision.ScreenGrabber().__enter__()
        return self._grabber

    def main_box(self) -> dict:
        obj = self._grab_obj()
        return obj.screen_box() if hasattr(obj, "screen_box") else obj.main_box()

    def grab(self, box):
        return self._grab_obj().grab(box)

    def find_image(self, shot, variants, accuracy):
        return self._vision().find_image(shot, variants, accuracy, self.stop)

    def find_color(self, shot, rgb, tol):
        return self._vision().find_pixel(shot, (rgb[2], rgb[1], rgb[0]), tol)

    def pixel(self, x, y):
        try:
            shot = self.grab({"left": int(x), "top": int(y), "width": 1, "height": 1})
            b, g, r = (int(v) for v in shot[0, 0][:3])
            return r, g, b
        except RuleError:
            raise
        except Exception:
            return None

    @staticmethod
    def closest_color(shot, rgb):
        """(x, y, (r, g, b), how far off) of the pixel that looks most like this color."""
        import cv2
        import numpy as np
        want = np.array([[[rgb[2], rgb[1], rgb[0]]]], np.uint8)
        off = cv2.absdiff(shot, np.broadcast_to(want, shot.shape).copy()).max(axis=2)
        y, x = divmod(int(off.argmin()), off.shape[1])
        b, g, r = (int(v) for v in shot[y, x][:3])
        return x, y, (r, g, b), int(off[y, x])

    @staticmethod
    def small_grey(shot):
        import cv2
        h, w = shot.shape[:2]
        scale = min(1.0, 200.0 / max(w, h))
        small = cv2.resize(shot, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    @staticmethod
    def changed_part(a, b) -> float:
        import cv2
        import numpy as np
        return float(np.count_nonzero(cv2.absdiff(a, b) > 24)) / a.size

    # -- sound ---------------------------------------------------------------------------------
    def sound_meter(self, mic, rule):
        from core import sound
        try:
            if self.checking:
                if mic:
                    sound._soundcard()
                elif not IS_WINDOWS:
                    raise sound.SoundError("Listening to the computer's sound works on Windows only.")
                return _Nothing()
            return sound.MicMeter() if mic else sound.OutputMeter()
        except sound.SoundError as exc:
            raise RuleError(f'"{rule}": {exc}') from None

    def sound_listener(self, name, rule):
        from core import sound
        import numpy as np
        path = paths.sub_dir("sounds") / f"{name}.npy"
        if not path.is_file():
            raise RuleError(f'"{rule}": the recorded sound "{name}" is missing. Record it again.')
        try:
            if self.checking:
                sound._soundcard()
                return _Nothing()
            return sound.Listener(np.load(path))
        except sound.SoundError as exc:
            raise RuleError(f'"{rule}": {exc}') from None

    # -- windows, you, the computer -------------------------------------------------------------------
    def _desktop(self):
        if self._desk is None:
            from core.winutil import Desktop
            self._desk = Desktop()
        return self._desk

    def window_exists(self, text) -> bool:
        return self._desktop().exists(text)

    def active_title(self) -> str:
        return self._desktop().active_title() or ""

    def in_front(self, text: str) -> bool:
        """Is this window in front? (Asked before every check: Windows is asked 10 times a second at most.)"""
        now = time.monotonic()
        if now - self._front[0] > 0.1:
            self._front = (now, self.active_title().lower())
        return text.lower() in self._front[1]

    def idle_seconds(self, count_own: bool = True) -> float:
        """Seconds since the last input. count_own=False: since YOUR last one (AutoKit's own
        clicks and keys do not count)."""
        return self._activity.idle_for_windows() if count_own else self._activity.idle()

    def watch_key(self, combo, rule) -> _KeyWatch:
        from core.hotkeys import normalize_combo
        c = normalize_combo(str(combo))
        if not c:
            raise RuleError(f'"{rule}": choose the key.')
        watch = _KeyWatch(c)
        with self._key_lock:
            self._watches = self._watches + [watch]
        return watch

    def unwatch_key(self, watch) -> None:
        with self._key_lock:
            self._watches = [w for w in self._watches if w is not watch]

    def _on_combo(self, combo) -> None:          # the keyboard hook's thread
        hits = [w for w in self._watches if w.combo == combo]
        if not hits and combo.startswith("shift+"):      # E while you run in a game (with Shift held)
            hits = [w for w in self._watches if w.combo == combo[6:]]
        if hits:
            with self._key_lock:
                for w in hits:
                    w.presses += 1

    def key_pressed(self, watch) -> bool:
        with self._key_lock:
            pressed, watch.presses = watch.presses > 0, 0
        return pressed

    @staticmethod
    def process_names() -> set:
        if not IS_WINDOWS:
            return set()
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
        k = windll.kernel32
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = k.CreateToolhelp32Snapshot(0x2, 0)
        names = set()
        if not snap or snap == wintypes.HANDLE(-1).value:
            return names
        try:
            e = PROCESSENTRY32W()
            e.dwSize = ctypes.sizeof(e)
            ok = k.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                names.add(e.szExeFile.lower())
                ok = k.Process32NextW(snap, ctypes.byref(e))
        finally:
            k.CloseHandle(snap)
        return names

    @staticmethod
    def clipboard_seq() -> int:
        if not IS_WINDOWS:
            return 0
        return int(windll.user32.GetClipboardSequenceNumber())

    def clipboard_text(self) -> str:
        try:
            return self._desktop().get_clipboard() or ""
        except Exception:
            return ""

    def online(self) -> bool:
        """The last answer (a check never holds up the other detectors: it runs on its own
        thread, at most every 4 s)."""
        checked, value = self._online
        if not self._net_busy and time.monotonic() - checked > 4:
            self._net_busy = True
            threading.Thread(target=self._check_online, name="detector-net", daemon=True).start()
        return value

    def online_known(self):
        """The last answer, or None when it is too old (a new check is on its way)."""
        self.online()
        checked, value = self._online
        return value if time.monotonic() - checked <= 4 else None

    def _check_online(self) -> None:
        self._online = (time.monotonic(), self.online_now())
        self._net_busy = False

    @staticmethod
    def online_now() -> bool:
        for host in ("1.1.1.1", "8.8.8.8", "9.9.9.9"):
            try:
                socket.create_connection((host, 53), timeout=2).close()
                return True
            except OSError:
                continue
        return False

    def cpu_percent(self) -> float:
        if not IS_WINDOWS:
            return 0.0
        import ctypes
        from ctypes import wintypes
        idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        val = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime  # noqa: E731
        now = (val(idle), val(kern), val(user))
        last, self._cpu_last = self._cpu_last, now
        if last is None:
            return 0.0
        d_idle, d_kern, d_user = (a - b for a, b in zip(now, last))
        total = d_kern + d_user                  # kernel time includes the idle time
        return 0.0 if total <= 0 else max(0.0, min(100.0, (total - d_idle) * 100.0 / total))

    @staticmethod
    def battery():
        if not IS_WINDOWS:
            return None
        import ctypes

        class SPS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                        ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
        s = SPS()
        if not windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) or s.BatteryFlag == 128 or s.BatteryLifePercent == 255:
            return None                          # no battery
        return int(s.BatteryLifePercent), s.ACLineStatus == 1

    # -- this app's own events -----------------------------------------------------------------------
    def app_events(self, rule) -> list:
        q: list = []
        self._app_queues.append(q)
        return q

    def drop_app_events(self, q) -> None:
        self._app_queues = [x for x in self._app_queues if x is not q]

    def app_event(self, kind: str, tool=None) -> None:      # any thread
        for q in self._app_queues:
            q.append((kind, tool))
            del q[:-50]

    # -- actions -------------------------------------------------------------------------------------
    def check_action(self, a: dict, rule: str) -> None:
        kind = a.get("type")
        if kind == "key":
            from core import keys
            try:
                keys.keys_from_combo(str(a.get("key") or ""))
            except ValueError as exc:
                raise RuleError(f'"{rule}": Press a key: {exc}.') from None
        elif kind == "click" and a.get("where") == "at a point":
            p = a.get("point")
            if not (isinstance(p, (list, tuple)) and len(p) == 2):
                raise RuleError(f'"{rule}": Click: pick the point first.')
        elif kind == "tool" and a.get("tool") not in TOOL_NAMES:
            raise RuleError(f'"{rule}": choose the tool to start or stop.')
        elif kind == "macro":
            from core.macro.checker import check
            errors = [p for p in check(str(a.get("code") or ""), self.ctl.screen, self.ctl.library.names(), tips=False)
                      if p.level == "error"]
            if errors:
                raise RuleError(f'"{rule}": the macro code, line {errors[0].line}: {errors[0].text}')
        elif kind == "discord" and not self.ctl.discord_link():
            raise RuleError(f'"{rule}": Send a Discord message: put in the Discord link first.')

    def _app(self, fn, *args) -> None:
        self.ctl.loop.call(fn, *args)

    def run_actions(self, rule, io, stop, report):
        """The actions of one detector, on its own thread. Other detectors may be at work at
        the same time, so a click (move + click) and a text are never cut in two: `_hands`."""
        spot, detail = rule.trigger.spot, rule.trigger.detail or ""
        fill = lambda text: str(text or "{rule}").replace("{rule}", rule.name).replace("{detail}", detail)  # noqa: E731
        for a in rule.actions:
            if stop.is_set():
                return None
            kind = a.get("type")
            try:
                if kind == "notify":
                    self._app(self._notify, fill(a.get("text")), a.get("sound", "Chime"), a.get("flash", "yes") == "yes")
                elif kind == "tool":
                    self._app(self._tool, a.get("tool"), a.get("do", "Start"))
                elif kind == "key":
                    hold = max(0, float(a.get("hold", 30) or 0)) / 1000.0
                    if hold > 0.2:                          # a long hold: the others go on meanwhile
                        io.press_combo(str(a["key"]), hold, stop)
                    else:
                        with self._hands:
                            io.press_combo(str(a["key"]), hold, stop)
                elif kind == "type":
                    with self._hands:
                        io.type_text(str(a.get("text") or ""), None, stop)
                elif kind == "click":
                    where = a.get("where", "where it was found")
                    target = spot if where == "where it was found" else (
                        tuple(a["point"]) if where == "at a point" else None)
                    if where == "where it was found" and spot is None:
                        report.log(0, f"           {rule.name}: nothing was found to click on")
                        continue
                    with self._hands:
                        if target is not None:
                            if a.get("move") == "smooth":
                                self._glide(io, target, stop)
                            else:
                                io.move_to(*target)
                        if not stop.is_set() and io.click(a.get("button", "left"), 0.0, stop) is False:
                            report.log(0, f"           {rule.name}: no click (the mouse was over AutoKit)")
                elif kind == "macro":
                    self._macro(str(a.get("code") or ""), io, stop, report, rule.name)
                elif kind == "stopwatch":
                    self._app(self._stopwatch, a.get("do", "start"))
                elif kind == "timer":
                    self._app(self._timer, a.get("do", "start"))
                elif kind == "screenshot":
                    self._screenshot(report, rule.name)
                elif kind == "discord":
                    self._discord(fill(a.get("text")), a.get("shot", "the screen"), report, rule.name)
                elif kind == "wait":
                    from core import clock
                    if clock.wait_or_stop(stop, max(1, float(a.get("ms", 500) or 500)) / 1000.0):
                        return None
                elif kind == "stop":
                    what = a.get("what", "this detector")
                    if what == "everything (like Esc)":
                        self._app(self.ctl.emergency_stop)
                        return "stop_all_rules"
                    return "stop_all_rules" if what == "all detectors" else "stop_rule"
            except Exception as exc:
                report.log(0, f"           {rule.name}: {ACTIONS.get(kind, {}).get('name', kind)} failed: {exc}")
        return None

    @staticmethod
    def _glide(io, target, stop, speed=2500.0) -> None:
        from core import clock
        x0, y0 = io.position()
        dist = max(abs(target[0] - x0), abs(target[1] - y0))
        steps = max(1, int(dist / 25))
        for i in range(1, steps + 1):
            if stop.is_set():
                return
            io.move_to(round(x0 + (target[0] - x0) * i / steps), round(y0 + (target[1] - y0) * i / steps))
            clock.wait_or_stop(stop, dist / speed / steps)

    def _notify(self, text, sound, flash) -> None:
        self.ctl.toast("🔔 " + text, "info", 6000)
        self.ctl.timing.play(sound)
        if flash:
            self.ctl.timing.hud_flash("🔔 " + text)

    def _tool(self, tool_id, do) -> None:
        tool = self.ctl.tools.get(tool_id)
        if tool is None:
            return
        running = tool.runner.running
        if do == "Stop" or (do == "Start or stop" and running):
            if running:
                tool.stop()
        elif not running:
            r = tool.start()
            if not r.get("ok"):
                self.ctl.toast(f"Detector: {TOOL_NAMES.get(tool_id, tool_id)} could not start: {r.get('message')}", "error", 6000)

    def _stopwatch(self, do) -> None:
        t = self.ctl.timing
        if do == "start" and not t.sw_running or do == "pause" and t.sw_running or do == "start or pause":
            t.sw_toggle()
        elif do == "lap":
            t.sw_lap()
        elif do == "reset":
            t.sw_reset()

    def _timer(self, do) -> None:
        t = self.ctl.timing
        if do == "start" and not t.tm_running or do == "pause" and t.tm_running:
            t.timer_toggle()
        elif do == "reset":
            t.timer_reset()

    def _macro(self, code, io, stop, report, name) -> None:
        from core.macro.runtime import run_macro

        class Rep:                               # the macro's Log lines go to the Detector's log
            def log(self_, line, text):
                report.log(0, f"           {name}: {text}")

            def __getattr__(self_, n):
                return lambda *a, **k: None
        from core import clock
        from .macrolink import MacroLink
        cfg = {"source": code, "repeat": "once", "screen": self.ctl.screen,
               "images": self.ctl.library.paths_by_key(), "app": MacroLink(self.ctl)}
        if self.ctl.picture_grabber is not None:              # tests: a fake screen
            cfg["screen_io"] = self.ctl.picture_grabber()
        run_macro(cfg, clock.LinkedStop(stop), io, Rep())     # (its own flag: a `stop` line ends only this macro)

    def _discord(self, text, shot, report, name) -> None:
        from core import discord
        picture = None
        if shot in ("the screen", "the window in front"):
            try:
                picture = screen_picture(shot == "the window in front")
            except Exception as exc:
                report.log(0, f"           {name}: the picture for Discord could not be made ({type(exc).__name__})")
        try:
            (getattr(self.ctl, "discord_send", None) or discord.send)(self.ctl.discord_link(), text, picture)
            report.log(0, f"           {name}: sent to Discord")
        except discord.DiscordError as exc:
            report.log(0, f"           {name}: {exc}")

    def _screenshot(self, report, name) -> None:
        from core.vision import new_mss, save_png
        folder = paths.sub_dir("screenshots")
        path = folder / time.strftime("detector %Y-%m-%d %H-%M-%S.png")
        with new_mss() as m:
            save_png(m.grab(m.monitors[0]), path)
        report.log(0, f"           {name}: saved {path.name}")


def screen_picture(front: bool = False) -> tuple:
    """(file name, kind, JPEG bytes) of the whole screen or of the window in front."""
    import cv2
    import numpy as np
    from core import vision
    with vision.ScreenGrabber() as g:
        box = g.screen_box()
        if front:
            from core.winutil import front_window_box
            win = front_window_box()
            if win is not None:
                left, top = max(win[0], box["left"]), max(win[1], box["top"])
                right, bottom = min(win[2], box["left"] + box["width"]), min(win[3], box["top"] + box["height"])
                if right - left > 20 and bottom - top > 20:
                    box = {"left": left, "top": top, "width": right - left, "height": bottom - top}
        shot = np.ascontiguousarray(g.grab(box))
    ok, data = cv2.imencode(".jpg", shot, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("no picture")
    return "screen.jpg", "image/jpeg", data.tobytes()
