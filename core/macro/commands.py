"""Every macro command, in ONE table: name, values, defaults, help and example.

The checker, the runtime and (in Stage 5) the Insert menu and the language reference
file all read this table, so they can never disagree.
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field

from ..keys import BlockedKey, canonical, keys_from_combo
from . import screen as scr
from . import windows as win
from .values import Color, MacroError, Position, fmt, is_number, kind_of

REQUIRED = object()

KIND_TEXT = {  # how each kind of value is described in messages and in the reference
    "number": "a number", "count": "a whole number (0 or more)", "time": "a time in ms (or 2s, 1m)",
    "speed": "a speed in pixels per second (0 = instant)", "text": "text in quotes",
    "position": "a position like 750x550", "offset": "an offset like 50x-20",
    "button": '"left", "right" or "middle"', "key": 'a key or combo like "W", "Enter" or "Ctrl+C"',
    "any": "any value", "cond": "a condition (true or false)", "byte": "a number from 0 to 255",
    "image": 'a picture from the Image Library: its name in quotes, like "Play button", or its number',
    "color": "a color like #FF8800 or RGB(255, 136, 0)",
    "target": 'a picture from the Image Library ("Enemy" or its number) or a color like #FF0000',
}


class _ScreenEnd:
    """The default 'to' of the screen searches: the bottom-right corner of the main screen."""
    def __str__(self) -> str:
        return "screen"

    def __repr__(self) -> str:
        return "SCREEN_END"


SCREEN_END = _ScreenEnd()


class _ScreenStart:
    """The default of `from` in the searches: the top left corner of the screen. That is 0x0
    on the main screen; with a second screen on its left it can start at -1920x0."""

    def __str__(self) -> str:
        return "0x0"


SCREEN_START = _ScreenStart()


class _ScreenCenter:
    """The default crosshair of MoveUntilTouch: the middle of the main screen."""
    def __str__(self) -> str:
        return "center"

    def __repr__(self) -> str:
        return "SCREEN_CENTER"


SCREEN_CENTER = _ScreenCenter()


class _KeyHold:
    """The default hold of Press: the key's own hold time (Settings > Configure keys), 30 ms if none."""
    def __str__(self) -> str:
        return "30"

    def __repr__(self) -> str:
        return "KEY_HOLD"


KEY_HOLD = _KeyHold()


def _hold_s(value, combo: str) -> float:
    if value is KEY_HOLD:
        from ..keys import REGISTRY
        return REGISTRY.hold_ms(combo) / 1000.0
    return value / 1000.0


@dataclass
class Param:
    name: str
    kind: str
    default: object = REQUIRED
    help: str = ""

    @property
    def required(self) -> bool:
        return self.default is REQUIRED


@dataclass
class Command:
    name: str                 # as shown to people, e.g. "MoveMouse"
    params: list
    help: str
    example: str
    impl: object = None       # impl(rt, args) -> value or None
    group: str = "Other"
    returns: str = None       # kind of value it gives back, or None
    flags: tuple = ()         # bare words like raw
    variadic: bool = False    # takes any number of values (Log)
    waits: bool = False       # takes some time by default (for the "loop never waits" warning)
    param_names: set = field(default_factory=set)

    def __post_init__(self):
        self.param_names = {p.name.lower() for p in self.params}

    def usage(self) -> str:
        parts = []
        for p in self.params:
            parts.append(p.name if p.required else f"{p.name}={_show_default(p.default)}")
        parts += [f"[{f}]" for f in self.flags]
        if self.variadic:
            parts = ["value", "..."]
        return f"{self.name}({', '.join(parts)})"


def _show_default(value) -> str:
    return f'"{value}"' if isinstance(value, str) else fmt(value)


def default_text(value) -> str:
    """For the reference: what a default means, in words."""
    if value is SCREEN_END:
        return "the bottom-right corner of the main screen"
    if value is SCREEN_START:
        return "0x0, the top-left corner of the main screen"
    if value is SCREEN_CENTER:
        return "the middle of the main screen (where a game's crosshair is)"
    if value is KEY_HOLD:
        return "the key's own hold time: 30 ms, unless it is changed in Settings > Configure keys"
    return _show_default(value)


# ----------------------------------------------------------------------------- conversion
def convert(kind: str, value, line: int, cmd: str, pname: str):
    """Check one value against what the command expects; returns it in the right form."""
    def bad(extra: str = ""):
        if value is False and kind in ("position", "offset"):
            extra = extra or " (a search that found nothing gives false: check it first, like: if Found:)"
        raise MacroError(line, f"{cmd}: '{pname}' must be {KIND_TEXT[kind]}, not {kind_of(value)}"
                               f"{extra}.")

    if kind == "any":
        return value
    if kind in ("number", "time", "speed", "count", "byte"):
        if not is_number(value):
            bad()
        if not math.isfinite(value):
            bad()
        if kind in ("time", "speed", "count") and value < 0:
            raise MacroError(line, f"{cmd}: '{pname}' cannot be negative.")
        if kind in ("count", "byte"):
            if value != int(value):
                raise MacroError(line, f"{cmd}: '{pname}' must be a whole number.")
            value = int(value)
            if kind == "byte" and not 0 <= value <= 255:
                raise MacroError(line, f"{cmd}: '{pname}' must be from 0 to 255.")
        return value
    if kind == "text":
        if isinstance(value, str):
            return value
        if is_number(value):
            return fmt(value)
        bad()
    if kind in ("position", "offset"):
        if not isinstance(value, Position):
            bad()
        return value
    if kind == "button":
        if not isinstance(value, str) or value.lower() not in ("left", "right", "middle"):
            raise MacroError(line, f'{cmd}: the button must be "left", "right" or "middle".')
        return value.lower()
    if kind == "key":
        if not isinstance(value, str):
            bad()
        try:
            keys_from_combo(value)
            value = canonical(value)
        except BlockedKey as exc:
            raise MacroError(line, f"{cmd}: {exc}.") from None
        except ValueError as exc:
            raise MacroError(line, f'{cmd}: {exc}. Examples: "W", "Enter", "Space", "F5", "Ctrl+C", '
                                   f'"Num Enter", or a key named in Settings > Configure keys.') from None
        return value
    if kind == "cond":
        return value
    if kind == "image":
        if isinstance(value, str) and value.strip():
            return value
        if is_number(value) and value == int(value) and value >= 1:
            return int(value)
        bad()
    if kind == "target":
        if isinstance(value, Color):
            return value
        if isinstance(value, str) and value.strip().startswith("#"):
            return convert("color", value, line, cmd, pname)
        return convert("image", value, line, cmd, pname)
    if kind == "color":
        if isinstance(value, Color):
            return value
        if isinstance(value, str):
            text = value.strip().lstrip("#")
            if len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text):
                return Color(int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        bad()
    raise AssertionError(kind)


# ----------------------------------------------------------------------------- the commands
def _click(button):
    def run(rt, a):
        hold = a["hold"] / 1000.0
        for i in range(a["times"]):
            if not rt.io.click(button, hold, rt.stop):
                rt.warn_once("own", "A click was skipped: the mouse was over AutoKit "
                                    "(it never clicks on itself).")
            if i < a["times"] - 1 and a["delay"] > 0:
                rt.wait(a["delay"])
            rt.check_stop()
    return run


def _move_mouse(rt, a):
    rt.move_to(a["position"], a["speed"])


def _move_mouse_by(rt, a):
    if a["raw"]:
        rt.move_raw(a["offset"], a["speed"])
    else:
        x, y = rt.io.position()
        rt.move_to(Position(x + a["offset"].x, y + a["offset"].y), a["speed"])


def _drag(rt, a):
    rt.move_to(a["from"], a["speed"])
    if not rt.io.button_down(a["button"]):
        rt.warn_once("own", "A drag was skipped: the mouse was over AutoKit.")
        return
    try:
        rt.wait(40)
        rt.move_to(a["to"], a["speed"])
        rt.wait(40)
    finally:
        rt.io.button_up(a["button"])


def _mouse_down(rt, a):
    if not rt.io.button_down(a["button"]):
        rt.warn_once("own", "MouseDown was skipped: the mouse was over AutoKit.")


def _jitter(rt, a):
    r = a["radius"]
    angle = rt.rng.uniform(0, 2 * math.pi)
    dist = r * math.sqrt(rt.rng.random())
    dx, dy = round(dist * math.cos(angle)), round(dist * math.sin(angle))
    while dx * dx + dy * dy > r * r:  # rounding may step just outside the circle
        if abs(dx) >= abs(dy):
            dx -= 1 if dx > 0 else -1
        else:
            dy -= 1 if dy > 0 else -1
    p = a["position"]
    return Position(p.x + dx, p.y + dy)


def _random(rt, a):
    lo, hi = a["low"], a["high"]
    if lo > hi:
        lo, hi = hi, lo
    if isinstance(lo, int) and isinstance(hi, int):
        return rt.rng.randint(lo, hi)
    return rt.rng.uniform(lo, hi)


def _wait_until(rt, a):
    deadline = rt.now() + a["timeout"] / 1000.0 if a["timeout"] > 0 else None
    while True:
        if rt.truth(a["condition"](), "WaitUntil"):
            return True
        if deadline is not None and rt.now() >= deadline:
            return False
        rt.wait(10)


def _play_sound(rt, a):
    if sys.platform != "win32":
        return
    import winsound
    name = a["sound"].lower()
    if name == "beep":
        winsound.Beep(1000, 150)
    else:
        kinds = {"ding": winsound.MB_OK, "error": winsound.MB_ICONHAND, "question": winsound.MB_ICONQUESTION}
        if name not in kinds:
            raise MacroError(rt.line, 'PlaySound: use "beep", "ding", "error" or "question".')
        winsound.MessageBeep(kinds[name])


P = Param
_COMMANDS = [
    # mouse --------------------------------------------------------------------------
    Command("MoveMouse", [P("position", "position"), P("speed", "speed", 0)],
            "Move the mouse to a screen position. Speed is in pixels per second; 0 jumps there at once.",
            "MoveMouse(750x550, 700)", _move_mouse, "Mouse"),
    Command("MoveMouseBy", [P("offset", "offset"), P("speed", "speed", 0)],
            "Move the mouse by a number of pixels (50x-20 = 50 right, 20 up). Add raw for games that "
            "read raw mouse movement (FPS games).",
            "MoveMouseBy(50x-20, 700, raw)", _move_mouse_by, "Mouse", flags=("raw",)),
    Command("LeftClick", [P("times", "count", 1), P("hold", "time", 30), P("delay", "time", 0)],
            "Click the left button. hold = how long each click holds the button (ms), delay = the "
            "time between clicks (ms).", "LeftClick(2, 30, 100)", _click("left"), "Mouse", waits=True),
    Command("RightClick", [P("times", "count", 1), P("hold", "time", 30), P("delay", "time", 0)],
            "Click the right button. Same values as LeftClick.", "RightClick()", _click("right"),
            "Mouse", waits=True),
    Command("MiddleClick", [P("times", "count", 1), P("hold", "time", 30), P("delay", "time", 0)],
            "Click the middle button (the wheel). Same values as LeftClick.", "MiddleClick()",
            _click("middle"), "Mouse", waits=True),
    Command("MouseDown", [P("button", "button", "left")],
            "Press a mouse button and keep holding it (until MouseUp or the end of the macro).",
            'MouseDown("left")', lambda rt, a: _mouse_down(rt, a), "Mouse"),
    Command("MouseUp", [P("button", "button", "left")], "Let go of a mouse button.",
            'MouseUp("left")', lambda rt, a: rt.io.button_up(a["button"]), "Mouse"),
    Command("Scroll", [P("amount", "number")],
            "Turn the mouse wheel. Positive = up, negative = down.", "Scroll(-3)",
            lambda rt, a: rt.io.scroll(round(a["amount"])), "Mouse"),
    Command("Drag", [P("from", "position"), P("to", "position"), P("speed", "speed", 0),
                     P("button", "button", "left")],
            "Hold a button at one position, move to another, let go.",
            "Drag(100x100, 400x300, 700)", _drag, "Mouse", waits=True),
    Command("Jitter", [P("position", "position"), P("radius", "number")],
            "Gives back a random position within `radius` pixels of a position.",
            "MoveMouse(Jitter(750x550, 5))", _jitter, "Mouse", returns="position"),
    # keyboard -----------------------------------------------------------------------
    Command("Press", [P("key", "key"), P("hold", "time", KEY_HOLD)],
            "Press a key (or a combo like Ctrl+C) and hold it for `hold` ms.",
            'Press("W", 100)', lambda rt, a: rt.io.press_combo(a["key"], _hold_s(a["hold"], a["key"]), rt.stop),
            "Keyboard", waits=True),
    Command("KeyDown", [P("key", "key")],
            "Press a key and keep holding it (until KeyUp or the end of the macro).",
            'KeyDown("Shift")', lambda rt, a: rt.io.key_down(a["key"]), "Keyboard"),
    Command("KeyUp", [P("key", "key")], "Let go of a key.", 'KeyUp("Shift")',
            lambda rt, a: rt.io.key_up(a["key"]), "Keyboard"),
    Command("Hotkey", [P("keys", "key"), P("hold", "time", KEY_HOLD)],
            "Press keys together, like a shortcut.", 'Hotkey("Ctrl+C")',
            lambda rt, a: rt.io.press_combo(a["keys"], _hold_s(a["hold"], a["keys"]), rt.stop), "Keyboard", waits=True),
    Command("Type", [P("text", "text"), P("delay", "time", 12)],
            "Type text. delay = the time between letters (ms).", 'Type("hello", 20)',
            lambda rt, a: rt.io.type_text(a["text"], a["delay"] / 1000.0, rt.stop), "Keyboard", waits=True),
    # time ---------------------------------------------------------------------------
    Command("Wait", [P("time", "time")], "Wait. The time is in ms; 2s and 1m also work.",
            "Wait(500)", lambda rt, a: rt.wait(a["time"]), "Time", waits=True),
    Command("WaitUntil", [P("condition", "cond"), P("timeout", "time", 0)],
            "Wait until a condition is true. Gives back true, or false if the timeout (ms) "
            "passed first. Timeout 0 = no limit.",
            "ok = WaitUntil(Mouse.X > 500, 5000)", _wait_until, "Time", returns="bool", waits=True),
    Command("Random", [P("low", "number"), P("high", "number")],
            "Gives back a random number from low to high (whole numbers if both are whole).",
            "Wait(Random(100, 300))", _random, "Time", returns="number"),
    # values -------------------------------------------------------------------------
    Command("Position", [P("x", "number"), P("y", "number")], "Makes a position from two numbers.",
            "MoveMouse(Position(Mouse.X + 50, 300))", lambda rt, a: Position(round(a["x"]), round(a["y"])),
            "Values", returns="position"),
    Command("RGB", [P("r", "byte"), P("g", "byte"), P("b", "byte")],
            "Makes a color from red, green and blue (0 to 255). Same as #FF8800.", "C = RGB(255, 136, 0)",
            lambda rt, a: Color(a["r"], a["g"], a["b"]), "Values", returns="color"),
    # the screen (Stage 6) ---------------------------------------------------------------
    Command("SearchForImage", [P("image", "image"), P("from", "position", SCREEN_START), P("to", "position", SCREEN_END),
                               P("accuracy", "number", 85)],
            "Look for a picture from the Image Library on the screen (or between from and to). Gives back where "
            "its middle is (a found spot), or false if it is not there. accuracy: 1 to 100, higher = stricter.",
            'Found = SearchForImage("Play button")', scr.search_for_image, "Screen", returns="spot", waits=True),
    Command("WaitForImage", [P("image", "image"), P("timeout", "time", 0), P("from", "position", SCREEN_START),
                             P("to", "position", SCREEN_END), P("accuracy", "number", 85)],
            "Wait until a picture appears on the screen. Gives back where it is, or false if the timeout (ms) "
            "passed first. Timeout 0 = wait as long as it takes.",
            'Found = WaitForImage("Play button", 5000)', scr.wait_for_image, "Screen", returns="spot", waits=True),
    Command("SearchForColor", [P("color", "color"), P("from", "position", SCREEN_START), P("to", "position", SCREEN_END),
                               P("tolerance", "number", 10)],
            "Look for a color on the screen (or between from and to). Gives back the middle of the biggest "
            "group of pixels with that color, or false. tolerance: 0 = exactly this color.",
            "Found = SearchForColor(#FF8800, 0x0, 960x540)", scr.search_for_color, "Screen", returns="spot", waits=True),
    Command("WaitForColor", [P("color", "color"), P("timeout", "time", 0), P("from", "position", SCREEN_START),
                             P("to", "position", SCREEN_END), P("tolerance", "number", 10)],
            "Wait until a color appears on the screen. Gives back where, or false if the timeout (ms) passed.",
            "Found = WaitForColor(#FF8800, 3000)", scr.wait_for_color, "Screen", returns="spot", waits=True),
    Command("GetPixelColor", [P("position", "position")],
            "Gives back the color of one pixel on the screen.",
            "C = GetPixelColor(Mouse.Position)", scr.get_pixel_color, "Screen", returns="color"),
    Command("CheckPixel", [P("position", "position"), P("color", "color"), P("tolerance", "number", 10)],
            "Is the pixel at a position this color? Gives back true or false. tolerance: how far each of "
            "red, green and blue may be off (0 = exact).",
            "Ready = CheckPixel(750x550, #00FF00)", scr.check_pixel, "Screen", returns="bool"),
    Command("MoveUntilTouch", [P("target", "target"), P("step", "number", 40), P("timeout", "time", 3000),
                               P("touch", "number", 3), P("crosshair", "position", SCREEN_CENTER)],
            "For FPS games: move the mouse with real (raw) mouse movements until the crosshair touches a "
            "picture or a color. It measures how far your game turns and corrects itself. step = the most "
            "pixels per move. Add the word mouse at the end to move the mouse pointer itself onto the target "
            "instead (for normal windows). Gives back true if it touched, false if not (not seen, or the timeout).",
            'Hit = MoveUntilTouch("Enemy")', scr.move_until_touch, "Screen", returns="bool", waits=True,
            flags=("mouse",)),
    # windows and the clipboard (Stage 7) -------------------------------------------------
    Command("WindowActive", [P("title", "text")],
            "Is the window in front (the one you are using) one whose title contains this text? "
            "Upper and lower case do not matter.", 'Playing = WindowActive("Roblox")', win.window_active,
            "Windows", returns="bool"),
    Command("WindowExists", [P("title", "text")],
            "Is any open window's title containing this text?", 'Open = WindowExists("Notepad")',
            win.window_exists, "Windows", returns="bool"),
    Command("FocusWindow", [P("title", "text")],
            "Bring the window whose title contains this text to the front. Gives back true if it worked.",
            'FocusWindow("Roblox")', win.focus_window, "Windows", returns="bool", waits=True),
    Command("WaitForWindow", [P("title", "text"), P("timeout", "time", 0)],
            "Wait until a window whose title contains this text is open. Gives back true, or false if the "
            "timeout (ms) passed first. Timeout 0 = no limit.",
            'ok = WaitForWindow("Notepad", 10000)', win.wait_for_window, "Windows", returns="bool", waits=True),
    Command("SetClipboard", [P("text", "text")], "Put text on the clipboard (like Ctrl+C).",
            'SetClipboard("hello")', win.set_clipboard, "Windows"),
    Command("GetClipboard", [], "Gives back the text on the clipboard.", "Text = GetClipboard()",
            win.get_clipboard, "Windows", returns="text"),
    # other --------------------------------------------------------------------------
    Command("Log", [], "Write values in the Log panel.", 'Log("The mouse is at", Mouse.Position)',
            lambda rt, a: rt.log(" ".join(fmt(v) for v in a["values"])), "Other", variadic=True),
    Command("Notify", [P("text", "text")], "Show a short message in the app.", 'Notify("Done")',
            lambda rt, a: rt.notify(a["text"]), "Other"),
    Command("PlaySound", [P("sound", "text", "beep")],
            'Play a sound: "beep", "ding", "error" or "question".', 'PlaySound("ding")', _play_sound,
            "Other"),
]

from . import appcmds as _appcmds  # noqa: E402  (Stage 11: the Timing and Detector pages)
_COMMANDS += _appcmds.commands(Command, P, SCREEN_END, SCREEN_START)
from . import appcmds2 as _appcmds2  # noqa: E402  (V2.3.1: Discord, the tools, detectors made by a macro, and more)
_COMMANDS += _appcmds2.commands(Command, P, SCREEN_END, SCREEN_START)
from . import webcmds as _webcmds  # noqa: E402  (V2.4.0: the hidden web browser)
_COMMANDS += _webcmds.commands(Command, P)
from . import textcmds as _textcmds  # noqa: E402  (V2.5.0: the text finder)
_COMMANDS += _textcmds.commands(Command, P, SCREEN_END, SCREEN_START)

COMMANDS = {c.name.lower(): c for c in _COMMANDS}

# Commands of later stages: a clear message instead of "unknown command".
LATER_COMMANDS = {
}

# Things that are always there: Mouse.X, Screen.Width, ...
BUILTINS = {
    "mouse": {"position": "position", "x": "number", "y": "number"},
    "screen": {"width": "number", "height": "number"},
    "window": {"title": "text"},
}


def is_param(command: str, name: str) -> bool:
    cmd = COMMANDS.get(command)
    return bool(cmd) and name in cmd.param_names
