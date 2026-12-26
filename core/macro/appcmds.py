"""Stage 11: macro commands for the Timing page (stopwatch, timer, flash, overlays) and the
Detector page (start / stop it, switch detectors, and its checks right inside a macro:
the sound, idle time, programs, a changing area, new files, keys held down ...).

The commands talk to `rt.app`, the app link of the run (webapp/macrolink.py). It is given
to every macro run by the app; tests give a fake one. In test mode actions are only
written in the Log (TestApp); questions ("how loud is it now?") are answered for real.
"""
from __future__ import annotations

from .values import MacroError

CHECK_MS = {"timer": 20, "sound": 30, "match": 100, "change": 100, "file": 500, "key": 10}


def _app(rt, cmd: str):
    app = getattr(rt, "app", None)
    if app is None:
        raise MacroError(rt.line, f"{cmd} works in the app's window only (not here).")
    return app


def _wait_for(rt, timeout_ms, every_ms, test):
    """Checks test() every every_ms until it gives back something true (that is returned) or
    the timeout passes (false). Timeout 0 = no limit. Stop and Pause work while waiting."""
    deadline = rt.now() + timeout_ms / 1000.0 if timeout_ms > 0 else None
    while True:
        got = test()
        if got:
            return got
        if deadline is not None and rt.now() >= deadline:
            return False
        left = every_ms if deadline is None else min(every_ms, max(1.0, (deadline - rt.now()) * 1000))
        rt.wait(left)


def _online(rt, a) -> bool:
    app = _app(rt, "Online")
    while True:                    # the first answer takes a moment (without internet a few seconds)
        online = app.online()
        if online is not None:
            return bool(online)
        rt.wait(20)


def _name(rt, text, cmd: str, what: str) -> str:
    text = str(text).strip()
    if not text:
        raise MacroError(rt.line, f"{cmd}: write the {what}'s name in quotes.")
    return text


# ----------------------------------------------------------------------------- the Timing page
def _stopwatch(do):
    def run(rt, a):
        _app(rt, "Stopwatch" + do.title()).stopwatch(do)
    return run


def _timer_start(rt, a):
    app = _app(rt, "TimerStart")
    ms = a["time"]
    if ms and ms < 1000:
        raise MacroError(rt.line, "TimerStart: the timer counts from 1 second (1s) up.")
    if ms > 100 * 3600 * 1000:
        raise MacroError(rt.line, "TimerStart: 100 hours at most.")
    ok, message = app.timer("start", ms or None)
    if not ok:
        raise MacroError(rt.line, f"TimerStart: {message}")


def _wait_for_timer(rt, a):
    app = _app(rt, "WaitForTimer")
    if not app.timer_running():
        return False                               # nothing to wait for
    ends = app.timer_ends()
    return bool(_wait_for(rt, a["timeout"], CHECK_MS["timer"], lambda: app.timer_ends() > ends))


def _flash(rt, a):
    ms = a["time"]
    if not 300 <= ms <= 60000:
        raise MacroError(rt.line, "Flash: the time is from 300 ms to 1 minute (60s).")
    _app(rt, "Flash").flash(str(a["text"]), int(ms))


def _overlay(on):
    cmd = "ShowOverlay" if on else "HideOverlay"

    def run(rt, a):
        name = _name(rt, a["name"], cmd, "overlay")
        found = _app(rt, cmd).overlay(name, on)
        if found is None:
            raise MacroError(rt.line, f'{cmd}: there is no overlay named "{name}" (Timing page > Screen overlays).')
        return True
    return run


# ----------------------------------------------------------------------------- the Detector page
def _detector(do):
    cmd = "DetectorStart" if do == "start" else "DetectorStop"

    def run(rt, a):
        ok, message = _app(rt, cmd).detector(do)
        if not ok:
            raise MacroError(rt.line, f"{cmd}: {message}")
    return run


def _detector_rule(on):
    cmd = "DetectorOn" if on else "DetectorOff"

    def run(rt, a):
        name = _name(rt, a["name"], cmd, "detector")
        if not _app(rt, cmd).detector_rule(name, on):
            raise MacroError(rt.line, f'{cmd}: there is no detector named "{name}" (Detector page).')
        return True
    return run


def _detector_fired(rt, a):
    return _app(rt, "DetectorFired").detector_fired(str(a["name"]).strip())


def _level(rt, value, cmd):
    if not 0 <= value <= 100:
        raise MacroError(rt.line, f"{cmd}: the level is a percent from 0 to 100.")
    return value


def _loudness(rt, app, cmd) -> float:
    try:
        return app.sound_level()
    except Exception as exc:          # not Windows, no speakers ...
        raise MacroError(rt.line, f"{cmd}: {exc}") from None


def _sound_level(rt, a):
    return round(_loudness(rt, _app(rt, "SoundLevel"), "SoundLevel"), 1)


def _wait_for_sound(rt, a):
    app = _app(rt, "WaitForSound")
    level = _level(rt, a["level"], "WaitForSound")
    return bool(_wait_for(rt, a["timeout"], CHECK_MS["sound"], lambda: _loudness(rt, app, "WaitForSound") >= level))


def _wait_for_recorded(rt, a):
    app = _app(rt, "WaitForRecordedSound")
    name = _name(rt, a["sound"], "WaitForRecordedSound", "recorded sound")
    similar = _level(rt, a["similar"], "WaitForRecordedSound") / 100.0
    try:
        listener = app.sound_listener(name)
    except Exception as exc:          # not recorded yet, no "soundcard" library ...
        raise MacroError(rt.line, f"WaitForRecordedSound: {exc}") from None

    def heard():
        try:
            return listener.best_since_last()
        except Exception as exc:      # the headphones were unplugged ...
            raise MacroError(rt.line, f"WaitForRecordedSound: {exc}") from None
    heard()                           # only what plays from now on counts
    return bool(_wait_for(rt, a["timeout"], CHECK_MS["match"], lambda: heard() >= similar))


def _wait_for_change(rt, a):
    from . import screen as scr
    pct = a["percent"]
    if not 0 < pct <= 100:
        raise MacroError(rt.line, "WaitForChange: percent is from 0.1 to 100 (how much of the area must change).")
    box = scr._box(rt, a["from"], a["to"], "WaitForChange")
    try:
        import cv2
        import numpy as np
    except ImportError:
        raise MacroError(rt.line, scr.NEEDS_LIBS) from None

    def grey():
        shot = rt.screen_io.grab(box)
        h, w = shot.shape[:2]
        scale = min(1.0, 200.0 / max(w, h))
        small = cv2.resize(shot, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    first = grey()
    return bool(_wait_for(rt, a["timeout"], CHECK_MS["change"],
                          lambda: float(np.count_nonzero(cv2.absdiff(first, grey()) > 24)) * 100 / first.size >= pct))


def _wait_for_file(rt, a):
    import fnmatch
    import os
    folder = os.path.expandvars(os.path.expanduser(str(a["folder"]).strip()))
    if not folder or not os.path.isdir(folder):
        raise MacroError(rt.line, f'WaitForFile: the folder "{a["folder"]}" does not exist.')
    pattern = str(a["pattern"]).strip() or "*"
    partial = (".crdownload", ".part", ".tmp", ".download", ".partial")

    def names():
        try:
            return {e.name for e in os.scandir(folder) if e.is_file()}
        except OSError:
            return set()
    before = names()

    def new():
        for n in sorted(names() - before):
            if fnmatch.fnmatch(n.lower(), pattern.lower()) and not n.lower().endswith(partial):
                return n
        return None
    return _wait_for(rt, a["timeout"], CHECK_MS["file"], new)


def _is_key_down(rt, a):
    return bool(_app(rt, "IsKeyDown").key_down(a["key"]))


def _wait_for_key(rt, a):
    app = _app(rt, "WaitForKey")
    key = a["key"]
    # the keyboard hook tells about every press, even a tap shorter than one check;
    # looking at the keys now and then (a new press: up first, then down) is the backup
    mark = app.key_mark() if hasattr(app, "key_mark") else None
    down = [app.key_down(key)]

    def pressed():
        if mark is not None and app.key_pressed_since(mark, key):
            return True
        now = app.key_down(key)
        hit = now and not down[0]
        down[0] = now
        return hit
    return bool(_wait_for(rt, a["timeout"], CHECK_MS["key"], pressed))


def _program_running(rt, a):
    name = _name(rt, a["name"], "ProgramRunning", "program").lower()
    if "." not in name:
        name += ".exe"
    return name in _app(rt, "ProgramRunning").process_names()


def _battery(rt, a):
    info = _app(rt, "Battery").battery()
    return -1 if not info else info[0]


def commands(Command, P, SCREEN_END, SCREEN_START):
    """The Stage 11 commands, in the same table as all the others (commands.py)."""
    t = "Timing"
    d = "Detector"
    return [
        # the Timing page --------------------------------------------------------------------
        Command("StopwatchStart", [], "Start the stopwatch of the Timing page (or let it go on after a pause).",
                "StopwatchStart()", _stopwatch("start"), t),
        Command("StopwatchPause", [], "Pause the stopwatch.", "StopwatchPause()", _stopwatch("pause"), t),
        Command("StopwatchLap", [], "Write a lap (a split time) on the stopwatch.", "StopwatchLap()", _stopwatch("lap"), t),
        Command("StopwatchReset", [], "Stop the stopwatch and set it back to 0 (the time is kept in its history).",
                "StopwatchReset()", _stopwatch("reset"), t),
        Command("StopwatchTime", [], "Gives back the stopwatch's time in ms.",
                'Log("Time:", StopwatchTime())', lambda rt, a: round(_app(rt, "StopwatchTime").stopwatch_ms()), t,
                returns="number"),
        Command("TimerStart", [P("time", "time", 0)],
                "Start the timer of the Timing page (or let it go on after a pause). With a time, the timer is "
                "set to it and starts from there. When it ends it does what the Timing page says (sound, flash ...).",
                "TimerStart(5m)", _timer_start, t),
        Command("TimerPause", [], "Pause the timer.", "TimerPause()",
                lambda rt, a: _app(rt, "TimerPause").timer("pause", None), t),
        Command("TimerReset", [], "Stop the timer and set it back to its full time.", "TimerReset()",
                lambda rt, a: _app(rt, "TimerReset").timer("reset", None), t),
        Command("TimerLeft", [], "Gives back the time left on the timer in ms.", "Log(TimerLeft())",
                lambda rt, a: round(_app(rt, "TimerLeft").timer_left()), t, returns="number"),
        Command("WaitForTimer", [P("timeout", "time", 0)],
                "Wait until the timer ends. Gives back true, or false if the timeout (ms) passed first or the "
                "timer is not running. Timeout 0 = no limit.",
                "Done = WaitForTimer(10m)", _wait_for_timer, t, returns="bool", waits=True),
        Command("Flash", [P("text", "text"), P("time", "time", 3000)],
                "Show a big message in the middle of the screen, over games too, for a while (ms).",
                'Flash("Boss is here!", 2000)', _flash, t),
        Command("ShowOverlay", [P("name", "text")],
                "Turn on a screen overlay of the Timing page, by its name.", 'ShowOverlay("Overlay 1")',
                _overlay(True), t),
        Command("HideOverlay", [P("name", "text")], "Turn off a screen overlay, by its name.",
                'HideOverlay("Overlay 1")', _overlay(False), t),
        # the Detector page ------------------------------------------------------------------
        Command("DetectorStart", [], "Start the Detector (like F11) with the detectors that are on. If it "
                "cannot start (no detector is on ...), the macro stops with the reason.", "DetectorStart()",
                _detector("start"), d),
        Command("DetectorStop", [], "Stop the Detector.", "DetectorStop()", _detector("stop"), d),
        Command("DetectorOn", [P("name", "text")],
                "Switch on one detector, by its name. If the Detector is watching, it goes on with the change.",
                'DetectorOn("Low health")', _detector_rule(True), d),
        Command("DetectorOff", [P("name", "text")], "Switch off one detector, by its name.",
                'DetectorOff("Low health")', _detector_rule(False), d),
        Command("DetectorFired", [P("name", "text", "")],
                "Gives back how many times a detector fired since the Detector started (no name = all of them).",
                'Bites = DetectorFired("Fish bite")', _detector_fired, d, returns="number"),
        Command("SoundLevel", [], "Gives back how loud the computer's sound is right now: 0 to 100 (%).",
                "Loud = SoundLevel() > 30", _sound_level, d, returns="number"),
        Command("WaitForSound", [P("level", "number", 10), P("timeout", "time", 0)],
                "Wait until the computer plays a sound louder than level (%). Gives back true, or false if the "
                "timeout (ms) passed first. Timeout 0 = no limit.",
                "WaitForSound(20, 10s)", _wait_for_sound, d, returns="bool", waits=True),
        Command("WaitForRecordedSound", [P("sound", "text"), P("similar", "number", 80), P("timeout", "time", 0)],
                "Wait until a sound you recorded on the Detector page plays again (louder or quieter). similar: "
                "how alike it must be, in %. Gives back true, or false if the timeout passed. Needs: pip install soundcard.",
                'WaitForRecordedSound("Fish bite", 80, 1m)', _wait_for_recorded, d, returns="bool", waits=True),
        Command("IdleTime", [], "Gives back how long you have not moved the mouse or pressed a key, in ms.",
                "Away = IdleTime() > 5m", lambda rt, a: round(_app(rt, "IdleTime").idle_seconds() * 1000), d,
                returns="number"),
        Command("WaitForChange", [P("from", "position", SCREEN_START), P("to", "position", SCREEN_END),
                                  P("percent", "number", 5), P("timeout", "time", 0)],
                "Wait until something changes on the screen (or between from and to): at least percent (%) of "
                "it. Gives back true, or false if the timeout passed. Timeout 0 = no limit.",
                "WaitForChange(800x400, 1100x600, 10, 30s)", _wait_for_change, d, returns="bool", waits=True),
        Command("WaitForFile", [P("folder", "text"), P("pattern", "text", "*"), P("timeout", "time", 0)],
                "Wait until a new file appears in a folder (a finished download ...). pattern: which names, like "
                '"*.zip". Gives back the file\'s name, or false if the timeout passed.',
                'Name = WaitForFile("~/Downloads", "*.zip")   # ~ = your user folder', _wait_for_file, d, returns="text",
                waits=True),
        Command("IsKeyDown", [P("key", "key")],
                "Is this key (or combo) held down right now? Works while a game is in front too.",
                'Held = IsKeyDown("Shift")', _is_key_down, d, returns="bool"),
        Command("WaitForKey", [P("key", "key"), P("timeout", "time", 0)],
                "Wait until you press a key (or combo), in any window. Other keys held with it (like Shift) do not "
                "matter. Gives back true, or false if the timeout passed first. Timeout 0 = no limit.", 'WaitForKey("F12")', _wait_for_key, d, returns="bool",
                waits=True),
        Command("ProgramRunning", [P("name", "text")],
                'Is a program running? Its name like "notepad.exe" (.exe may be left out).',
                'Open = ProgramRunning("Discord")', _program_running, d, returns="bool"),
        Command("CPU", [], "Gives back how busy the computer is: 0 to 100 (%). The first one in a run is 0.",
                "Log(CPU())", lambda rt, a: round(_app(rt, "CPU").cpu_percent(), 1), d, returns="number"),
        Command("Battery", [], "Gives back the battery's charge in %, or -1 on a computer without a battery.",
                "Low = Battery() < 20", _battery, d, returns="number"),
        Command("Online", [], "Is the computer connected to the internet? (checked every few seconds)",
                "Connected = Online()", _online, d, returns="bool"),
    ]


def _with_picture(shot: str) -> str:
    import os
    if shot == "nothing":
        return ""
    if shot.startswith("file:"):
        return f" with the picture {os.path.basename(shot[5:])}"
    return f" with a picture of the {shot}"


class TestApp:
    """The app link in test mode: questions are answered for real, actions only written down."""

    def __init__(self, real, write):
        self.real, self._write = real, write

    def __getattr__(self, name):                # questions: stopwatch_ms, sound_level, key_down ...
        if self.real is None:
            raise AttributeError(name)
        return getattr(self.real, name)

    def stopwatch(self, do):
        self._write({"start": "Start the stopwatch", "pause": "Pause the stopwatch", "lap": "Write a stopwatch lap",
                     "reset": "Reset the stopwatch"}[do])

    def timer(self, do, ms=None):
        from ..timefmt import duration
        self._write({"start": "Start the timer" + (f" at {duration(ms)}" if ms else ""), "pause": "Pause the timer",
                     "reset": "Reset the timer"}[do])
        return True, ""

    def flash(self, text, ms):
        self._write(f'Flash "{text}" on the screen for {ms} ms')

    def overlay(self, name, on):
        found = self.real.overlay_exists(name) if self.real is not None else True
        if found:
            self._write(f'{"Show" if on else "Hide"} the overlay "{name}"')
        return True if found else None

    def detector(self, do):
        self._write("Start the Detector" if do == "start" else "Stop the Detector")
        return True, ""

    def detector_rule(self, name, on):
        found = self.real.detector_exists(name) if self.real is not None else True
        if found:
            self._write(f'Switch {"on" if on else "off"} the detector "{name}"')
        return found

    testing = True              # (webcmds.py: what changes a website is only written in the Log)

    # -- V2.4.0 (webcmds.py): opening and reading websites is done; what changes them is only written
    def web_close(self):
        self._write("Close the hidden web browser")

    def web_screenshot(self, png):
        self._write("Save a picture of the website")
        return "(test mode: no file)"

    # -- V2.3.1 (appcmds2.py) -----------------------------------------------------------------
    def discord_send(self, text, shot):
        self._write(f'Send "{text}" to Discord' + _with_picture(shot))

    def discord_reply(self, text, shot):
        self._write(f'Answer in Discord: "{text}"' + _with_picture(shot))

    def tool_start(self, tool_id, profile=""):
        from .appcmds2 import TOOL_NAMES
        self._write(f"Start {TOOL_NAMES.get(tool_id, tool_id)}" + (f' with the profile "{profile}"' if profile else ""))
        return True, ""

    def tool_stop(self, tool_id):
        from .appcmds2 import TOOL_NAMES
        self._write(f"Stop {TOOL_NAMES.get(tool_id, tool_id)}")

    def load_profile(self, tool_id, name):
        from .appcmds2 import TOOL_NAMES
        self._write(f'Load the profile "{name}" of {TOOL_NAMES.get(tool_id, tool_id)}')
        return True, ""

    def stop_everything(self):
        self._write("Stop everything (like the emergency stop key)")

    def detector_add(self, rule):
        ok, message = self.real.detector_check(rule) if self.real is not None else (True, "")
        if ok:
            self._write(f'Add the detector "{rule["name"]}" ({rule["trigger"]["type"]})')
        return ok, message

    def detector_remove(self, name):
        found = self.real.detector_exists(name) if self.real is not None else True
        if found:
            self._write(f'Remove the detector "{name}"')
        return found

    def timer_set(self, ms):
        from ..timefmt import duration
        self._write(f"Set the timer to {duration(ms)}")

    def take_picture(self, name, bgr):
        self._write(f'Take a picture "{name}" ({bgr.shape[1]} x {bgr.shape[0]}) into the Image Library')
        return {"name": name or "Image", "id": 0, "path": ""}

    def screenshot(self, bgr):
        self._write(f"Save a screenshot ({bgr.shape[1]} x {bgr.shape[0]})")
        return "(test mode: no file)"

    def close(self):
        if self.real is not None:
            self.real.close()
