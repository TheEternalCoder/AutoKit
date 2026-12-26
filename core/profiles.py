"""Saved profiles for every tool: data/profiles/<tool>/<name>.json"""
from __future__ import annotations

import re
from pathlib import Path

from . import paths, storage

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')  # characters Windows does not allow in names
_RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{i}" for p in ("com", "lpt") for i in "123456789\u00b9\u00b2\u00b3")}


def clean_name(name: str) -> str:
    """A safe file name that keeps any language (names in some languages used to become empty)."""
    name = str(name).encode("utf-8", "ignore").decode("utf-8")       # (half an emoji is no file name)
    name = _FORBIDDEN.sub("", name).strip().rstrip(".").strip()[:60].rstrip(". ")
    return "" if _reserved(name) else name


def _reserved(name: str) -> bool:
    """Names that Windows keeps for itself (also with an ending: con.txt)."""
    return name.split(".")[0].strip().lower() in _RESERVED


def good_name(name) -> str:
    """clean_name, or a ValueError that says what is wrong with the name."""
    clean = clean_name(name)
    if clean:
        return clean
    if _reserved(_FORBIDDEN.sub("", str(name)).strip()):
        raise ValueError(f'Windows does not allow the name "{str(name).strip()}". Choose another name.')
    raise ValueError("The profile needs a name (letters or numbers).")


def _folder(tool_id: str) -> Path:
    return paths.sub_dir("profiles", clean_name(tool_id))


def list_profiles(tool_id: str) -> list:
    return sorted((p.stem for p in _folder(tool_id).glob("*.json")), key=str.lower)


def save_profile(tool_id: str, name: str, data: dict) -> str:
    name = good_name(name)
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
    new = good_name(new)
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
