"""V2.3.1: macro commands for everything else the app can do.

- Discord: send a message, wait for one (with your own bot), read it, answer it.
- The tools: start (with a profile), stop, is it running, wait until it ends, load a profile,
  stop everything.
- Detectors made by a macro: one DetectorAdd... command for each kind of detector (they stay on
  the Detector page), DetectorRemove, DetectorExists.
- What a detector watches for, right inside a macro: a picture that goes away, a pixel's color,
  the microphone, a window that closes or comes to the front, a program that starts or closes,
  you being away (or back), something copied, the internet, a time of day.
- The clock (Clock, Hour, Minute, Weekday, Date), more of the Timing page, and pictures:
  TakePicture (into the Image Library) and Screenshot.

They talk to `rt.app` (webapp/macrolink.py), like the commands of appcmds.py. In test mode the
actions are only written in the Log (TestApp); questions are answered for real.
"""
from __future__ import annotations

import datetime
import re
import time
import uuid

from .appcmds import _app, _name, _wait_for
from .values import MacroError, Position

# ------------------------------------------------------------------------------------------ helpers
TOOL_WORDS = {"autoclicker": "autoclicker", "clicker": "autoclicker", "autopress": "autopress", "keypresser": "autopress",
              "presser": "autopress", "screenfinder": "screenfinder", "finder": "screenfinder", "detector": "detector",
              "macro": "macro"}
TOOL_NAMES = {"autoclicker": "AutoClicker", "autopress": "AutoPress", "screenfinder": "Screen Finder", "detector": "Detector",
              "macro": "Macro"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PICTURE = ["nothing", "screen", "window", "web"]


def _choice(rt, value, options, cmd: str, what: str) -> str:
    """One of the options (upper/lower case does not matter)."""
    v = " ".join(str(value).split()).lower()
    for o in options:
        if o.lower() == v:
            return o
    raise MacroError(rt.line, f"{cmd}: {what} is " + ", ".join(f'"{o}"' for o in options[:-1]) + f' or "{options[-1]}".')


def _tool(rt, text, cmd: str, macro: bool = False) -> str:
    key = "".join(ch for ch in str(text).lower() if ch.isalnum())
    tid = TOOL_WORDS.get(key)
    if tid is None or (tid == "macro" and not macro):
        raise MacroError(rt.line, f'{cmd}: the tool is "AutoClicker", "AutoPress", "Screen Finder" or "Detector".')
    return tid


def _area(rt, a, cmd: str):
    """from/to -> [x1, y1, x2, y2] for a detector (None: the whole screen)."""
    if not isinstance(a["from"], Position) and not isinstance(a["to"], Position):
        return None
    from . import screen as scr
    box = scr._box(rt, a["from"], a["to"], cmd)
    return [box["left"], box["top"], box["left"] + box["width"], box["top"] + box["height"]]


def _hhmm(rt, text, cmd: str) -> tuple:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*", str(text))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59 or int(m.group(3) or 0) > 59:
        raise MacroError(rt.line, f'{cmd}: the time of day looks like "07:30" or "18:05".')
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def _days(rt, text, cmd: str) -> list:
    t = " ".join(str(text).lower().split())
    if t in ("", "every day", "everyday", "daily", "all"):
        return list(range(7))
    if t in ("weekdays", "workdays", "mon-fri"):
        return [0, 1, 2, 3, 4]
    if t in ("weekend", "weekends", "sat-sun"):
        return [5, 6]
    out = set()
    for w in re.split(r"[,\s]+", t):
        hit = next((i for i, d in enumerate(DAYS) if w and w.startswith(d)), None)
        if hit is None:
            raise MacroError(rt.line, f'{cmd}: days are "every day", "weekdays", "weekend", or names like "Mon, Wed, Fri".')
        out.add(hit)
    return sorted(out)


def _picture_name(rt, key, cmd: str) -> str:
    k = str(int(key)) if isinstance(key, (int, float)) and not isinstance(key, bool) else str(key).strip().lower()
    entry = rt.images.get(k) if rt.images else None
    if entry is None:
        what = f"number {k}" if k.isdigit() else f'"{key}"'
        raise MacroError(rt.line, f"{cmd}: there is no picture {what} in the Image Library.")
    return entry[0]


def _code(rt, code, cmd: str) -> str:
    from .checker import check
    code = str(code)
    if not code.strip():
        raise MacroError(rt.line, f'{cmd}: write what the detector does in "do", as macro code, like do="Notify(\\"Hello\\")".')
    images = set(rt.images) if rt.images else None
    errors = [p for p in check(code, rt.screen, images, tips=False) if p.level == "error"]
    if errors:
        raise MacroError(rt.line, f'{cmd}: the code in "do", line {errors[0].line}: {errors[0].text}')
    return code


PICTURE_FILES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")


def _shot(rt, value, cmd: str) -> str:
    """"nothing", "screen", "window", "web", or "file:<path>" for a picture file (like the one Screenshot()
    gives back; V2.5.0)."""
    import os
    v = str(value).strip()
    if v.lower().endswith(PICTURE_FILES) and ("/" in v or "\\" in v):
        if not os.path.isfile(v):
            raise MacroError(rt.line, f"{cmd}: there is no picture file {v}")
        return "file:" + v
    try:
        return _choice(rt, value, PICTURE, cmd, "picture")
    except MacroError:
        raise MacroError(rt.line, f'{cmd}: picture is "nothing", "screen", "window" or "web", or the file of a picture '
                                  "(like the one Screenshot() or WebScreenshot() gives back).") from None


# ------------------------------------------------------------------------------------------ Discord
def _discord_send(rt, a):
    from ..discord import DiscordError
    text = str(a["text"])
    shot = _shot(rt, a["picture"], "DiscordSend")
    if not text.strip() and shot == "nothing":
        raise MacroError(rt.line, "DiscordSend: the message is empty.")
    try:
        _app(rt, "DiscordSend").discord_send(text, shot)
    except DiscordError as exc:
        raise MacroError(rt.line, f"DiscordSend: {exc}") from None


def _discord_wait(rt, a):
    from ..discordbot import HOW_TEXT, NEEDS, WHO, BotError, Filter
    cmd = "WaitForDiscordMessage"
    app = _app(rt, cmd)
    flt = Filter(server=a["server"], channels=a["channel"], names=a["names"], who=_choice(rt, a["who"], WHO, cmd, "who"),
                 text=a["text"], how=_choice(rt, a["match"], HOW_TEXT, cmd, "match"),
                 needs=_choice(rt, a["needs"], NEEDS, cmd, "needs"))

    def got():
        while True:
            try:
                m = app.discord_next()
            except BotError as exc:
                raise MacroError(rt.line, f"{cmd}: {exc}") from None
            if m is None:
                return None
            if flt.fits(m):
                app.discord_last = m
                return m
    m = _wait_for(rt, a["timeout"], 100, got)
    if not m:
        return False
    return m["text"] or m["full"] or ("[picture]" if m["pictures"] else "[file]" if m["files"] else "[message]")


DISCORD_PARTS = ["text", "author", "channel", "server", "link", "picture"]


def _discord_message(rt, a):
    part = _choice(rt, a["part"], DISCORD_PARTS, "DiscordMessage", "part")
    m = getattr(_app(rt, "DiscordMessage"), "discord_last", None)
    if not m:
        return ""
    return {"text": m["text"] or m["full"], "author": m["author"], "channel": m["channel"], "server": m["server"],
            "link": m["link"], "picture": (m["pictures"] or [""])[0]}[part]


def _discord_reply(rt, a):
    from ..discord import DiscordError
    from ..discordbot import BotError
    text = str(a["text"])
    shot = _shot(rt, a["picture"], "DiscordReply")
    if not text.strip() and shot == "nothing":
        raise MacroError(rt.line, "DiscordReply: the message is empty.")
    try:
        _app(rt, "DiscordReply").discord_reply(text, shot)
    except (BotError, DiscordError) as exc:
        raise MacroError(rt.line, f"DiscordReply: {exc}") from None


# ------------------------------------------------------------------------------------------ the tools
def _tool_start(rt, a):
    tid = _tool(rt, a["tool"], "ToolStart")
    ok, message = _app(rt, "ToolStart").tool_start(tid, str(a["profile"]).strip())
    if not ok:
        raise MacroError(rt.line, f"ToolStart: {TOOL_NAMES[tid]}: {message}")
    return True


def _tool_stop(rt, a):
    _app(rt, "ToolStop").tool_stop(_tool(rt, a["tool"], "ToolStop"))


def _tool_running(rt, a):
    return bool(_app(rt, "ToolRunning").tool_running(_tool(rt, a["tool"], "ToolRunning", macro=True)))


def _wait_tool_end(rt, a):
    app = _app(rt, "WaitForToolEnd")
    tid = _tool(rt, a["tool"], "WaitForToolEnd")
    return bool(_wait_for(rt, a["timeout"], 100, lambda: not app.tool_running(tid)))


def _load_profile(rt, a):
    tid = _tool(rt, a["tool"], "LoadProfile")
    name = _name(rt, a["name"], "LoadProfile", "profile")
    ok, message = _app(rt, "LoadProfile").load_profile(tid, name)
    if not ok:
        raise MacroError(rt.line, f"LoadProfile: {TOOL_NAMES[tid]}: {message}")
    return True


# ------------------------------------------------------------------------------------------ detectors made by a macro
def _adder(kind: str, cmd: str, trigger):
    """The command DetectorAdd<kind>: trigger(rt, a, cmd) gives the detector's fields."""
    def run(rt, a):
        app = _app(rt, cmd)
        name = _name(rt, a["name"], cmd, "detector")[:40]
        fields = trigger(rt, a, cmd)
        code = _code(rt, a["do"], cmd)
        rule = {"id": "m" + uuid.uuid4().hex[:10], "name": name, "on": True, "trigger": dict(type=kind, **fields),
                "every": "", "cooldown": "1", "repeat": "once when it starts", "max_times": "0", "only": "",
                "actions": [{"type": "macro", "code": code}]}
        ok, message = app.detector_add(rule)
        if not ok:
            raise MacroError(rt.line, f"{cmd}: {message.removeprefix(chr(34) + name + chr(34) + ': ')}")
        return True
    return run


def _opts(kind: str, key: str) -> list:
    from ..engines.detector import TRIGGERS
    return next(f["options"] for f in TRIGGERS[kind]["fields"] if f["key"] == key)


def _num_between(rt, value, lo, hi, cmd, what) -> float:
    if not lo <= value <= hi:
        raise MacroError(rt.line, f"{cmd}: {what} is from {lo:g} to {hi:g}.")
    return value


ADD = {   # suffix: (kind, its own params, trigger(rt, a, cmd), help, example)
    "Picture": ("image", [("image", "image"), ("do", "text"), ("mode", "text", "appears"), ("from", "position", "START"),
                          ("to", "position", "END"), ("accuracy", "number", 85)],
                lambda rt, a, c: {"image": _picture_name(rt, a["image"], c), "mode": _choice(rt, a["mode"], _opts("image", "mode"), c, "mode"),
                                  "area": _area(rt, a, c), "accuracy": _num_between(rt, a["accuracy"], 50, 100, c, "accuracy")},
                'when a picture from the Image Library appears (mode="goes away": when it goes away).',
                'DetectorAddPicture("Boss", "Boss bar", "Notify(\\"The boss is here!\\")")'),
    "Pixel": ("pixel", [("position", "position"), ("color", "color"), ("do", "text"), ("mode", "text", "is this color"),
                        ("tolerance", "number", 20)],
              lambda rt, a, c: {"point": [a["position"].x, a["position"].y], "color": "#%02X%02X%02X" % (a["color"].r, a["color"].g, a["color"].b),
                                "mode": _choice(rt, a["mode"], _opts("pixel", "mode"), c, "mode"),
                                "tolerance": _num_between(rt, a["tolerance"], 0, 255, c, "tolerance")},
              'when one point of the screen gets a color (mode="is not this color": when it loses it).',
              'DetectorAddPixel("Low health", 120x40, #FF0000, "Press(\\"Q\\")")'),
    "Color": ("color", [("color", "color"), ("do", "text"), ("from", "position", "START"), ("to", "position", "END"),
                        ("tolerance", "number", 20)],
              lambda rt, a, c: {"color": "#%02X%02X%02X" % (a["color"].r, a["color"].g, a["color"].b), "area": _area(rt, a, c),
                                "tolerance": _num_between(rt, a["tolerance"], 0, 255, c, "tolerance")},
              "when a color shows up anywhere on the screen (or between from and to).",
              'DetectorAddColor("Red alert", #FF0000, "PlaySound(\\"ding\\")", 0x0, 400x200)'),
    "Change": ("change", [("do", "text"), ("from", "position", "START"), ("to", "position", "END"), ("percent", "number", 2)],
               lambda rt, a, c: {"area": _area(rt, a, c), "percent": _num_between(rt, a["percent"], 0.1, 100, c, "percent")},
               "when something moves or changes on the screen (or between from and to): at least percent (%) of it.",
               'DetectorAddChange("Chat moved", "Notify(\\"New chat\\")", 0x700, 500x1000, 5)'),
    "Sound": ("loud", [("do", "text"), ("level", "number", 20), ("time", "time", 0)],
              lambda rt, a, c: {"level": _num_between(rt, a["level"], 1, 100, c, "level"), "for_ms": _num_between(rt, a["time"], 0, 10000, c, "time")},
              "when the computer plays a sound louder than level (%), for at least time (ms).",
              'DetectorAddSound("Loud", "Notify(\\"Something is loud\\")", 40)'),
    "Mic": ("mic", [("do", "text"), ("level", "number", 20)],
            lambda rt, a, c: {"level": _num_between(rt, a["level"], 1, 100, c, "level")},
            "when the microphone hears something louder than level (%). Needs: pip install soundcard.",
            'DetectorAddMic("Clap", "ToolStart(\\"AutoClicker\\")", 60)'),
    "RecordedSound": ("sound_match", [("sound", "text"), ("do", "text"), ("similar", "number", 80)],
                      lambda rt, a, c: {"sound": _name(rt, a["sound"], c, "recorded sound"), "similar": _num_between(rt, a["similar"], 40, 99, c, "similar")},
                      "when a sound you recorded on the Detector page plays again. Needs: pip install soundcard.",
                      'DetectorAddRecordedSound("Bite", "Fish bite", "RightClick()")'),
    "Window": ("window", [("title", "text"), ("do", "text"), ("mode", "text", "opens")],
               lambda rt, a, c: {"title": _name(rt, a["title"], c, "window"), "mode": _choice(rt, a["mode"], _opts("window", "mode"), c, "mode")},
               'when a window opens (mode: "opens", "closes", "comes to the front" or "leaves the front").',
               'DetectorAddWindow("Game closed", "Roblox", "Notify(\\"Roblox closed\\")", "closes")'),
    "Idle": ("idle", [("do", "text"), ("time", "time", 300000), ("mode", "text", "you are away")],
             lambda rt, a, c: {"seconds": _num_between(rt, a["time"] / 1000, 1, 86400, c, "time (in seconds)"),
                               "mode": _choice(rt, a["mode"], _opts("idle", "mode"), c, "mode"), "own": "do not count"},
             'when you do nothing for time (mode="you come back": when you come back after it).',
             'DetectorAddIdle("Away", "ToolStop(\\"AutoClicker\\")", 5m)'),
    "Key": ("key", [("key", "key"), ("do", "text")],
            lambda rt, a, c: {"key": str(a["key"])},
            "when you press a key (or a combo), in any window.",
            'DetectorAddKey("Panic", "F8", "StopEverything()")'),
    "Time": ("time", [("at", "text"), ("do", "text"), ("days", "text", "every day")],
             lambda rt, a, c: {"at": "%02d:%02d" % _hhmm(rt, a["at"], c)[:2], "days": _days(rt, a["days"], c)},
             'at a time of day, like "18:30" (days: "every day", "weekdays", "weekend" or names like "Mon, Wed").',
             'DetectorAddTime("Shop", "02:00", "Notify(\\"The item shop changed\\")")'),
    "Every": ("every", [("time", "time"), ("do", "text")],
              lambda rt, a, c: {"minutes": _num_between(rt, a["time"] / 60000, 0.05, 10080, c, "time (3 seconds to a week)")},
              "again and again, every time (counted from the start of the Detector).",
              'DetectorAddEvery("Drink", 30m, "Flash(\\"Drink water!\\")")'),
    "Program": ("process", [("program", "text"), ("do", "text"), ("mode", "text", "starts")],
                lambda rt, a, c: {"name": _name(rt, a["program"], c, "program"), "mode": _choice(rt, a["mode"], _opts("process", "mode"), c, "mode")},
                'when a program starts (mode="closes": when it closes), by the name of its .exe.',
                'DetectorAddProgram("Game on", "FortniteClient-Win64-Shipping.exe", "StopwatchStart()")'),
    "File": ("file", [("folder", "text"), ("do", "text"), ("pattern", "text", "*"), ("mode", "text", "appears")],
             lambda rt, a, c: {"folder": _name(rt, a["folder"], c, "folder"), "pattern": str(a["pattern"]).strip() or "*",
                               "mode": _choice(rt, a["mode"], _opts("file", "mode"), c, "mode")},
             'when a new file appears in a folder (mode="appears or changes": also a changed one). ~ is your user folder.',
             'DetectorAddFile("Download", "~/Downloads", "Notify(\\"Downloaded\\")", "*.zip")'),
    "Clipboard": ("clipboard", [("do", "text"), ("contains", "text", "")],
                  lambda rt, a, c: {"contains": str(a["contains"])},
                  "when you copy something (that has this text).",
                  'DetectorAddClipboard("Link", "Notify(GetClipboard())", "https://")'),
    "Internet": ("internet", [("do", "text"), ("mode", "text", "goes down")],
                 lambda rt, a, c: {"mode": _choice(rt, a["mode"], _opts("internet", "mode"), c, "mode")},
                 'when the internet goes down (mode="comes back": when it comes back).',
                 'DetectorAddInternet("Offline", "ToolStop(\\"AutoClicker\\")")'),
    "CPU": ("cpu", [("do", "text"), ("percent", "number", 90), ("time", "time", 10000)],
            lambda rt, a, c: {"percent": _num_between(rt, a["percent"], 1, 100, c, "percent"),
                              "seconds": _num_between(rt, a["time"] / 1000, 1, 3600, c, "time (in seconds)")},
            "when the computer is busier than percent (%) for time.",
            'DetectorAddCPU("Busy", "Notify(\\"The PC is busy\\")", 95, 30s)'),
    "Battery": ("battery", [("do", "text"), ("mode", "text", "below"), ("percent", "number", 20)],
                lambda rt, a, c: {"mode": _choice(rt, a["mode"], _opts("battery", "mode"), c, "mode"),
                                  "percent": _num_between(rt, a["percent"], 1, 99, c, "percent")},
                'when the battery gets below percent (mode="the charger is unplugged": when it is unplugged).',
                'DetectorAddBattery("Low battery", "StopEverything()", "below", 15)'),
    "AppEvent": ("app", [("event", "text"), ("do", "text"), ("tool", "text", "any")],
                 lambda rt, a, c: {"event": _choice(rt, a["event"], _opts("app", "event"), c, "event"),
                                   "tool": "any" if str(a["tool"]).strip().lower() in ("", "any") else _tool(rt, a["tool"], c, macro=True)},
                 'when something happens in AutoKit: "a tool starts", "a tool stops", "the timer ends", "the stopwatch starts" '
                 'or "the stopwatch pauses" (tool: which one, or "any").',
                 'DetectorAddAppEvent("Timer done", "the timer ends", "ToolStart(\\"AutoClicker\\")")'),
    "Discord": ("discord", [("do", "text"), ("text", "text", ""), ("channel", "text", ""), ("names", "text", ""),
                            ("server", "text", ""), ("match", "text", "has"), ("who", "text", "anyone (also bots)"),
                            ("needs", "text", "anything")],
                lambda rt, a, c: {"text": str(a["text"]), "channels": str(a["channel"]), "names": str(a["names"]),
                                  "server": str(a["server"]), "match": _choice(rt, a["match"], _opts("discord", "match"), c, "match"),
                                  "from": _choice(rt, a["who"], _opts("discord", "from"), c, "who"),
                                  "needs": _choice(rt, a["needs"], _opts("discord", "needs"), c, "needs")},
                "when a Discord message arrives (read by your own bot: Detector page > Set up the bot). Empty values: "
                "every message. In do, DiscordMessage() gives the message and DiscordReply() answers it.",
                'DetectorAddDiscord("Start", "ToolStart(\\"AutoClicker\\")\\nDiscordReply(\\"Started!\\")", "!start")'),
    "Website": ("web", [("url", "text"), ("text", "text"), ("do", "text"), ("mode", "text", "shows this text"), ("minutes", "number", 5)],
                lambda rt, a, c: {"url": str(a["url"]).strip(), "text": str(a["text"]),
                                  "mode": _choice(rt, a["mode"], _opts("web", "mode"), c, "mode"),
                                  "minutes": _num_between(rt, a["minutes"], 0.5, 1440, c, "minutes")},
                'when a website shows a text (mode: "shows this text", "no longer shows this text" or "changes"; then the '
                "text can be empty). AutoKit checks it every few minutes in its hidden browser.",
                'DetectorAddWebsite("Back in stock", "https://www.example.com/item", "In stock", "Notify(\\"It is back!\\")")'),
    "WebNumber": ("web_number", [("url", "text"), ("mode", "text"), ("value", "number"), ("do", "text"), ("part", "text", ""),
                                 ("minutes", "number", 5)],
                  lambda rt, a, c: {"url": str(a["url"]).strip(), "part": str(a["part"]).strip(),
                                    "mode": _choice(rt, a["mode"], _opts("web_number", "mode"), c, "mode"),
                                    "value": _num_between(rt, a["value"], -1e12, 1e12, c, "value"),
                                    "minutes": _num_between(rt, a["minutes"], 0.5, 1440, c, "minutes")},
                  'when a number on a website (like a price) "is below" or "is above" the value, or "changes". part: a CSS '
                  "selector, like #price (empty: the first number of the website).",
                  'DetectorAddWebNumber("Cheap", "https://www.example.com/item", "is below", 20, "Notify(\\"Buy it now!\\")", "#price")'),
    "WebPicture": ("web_image", [("url", "text"), ("image", "image"), ("do", "text"), ("mode", "text", "appears"),
                                 ("accuracy", "number", 85), ("minutes", "number", 5)],
                   lambda rt, a, c: {"url": str(a["url"]).strip(), "image": _picture_name(rt, a["image"], c),
                                     "mode": _choice(rt, a["mode"], _opts("web_image", "mode"), c, "mode"),
                                     "accuracy": _num_between(rt, a["accuracy"], 50, 100, c, "accuracy"),
                                     "minutes": _num_between(rt, a["minutes"], 0.5, 1440, c, "minutes")},
                   "when a picture of the Image Library shows up at the top of a website (mode=\"goes away\": when it is "
                   "gone).", 'DetectorAddWebPicture("Live", "https://www.example.com", "Live badge", "Notify(\\"Live now\\")")'),
    "Text": ("text", [("text", "text"), ("do", "text"), ("mode", "text", "appears"), ("from", "position", "START"),
                      ("to", "position", "END")],
             lambda rt, a, c: {"text": " ".join(str(a["text"]).split()), "mode": _choice(rt, a["mode"], _opts("text", "mode"), c, "mode"),
                               "area": _area(rt, a, c)},
             "when a text shows up on the screen (Windows' own text reader; mode=\"goes away\": when it is gone).",
             'DetectorAddText("Won", "Victory", "Screenshot()")'),
}


def _detector_remove(rt, a):
    return bool(_app(rt, "DetectorRemove").detector_remove(_name(rt, a["name"], "DetectorRemove", "detector")))


def _detector_exists(rt, a):
    return bool(_app(rt, "DetectorExists").detector_exists(_name(rt, a["name"], "DetectorExists", "detector")))


# ------------------------------------------------------------------------------------------ what detectors watch, in a macro
def _image_gone(rt, a):
    from . import screen as scr
    args = dict(a)
    return bool(_wait_for(rt, a["timeout"], int(scr.WAIT_GAP * 1000), lambda: scr._look_image(rt, args, "WaitForImageGone") is False))


def _wait_pixel(rt, a):
    from . import screen as scr
    args = {"position": a["position"], "color": a["color"], "tolerance": a["tolerance"]}
    return bool(_wait_for(rt, a["timeout"], 30, lambda: scr.check_pixel(rt, args)))


def _mic(rt, app, cmd) -> float:
    try:
        return app.mic_level()
    except Exception as exc:          # no microphone, no soundcard library ...
        raise MacroError(rt.line, f"{cmd}: {exc}") from None


def _wait_mic(rt, a):
    app = _app(rt, "WaitForMic")
    if not 0 <= a["level"] <= 100:
        raise MacroError(rt.line, "WaitForMic: the level is a percent from 0 to 100.")
    return bool(_wait_for(rt, a["timeout"], 30, lambda: _mic(rt, app, "WaitForMic") >= a["level"]))


def _window_wait(gone: bool):
    cmd = "WaitForWindowClose" if gone else "WaitForWindowActive"

    def run(rt, a):
        title = _name(rt, a["title"], cmd, "window")
        test = (lambda: not rt.desk.exists(title)) if gone else (lambda: title.lower() in rt.desk.active_title().lower())
        return bool(_wait_for(rt, a["timeout"], 200, test))
    return run


def _program(rt, text, cmd) -> str:
    name = _name(rt, text, cmd, "program").lower()
    return name if "." in name else name + ".exe"


def _program_wait(closes: bool):
    cmd = "WaitForProgramClose" if closes else "WaitForProgram"

    def run(rt, a):
        app, name = _app(rt, cmd), _program(rt, a["name"], cmd)
        return bool(_wait_for(rt, a["timeout"], 1000, lambda: (name in app.process_names()) != closes))
    return run


def _wait_idle(rt, a):
    app = _app(rt, "WaitForIdle")
    need = a["time"] / 1000.0
    if need < 1:
        raise MacroError(rt.line, "WaitForIdle: the time is 1 second (1s) or more.")
    return bool(_wait_for(rt, a["timeout"], 200, lambda: app.idle_seconds(False) >= need))


def _wait_input(rt, a):
    app = _app(rt, "WaitForInput")
    last = [app.idle_seconds(False)]

    def back():
        now = app.idle_seconds(False)
        moved = now < last[0] - 0.05          # the time since your last input started again
        last[0] = now
        return moved
    return bool(_wait_for(rt, a["timeout"], 50, back))


def _wait_clipboard(rt, a):
    app = _app(rt, "WaitForClipboard")
    want = str(a["contains"]).lower()
    seq = [app.clipboard_seq()]

    def copied():
        now = app.clipboard_seq()
        if now == seq[0]:
            return None
        seq[0] = now
        text = app.clipboard_text() or ""
        if want and want not in text.lower():
            return None
        return text or True
    return _wait_for(rt, a["timeout"], 100, copied)


def _wait_net(online: bool):
    cmd = "WaitForOnline" if online else "WaitForOffline"

    def run(rt, a):
        app = _app(rt, cmd)
        return bool(_wait_for(rt, a["timeout"], 500, lambda: app.online() is online))
    return run


def _wait_time(rt, a):
    h, m, s = _hhmm(rt, a["at"], "WaitForTime")
    now = datetime.datetime.now()
    when = now.replace(hour=h, minute=m, second=s, microsecond=0)
    if when <= now:
        when += datetime.timedelta(days=1)
    target = when.timestamp()
    while True:                                # (the wall clock: right after sleep, too)
        left = target - time.time()
        if left <= 0:
            return True
        rt.wait(min(left * 1000, 1000))


# ------------------------------------------------------------------------------------------ pictures
def _grab(rt, a, cmd):
    from . import screen as scr
    box = scr._box(rt, a["from"], a["to"], cmd)
    try:
        return rt.screen_io.grab(box), box
    except ImportError:
        raise MacroError(rt.line, scr.NEEDS_LIBS) from None


def _take_picture(rt, a):
    shot, box = _grab(rt, a, "TakePicture")
    if box["width"] < 2 or box["height"] < 2:
        raise MacroError(rt.line, "TakePicture: the area is too small.")
    name = str(a["name"]).strip()
    try:
        item = _app(rt, "TakePicture").take_picture(name, shot)
    except Exception as exc:          # a wrong name, a full disk ...
        raise MacroError(rt.line, f"TakePicture: {exc}") from None
    if rt.images is not None and item.get("path"):    # usable at once in this macro
        rt.images[item["name"].lower()] = (item["name"], item["path"])
        rt.images[str(item["id"])] = (item["name"], item["path"])
    return item["name"]


def _screenshot(rt, a):
    shot, _box = _grab(rt, a, "Screenshot")
    try:
        return _app(rt, "Screenshot").screenshot(shot)
    except OSError as exc:
        raise MacroError(rt.line, f"Screenshot: {exc}") from None


# ------------------------------------------------------------------------------------------ the table
def commands(Command, P, SCREEN_END, SCREEN_START):
    dc, tl, dt, sc, wn, tm, tg = "Discord", "Tools", "Detector", "Screen", "Windows", "Time", "Timing"
    out = [
        # Discord ---------------------------------------------------------------------------------
        Command("DiscordSend", [P("text", "text"), P("picture", "text", "nothing")],
                'Send a message to your Discord channel, through your webhook link (Detector page > an action "Send a Discord '
                'message" > Put in the link). picture: "nothing", "screen", "window" (the window in front), "web" (the '
                "website of the hidden browser), or a picture file (like the one Screenshot() gives back).",
                'DiscordSend("The farm is done!", "screen")', _discord_send, dc, waits=True),
        Command("WaitForDiscordMessage", [P("text", "text", ""), P("timeout", "time", 0), P("channel", "text", ""),
                                          P("names", "text", ""), P("server", "text", ""), P("match", "text", "has"),
                                          P("who", "text", "anyone (also bots)"), P("needs", "text", "anything")],
                "Wait for a new message in your Discord server, read by your own bot (Detector page > a detector \"A Discord "
                'message arrives\" > Set up the bot). text: what it must have (match: "has", "is" or "starts with"; empty = '
                'any message). channel and names: one or more, with commas. who: "anyone (also bots)", "people only (not '
                'bots)" or "bots only". needs: "anything", "a picture", "a file", "a link" or "a mention of the bot". Gives '
                "back the message's text, or false if the timeout passed. Messages that come while the macro does other "
                "things are kept for the next wait.",
                'Order = WaitForDiscordMessage("!", 0, "commands", match="starts with")', _discord_wait, dc,
                returns="text", waits=True),
        Command("DiscordMessage", [P("part", "text", "text")],
                'Gives back a part of the last Discord message (WaitForDiscordMessage, or the one that made a Discord '
                'detector fire): "text", "author", "channel", "server", "link" or "picture" (the address of its first picture). '
                '"" if there is none.', 'Log(DiscordMessage("author"), "wrote:", DiscordMessage())', _discord_message, dc,
                returns="text"),
        Command("DiscordReply", [P("text", "text"), P("picture", "text", "nothing")],
                'Answer the last Discord message, with your bot, in its channel. picture: "nothing", "screen", "window", "web" '
                "or a picture file.",
                'DiscordReply("Here is my screen:", "screen")', _discord_reply, dc, waits=True),
        # the tools ----------------------------------------------------------------------------------
        Command("ToolStart", [P("tool", "text"), P("profile", "text", "")],
                'Start a tool: "AutoClicker", "AutoPress", "Screen Finder" or "Detector". With a profile (a name from the '
                "tool's Profiles card), that profile is loaded first. If it cannot start, the macro stops with the reason.",
                'ToolStart("AutoClicker", "Fast clicks")', _tool_start, tl),
        Command("ToolStop", [P("tool", "text")], "Stop a tool (nothing happens if it is not running).", 'ToolStop("AutoClicker")',
                _tool_stop, tl),
        Command("ToolRunning", [P("tool", "text")], 'Is a tool running now? ("Macro" is this macro: always true.)',
                'Busy = ToolRunning("Screen Finder")', _tool_running, tl, returns="bool"),
        Command("WaitForToolEnd", [P("tool", "text"), P("timeout", "time", 0)],
                "Wait until a tool stops (by itself, or you stopped it). Gives back true, or false if the timeout passed. "
                "Timeout 0 = no limit.", 'ToolStart("Screen Finder")\nWaitForToolEnd("Screen Finder", 1m)', _wait_tool_end, tl,
                returns="bool", waits=True),
        Command("LoadProfile", [P("tool", "text"), P("name", "text")],
                "Load one of a tool's profiles (its page shows it). It does not start the tool.",
                'LoadProfile("AutoPress", "Farming")', _load_profile, tl),
        Command("StopEverything", [], "Stop every tool and this macro, like the emergency stop key.",
                "StopEverything()", _stop_everything, tl),
        # detectors made by a macro -----------------------------------------------------------------
        Command("DetectorRemove", [P("name", "text")], "Remove a detector from the Detector page, by its name. Gives back "
                "true, or false if there was none.", 'DetectorRemove("Boss")', _detector_remove, dt, returns="bool"),
        Command("DetectorExists", [P("name", "text")], "Is there a detector with this name (on or off)?",
                'There = DetectorExists("Boss")', _detector_exists, dt, returns="bool"),
    ]
    for suffix, (kind, params, trigger, text, example) in ADD.items():
        ps = [P("name", "text")]
        for p in params:
            default = p[2] if len(p) > 2 else None
            default = SCREEN_START if default == "START" else SCREEN_END if default == "END" else default
            ps.append(P(p[0], p[1]) if len(p) == 2 else P(p[0], p[1], default))
        out.append(Command(f"DetectorAdd{suffix}", ps,
                           f"Add a detector (it stays on the Detector page, switched on) that runs the macro code in do {text} "
                           "A detector with the same name is replaced. Start watching with DetectorStart().",
                           example, _adder(kind, f"DetectorAdd{suffix}", trigger), dt))
    out += [
        # what detectors watch, in a macro -------------------------------------------------------------
        Command("WaitForImageGone", [P("image", "image"), P("timeout", "time", 0), P("from", "position", SCREEN_START),
                                     P("to", "position", SCREEN_END), P("accuracy", "number", 85)],
                "Wait until a picture is no longer on the screen. Gives back true, or false if the timeout passed first.",
                'WaitForImageGone("Loading", 30s)', _image_gone, sc, returns="bool", waits=True),
        Command("WaitForPixel", [P("position", "position"), P("color", "color"), P("timeout", "time", 0),
                                 P("tolerance", "number", 10)],
                "Wait until the pixel at a position has this color. Gives back true, or false if the timeout passed.",
                "WaitForPixel(750x550, #00FF00, 10s)", _wait_pixel, sc, returns="bool", waits=True),
        Command("MicLevel", [], "Gives back how loud the microphone is right now: 0 to 100 (%). Needs: pip install soundcard.",
                "Talking = MicLevel() > 20", lambda rt, a: round(_mic(rt, _app(rt, "MicLevel"), "MicLevel"), 1), dt,
                returns="number"),
        Command("WaitForMic", [P("level", "number", 10), P("timeout", "time", 0)],
                "Wait until the microphone hears something louder than level (%). Gives back true, or false if the timeout "
                "passed. Needs: pip install soundcard.", "WaitForMic(30)", _wait_mic, dt, returns="bool", waits=True),
        Command("WaitForWindowClose", [P("title", "text"), P("timeout", "time", 0)],
                "Wait until no open window's title has this text any more. Gives back true, or false if the timeout passed.",
                'WaitForWindowClose("Roblox")', _window_wait(True), wn, returns="bool", waits=True),
        Command("WaitForWindowActive", [P("title", "text"), P("timeout", "time", 0)],
                "Wait until a window whose title has this text is in front. Gives back true, or false if the timeout passed.",
                'WaitForWindowActive("Roblox", 1m)', _window_wait(False), wn, returns="bool", waits=True),
        Command("WaitForClipboard", [P("contains", "text", ""), P("timeout", "time", 0)],
                "Wait until something is copied (that has this text). Gives back the copied text, or false if the timeout "
                "passed.", 'Link = WaitForClipboard("https://")', _wait_clipboard, wn, returns="text", waits=True),
        Command("WaitForProgram", [P("name", "text"), P("timeout", "time", 0)],
                'Wait until a program runs, like "notepad.exe" (.exe may be left out). Gives back true, or false if the '
                "timeout passed.", 'WaitForProgram("RobloxPlayerBeta")', _program_wait(False), dt, returns="bool", waits=True),
        Command("WaitForProgramClose", [P("name", "text"), P("timeout", "time", 0)],
                "Wait until a program no longer runs. Gives back true, or false if the timeout passed.",
                'WaitForProgramClose("RobloxPlayerBeta")', _program_wait(True), dt, returns="bool", waits=True),
        Command("WaitForIdle", [P("time", "time"), P("timeout", "time", 0)],
                "Wait until you have not moved the mouse or pressed a key for this time (AutoKit's own clicks and keys do "
                "not count). Gives back true, or false if the timeout passed.", "WaitForIdle(5m)", _wait_idle, dt,
                returns="bool", waits=True),
        Command("WaitForInput", [P("timeout", "time", 0)],
                "Wait until you move the mouse or press a key (you are back). Gives back true, or false if the timeout passed.",
                "WaitForInput()", _wait_input, dt, returns="bool", waits=True),
        Command("WaitForOnline", [P("timeout", "time", 0)], "Wait until the computer is connected to the internet. Gives "
                "back true, or false if the timeout passed.", "WaitForOnline(5m)", _wait_net(True), dt, returns="bool", waits=True),
        Command("WaitForOffline", [P("timeout", "time", 0)], "Wait until the internet goes down. Gives back true, or false "
                "if the timeout passed.", "WaitForOffline()", _wait_net(False), dt, returns="bool", waits=True),
        # the clock --------------------------------------------------------------------------------
        Command("WaitForTime", [P("at", "text")], 'Wait until a time of day, like "18:30" or "07:05:30" (today, or tomorrow '
                "if it has passed).", 'WaitForTime("18:30")', _wait_time, tm, waits=True),
        Command("Clock", [], 'Gives back the time of day, like "18:30:05".', 'Log("Now:", Clock())',
                lambda rt, a: time.strftime("%H:%M:%S"), tm, returns="text"),
        Command("Hour", [], "Gives back the hour of the day: 0 to 23.", "Late = Hour() >= 22", lambda rt, a: time.localtime().tm_hour,
                tm, returns="number"),
        Command("Minute", [], "Gives back the minute of the hour: 0 to 59.", "Log(Minute())",
                lambda rt, a: time.localtime().tm_min, tm, returns="number"),
        Command("Weekday", [], 'Gives back the day of the week, like "Monday".', 'Weekend = Weekday() = "Saturday"',
                lambda rt, a: WEEKDAYS[time.localtime().tm_wday], tm, returns="text"),
        Command("Date", [], 'Gives back today\'s date, like "2026-12-26".', 'Log("Today is", Date())',
                lambda rt, a: time.strftime("%Y-%m-%d"), tm, returns="text"),
        # more of the Timing page ----------------------------------------------------------------------
        Command("StopwatchRunning", [], "Is the stopwatch of the Timing page running right now?", "Going = StopwatchRunning()",
                lambda rt, a: _app(rt, "StopwatchRunning").stopwatch_running(), tg, returns="bool"),
        Command("StopwatchLaps", [], "Gives back how many laps the stopwatch has.", "Log(StopwatchLaps())",
                lambda rt, a: _app(rt, "StopwatchLaps").stopwatch_laps(), tg, returns="number"),
        Command("TimerRunning", [], "Is the timer of the Timing page running right now?", "Counting = TimerRunning()",
                lambda rt, a: bool(_app(rt, "TimerRunning").timer_running()), tg, returns="bool"),
        Command("TimerSet", [P("time", "time")], "Set the timer to a time without starting it (a running timer stops).",
                "TimerSet(10m)", _timer_set, tg),
        # pictures -------------------------------------------------------------------------------------
        Command("TakePicture", [P("name", "text"), P("from", "position", SCREEN_START), P("to", "position", SCREEN_END)],
                "Take a picture of the screen (or of the area between from and to) into the Image Library. Gives back its "
                'name (if the name is taken, a number is added, like "Enemy 2"), which the searches can use at once.',
                'Pic = TakePicture("Item", 800x400, 900x500)\nFound = WaitForImage(Pic, 5s)', _take_picture, sc,
                returns="text"),
        Command("Screenshot", [P("from", "position", SCREEN_START), P("to", "position", SCREEN_END)],
                "Save a picture of the screen (or of an area) in the folder \"screenshots\" of AutoKit's data folder. "
                "Gives back the file's path.", 'File = Screenshot()', _screenshot, sc, returns="text"),
    ]
    return out


def _stop_everything(rt, a):
    from .runtime import StopMacro
    _app(rt, "StopEverything").stop_everything()
    raise StopMacro                    # this macro ends here too (also when it runs inside a detector)


def _timer_set(rt, a):
    ms = a["time"]
    if not 1000 <= ms <= 100 * 3600 * 1000:
        raise MacroError(rt.line, "TimerSet: the time is from 1 second (1s) to 100 hours.")
    _app(rt, "TimerSet").timer_set(ms)
