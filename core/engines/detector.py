"""Detector: "when this happens, do that".

Each detector (a "rule") has one trigger (something to watch for) and a list of actions.
The engine checks every rule at its own pace (a picture every 250 ms, the internet every
5 s ...) on one thread, so it costs only what the rules need.

State triggers (a picture is on the screen, a window is open, the computer is idle ...)
fire when their state BECOMES true - or, if the rule says so, again and again while it
stays true (with the rule's cooldown between). Event triggers (a key, a new file, the
clipboard, a clock time ...) fire once per event.

Everything outside this file (the screen, sounds, windows, the tools, the stopwatch) comes
through `env` (see webapp/detectorenv.py), so the engine is tested with fakes.
"""
from __future__ import annotations

import fnmatch
import os
import re
import time

from .. import clock

MAX_RULES = 40
MAX_ACTIONS = 10

# ------------------------------------------------------------------ what can be watched
# field: (key, label, kind, default, extra)   kinds: text number choice image point area color key
#        time days folder code tool sound
F = lambda key, label, kind, default=None, **extra: {"key": key, "label": label, "kind": kind,  # noqa: E731
                                                      "default": default, **extra}

TRIGGERS = {
    # -- screen
    "image": {"short": "Picture", "group": "Screen", "name": "A picture appears / goes away", "every": 250, "state": True,
              "help": "A picture from the Image Library, on the whole screen or in an area.",
              "fields": [F("image", "Picture", "image", ""), F("mode", "When it", "choice", "appears", options=["appears", "goes away"]),
                         F("area", "Where", "area", None), F("accuracy", "Accuracy", "number", 85, lo=50, hi=100, unit="%")]},
    "pixel": {"short": "Pixel color", "group": "Screen", "name": "A pixel has (or loses) a color", "every": 100, "state": True,
              "help": "One point of the screen: its color is (or is no longer) the one you choose.",
              "fields": [F("point", "Point", "point", None), F("color", "Color", "color", "#FF0000"),
                         F("mode", "When the pixel", "choice", "is this color", options=["is this color", "is not this color"]),
                         F("tolerance", "Tolerance", "number", 20, lo=0, hi=255)]},
    "color": {"short": "Color on screen", "group": "Screen", "name": "A color shows up somewhere", "every": 200, "state": True,
              "help": "Any pixel of this color, on the whole screen or in an area (a health bar turning red ...).",
              "fields": [F("color", "Color", "color", "#FF0000"), F("area", "Where", "area", None),
                         F("tolerance", "Tolerance", "number", 20, lo=0, hi=255)]},
    "change": {"short": "Screen change", "group": "Screen", "name": "Something moves or changes in an area", "every": 200, "state": True,
               "help": "A part of the screen changes (a message pops up, something moves, a flash ...).",
               "fields": [F("area", "Where", "area", None), F("percent", "When at least", "number", 2, lo=0.1, hi=100, unit="% of it changes")]},
    # -- sound
    "loud": {"short": "Computer sound", "group": "Sound", "name": "The computer plays a sound", "every": 50, "state": True,
             "help": "The sound of the computer (games, apps ...) gets louder than a level. No extra library.",
             "fields": [F("level", "Louder than", "number", 20, lo=1, hi=100, unit="%"),
                        F("for_ms", "For at least", "number", 0, lo=0, hi=10000, unit="ms")]},
    "mic": {"short": "Microphone", "group": "Sound", "name": "The microphone hears something", "every": 50, "state": True,
            "help": "The microphone gets louder than a level (needs: pip install soundcard).",
            "fields": [F("level", "Louder than", "number", 20, lo=1, hi=100, unit="%")]},
    "sound_match": {"short": "Recorded sound", "group": "Sound", "name": "A sound you recorded plays again", "every": 100, "state": False,
                    "help": "Record a sound once (a fish bite, a notification ...): it is found when it plays again "
                            "(needs: pip install soundcard).",
                    "fields": [F("sound", "Sound", "sound", ""), F("similar", "How similar", "number", 80, lo=40, hi=99, unit="%")]},
    # -- windows
    "window": {"short": "Window", "group": "Windows", "name": "A window opens, closes or comes to the front", "every": 500, "state": True,
               "help": "A window whose title has this text.",
               "fields": [F("title", "Title has", "text", ""),
                          F("mode", "When it", "choice", "opens", options=["opens", "closes", "comes to the front", "leaves the front"])]},
    # -- you
    "idle": {"short": "Away", "group": "You", "name": "You do nothing for a while (or come back)", "every": 1000, "state": True,
             "help": "No mouse and no keyboard for some time.",
             "fields": [F("seconds", "No input for", "number", 300, lo=1, hi=86400, unit="s"),
                        F("mode", "Fire when", "choice", "you are away", options=["you are away", "you come back"])]},
    "key": {"short": "Key", "group": "You", "name": "You press a key", "every": 30, "state": False,
            "help": "A key or a combo, from any window.",
            "fields": [F("key", "Key", "key", "")]},
    # -- time
    "time": {"short": "Time of day", "group": "Time", "name": "At a time of day", "every": 1000, "state": False,
             "help": "Every day (or on the days you choose) at this time.",
             "fields": [F("at", "At", "time", "12:00"), F("days", "On", "days", [0, 1, 2, 3, 4, 5, 6])]},
    "every": {"short": "Every few minutes", "group": "Time", "name": "Every few minutes", "every": 1000, "state": False,
              "help": "Again and again, from the moment the detector starts.",
              "fields": [F("minutes", "Every", "number", 5, lo=0.05, hi=10080, unit="minutes")]},
    # -- computer
    "process": {"short": "Program", "group": "Computer", "name": "A program starts or closes", "every": 2000, "state": True,
                "help": "By the name of its .exe (like notepad.exe or RobloxPlayerBeta.exe).",
                "fields": [F("name", "Program", "text", ""), F("mode", "When it", "choice", "starts", options=["starts", "closes"])]},
    "file": {"short": "New file", "group": "Computer", "name": "A file appears or changes in a folder", "every": 1000, "state": False,
             "help": "A new (or changed) file in a folder, like a finished download.",
             "fields": [F("folder", "Folder", "folder", ""), F("pattern", "Names like", "text", "*"),
                        F("mode", "When a file", "choice", "appears", options=["appears", "appears or changes"])]},
    "clipboard": {"short": "Copied text", "group": "Computer", "name": "Something is copied", "every": 300, "state": False,
                  "help": "The clipboard changes (optionally: and has this text).",
                  "fields": [F("contains", "And it has", "text", "")]},
    "internet": {"short": "Internet", "group": "Computer", "name": "The internet goes down (or comes back)", "every": 5000, "state": True,
                 "help": "Checked every few seconds.",
                 "fields": [F("mode", "When it", "choice", "goes down", options=["goes down", "comes back"])]},
    "cpu": {"short": "Busy computer", "group": "Computer", "name": "The computer gets busy", "every": 1000, "state": True,
            "help": "The processor (CPU) is busier than this for some time.",
            "fields": [F("percent", "Busier than", "number", 90, lo=1, hi=100, unit="%"),
                       F("seconds", "For", "number", 10, lo=1, hi=3600, unit="s")]},
    "battery": {"short": "Battery", "group": "Computer", "name": "The battery gets low (or unplugged)", "every": 10000, "state": True,
                "help": "For laptops.",
                "fields": [F("mode", "When", "choice", "below", options=["below", "the charger is unplugged"]),
                           F("percent", "Below", "number", 20, lo=1, hi=99, unit="%")]},
    # -- the app
    "app": {"short": "App event", "group": "This app", "name": "A tool starts or stops, the timer ends", "every": 50, "state": False,
            "help": "Something in AutoKit itself.",
            "fields": [F("event", "When", "choice", "a tool starts",
                         options=["a tool starts", "a tool stops", "the timer ends", "the stopwatch starts", "the stopwatch pauses"]),
                       F("tool", "Tool", "tool", "any")]},
}

ACTIONS = {
    "notify": {"name": "Tell me (sound, message)", "fields": [
        F("text", "Message", "text", "{rule}"), F("sound", "Sound", "sound_kind", "Chime"),
        F("flash", "Big message on the screen", "choice", "yes", options=["yes", "no"])]},
    "tool": {"name": "Start or stop a tool", "fields": [
        F("tool", "Tool", "tool", "autoclicker"), F("do", "Do", "choice", "Start", options=["Start", "Stop", "Start or stop"])]},
    "key": {"name": "Press a key", "fields": [F("key", "Key", "key", "space"), F("hold", "Hold", "number", 30, lo=0, hi=10000, unit="ms")]},
    "type": {"name": "Type text", "fields": [F("text", "Text", "text", "")]},
    "click": {"name": "Click", "fields": [
        F("where", "Where", "choice", "where it was found", options=["where it was found", "at a point", "where the mouse is"]),
        F("point", "Point", "point", None), F("button", "Button", "choice", "left", options=["left", "right", "middle"]),
        F("move", "Move the mouse", "choice", "teleport", options=["teleport", "smooth"])]},
    "macro": {"name": "Run macro code", "fields": [F("code", "Code", "code", 'Log("Hello")')]},
    "stopwatch": {"name": "Stopwatch", "fields": [
        F("do", "Do", "choice", "start", options=["start", "pause", "start or pause", "lap", "reset"])]},
    "timer": {"name": "Timer", "fields": [F("do", "Do", "choice", "start", options=["start", "pause", "reset"])]},
    "screenshot": {"name": "Save a screenshot", "fields": []},
    "wait": {"name": "Wait", "fields": [F("ms", "Wait", "number", 500, lo=1, hi=600000, unit="ms")]},
    "stop": {"name": "Stop", "fields": [
        F("what", "Stop", "choice", "this detector", options=["this detector", "all detectors", "everything (like Esc)"])]},
}


class RuleError(ValueError):
    user_error = True       # a detector set up wrong (shown as a message, not logged as a bug)


def _num(rule, value, lo, hi, label):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise RuleError(f'"{rule}": {label} must be a number.') from None
    if not lo <= v <= hi:
        raise RuleError(f'"{rule}": {label} must be from {lo:g} to {hi:g}.')
    return v


def _color(rule, text):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(text or "").strip())
    if not m:
        raise RuleError(f'"{rule}": the color must look like #FF8800.')
    h = m.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _point(rule, value, label="the point"):
    if not (isinstance(value, (list, tuple)) and len(value) == 2):
        raise RuleError(f'"{rule}": pick {label} first.')
    return int(value[0]), int(value[1])


def _area(value):
    """None = the whole main screen; else [x1, y1, x2, y2]."""
    if isinstance(value, (list, tuple)) and len(value) == 4:
        x1, y1, x2, y2 = (int(v) for v in value)
        if x2 > x1 and y2 > y1:
            return {"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1}
    return None


# ================================================================== triggers
class Trigger:
    state = True            # a state (fires when it becomes true) or an event
    fire_at_start = True    # a state that is already true when the detector starts fires at once

    def __init__(self, rule, p, env):
        self.rule, self.p, self.env = rule, p, env
        self.spot = None    # where something was found (for "click where it was found")
        self.detail = ""    # a few words for the log

    def check(self) -> bool:
        raise NotImplementedError

    def close(self) -> None:
        pass


class ImageTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        if not p.get("image"):
            raise RuleError(f'"{rule}": choose a picture.')
        self.variants = env.picture(p["image"], rule)
        self.box = _area(p.get("area"))
        self.acc = _num(rule, p.get("accuracy", 85), 50, 100, "accuracy") / 100
        self.gone = p.get("mode") == "goes away"
        self.fire_at_start = not self.gone

    def check(self):
        box = self.box or self.env.main_box()
        hit = self.env.find_image(self.env.grab(box), self.variants, self.acc)
        if hit is not None:
            self.spot = (box["left"] + hit[0], box["top"] + hit[1])
            self.detail = f"at {self.spot[0]}x{self.spot[1]} ({hit[2] * 100:.0f}%)"
        return (hit is None) if self.gone else (hit is not None)


class PixelTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.pt = _point(rule, p.get("point"))
        self.rgb = _color(rule, p.get("color"))
        self.tol = _num(rule, p.get("tolerance", 20), 0, 255, "tolerance")
        self.neg = p.get("mode") == "is not this color"
        self.fire_at_start = not self.neg
        self.spot = self.pt

    def check(self):
        c = self.env.pixel(*self.pt)
        if c is None:
            return False
        same = all(abs(a - b) <= self.tol for a, b in zip(c, self.rgb))
        self.detail = "#%02X%02X%02X" % tuple(c)
        return not same if self.neg else same


class ColorTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.rgb = _color(rule, p.get("color"))
        self.box = _area(p.get("area"))
        self.tol = int(_num(rule, p.get("tolerance", 20), 0, 255, "tolerance"))

    def check(self):
        box = self.box or self.env.main_box()
        hit = self.env.find_color(self.env.grab(box), self.rgb, self.tol)
        if hit is not None:
            self.spot = (box["left"] + hit[0], box["top"] + hit[1])
            self.detail = f"at {self.spot[0]}x{self.spot[1]}"
        return hit is not None


class ChangeTrigger(Trigger):
    fire_at_start = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.box = _area(p.get("area"))
        self.need = _num(rule, p.get("percent", 2), 0.1, 100, "the percent") / 100
        self.last = None

    def check(self):
        box = self.box or self.env.main_box()
        small = self.env.small_grey(self.env.grab(box))
        last, self.last = self.last, small
        if last is None or last.shape != small.shape:
            return False
        part = self.env.changed_part(last, small)
        self.detail = f"{part * 100:.1f}% changed"
        if part >= self.need:
            self.spot = (box["left"] + box["width"] // 2, box["top"] + box["height"] // 2)
            return True
        return False


class LoudTrigger(Trigger):
    def __init__(self, rule, p, env, mic=False):
        super().__init__(rule, p, env)
        self.level = _num(rule, p.get("level", 20), 1, 100, "the level") / 100
        self.for_s = _num(rule, p.get("for_ms", 0) or 0, 0, 10000, "the time") / 1000
        self.meter = env.sound_meter(mic, rule)
        self.since = None

    def check(self):
        peak = self.meter.peak()
        now = clock.perf()
        self.detail = f"{peak * 100:.0f}%"
        if peak >= self.level:
            if self.since is None:
                self.since = now
            return now - self.since >= self.for_s
        self.since = None
        return False

    def close(self):
        self.meter.close()


class SoundMatchTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        if not p.get("sound"):
            raise RuleError(f'"{rule}": record the sound first.')
        self.need = _num(rule, p.get("similar", 80), 40, 99, "how similar") / 100
        self.listener = env.sound_listener(p["sound"], rule)

    def check(self):
        score = self.listener.best_since_last()
        self.detail = f"{score * 100:.0f}% similar"
        return score >= self.need

    def close(self):
        self.listener.close()


class WindowTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.text = str(p.get("title") or "").strip()
        if not self.text:
            raise RuleError(f'"{rule}": write a part of the window\'s title.')
        self.mode = p.get("mode", "opens")
        self.fire_at_start = self.mode in ("opens", "comes to the front")

    def check(self):
        if self.mode in ("opens", "closes"):
            there = self.env.window_exists(self.text)
            return there if self.mode == "opens" else not there
        front = self.text.lower() in self.env.active_title().lower()
        self.detail = self.env.active_title()[:60]
        return front if self.mode == "comes to the front" else not front


class IdleTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.secs = _num(rule, p.get("seconds", 300), 1, 86400, "the time")
        self.back = p.get("mode") == "you come back"
        self.was_idle = False
        self.fire_at_start = not self.back

    def check(self):
        idle = self.env.idle_seconds()
        self.detail = f"no input for {idle:.0f} s"
        if not self.back:
            return idle >= self.secs
        if idle >= self.secs:
            self.was_idle = True
            return False
        if self.was_idle:
            self.was_idle = False
            return True
        return False


class KeyTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        if not p.get("key"):
            raise RuleError(f'"{rule}": choose the key.')
        self.combo = env.watch_key(p["key"], rule)

    def check(self):
        return self.env.key_pressed(self.combo)


class TimeTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(p.get("at") or "").strip())
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise RuleError(f'"{rule}": the time must look like 07:30 or 18:05.')
        self.hm = (int(m.group(1)), int(m.group(2)))
        days = p.get("days")
        self.days = {int(d) for d in days} if isinstance(days, list) else set(range(7))
        if not self.days:
            raise RuleError(f'"{rule}": choose at least one day.')
        self.last_day = None

    def check(self):
        now = time.localtime(self.env.wall())
        key = (now.tm_year, now.tm_yday)
        if (now.tm_hour, now.tm_min) == self.hm and now.tm_wday in self.days and key != self.last_day:
            self.last_day = key
            return True
        return False


class EveryTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.gap = _num(rule, p.get("minutes", 5), 0.05, 10080, "the minutes") * 60
        self.next = clock.perf() + self.gap

    def check(self):
        now = clock.perf()
        if now >= self.next:
            self.next = max(self.next + self.gap, now)
            return True
        return False


class ProcessTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.name = str(p.get("name") or "").strip().lower()
        if not self.name:
            raise RuleError(f'"{rule}": write the program\'s name (like notepad.exe).')
        if not self.name.endswith(".exe") and "." not in self.name:
            self.name += ".exe"
        self.closes = p.get("mode") == "closes"
        self.fire_at_start = not self.closes

    def check(self):
        running = self.name in self.env.process_names()
        return not running if self.closes else running


class FileTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.folder = str(p.get("folder") or "").strip().strip('"')
        if not self.folder or not os.path.isdir(self.folder):
            raise RuleError(f'"{rule}": the folder does not exist: {self.folder or "(empty)"}')
        self.pattern = str(p.get("pattern") or "*").strip() or "*"
        self.changes = p.get("mode") == "appears or changes"
        self.seen = self._scan()

    def _scan(self) -> dict:
        out = {}
        try:
            with os.scandir(self.folder) as it:
                for e in it:
                    if e.is_file() and fnmatch.fnmatch(e.name.lower(), self.pattern.lower()) and \
                            not e.name.endswith((".crdownload", ".part", ".tmp")):
                        st = e.stat()
                        out[e.name] = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
        return out

    def check(self):
        now = self._scan()
        new = [n for n in now if n not in self.seen or (self.changes and now[n] != self.seen[n])]
        self.seen = now
        if new:
            self.detail = new[0] + (f" (+{len(new) - 1} more)" if len(new) > 1 else "")
        return bool(new)


class ClipboardTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.text = str(p.get("contains") or "")
        self.seq = env.clipboard_seq()

    def check(self):
        seq = self.env.clipboard_seq()
        if seq == self.seq:
            return False
        self.seq = seq
        if not self.text:
            return True
        clip = self.env.clipboard_text() or ""
        self.detail = clip[:40]
        return self.text.lower() in clip.lower()


class InternetTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.back = p.get("mode") == "comes back"
        self.fire_at_start = not self.back

    def check(self):
        online = self.env.online()
        return online if self.back else not online


class CpuTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.pct = _num(rule, p.get("percent", 90), 1, 100, "the percent")
        self.secs = _num(rule, p.get("seconds", 10), 1, 3600, "the time")
        self.since = None

    def check(self):
        use = self.env.cpu_percent()
        self.detail = f"CPU {use:.0f}%"
        now = clock.perf()
        if use >= self.pct:
            if self.since is None:
                self.since = now
            return now - self.since >= self.secs
        self.since = None
        return False


class BatteryTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.unplug = p.get("mode") == "the charger is unplugged"
        self.pct = _num(rule, p.get("percent", 20), 1, 99, "the percent")

    def check(self):
        b = self.env.battery()
        if b is None:
            return False
        pct, plugged = b
        self.detail = f"battery {pct}%" + (" (charging)" if plugged else "")
        return (not plugged) if self.unplug else (pct < self.pct and not plugged)


class AppTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.event = p.get("event", "a tool starts")
        self.tool = p.get("tool") or "any"
        self.queue = env.app_events(rule)

    def check(self):
        fired = False
        while self.queue:
            kind, tool = self.queue.pop(0)
            if kind == self.event and (self.tool in ("any", "", None) or tool in (None, self.tool)):
                fired = True
                self.detail = tool or ""
        return fired


TRIGGER_CLASSES = {"image": ImageTrigger, "pixel": PixelTrigger, "color": ColorTrigger, "change": ChangeTrigger,
                   "loud": LoudTrigger, "mic": lambda r, p, e: LoudTrigger(r, p, e, mic=True),
                   "sound_match": SoundMatchTrigger, "window": WindowTrigger, "idle": IdleTrigger, "key": KeyTrigger,
                   "time": TimeTrigger, "every": EveryTrigger, "process": ProcessTrigger, "file": FileTrigger,
                   "clipboard": ClipboardTrigger, "internet": InternetTrigger, "cpu": CpuTrigger,
                   "battery": BatteryTrigger, "app": AppTrigger}


# ================================================================== rules
class Rule:
    def __init__(self, cfg: dict, env):
        self.name = str(cfg.get("name") or "Detector").strip()[:40] or "Detector"
        kind = cfg.get("trigger", {}).get("type")
        if kind not in TRIGGER_CLASSES:
            raise RuleError(f'"{self.name}": choose what to watch for.')
        self.kind = kind
        spec = TRIGGERS[kind]
        self.every = _num(self.name, cfg.get("every") or spec["every"], 10, 3_600_000, "the check time") / 1000
        self.cooldown = _num(self.name, cfg.get("cooldown", 1) or 0, 0, 86400, "the cooldown")
        self.repeat = cfg.get("repeat") == "again and again while it is true"
        self.max_times = int(_num(self.name, cfg.get("max_times", 0) or 0, 0, 1_000_000, "the number of times"))
        self.actions = [a for a in (cfg.get("actions") or []) if isinstance(a, dict) and a.get("type") in ACTIONS][:MAX_ACTIONS]
        if not self.actions:
            raise RuleError(f'"{self.name}": add at least one thing to do.')
        for a in self.actions:
            env.check_action(a, self.name)
        self.trigger = TRIGGER_CLASSES[kind](self.name, cfg.get("trigger") or {}, env)
        self.next = clock.perf()
        self.last = None            # the state at the last check (None = not checked yet)
        self.fired_at = -1e9
        self.times = 0

    def due_check(self, now: float) -> bool:
        """Checks the trigger; True if the actions should run now."""
        self.next = now + self.every
        t = self.trigger
        cond = bool(t.check())
        last, self.last = self.last, cond
        if not cond:
            return False
        if t.state:
            if last is None and not t.fire_at_start:
                return False
            if last and not self.repeat:
                return False
        if now - self.fired_at < self.cooldown:
            return False
        return True


def check_rules(rule_cfgs, env) -> None:
    """Builds every rule once (with `env` in its checking mode: nothing is opened) and closes
    it again: a detector set up wrong is told BEFORE the start. Raises RuleError."""
    for rc in rule_cfgs:
        rule = Rule(rc, env)
        try:
            rule.trigger.close()
        except Exception:
            pass


def run_detector(cfg: dict, stop, io, report, env) -> dict:
    """cfg: {"rules": [rule configs that are on]}. Runs until stopped (or until every rule is done)."""
    rules = []
    try:
        for rc in cfg["rules"]:
            rules.append(Rule(rc, env))
        if not rules:
            raise RuleError("Turn on at least one detector.")
        env.started(rules)
        fired = 0
        report.progress(watching=len(rules), fired=0)
        while not stop.is_set() and rules:
            now = clock.perf()
            rule = min(rules, key=lambda r: r.next)
            if rule.next > now:
                if clock.wait_or_stop(stop, min(rule.next - now, 0.5)):
                    break
                continue
            try:
                hit = rule.due_check(now)
            except RuleError:
                raise
            except Exception as exc:          # one rule's problem is logged, the others go on
                report.log(0, f"  {time.strftime('%H:%M:%S')}  {rule.name}: could not check ({exc})")   # (indented: not a fire)
                rule.next = clock.perf() + max(rule.every, 2.0)
                continue
            if not hit:
                continue
            rule.fired_at = clock.perf()
            rule.times += 1
            fired += 1
            detail = f" ({rule.trigger.detail})" if rule.trigger.detail else ""
            report.log(0, f"{time.strftime('%H:%M:%S')}  {rule.name}{detail}")
            result = env.run_actions(rule, io, stop, report)
            report.progress(watching=len(rules), fired=fired, last=rule.name)
            report.pump(force=True)
            if result == "stop_all_rules":
                break
            if result == "stop_rule" or (rule.max_times and rule.times >= rule.max_times):
                rule.trigger.close()
                rules.remove(rule)
                if rules:
                    report.log(0, f"  {time.strftime('%H:%M:%S')}  {rule.name} is done.")
        return {"fired": fired}
    finally:
        for r in rules:
            try:
                r.trigger.close()
            except Exception:
                pass
        env.finished()
        try:
            io.release_all()
        except Exception:
            pass


# keep the names used by the page in one place
def schema() -> dict:
    return {"triggers": TRIGGERS, "actions": ACTIONS,
            "groups": ["Screen", "Sound", "Windows", "You", "Time", "Computer", "This app"]}

