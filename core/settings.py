"""App settings, saved as JSON in the data folder."""
from __future__ import annotations

import copy
import logging
import shutil
import time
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
        self.recovered = ""   # a message for the user when the settings file was damaged
        self.backup = self.path.with_name(self.path.stem + ".backup.json")
        loaded = storage.read_json(self.path, None)
        self.first = not self.path.is_file()          # the first start of all: there are no settings yet
        if isinstance(loaded, dict):
            self._keep_backup()
        elif self.path.is_file():
            loaded = self._rescue()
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

    def _keep_backup(self) -> None:
        """The file could be read: keep a copy of it (one, from the last start)."""
        try:
            shutil.copyfile(self.path, self.backup)
        except OSError:
            log.warning("Could not keep a copy of the settings", exc_info=True)

    def _rescue(self):
        """The settings file is damaged (a power cut, a full disk ...): keep it under another
        name and use the copy from the last good start."""
        kept = self.path.with_name(f"{self.path.stem} (damaged {time.strftime('%Y-%m-%d %H%M%S')}).json")
        try:
            shutil.copyfile(self.path, kept)
        except OSError:
            log.exception("Could not keep the damaged settings file")
        loaded = storage.read_json(self.backup, None)
        self._dirty = True
        good = isinstance(loaded, dict)
        self.recovered = ("The settings file was damaged. " + ("AutoKit uses the copy from the last start."
                          if good else "AutoKit starts with new settings.") + f' The damaged file is kept as "{kept.name}".')
        log.error(self.recovered)
        return loaded if good else None

    def get(self, key: str, default=None):
        """The value (a copy: changing it in place does not change the settings - use `set`)."""
        node = self._data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return copy.deepcopy(node) if isinstance(node, (dict, list)) else node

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
        node[parts[-1]] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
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
        except (OSError, TypeError, ValueError):
            log.exception("Could not save settings")
            return False
