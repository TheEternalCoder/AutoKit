"""Detector: "when this happens, do that".

Each detector (a "rule") has one trigger (something to watch for) and a list of actions.
The engine checks every rule at its own pace (a picture every 250 ms, the internet every
5 s ...) on one thread, so it costs only what the rules need.

State triggers (a picture is on the screen, a window is open, the computer is idle ...)
fire when their state BECOMES true - or, if the rule says so, again and again while it
stays true (with the rule's cooldown between). Event triggers (a key, a new file, the
clipboard, a clock time ...) fire once per event.

The actions of a detector run on a thread of their own, so a long one (a Wait, a macro)
never holds up the other detectors. While its actions run, a detector does not look.
The detectors can be changed while the engine runs (LiveRules): the ones that stay the
same just go on.

Everything outside this file (the screen, sounds, windows, the tools, the stopwatch) comes
through `env` (see webapp/detectorenv.py), so the engine is tested with fakes.
"""
from __future__ import annotations

import copy
import datetime
import fnmatch
import os
import queue
import re
import threading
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
                        F("mode", "Fire when", "choice", "you are away", options=["you are away", "you come back"]),
                        F("own", "AutoKit's own clicks and keys", "choice", "do not count", options=["do not count", "count as yours"])]},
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
    "discord": {"name": "Send a Discord message", "fields": [
        F("text", "Message", "text", "{rule}"),
        F("shot", "With a picture of", "choice", "the screen", options=["nothing", "the screen", "the window in front"]),
        F("link", "Discord link", "discord_link")]},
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

    def look(self) -> dict:
        """For the Test button: what it sees right now, in words.
        {"yes": would it fire (None = cannot be said), "text": ..., "box": [x, y, w, h] or None}"""
        return {"yes": None, "text": "", "box": None}

    def close(self) -> None:
        pass


def _seen(yes, text: str, box=None) -> dict:
    return {"yes": yes, "text": text, "box": box}


def _pct(value) -> str:
    return f"{value * 100:.0f}%"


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

    def look(self):
        box = self.box or self.env.main_box()
        shot = self.env.grab(box)
        hit = self.env.find_image(shot, self.variants, self.acc)
        near = hit or self.env.find_image(shot, self.variants, 0.3)
        place = None
        if near is not None:
            w, h = near[3], near[4]
            place = [box["left"] + near[0] - w // 2, box["top"] + near[1] - h // 2, w, h]
        if hit is not None:
            return _seen(not self.gone, f"The picture is there now, at {box['left'] + hit[0]}x{box['top'] + hit[1]} "
                                        f"({_pct(hit[2])} the same).", place)
        text = "The picture is not there now."
        if near is not None:
            text += f" The spot that looks most like it is {_pct(near[2])} the same, and your Accuracy is {_pct(self.acc)}."
        return _seen(self.gone, text, None if self.gone else place)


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

    def look(self):
        box = [self.pt[0] - 9, self.pt[1] - 9, 19, 19]
        c = self.env.pixel(*self.pt)
        if c is None:
            return _seen(False, "This point is not on a screen, so its color cannot be read.")
        off = max(abs(a - b) for a, b in zip(c, self.rgb))
        same = off <= self.tol
        text = f"The pixel is #{c[0]:02X}{c[1]:02X}{c[2]:02X} now: " + (
            "that is your color." if same else f"not your color. It differs by {off:.0f}, and your Tolerance is {self.tol:g}.")
        return _seen(not same if self.neg else same, text, box)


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

    def look(self):
        box = self.box or self.env.main_box()
        shot = self.env.grab(box)
        hit = self.env.find_color(shot, self.rgb, self.tol)
        if hit is not None:
            x, y = box["left"] + hit[0], box["top"] + hit[1]
            return _seen(True, f"The color is there now, at {x}x{y}.", [x - 12, y - 12, 25, 25])
        near = self.env.closest_color(shot, self.rgb)
        if near is None:
            return _seen(False, "The color is not there now.")
        x, y, (r, g, b), off = near
        x, y = box["left"] + x, box["top"] + y
        return _seen(False, f"The color is not there now. The closest one is #{r:02X}{g:02X}{b:02X}, at {x}x{y}: it differs "
                            f"by {off}, and your Tolerance is {self.tol}.", [x - 12, y - 12, 25, 25])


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

    def look(self):
        box = self.box or self.env.main_box()
        most, last = 0.0, self.env.small_grey(self.env.grab(box))
        for _ in range(10):
            if clock.wait_or_stop(self.env.stop, 0.2):
                break
            now = self.env.small_grey(self.env.grab(box))
            most, last = max(most, self.env.changed_part(last, now)), now
        return _seen(most >= self.need, f"In the last 2 seconds at most {most * 100:.1f}% of it changed at once. "
                                        f"It fires from {self.need * 100:g}%.",
                     [box["left"], box["top"], box["width"], box["height"]] if self.box else None)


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

    def look(self):
        most, end = 0.0, clock.perf() + 2.0
        while clock.perf() < end and not clock.wait_or_stop(self.env.stop, 0.05):
            most = max(most, self.meter.peak())
        return _seen(most >= self.level, f"The loudest sound of the last 2 seconds was {_pct(most)}. "
                                         f"It fires above {_pct(self.level)}.")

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

    def look(self):
        best, end = 0.0, clock.perf() + 5.0
        while clock.perf() < end and best < self.need and not clock.wait_or_stop(self.env.stop, 0.1):
            best = max(best, self.listener.best_since_last())
        return _seen(best >= self.need, f"The most similar sound it heard was {_pct(best)} similar. "
                                        f"It fires from {_pct(self.need)}. (Play the sound while the test runs.)")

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

    def look(self):
        title = self.env.active_title() or "(no title)"
        if self.mode in ("opens", "closes"):
            there = self.env.window_exists(self.text)
            return _seen(there == (self.mode == "opens"),
                         f'A window with "{self.text}" in its title is open now.' if there else
                         f'No open window has "{self.text}" in its title. The window in front is "{title[:60]}".')
        front = self.text.lower() in title.lower()
        return _seen(front == (self.mode == "comes to the front"), f'The window in front is "{title[:60]}" now: '
                     + ("yes, that is it." if front else f'its title does not have "{self.text}".'))


class IdleTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.secs = _num(rule, p.get("seconds", 300), 1, 86400, "the time")
        self.back = p.get("mode") == "you come back"
        # (a detector made before version 2.1 has no "own": there they counted, so a detector
        # "away for 5 minutes: press a key" pressed it every 5 minutes. It still does.)
        self.own = not self.back and p.get("own", "count as yours") == "count as yours"
        self.was_idle = False
        self.fire_at_start = not self.back

    def check(self):
        idle = self.env.idle_seconds(self.own)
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

    def look(self):
        return _seen(None, f"The last input was {self.env.idle_seconds(self.own):.0f} s ago"
                     + ("" if self.own else " (AutoKit's own clicks do not count)") + ". "
                     + (f"It fires when you come back after {self.secs:g} s." if self.back else f"It fires after {self.secs:g} s."))


class KeyTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        if not p.get("key"):
            raise RuleError(f'"{rule}": choose the key.')
        self.watch = env.watch_key(p["key"], rule)

    def check(self):
        return self.env.key_pressed(self.watch)

    def look(self):
        end = clock.perf() + 6.0
        while clock.perf() < end and not clock.wait_or_stop(self.env.stop, 0.03):
            if self.env.key_pressed(self.watch):
                return _seen(True, "It saw your key.")
        return _seen(False, "The key was not pressed in 6 seconds.")

    def close(self):
        self.env.unwatch_key(self.watch)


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

    def look(self):
        now = datetime.datetime.fromtimestamp(self.env.wall())
        for ahead in range(8):
            day = (now + datetime.timedelta(days=ahead)).replace(hour=self.hm[0], minute=self.hm[1], second=0, microsecond=0)
            if day > now and day.weekday() in self.days:
                name = {0: "today", 1: "tomorrow"}.get(ahead) or "on " + ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                                                          "Saturday", "Sunday")[day.weekday()]
                return _seen(None, f"It is {now:%H:%M} now. It fires next {name} at {day:%H:%M}.")
        return _seen(None, f"It is {now:%H:%M} now.")


class EveryTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.gap = _num(rule, p.get("minutes", 5), 0.05, 10080, "the minutes") * 60
        self.next = clock.perf() + self.gap

    def check(self):
        now = clock.perf()
        if now >= self.next:
            self.next += self.gap
            if self.next <= now:                   # a time was missed (the computer slept): not two at once
                self.next = now + self.gap
            return True
        return False

    def look(self):
        return _seen(None, f"It fires every {self.gap / 60:g} minutes, counted from the start of the Detector.")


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

    def look(self):
        names = self.env.process_names()
        running = self.name in names
        text = f"{self.name} is running now." if running else f"{self.name} is not running now."
        if not running:
            stem = self.name.rsplit(".", 1)[0]
            near = sorted((n for n in names if stem and (stem in n or (len(n) > 7 and n.rsplit(".", 1)[0] in stem))), key=len)[:3]
            if near:
                text += " These programs are: " + ", ".join(near) + "."
        return _seen(running != self.closes, text)


class FileTrigger(Trigger):
    state = False

    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.folder = os.path.expandvars(os.path.expanduser(str(p.get("folder") or "").strip().strip('"')))   # (~ = your user folder)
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

    def look(self):
        n = len(self._scan())
        return _seen(None, f"The folder has {n} file{'s' if n != 1 else ''} like {self.pattern} now. It fires when "
                     + ("one appears or changes." if self.changes else "a new one appears."))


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

    def look(self):
        if not self.text:
            return _seen(None, "It fires when you copy something.")
        has = self.text.lower() in (self.env.clipboard_text() or "").lower()
        return _seen(None, f'What you copied last {"has" if has else "does not have"} "{self.text}" in it. '
                           "It fires when you copy something that has it.")


class InternetTrigger(Trigger):
    def __init__(self, rule, p, env):
        super().__init__(rule, p, env)
        self.back = p.get("mode") == "comes back"
        self.fire_at_start = not self.back

    def check(self):
        online = self.env.online()
        return online if self.back else not online

    def look(self):
        online = self.env.online_now()
        return _seen(online == self.back, "The internet works now." if online else "There is no internet now.")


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

    def look(self):
        self.env.cpu_percent()
        clock.wait_or_stop(self.env.stop, 1.0)
        use = self.env.cpu_percent()
        return _seen(None, f"The processor is {use:.0f}% busy now. It fires at {self.pct:g}% for {self.secs:g} s.")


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

    def look(self):
        b = self.env.battery()
        if b is None:
            return _seen(False, "This computer has no battery, so this detector never fires.")
        return _seen(self.check(), f"The battery has {b[0]}% and the charger is {'plugged in' if b[1] else 'not plugged in'}.")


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

    def look(self):
        return _seen(None, f"It fires when {self.event} in AutoKit.")

    def close(self):
        self.env.drop_app_events(self.queue)


TRIGGER_CLASSES = {"image": ImageTrigger, "pixel": PixelTrigger, "color": ColorTrigger, "change": ChangeTrigger,
                   "loud": LoudTrigger, "mic": lambda r, p, e: LoudTrigger(r, p, e, mic=True),
                   "sound_match": SoundMatchTrigger, "window": WindowTrigger, "idle": IdleTrigger, "key": KeyTrigger,
                   "time": TimeTrigger, "every": EveryTrigger, "process": ProcessTrigger, "file": FileTrigger,
                   "clipboard": ClipboardTrigger, "internet": InternetTrigger, "cpu": CpuTrigger,
                   "battery": BatteryTrigger, "app": AppTrigger}


# ================================================================== rules
class Rule:
    """One detector that is on. `old`: the same detector before a small change (see
    run_detector): when it watches for the same thing, it goes on where the old one was."""

    def __init__(self, cfg: dict, env, old: "Rule | None" = None):
        self.cfg = copy.deepcopy(cfg)
        self.id = cfg.get("id")
        self.name = str(cfg.get("name") or "Detector").strip()[:40] or "Detector"
        kind = (cfg.get("trigger") or {}).get("type")
        if kind not in TRIGGER_CLASSES:
            raise RuleError(f'"{self.name}": choose what to watch for.')
        self.kind = kind
        spec = TRIGGERS[kind]
        self.every = _num(self.name, cfg.get("every") or spec["every"], 10, 3_600_000, "the check time") / 1000
        self.cooldown = _num(self.name, cfg.get("cooldown", 1) or 0, 0, 86400, "the cooldown")
        self.repeat = cfg.get("repeat") == "again and again while it is true"
        self.max_times = int(_num(self.name, cfg.get("max_times", 0) or 0, 0, 1_000_000, "the number of times"))
        self.only = str(cfg.get("only") or "").strip().lower()      # works only while this window is in front
        self.actions = [a for a in (cfg.get("actions") or []) if isinstance(a, dict) and a.get("type") in ACTIONS][:MAX_ACTIONS]
        if not self.actions:
            raise RuleError(f'"{self.name}": add at least one thing to do.')
        for a in self.actions:
            env.check_action(a, self.name)
        self.last = None            # the state at the last check (None = not checked yet)
        self.fired_at = -1e9
        self.times = 0
        self.next = clock.perf()
        if old is not None and old.cfg.get("trigger") == cfg.get("trigger"):
            self.trigger, old.trigger = old.trigger, None
            self.trigger.rule = self.name
            self.last, self.fired_at, self.times, self.next = old.last, old.fired_at, old.times, old.next
        else:
            self.trigger = TRIGGER_CLASSES[kind](self.name, cfg.get("trigger") or {}, env)
        self.busy = False           # its actions are running (on their own thread)
        self.stop = None            # ... this ends them
        self.thread = None
        self.io = None

    def due_check(self, now: float, env=None) -> bool:
        """Checks the trigger; True if the actions should run now."""
        self.next = now + self.every
        t = self.trigger
        if self.only and env is not None and not env.in_front(self.only):
            if t.state:
                self.last = None    # when the window is back, it starts to look as if it was new
            else:
                t.check()           # what happens meanwhile does not count later
            return False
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
            if t.state and not last:
                self.last = last    # too soon after the last time: it fires when the cooldown is over (if still true)
            return False
        return True

    def close(self) -> None:
        if self.stop is not None:
            self.stop.set()         # its actions end too
        if self.trigger is not None:
            try:
                self.trigger.close()
            except Exception:
                pass


class LiveRules:
    """The page (or a macro) changed the detectors while they run: the engine picks it up."""

    def __init__(self):
        self._box: queue.SimpleQueue = queue.SimpleQueue()

    def put(self, rule_cfgs: list) -> None:
        self._box.put(copy.deepcopy(rule_cfgs))

    def take(self):
        """The newest list, or None when nothing changed."""
        out = None
        while True:
            try:
                out = self._box.get_nowait()
            except queue.Empty:
                return out


def check_rules(rule_cfgs, env) -> None:
    """Builds every rule once (with `env` in its checking mode: nothing is opened) and closes
    it again: a detector set up wrong is told BEFORE the start. Raises RuleError."""
    for rc in rule_cfgs:
        Rule(rc, env).close()


def look_once(rule_cfg: dict, env) -> dict:
    """The Test button: what does this detector see right now? (Its actions do not run.)"""
    rule = Rule(dict(rule_cfg, actions=rule_cfg.get("actions") or [{"type": "wait", "ms": 1}]), env)
    try:
        env.rules_changed([rule])
        out = rule.trigger.look()
        if rule.only:
            front = env.in_front(rule.only)
            out["text"] += (f' It only works while "{rule_cfg["only"].strip()}" is in front'
                            + (" (it is)." if front else f' (now it is "{(env.active_title() or "")[:40]}").'))
        return out
    finally:
        rule.close()
        env.finished()


def run_detector(cfg: dict, stop, io, report, env) -> dict:
    """cfg: {"rules": [rule configs that are on], "live": LiveRules or None}. Runs until
    stopped (or until every rule is done)."""
    live = cfg.get("live")
    rules: list = []                 # the detectors that watch
    done: list = []                  # ... and the configs of those that are finished
    over: queue.SimpleQueue = queue.SimpleQueue()      # (rule, what its actions gave back)
    ended = clock.LinkedStop(stop)   # the end of this run (Esc, Stop, "all detectors")
    fired = 0
    problem = ""

    def act(rule):
        result = None
        try:
            result = env.run_actions(rule, rule.io, rule.stop, report)
        except Exception as exc:
            report.log(0, f"           {rule.name}: {exc}")
        finally:
            over.put((rule, result))

    def change(cfgs):
        """New settings while it runs: keep what stayed the same, (re)make the rest."""
        nonlocal rules, done, problem
        left, keep, problem = list(rules), [], ""
        done = [d for d in done if d in cfgs]
        for rc in cfgs:
            if rc in done:
                continue
            rule = next((r for r in left if r.cfg == rc), None)
            if rule is None:
                old = next((r for r in left if r.id and r.id == rc.get("id")), None)
                try:
                    rule = Rule(rc, env, old)
                except RuleError as exc:             # half filled in: not used until it is complete
                    problem = problem or str(exc)
                    continue
                if old is not None:
                    left.remove(old)
                    old.close()
            else:
                left.remove(rule)
            keep.append(rule)
        for r in left:
            r.close()
        rules = keep
        env.rules_changed(rules)

    def tell(force=False, **more):
        report.progress(watching=len(rules), fired=fired, problem=problem, **more)
        if force:
            report.pump(force=True)

    try:
        for rc in cfg["rules"]:
            rules.append(Rule(rc, env))
        if not rules:
            raise RuleError("Turn on at least one detector.")
        env.rules_changed(rules)
        tell()
        all_over = False
        while not stop.is_set() and not all_over and (rules or problem):
            cfgs = live.take() if live is not None else None
            if cfgs is not None:
                change(cfgs)
                tell()
                continue
            while True:                              # detectors whose actions have ended
                try:
                    rule, result = over.get_nowait()
                except queue.Empty:
                    break
                rule.busy = False
                if result == "stop_all_rules":
                    all_over = True
                elif rule in rules and (result == "stop_rule" or (rule.max_times and rule.times >= rule.max_times)):
                    rules.remove(rule)
                    done.append(rule.cfg)
                    rule.close()
                    tell()
                    if rules:
                        report.log(0, f"  {time.strftime('%H:%M:%S')}  {rule.name} is done.")
            if all_over or not (rules or problem):
                continue
            now = clock.perf()
            free = [r for r in rules if not r.busy]
            rule = min(free, key=lambda r: r.next, default=None)
            if rule is None or rule.next > now:
                report.pump()                        # what the actions wrote in the log meanwhile
                wait = min(rule.next - now, 0.3) if rule is not None else 0.3
                if clock.wait_or_stop(stop, min(wait, 0.015) if len(free) < len(rules) else wait):
                    break
                continue
            try:
                hit = rule.due_check(now, env)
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
            env.count(rule.name)
            detail = f" ({rule.trigger.detail})" if rule.trigger.detail else ""
            report.log(0, f"{time.strftime('%H:%M:%S')}  {rule.name}{detail}")
            tell(force=True, last=rule.name)
            rule.busy, rule.stop = True, clock.LinkedStop(ended)
            rule.io = rule.io or env.new_io(io)
            rule.thread = threading.Thread(target=act, args=(rule,), name=f"detector-{rule.name}", daemon=True)
            rule.thread.start()
        return {"fired": fired}
    finally:
        ended.set()
        for r in rules:
            r.close()
        end = clock.perf() + 2.0
        for r in rules:
            if r.thread is not None:
                r.thread.join(max(0.0, end - clock.perf()))     # its actions let go of their keys
        env.finished()
        for one in [io] + [r.io for r in rules if r.io is not None]:
            try:
                one.release_all()
            except Exception:
                pass


# keep the names used by the page in one place
def schema() -> dict:
    return {"triggers": TRIGGERS, "actions": ACTIONS,
            "groups": ["Screen", "Sound", "Windows", "You", "Time", "Computer", "This app"]}
