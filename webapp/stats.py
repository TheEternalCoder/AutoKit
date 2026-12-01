"""History and stats (Home page): how much each tool did (today and in all), how long it ran,
and the last runs. Kept in data/stats.json; written a moment after a change (not on every run)."""
from __future__ import annotations

import json
import logging
import time

from core import paths

log = logging.getLogger(__name__)
UNITS = {"autoclicker": ("click", "clicks"), "autopress": ("press", "presses"), "macro": ("run", "runs"),
         "screenfinder": ("find", "finds"), "detector": ("fire", "fires")}
COUNT_KEYS = {"autoclicker": "clicks", "autopress": "presses", "detector": "fired"}
MAX_RECENT = 60
MAX_DAYS = 31


def _empty() -> dict:
    return {"tools": {}, "days": {}, "recent": [], "since": time.time()}


class StatsService:
    def __init__(self, ctl, file=None):
        self.ctl = ctl
        self.file = file
        self.data = None
        self._job = None

    def _path(self):
        return self.file or paths.sub_dir() / "stats.json"

    def load(self) -> dict:
        if self.data is None:
            try:
                data = json.loads(self._path().read_text(encoding="utf-8"))
                self.data = data if isinstance(data, dict) and isinstance(data.get("tools"), dict) else _empty()
            except (OSError, ValueError):
                self.data = _empty()
            for key, value in _empty().items():
                self.data.setdefault(key, value)
        return self.data

    @staticmethod
    def count_of(tool_id: str, result: dict) -> int:
        result = result or {}
        if tool_id == "screenfinder":
            return 1 if result.get("found") else 0
        if tool_id == "macro":
            return 1                    # a run = a start (a loop can go round any number of times)
        try:
            return max(0, int(result.get(COUNT_KEYS.get(tool_id, ""), 0) or 0))
        except (TypeError, ValueError):
            return 0

    def add(self, tool_id: str, seconds: float, count: int, text: str, kind: str) -> None:
        """One run of a tool ended (the app's thread)."""
        if tool_id not in UNITS:
            return
        d = self.load()
        seconds = max(0.0, float(seconds))
        for bucket in (d["tools"].setdefault(tool_id, {}),
                       d["days"].setdefault(time.strftime("%Y-%m-%d"), {}).setdefault(tool_id, {})):
            bucket["runs"] = bucket.get("runs", 0) + 1
            bucket["seconds"] = round(bucket.get("seconds", 0.0) + seconds, 1)
            bucket["count"] = bucket.get("count", 0) + int(count)
        d["tools"][tool_id]["last"] = time.time()
        for day in sorted(d["days"])[:-MAX_DAYS]:
            del d["days"][day]
        d["recent"] = ([{"t": round(time.time(), 1), "tool": tool_id, "seconds": round(seconds, 1),
                         "text": str(text)[:120], "kind": kind}] + d["recent"])[:MAX_RECENT]
        self._save_soon()
        self.ctl.push({"t": "stats", "stats": self.state()})

    def clear(self) -> dict:
        self.data = _empty()
        self._save_soon()
        st = self.state()
        self.ctl.push({"t": "stats", "stats": st})
        return st

    def _save_soon(self) -> None:
        if self._job is None:
            self._job = self.ctl.loop.after(2000, self.save)

    def save(self) -> None:
        self._job = None
        if self.data is None:
            return
        try:
            path = self._path()
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            log.warning("Could not save the stats", exc_info=True)

    def state(self) -> dict:
        """What the Home page shows."""
        d = self.load()
        today = d["days"].get(time.strftime("%Y-%m-%d"), {})
        rows = []
        for tool_id, (one, many) in UNITS.items():
            total, now = d["tools"].get(tool_id, {}), today.get(tool_id, {})
            rows.append({"tool": tool_id, "one": one, "many": many, "runs": total.get("runs", 0),
                         "count": total.get("count", 0), "seconds": total.get("seconds", 0.0),
                         "today": now.get("count", 0), "today_runs": now.get("runs", 0),
                         "today_seconds": now.get("seconds", 0.0), "last": total.get("last")})
        return {"rows": rows, "recent": d["recent"][:30], "since": d.get("since"), "now": time.time()}
