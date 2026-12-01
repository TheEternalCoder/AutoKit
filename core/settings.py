"""App settings, saved as JSON in the data folder."""
from __future__ import annotations

import copy
import logging
from pathlib import Path

from . import paths, storage, tools

log = logging.getLogger(__name__)

DEFAULTS = {
    "version": 2,
    "tools": {},  # last used settings of each tool
    "appearance": {"theme": "dark", "accent": "turquoise"},
    "window": {"remember": True, "x": None, "y": None, "w": None, "h": None, "maximized": False},
    "hotkeys": dict({"emergency_stop": "esc"},
                    **{t.id: t.hotkey for t in tools.TOOLS if t.hotkey}),
}


def _merge(base: dict, extra: dict) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value


class Settings:
    """Dotted keys, e.g. settings.get("appearance.theme")."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else paths.data_dir() / "settings.json"
        self._data = copy.deepcopy(DEFAULTS)
        self._dirty = False
        self.on_dirty = None  # the window sets this to schedule a save
        loaded = storage.read_json(self.path, None)
        if isinstance(loaded, dict):
            version = loaded.get("version", 1)
            if not isinstance(version, int) or version < 2:
                # Stage 1 saved different default tool hotkeys. Drop them so the
                # new defaults (the same F-keys as v1) apply.
                hotkeys = loaded.get("hotkeys")
                if isinstance(hotkeys, dict):
                    for tool in tools.TOOLS:
                        hotkeys.pop(tool.id, None)
                loaded["version"] = 2
                self._dirty = True
            _merge(self._data, loaded)

    def get(self, key: str, default=None):
        node = self._data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, key: str, value) -> None:
        parts = key.split(".")
        node = self._data
        for part in parts[:-1]:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                nxt = node[part] = {}
            node = nxt
        if parts[-1] in node and node[parts[-1]] == value:
            return
        node[parts[-1]] = value
        self._dirty = True
        if self.on_dirty:
            self.on_dirty()

    def flush(self) -> bool:
        """Write to disk if something changed. Returns False if saving failed."""
        if not self._dirty:
            return True
        try:
            storage.write_json_atomic(self.path, self._data)
            self._dirty = False
            return True
        except OSError:
            log.exception("Could not save settings")
            return False
