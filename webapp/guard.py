"""Games where AutoKit stays off (Settings > Games where AutoKit stays off).

Some games forbid macros and can ban your account. When one of the games on your list is in
front, no tool starts, and the tools that run are stopped. The list is empty until you add
one. It looks only while a tool runs (a few times a second), and only at the name of the
window in front and of its program.
"""
from __future__ import annotations

import logging

from core import winutil

log = logging.getLogger(__name__)
EVERY_MS = 300
MAX_GAMES = 50
_BROWSERS = ("chrome", "msedge", "firefox", "opera", "brave", "vivaldi", "iexplore", "browser")


def is_game(name: str, title: str, program: str) -> bool:
    """Is the window in front the game `name`? "Fortnite" is, by its title or by its program
    (FortniteClient-Win64-Shipping.exe). A web page about it ("Fortnite shop - Chrome") is not."""
    name, title = " ".join(name.lower().split()), " ".join(title.lower().split())
    program = program.lower().removesuffix(".exe")
    if not name:
        return False
    if title == name or program == name.removesuffix(".exe"):
        return True
    if any(b in program for b in _BROWSERS):
        return False
    short = name.removesuffix(".exe").replace(" ", "")
    return title.startswith(name) or (len(short) >= 3 and short in program.replace(" ", ""))


class GameGuard:
    def __init__(self, ctl):
        self.ctl = ctl
        self.front = winutil.front_window       # (tests put a pretend one here)
        self._job = None
        ctl.bus.on("running_changed", lambda _tool, value: value and self.watch())

    def games(self) -> list:
        saved = self.ctl.settings.get("blocked_games")
        return [g for g in saved if isinstance(g, str) and g.strip()][:MAX_GAMES] if isinstance(saved, list) else []

    def set_games(self, names) -> dict:
        out = []
        for n in names if isinstance(names, list) else []:
            n = " ".join(str(n).split())[:80]
            if len(n) < 2:
                return {"ok": False, "message": "Write the name of the game (2 letters or more)."}
            if n.lower() not in (x.lower() for x in out):
                out.append(n)
        if len(out) > MAX_GAMES:
            return {"ok": False, "message": f"{MAX_GAMES} games at most."}
        self.ctl.settings.set("blocked_games", out)
        self.watch()
        return {"ok": True, "games": out}

    def hit(self) -> str:
        """The game on the list that is in front now, or ""."""
        games = self.games()
        if not games:
            return ""
        try:
            title, program = self.front()
        except Exception:
            log.exception("Could not read the window in front")
            return ""
        return next((g for g in games if is_game(g, title, program)), "")

    def watch(self) -> None:
        if self._job is None and self.games() and self.ctl.appstate.running_tools():
            self._job = self.ctl.loop.after(EVERY_MS, self._tick)

    def _tick(self) -> None:
        self._job = None
        if not self.ctl.appstate.running_tools():
            return
        game = self.hit()
        if game:
            stopped = self.ctl.appstate.stop_all()
            self.ctl.inputs.release_everything()
            if stopped:
                self.ctl.toast(f"Stopped: {game} is in front, and it is on your list of games where AutoKit stays off.", "warn", 8000)
                log.info("Stopped the tools: a game on the list is in front")
        self.watch()
