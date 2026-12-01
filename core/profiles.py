"""Saved profiles for every tool: data/profiles/<tool>/<name>.json"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import paths, storage

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')  # characters Windows does not allow in names
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
             *(f"lpt{i}" for i in range(1, 10))}


def clean_name(name: str) -> str:
    """A safe file name that keeps any language (Hebrew names used to become empty)."""
    name = _FORBIDDEN.sub("", str(name)).strip().rstrip(".").strip()[:60]
    return "" if name.lower() in _RESERVED else name


def _folder(tool_id: str) -> Path:
    return paths.sub_dir("profiles", clean_name(tool_id))


def list_profiles(tool_id: str) -> list:
    return sorted((p.stem for p in _folder(tool_id).glob("*.json")), key=str.lower)


def save_profile(tool_id: str, name: str, data: dict) -> str:
    name = clean_name(name)
    if not name:
        raise ValueError("The profile needs a name.")
    storage.write_json_atomic(_folder(tool_id) / (name + ".json"), {"name": name, "data": data})
    return name


def load_profile(tool_id: str, name: str):
    obj = storage.read_json(_folder(tool_id) / (clean_name(name) + ".json"), None)
    return obj.get("data") if isinstance(obj, dict) else None


def delete_profile(tool_id: str, name: str) -> bool:
    path = _folder(tool_id) / (clean_name(name) + ".json")
    try:
        path.unlink()
        return True
    except OSError:
        return False


def rename_profile(tool_id: str, old: str, new: str) -> str:
    new = clean_name(new)
    if not new:
        raise ValueError("The profile needs a name.")
    src = _folder(tool_id) / (clean_name(old) + ".json")
    dst = _folder(tool_id) / (new + ".json")
    if dst.exists():
        raise FileExistsError("A profile with this name already exists.")
    obj = storage.read_json(src, None)
    if not isinstance(obj, dict):
        raise FileNotFoundError(old)
    obj["name"] = new
    storage.write_json_atomic(dst, obj)
    src.unlink()
    return new


def export_profile(tool_id: str, name: str, dest) -> None:
    shutil.copyfile(_folder(tool_id) / (clean_name(name) + ".json"), dest)


def import_profile(tool_id: str, source, name: str | None = None) -> str:
    """Copy a profile file in. The UI must warn the user first (Stage 8):
    profiles from other people can move your mouse and press keys."""
    obj = storage.read_json(source, None)
    if not isinstance(obj, dict) or not isinstance(obj.get("data"), dict):
        raise ValueError("This is not a valid profile file.")
    return save_profile(tool_id, name or obj.get("name") or Path(source).stem, obj["data"])
