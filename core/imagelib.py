"""The Image Library: the pictures macros look for on the screen.

Every picture has a name and a number: its place in the list (1, 2, 3 ... - after a delete,
the pictures below it move up one number). Macros use either:
    SearchForImage("Play button")      SearchForImage(3)
Names are not case-sensitive. The pictures are PNG files in data/images/library/, and the
list is data/images/library.json. Nothing here needs a window, so it is easy to test.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import threading
import time
from pathlib import Path

from . import paths, storage

MAX_NAME = 40
MAX_BYTES = 15 * 1024 * 1024
PREVIEW_BYTES = 2 * 1024 * 1024
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
_BAD_NAME = re.compile(r'["\\\x00-\x1f]')


class LibraryError(ValueError):
    """A problem the user can fix (shown as it is)."""


def check_name(name) -> str:
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if not name:
        raise LibraryError("The picture needs a name.")
    if len(name) > MAX_NAME:
        raise LibraryError(f"The name is too long (at most {MAX_NAME} letters).")
    if _BAD_NAME.search(name):
        raise LibraryError('A name cannot contain " or \\.')
    if name.isdigit():
        raise LibraryError("A name cannot be only a number (numbers are the pictures' ids).")
    return name


def _image_size(data: bytes):
    """(width, height) of a PNG/JPEG/BMP/WEBP without decoding it, or None."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if data[:2] == b"BM":
            return int.from_bytes(data[18:22], "little"), abs(int.from_bytes(data[22:26], "little", signed=True))
        if data[:2] == b"\xff\xd8":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            from io import BytesIO
            from PIL import Image
            return Image.open(BytesIO(data)).size
    except Exception:
        pass
    return None


def _readable(data: bytes):
    """Can the picture really be read? Returns (data, changed): a picture with 16 bits per
    color becomes a normal one (the searches need 8). Raises LibraryError for a damaged file."""
    try:
        import cv2
        import numpy as np
    except ImportError:                       # (without the search libraries Pillow looks at it)
        from io import BytesIO
        from PIL import Image
        try:
            Image.open(BytesIO(data)).load()
        except Exception:
            raise LibraryError("This picture cannot be read: the file is damaged or not complete.") from None
        return data, False
    if data[:8] == b"\x89PNG\r\n\x1a\n" and b"IEND" not in data[-64:] and b"IEND" not in data:
        raise LibraryError("This picture cannot be read: the file is damaged or not complete.")
    try:
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    except cv2.error:
        img = None
    if img is None:
        raise LibraryError("This picture cannot be read: the file is damaged or not complete.")
    if img.dtype == np.uint8:
        return data, False
    if img.dtype == np.uint16:
        img = (img // 257).astype(np.uint8)
    else:
        img = np.clip(img * 255.0, 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise LibraryError("This kind of picture cannot be used. Save it as a normal PNG.")
    return buf.tobytes(), True


class ImageLibrary:
    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder) if folder else paths.sub_dir("images", "library")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.index_path = self.folder.parent / "library.json"
        self._lock = threading.RLock()
        self._items: list = []
        self._next = 1                   # for file names only (a file name is never reused)
        self.version = 0                 # goes up at every change (the page and the checker follow it)
        self._load()

    # -- the list ---------------------------------------------------------------------------
    def _load(self) -> None:
        data = storage.read_json(self.index_path, {})
        items = data.get("images") if isinstance(data, dict) else None
        seen_ids, seen_names = set(), set()
        for it in items if isinstance(items, list) else []:
            try:
                item = {"id": int(it["id"]), "name": check_name(it["name"]), "file": str(it["file"]),
                        "w": int(it.get("w", 0)), "h": int(it.get("h", 0)), "added": str(it.get("added", ""))}
            except (KeyError, TypeError, ValueError):
                continue
            if not (self.folder / item["file"]).is_file() or any(i["file"] == item["file"] for i in self._items):
                continue
            if item["name"].lower() in seen_names:      # (version 2.0 could give two long names the same end)
                item["name"] = self.free_name(item["name"])
            if item["id"] in seen_ids:
                item["id"] = max(seen_ids) + 1
            seen_ids.add(item["id"])
            seen_names.add(item["name"].lower())
            self._items.append(item)
        nums = [int(Path(i["file"]).stem) for i in self._items if Path(i["file"]).stem.isdigit()]
        self._next = max([int(data.get("next_file", data.get("next_id", 1))) if isinstance(data, dict) else 1] +
                         [n + 1 for n in nums])
        self._renumber()

    def _renumber(self) -> None:
        """The number of a picture is its place in the list."""
        for n, item in enumerate(self._items, start=1):
            item["id"] = n

    def _save(self) -> None:
        storage.write_json_atomic(self.index_path, {"next_file": self._next, "images": self._items})
        self.version += 1

    def items(self) -> list:
        with self._lock:
            return [dict(i) for i in self._items]

    def names(self) -> dict:
        """lower-case name -> id, and str(id) -> id (what the checker needs)."""
        with self._lock:
            out = {i["name"].lower(): i["id"] for i in self._items}
            out.update({str(i["id"]): i["id"] for i in self._items})
            return out

    def resolve(self, key):
        """A name (text) or an id (number) -> the picture, or None."""
        with self._lock:
            if isinstance(key, (int, float)) and not isinstance(key, bool):
                return next((dict(i) for i in self._items if i["id"] == int(key)), None)
            k = str(key).strip().lower()
            return next((dict(i) for i in self._items if i["name"].lower() == k or str(i["id"]) == k), None)

    def path(self, item) -> str:
        return str(self.folder / item["file"])

    def paths_by_key(self) -> dict:
        """Everything a running macro needs: lower-case name and id -> (name, file path)."""
        with self._lock:
            out = {}
            for i in self._items:
                entry = (i["name"], str(self.folder / i["file"]))
                out[i["name"].lower()] = entry
                out[str(i["id"])] = entry
            return out

    def free_name(self, base: str) -> str:
        base = check_name(base)
        with self._lock:
            taken = {i["name"].lower() for i in self._items}
            if base.lower() not in taken:
                return base
            n = 2
            while True:                     # (a long name is cut, the number is not)
                name = base[:MAX_NAME - len(f" {n}")].rstrip() + f" {n}"
                if name.lower() not in taken:
                    return name
                n += 1

    # -- changes ----------------------------------------------------------------------------------
    def add_bytes(self, name: str | None, data: bytes, ext: str = ".png") -> dict:
        ext = ext.lower() if ext.lower() in IMAGE_TYPES else ".png"
        if not data or len(data) > MAX_BYTES:
            raise LibraryError("The picture must be smaller than 15 MB.")
        size = _image_size(data)
        if not size or size[0] < 2 or size[1] < 2:
            raise LibraryError("This is not a picture that can be used (PNG, JPG, BMP or WEBP).")
        data, changed = _readable(data)
        if changed:
            ext = ".png"
        with self._lock:
            number = len(self._items) + 1
            name = self.free_name(name or f"Image {number}")
            item = {"id": number, "name": name, "file": f"{self._next}{ext}", "w": size[0], "h": size[1],
                    "added": time.strftime("%Y-%m-%d %H:%M")}
            (self.folder / item["file"]).write_bytes(data)
            self._items.append(item)
            self._next += 1
            self._save()
            return dict(item)

    def add_data_url(self, name: str | None, data_url: str, filename: str = "") -> dict:
        try:
            raw = base64.b64decode(str(data_url).split(",", 1)[-1])
        except (ValueError, TypeError):
            raise LibraryError("Could not read that picture.") from None
        ext = os.path.splitext(filename)[1] if filename else ".png"
        if filename and ext.lower() not in IMAGE_TYPES:
            raise LibraryError("Choose a PNG, JPG, BMP or WEBP picture.")
        if not name and filename:
            name = re.sub(r"[_\-]+", " ", os.path.splitext(os.path.basename(filename))[0]).strip()[:MAX_NAME] or None
            if name and (name.isdigit() or _BAD_NAME.search(name)):
                name = None
        return self.add_bytes(name, raw, ext or ".png")

    def add_array(self, name: str | None, bgr) -> dict:
        """A picture taken from the screen (a NumPy BGR array)."""
        import cv2
        ok, buf = cv2.imencode(".png", bgr)
        if not ok:
            raise LibraryError("Could not save the picture.")
        return self.add_bytes(name, buf.tobytes(), ".png")

    def put_array(self, name: str, bgr, replace: bool = True) -> dict:
        """A picture taken by a detector (V2.5.0). replace: a picture that already has this name gets the new
        one (its number stays the same); else the new one gets a free name (Name 2 ...)."""
        import cv2
        name = re.sub(r'["\\\x00-\x1f]', "", str(name or "")).strip()[:MAX_NAME] or "Picture"
        if name.isdigit():
            name = f"Picture {name}"
        ok, buf = cv2.imencode(".png", bgr)
        if not ok:
            raise LibraryError("Could not save the picture.")
        data = buf.tobytes()
        with self._lock:
            item = next((i for i in self._items if i["name"].lower() == check_name(name).lower()), None) if replace else None
            if item is None:
                return self.add_bytes(name, data, ".png")
            size = _image_size(data)
            if not size or len(data) > MAX_BYTES:
                raise LibraryError("The picture must be smaller than 15 MB.")
            old = self.folder / item["file"]
            item["file"] = f"{self._next}.png"                 # (a new file: the page shows the new picture at once)
            self._next += 1
            item["w"], item["h"] = size
            item["added"] = time.strftime("%Y-%m-%d %H:%M")
            (self.folder / item["file"]).write_bytes(data)
            try:
                old.unlink()
            except OSError:
                pass
            self._save()
            return dict(item)

    def rename(self, image_id: int, name: str) -> dict:
        name = check_name(name)
        with self._lock:
            item = next((i for i in self._items if i["id"] == int(image_id)), None)
            if item is None:
                raise LibraryError("That picture is not in the library any more.")
            if any(i["name"].lower() == name.lower() and i is not item for i in self._items):
                raise LibraryError(f'There is already a picture called "{name}".')
            old = item["name"]
            item["name"] = name
            self._save()
            return {"old": old, "item": dict(item)}

    def delete(self, image_id: int):
        """Removes the picture. Returns how the numbers changed: {old number: new number,
        the deleted one: None}, or None if there was no such picture."""
        with self._lock:
            item = next((i for i in self._items if i["id"] == int(image_id)), None)
            if item is None:
                return None
            gone = item["id"]
            self._items.remove(item)
            try:
                os.remove(self.folder / item["file"])
            except OSError:
                pass
            self._renumber()
            self._save()
            changes = {gone: None}
            changes.update({i["id"] + 1: i["id"] for i in self._items if i["id"] >= gone})
            return changes

    # -- for the page and for profiles -----------------------------------------------------------
    def data_url(self, item) -> str | None:
        path = self.folder / item["file"]
        try:
            if path.stat().st_size > PREVIEW_BYTES:
                return None
            raw = path.read_bytes()
        except OSError:
            return None
        ext = path.suffix.lower().lstrip(".")
        mime = {"jpg": "jpeg"}.get(ext, ext)
        return f"data:image/{mime};base64," + base64.b64encode(raw).decode("ascii")

    def digest(self, item) -> str:
        try:
            return hashlib.sha1((self.folder / item["file"]).read_bytes()).hexdigest()
        except OSError:
            return ""

    def export(self, keys) -> list:
        """The pictures a macro uses, ready to be saved inside its profile."""
        out = []
        for key in keys:
            item = self.resolve(key)
            if item is None:
                continue
            try:
                raw = (self.folder / item["file"]).read_bytes()
            except OSError:
                continue
            out.append({"id": item["id"], "name": item["name"], "ext": Path(item["file"]).suffix,
                        "data": base64.b64encode(raw).decode("ascii")})
        return out

    def import_missing(self, pictures) -> list:
        """Pictures saved in a profile: the ones the library does not have are added (by name).
        Returns the names that were added."""
        added = []
        for p in pictures if isinstance(pictures, list) else []:
            try:
                name = check_name(p["name"])
                if self.resolve(name) is not None:
                    continue
                self.add_bytes(name, base64.b64decode(p["data"]), p.get("ext", ".png"))
                added.append(name)
            except (KeyError, TypeError, ValueError):
                continue
        return added


# ------------------------------------------------------------------ keeping macro code in step
_REF = re.compile(r'((?:SearchForImage|WaitForImage|MoveUntilTouch)\(\s*)(\d+)(?=\s*[,)])', re.I)


def renumber_code(code: str, changes: dict) -> str:
    """After a delete: SearchForImage(3) -> SearchForImage(2); the deleted picture's number
    becomes a name that does not exist, so the editor points at it."""
    def fix(m):
        old = int(m.group(2))
        line_start = m.string.rfind("\n", 0, m.start()) + 1
        if old not in changes or m.string.count('"', line_start, m.start()) % 2:   # inside text: leave it
            return m.group(0)
        new = changes[old]
        return m.group(1) + (f'"deleted picture {old}"' if new is None else str(new))
    return _REF.sub(fix, code)


def name_code(code: str, names: dict) -> str:
    """SearchForImage(3) -> SearchForImage("Enemy"), for a profile: a number is only right in the
    library of this moment. `names`: {"3": "Enemy"}."""
    def fix(m):
        line_start = m.string.rfind("\n", 0, m.start()) + 1
        if m.group(2) not in names or m.string.count('"', line_start, m.start()) % 2:
            return m.group(0)
        return f'{m.group(1)}"{names[m.group(2)]}"'
    return _REF.sub(fix, code)


def rename_code(code: str, old: str, new: str) -> str:
    """After a rename: "Old name" -> "New name" (in quotes, any upper/lower case)."""
    return re.sub('"' + re.escape(old) + '"', lambda _m: '"' + new + '"', code, flags=re.I)
