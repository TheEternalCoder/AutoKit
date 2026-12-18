"""Is there a newer AutoKit? Once a day it asks GitHub for the name of the newest version and
Home shows a small note if there is one. Nothing about you or this computer is sent, and it
downloads nothing: the button only opens the page of the new version in your browser.
Settings > About has the switch.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

from core import paths

log = logging.getLogger(__name__)
ASK = f"https://api.github.com/repos/{paths.AUTHOR}/AutoKit/releases/latest"
PAGE = f"{paths.PROJECT_URL}/releases/latest"
EVERY = 24 * 3600          # seconds between two questions
AGAIN = 3 * 3600           # ... after one that did not work (no internet)
FIRST_MS = 8000            # after the start: first the app, then this


def numbers(text) -> tuple | None:
    """"V2.1.0" -> (2, 1, 0), "v2" -> (2, 0, 0). None when it is not a version."""
    number = r"(\d{1,2})(?:\.(\d{1,4}))?(?:\.(\d{1,4}))?"
    text = str(text or "")
    m = re.search(r"(?<![A-Za-z])[vV]\.?\s?" + number + r"(?!\d)", text) or re.fullmatch(rf"\s*{number}\s*", text)
    return tuple(int(x or 0) for x in m.groups()) if m else None


def newer(text, mine: str) -> bool:
    a, b = numbers(text), numbers(mine)
    return a is not None and b is not None and a > b


def fetch() -> str:
    """The name of the newest version on GitHub, like "V2.1.0" (OSError or ValueError if it did not work)."""
    import urllib.request
    ask = urllib.request.Request(ASK, headers={"Accept": "application/vnd.github+json", "User-Agent": "AutoKit"})
    with urllib.request.urlopen(ask, timeout=10) as answer:      # noqa: S310  (always the address above)
        data = json.loads(answer.read(300_000))
    for key in ("tag_name", "name"):
        if isinstance(data, dict) and isinstance(data.get(key), str) and numbers(data[key]):
            return re.sub(r"[^\w. -]", "", str(data[key])).strip()[:20]
    raise ValueError("no version in the answer")


class UpdateCheck:
    def __init__(self, ctl):
        self.ctl = ctl
        self.fetch = fetch         # (tests put their own here)
        self.tried = 0.0           # when the last question was sent (this start)
        self._busy = False

    def _saved(self) -> dict:
        saved = self.ctl.settings.get("updates")
        return saved if isinstance(saved, dict) else {}

    def _save(self, **change) -> None:
        self.ctl.settings.set("updates", dict(self._saved(), **change))

    @property
    def on(self) -> bool:
        return self._saved().get("on") is not False

    def set_on(self, on) -> dict:
        self._save(on=bool(on))
        self.maybe()
        return self.state()

    def state(self) -> dict:
        """For the page: {"on", "new": the newer version or "", "hidden": "Not now" was chosen for it}."""
        saved = self._saved()
        latest = str(saved.get("latest") or "")[:20]
        new = latest if newer(latest, paths.VERSION) else ""
        return {"on": self.on, "new": new, "hidden": bool(new) and saved.get("hidden") == new}

    def hide(self) -> dict:
        """"Not now": no note about this version any more (about the next one: yes)."""
        self._save(hidden=self.state()["new"])
        return self.state()

    # -- asking ---------------------------------------------------------------------------------
    def start(self) -> None:
        self.ctl.loop.after(FIRST_MS, self._tick)

    def _tick(self) -> None:
        self.maybe()
        self.ctl.loop.after(3600 * 1000, self._tick)        # (AutoKit can stay open for days)

    def maybe(self) -> None:
        """Ask, if it is on and the last answer is a day old."""
        last = self._saved().get("asked")
        last = last if isinstance(last, (int, float)) and not isinstance(last, bool) else 0
        age = time.time() - last
        if self.on and not (0 <= age < EVERY) and not (self.tried and time.monotonic() - self.tried < AGAIN):
            self.ask()

    def ask(self, by_user: bool = False) -> bool:
        if self._busy:
            return False
        self._busy = True
        self.tried = time.monotonic()

        def work():
            try:
                latest, problem = self.fetch(), ""
            except Exception as exc:                 # no internet, GitHub is down, an odd answer ...
                latest, problem = "", f"{type(exc).__name__}: {exc}"
            self.ctl.loop.call(self._answer, latest, problem, by_user)
        threading.Thread(target=work, name="update-check", daemon=True).start()
        return True

    def _answer(self, latest: str, problem: str, by_user: bool) -> None:
        self._busy = False
        if problem:
            log.info("Could not ask for the newest version: %s", problem)
            if by_user:
                self.ctl.toast("Could not ask GitHub for the newest version. Is there internet?", "warn", 5000)
            return
        self._save(latest=latest, asked=round(time.time()))
        st = self.state()
        log.info("The newest version is %s", latest)
        self.ctl.push({"t": "update", "state": st})
        if by_user:
            self.ctl.toast(f"AutoKit {st['new']} is out. You have {paths.VERSION}." if st["new"]
                           else f"You have the newest version ({paths.VERSION}).", "ok", 6000)
