"""Things that only this computer may know, like a Discord webhook link.

They have a small file of their own, so they can never go along with the settings file, its
copies or a profile that somebody shares.
"""
from __future__ import annotations

import logging

from . import paths, storage

log = logging.getLogger(__name__)
FILE = "private.json"


def get(key: str, default: str = "") -> str:
    data = storage.read_json(paths.data_dir() / FILE, {})
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, str) else default


def put(key: str, value: str) -> bool:
    """Keeps it ("" forgets it). False if it could not be written."""
    path = paths.data_dir() / FILE
    data = storage.read_json(path, {})
    data = data if isinstance(data, dict) else {}
    if value:
        data[key] = value
    else:
        data.pop(key, None)
    try:
        storage.write_json_atomic(path, data)
        return True
    except OSError:
        log.exception("Could not save the private file")
        return False
