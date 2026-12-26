"""Small helpers to read and write JSON files safely."""
from __future__ import annotations

import json
import os
from pathlib import Path


def read_json(path, default=None):
    """Return the parsed JSON file, or `default` if it is missing or broken."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data) -> None:
    """Write JSON to a temp file first, then swap it in.

    This way a crash or power loss in the middle of saving can never leave a
    half-written (broken) file behind.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", errors="replace") as f:     # (half an emoji must not stop a save)
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
