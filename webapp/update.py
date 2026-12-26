"""Is there a newer AutoKit? Once a day it asks GitHub for the name of the newest version, and a small note
shows up if there is one. Nothing about you or this computer is sent. Settings > About has the switch.

Nothing is downloaded by itself. "Update now" (only in the installed AutoKit) gets the new version from GitHub,
checks that it is the right and complete file, and starts it: that is the same setup file that you can
download there yourself. It closes AutoKit, puts the new version in its place and opens it again.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from core import installed, paths
from core.versions import newer, numbers

from .backup import _patient

log = logging.getLogger(__name__)
ASK = f"https://api.github.com/repos/{paths.AUTHOR}/AutoKit/releases/latest"
PAGE = f"{paths.PROJECT_URL}/releases/latest"
EVERY = 24 * 3600          # seconds between two questions
AGAIN = 3 * 3600           # ... after one that did not work (no internet)
FIRST_MS = 8000            # after the start: first the app, then this
FILES = f"{paths.PROJECT_URL}/releases/download/"     # every file of every version is there, and nowhere else
FOLDER = "AutoKit update"  # (in the temporary folder: the downloaded setup file, until the new version runs)
BIGGEST = 600_000_000      # bytes


def ask_github() -> dict:
    """What GitHub says about the newest version (OSError or ValueError if it did not work)."""
    import urllib.request
    ask = urllib.request.Request(ASK, headers={"Accept": "application/vnd.github+json", "User-Agent": "AutoKit"})
    with urllib.request.urlopen(ask, timeout=10) as answer:      # noqa: S310  (always the address above)
        data = json.loads(answer.read(1_000_000))
    if not isinstance(data, dict):
        raise ValueError("GitHub gave an odd answer.")
    return data


def name_in(data: dict) -> str:
    for key in ("tag_name", "name"):
        if isinstance(data.get(key), str) and numbers(data[key]):
            return re.sub(r"[^\w. -]", "", data[key]).strip()[:20]
    raise ValueError("GitHub gave an odd answer.")


def fetch() -> str:
    """The name of the newest version on GitHub, like "V2.1.0"."""
    return name_in(ask_github())


def setup_file_in(data: dict) -> dict:
    """The setup file of that version: {"version", "name", "url", "size", "sha256" ("" = GitHub does not say)}."""
    version = name_in(data)
    want = f"autokit_{version}_app.exe".lower()
    for a in data.get("assets") if isinstance(data.get("assets"), list) else []:
        if isinstance(a, dict) and str(a.get("name")).lower() == want and str(a.get("browser_download_url")).startswith(FILES):
            size, digest = a.get("size"), str(a.get("digest") or "")
            if not isinstance(size, int) or not 1_000_000 < size < BIGGEST:
                raise ValueError("GitHub gave an odd answer.")
            return {"version": version, "name": a["name"], "url": a["browser_download_url"], "size": size,
                    "sha256": digest[7:].lower() if digest.startswith("sha256:") else ""}
    raise ValueError(f"AutoKit {version} has no setup file on GitHub yet.")


def open_url(url: str):
    import urllib.request
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AutoKit"}), timeout=20)      # noqa: S310  (only FILES)


def clean_up() -> None:
    """The downloaded file is not needed any more."""
    shutil.rmtree(Path(tempfile.gettempdir()) / FOLDER, ignore_errors=True)


class Cancelled(Exception):
    pass


class UpdateCheck:
    def __init__(self, ctl):
        self.ctl = ctl
        self.fetch = fetch         # (tests put their own here, and for the next three)
        self.ask_github, self.open_url, self.run_setup = ask_github, open_url, self._run_setup
        self.can = installed.is_installed_copy()      # "Update now" is for the installed AutoKit
        self.tried = 0.0           # when the last question was sent (this start)
        self._busy = False
        self.now = None            # "Update now": {"step": "load" | "check" | "start", "part": 0.42} while it works
        self._cancel = False
        self.asked = False         # you clicked "Is there a new version?": the answer is shown also when the switch is off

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
        return {"on": self.on, "new": new, "hidden": bool(new) and saved.get("hidden") == new, "can": self.can, "now": self.now, "asked": self.asked}

    def hide(self) -> dict:
        """"Not now": no note about this version any more (about the next one: yes)."""
        self.asked = False
        self._save(hidden=self.state()["new"])
        return self.state()

    # -- asking ---------------------------------------------------------------------------------
    def start(self) -> None:
        self.ctl.loop.after(FIRST_MS, self._tick)
        if self.can:
            self.ctl.loop.after(60_000, clean_up)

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
        if by_user:                                   # ("Not now" was for the note that comes by itself)
            self.asked = bool(st["new"])
            if st["hidden"]:
                self._save(hidden="")
            st = self.state()
        self.ctl.push({"t": "update", "state": st})
        if by_user:
            self.ctl.toast(f"AutoKit {st['new']} is out. You have {paths.VERSION}." if st["new"]
                           else f"You have the newest version ({paths.VERSION}).", "ok", 6000)

    # -- "Update now" ------------------------------------------------------------------------------
    def update_now(self) -> dict:
        if not self.can:
            return {"ok": False, "message": "This AutoKit is not installed: get the new version from GitHub."}
        if self.now is None:
            self._cancel = False
            self.now = {"step": "load", "part": 0}
            self.ctl.push({"t": "update", "state": self.state()})          # (not in the answer: that could come after the next state)
            threading.Thread(target=self._update, name="update", daemon=True).start()
        return {"ok": True}

    def cancel(self) -> dict:
        self._cancel = True
        return self.state()

    def _show(self, now) -> None:
        self.now = now
        self.ctl.push({"t": "update", "state": self.ctl.loop.call(self.state)})

    def _update(self) -> None:
        try:
            info = setup_file_in(self.ask_github())
            if not newer(info["version"], paths.VERSION):
                raise ValueError(f"You have the newest version ({paths.VERSION}).")
            file = self._download(info)
            self._show({"step": "start", "part": 1})
            log.info("Starting the setup of %s", info["version"])
            self.run_setup(file)                           # (it closes this AutoKit in a moment)
            time.sleep(40)
            self._show(None)                               # (still here: you closed the setup window)
        except Cancelled:
            log.info("The update was cancelled")
            clean_up()
            self._show(None)
        except Exception as exc:
            log.warning("The update did not work: %s", exc, exc_info=not isinstance(exc, ValueError))
            why = str(exc) if isinstance(exc, ValueError) else "GitHub did not answer. Is there internet?"
            clean_up()
            self._show(None)
            self.ctl.toast(f"The update did not work, and nothing was changed. {why}", "error", 12000)

    def _download(self, info: dict) -> Path:
        folder = Path(tempfile.gettempdir()) / FOLDER
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        file, part = folder / info["name"], folder / "download.part"
        if shutil.disk_usage(folder).free < info["size"] * 5:
            raise ValueError("There is not enough free space.")
        digest, got, shown = hashlib.sha256(), 0, 0.0
        with self.open_url(info["url"]) as source, open(part, "wb") as target:
            while True:
                if self._cancel:
                    raise Cancelled()
                block = source.read(1 << 17)
                if not block:
                    break
                got += len(block)
                if got > info["size"]:
                    raise ValueError("The file from GitHub is not the right one.")
                digest.update(block)
                try:
                    target.write(block)
                except OSError as exc:
                    raise ValueError(f"The file could not be saved ({exc.strerror or exc}).") from exc
                if time.monotonic() - shown > 0.15:
                    shown = time.monotonic()
                    self._show({"step": "load", "part": round(got / info["size"], 3)})
        self._show({"step": "check", "part": 1})
        if got != info["size"] or info["sha256"] and digest.hexdigest() != info["sha256"]:
            raise ValueError("The download is not complete. Try it again.")
        if self._setup_version(part).lower() != info["version"].lower():
            raise ValueError("The file from GitHub is not the right one.")
        try:
            _patient(part.replace, file)               # (a virus scanner may look at it first)
        except OSError as exc:
            raise ValueError(f"Another program holds the new file ({exc.strerror or exc}). Try it again.") from exc
        return file

    @staticmethod
    def _setup_version(file: Path) -> str:
        """The version that this setup file installs ("" = it is no setup file of AutoKit)."""
        try:
            with zipfile.ZipFile(file) as z:
                mark = z.comment
        except (OSError, zipfile.BadZipFile):
            return ""
        return mark[len(installed.MARK):].decode("ascii", "replace").strip() if mark.startswith(installed.MARK) else ""

    def _run_setup(self, file: Path) -> None:
        from core import front
        try:
            front.open_in_front(lambda: _patient(installed.start_program, [str(file), "--update"], tempfile.gettempdir()), self.ctl.window_hwnd)
        except OSError as exc:
            raise ValueError(f"Windows did not start the setup ({exc.strerror or exc}).") from exc
