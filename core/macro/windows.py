"""The macro commands for windows and the clipboard (they use rt.desk: the real Windows
desktop, or a fake one in the tests)."""
from __future__ import annotations

from .. import clock
from .values import MacroError

WINDOW_CHECK_GAP = 0.1   # seconds between two looks while waiting for a window


def _text(rt, a, cmd: str) -> str:
    title = str(a["title"]).strip()
    if not title:
        raise MacroError(rt.line, f'{cmd}: write a part of the window\'s title, like {cmd}("Notepad").')
    return title


def window_active(rt, a):
    return _text(rt, a, "WindowActive").lower() in rt.desk.active_title().lower()


def window_exists(rt, a):
    return rt.desk.exists(_text(rt, a, "WindowExists"))


def focus_window(rt, a):
    return bool(rt.desk.focus(_text(rt, a, "FocusWindow")))


def wait_for_window(rt, a):
    title = _text(rt, a, "WaitForWindow")
    timeout = a["timeout"] / 1000.0
    started = clock.perf()
    while True:
        rt.tick_report()
        if rt.desk.exists(title):
            return True
        if timeout and clock.perf() - started >= timeout:
            return False
        if clock.wait_or_stop(rt.stop, WINDOW_CHECK_GAP):
            from .runtime import StopMacro
            raise StopMacro


def set_clipboard(rt, a):
    try:
        rt.desk.set_clipboard(a["text"])
    except OSError as exc:
        raise MacroError(rt.line, f"SetClipboard: {exc}") from None


def get_clipboard(rt, a):
    try:
        return rt.desk.get_clipboard()
    except OSError as exc:
        raise MacroError(rt.line, f"GetClipboard: {exc}") from None
