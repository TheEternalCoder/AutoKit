"""V2.5.0: macro commands that read the screen with the text finder (core/ocr.py: Windows' own
text reader): FindText, WaitForText, WaitForTextGone, ReadText, ReadNumber.

They look at the screen (or an area of it) like SearchForImage, and they never read AutoKit's own
window (its macro code has the same words in it). In test mode they look for real, too.
"""
from __future__ import annotations

from .. import clock
from ..validation import number_in
from .values import MacroError, Spot


def _words(rt, a, cmd: str, memo=None):
    """(words, box) of the area, or (None, box) when the screen did not change since the last look."""
    from .. import ocr
    from . import screen as scr
    box = scr._box(rt, a["from"], a["to"], cmd)
    try:
        shot = rt.screen_io.grab(box)
    except ImportError:
        raise MacroError(rt.line, scr.NEEDS_LIBS) from None
    if memo is not None and scr._unchanged(memo, shot):
        return memo.get("words"), box
    ignore = [(l - box["left"], t - box["top"], r - box["left"], b - box["top"]) for l, t, r, b in own_boxes()]
    try:
        words = ocr.read(shot, ignore)
    except ocr.OcrError as exc:
        raise MacroError(rt.line, f"{cmd}: {exc}") from None
    if memo is not None:
        memo["words"] = words
    return words, box


def own_boxes() -> list:
    from ..winutil import own_boxes as boxes
    return boxes()


def _want(rt, a, cmd: str) -> str:
    text = " ".join(str(a["text"]).split())
    if not text:
        raise MacroError(rt.line, f'{cmd}: write the text to look for, like {cmd}("Play").')
    return text


def _look(rt, a, cmd, memo=None):
    from .. import ocr
    words, box = _words(rt, a, cmd, memo)
    hit = ocr.find(words or [], _want(rt, a, cmd))
    if hit is None:
        return False
    cx, cy = hit.center
    return Spot(box["left"] + cx, box["top"] + cy, hit.score)


def _wait(rt, a, cmd, gone: bool):
    timeout = a["timeout"] / 1000.0
    started = clock.perf()
    memo: dict = {}
    while True:
        rt.tick_report()
        t0 = clock.perf()
        found = _look(rt, a, cmd, memo)
        if (found is False) == gone:
            return found if not gone else True
        if timeout and clock.perf() - started >= timeout:
            return False
        spent = clock.perf() - t0
        rt.wait(max(1.0, 250 - spent * 1000))


def _read(rt, a):
    from .. import ocr
    words, _box = _words(rt, a, "ReadText")
    return ocr.text_of(words or [])


def _read_number(rt, a):
    from .. import ocr
    words, _box = _words(rt, a, "ReadNumber")
    text = ocr.text_of(words or [])
    value = number_in(text)
    if value is None:
        raise MacroError(rt.line, f'ReadNumber: there is no number in that part of the screen (it reads: "{" ".join(text.split())[:60]}").')
    return value


def commands(Command, P, END, START):
    g = "Screen"
    area = [P("from", "position", START), P("to", "position", END)]
    return [
        Command("FindText", [P("text", "text")] + area,
                "Look for a text on the screen (or between from and to) with Windows' own text reader. Gives back where it "
                "is, or false. Upper and lower case do not matter. AutoKit's own window is not read.",
                'Spot = FindText("Play")\nif Spot:\n    MoveMouse(Spot)\n    LeftClick()\nend',
                lambda rt, a: _look(rt, a, "FindText"), g, returns="spot", waits=True),
        Command("WaitForText", [P("text", "text"), P("timeout", "time", 0)] + area,
                "Wait until a text shows up on the screen. Gives back where it is, or false if the timeout passed first "
                "(0 = no limit).", 'Spot = WaitForText("Victory", 2m)', lambda rt, a: _wait(rt, a, "WaitForText", False),
                g, returns="spot", waits=True),
        Command("WaitForTextGone", [P("text", "text"), P("timeout", "time", 0)] + area,
                "Wait until a text is no longer on the screen. Gives back true, or false if the timeout passed first.",
                'WaitForTextGone("Loading", 30s)', lambda rt, a: _wait(rt, a, "WaitForTextGone", True), g,
                returns="bool", waits=True),
        Command("ReadText", area, "Read the text on the screen (or between from and to). Gives back the text, one line of "
                "text per line.", "Log(ReadText(100x100, 600x300))", _read, g, returns="text", waits=True),
        Command("ReadNumber", area, 'Read the first number on the screen between from and to ("Coins: 1,250" gives 1250). '
                "If there is no number, the macro stops with the reason.", "Coins = ReadNumber(1500x20, 1900x80)\n"
                "if Coins >= 1000:\n    Notify(\"1000 coins!\")\nend", _read_number, g, returns="number", waits=True),
    ]
