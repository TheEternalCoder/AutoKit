"""Your things in one .zip file, and back: Settings > Backup, and the uninstall window (it saves them
before it deletes everything).

  AutoKit.exe --export FILE.zip files      your macros (Name.akc) and profiles (Name.aka, .akp ...)
  AutoKit.exe --export FILE.zip all        ... and your pictures, and all the data as AutoKit keeps it

Loading a backup goes in two steps, because a running AutoKit has its data in its memory and writes it again:
  load()      the file is unpacked next to the data folder ("AutoKit.load"); nothing is changed yet
  finish()    AutoKit starts again, and before it reads anything the folders change places. What was there before
              stays in "AutoKit.before" for a day: "Undo" brings it back the same way.

The link to your Discord channel is like a password: it is never in the file, and loading leaves it alone.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import zipfile
import zlib
from pathlib import Path

from core import paths, profiles, storage

log = logging.getLogger(__name__)
NOT_DATA = ("edge", "logs", "instance.json", "private.json", "app.ico")       # (the browser part, and what belongs to this PC)
STAYS = NOT_DATA + ("open.json", "instance.lock")       # what a loaded backup does not touch
DATA = "AutoKit data/"                                  # the folder in the .zip with all the data
MARK = "load.json"                                      # everything is unpacked: the next start finishes it
BACK = "back.json"                                      # it did not work, and something is still in "AutoKit.before"
UNDO_TIME = 24 * 3600                                   # seconds: so long "Undo" is there
BIGGEST = 4 << 30                                       # bytes, unpacked (a damaged or a strange file)
DAMAGED = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError)       # what a damaged .zip (or one with a password) does


class BackupError(ValueError):
    """The text is for the user."""

README = """Your things from AutoKit {version}, saved on {day}

Macros          the code of your macros. Name.akc is a text: Notepad can open it.
Profiles        your profiles, one folder for each page of AutoKit.
To use one of them: install AutoKit and double-click the file (or drop it on AutoKit's window).
{more}
Not in this file: the link to your Discord channel (it is like a password).
"""
MORE = """
Pictures        the pictures of your Image Library.
AutoKit data    everything, the way AutoKit keeps it. To get it all back exactly as it was:
                install AutoKit, open Settings > Backup and click "Load a backup...".
"""


def export(ctl, target, everything: bool) -> int:
    """Writes the file. Gives back how many things are in it. AutoKit's own data is deleted after it, so nothing
    may be missing: when a macro or profile does not fit into a file of its own (more than 20 MB of pictures,
    a damaged profile), all the data goes into it too, as it is."""
    target = Path(target)
    part = target.with_name(target.name + ".part")
    names: set = set()

    def free(folder: str, name: str, ext: str) -> str:
        n, path = 2, f"{folder}/{name}{ext}"
        while path.lower() in names:
            path, n = f"{folder}/{name} ({n}){ext}", n + 1
        names.add(path.lower())
        return path
    count, missing = 0, 0
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Read me.txt", README.format(version=paths.VERSION, day=time.strftime("%Y-%m-%d"), more=MORE if everything else "").replace("\n", "\r\n"))
            if everything:
                data = paths.data_dir()
                for p in sorted(data.rglob("*")):
                    where = p.relative_to(data)
                    if where.parts[0] not in NOT_DATA and p.is_file() and p != part and p != target and p.suffix != ".tmp":
                        z.write(p, "AutoKit data/" + where.as_posix())
                for item in ctl.library.items():
                    p = Path(ctl.library.path(item))
                    if p.is_file():
                        z.write(p, free("Pictures", profiles.clean_name(item["name"]) or "Picture", p.suffix))
            from . import share
            for m in ctl.loop.call(lambda: list(ctl.shelf.list)):
                if str(m.get("code") or "").strip():
                    r = ctl.loop.call(ctl.profile_share, "macro", profiles.clean_name(m["name"]) or "Macro", {"code": m["code"]}, True)
                    z.writestr(free("Macros", r["name"], r["ext"]), r["text"]) if r["ok"] else \
                        z.writestr(free("Macros", profiles.clean_name(m["name"]) or "Macro", share.CODE_EXT), m["code"])
                    count += 1
                    missing += not r["ok"]
            for tool_id, tool_name in share.TOOLS.items():
                for name in profiles.list_profiles(tool_id):
                    data = ctl.loop.call(ctl.profile_load, tool_id, name)       # (brings back pictures that are only in the profile)
                    r = ctl.loop.call(ctl.profile_share, tool_id, name, data) if isinstance(data, dict) else {"ok": False}
                    if r["ok"]:
                        z.writestr(free(f"Profiles/{tool_name}", r["name"], r["ext"]), r["text"])
                        count += 1
                    else:
                        log.warning("A profile of %s could not be saved as a file of its own", tool_id)
                        missing += 1
        if missing and not everything:
            return export(ctl, target, True)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return count


def main(target: str, everything: bool) -> int:
    """The start of AutoKit.exe --export: no window, no hotkeys, only the file."""
    from .bridge import Pusher
    from .controller import AppController
    pusher = Pusher()
    ctl = AppController(pusher)
    ctl.start()
    try:
        export(ctl, target, everything)
        return 0
    except Exception:
        log.exception("The backup could not be written")
        return 1
    finally:
        ctl.loop.stop()
        pusher.close()


# ============================================================================== loading a backup
def _next_to(data: Path, what: str) -> Path:
    """AutoKit.load and AutoKit.before are next to the data folder (on the same disk: a folder changes its place at once)."""
    return data.with_name(f"{data.name}.{what}")


def _safe(name: str) -> str:
    """A file name from the .zip, or "" when it points somewhere else or is not for this PC."""
    parts = name.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") or re.search(r'[<>:"|?*\x00-\x1f]', p) or p != p.strip() or p.endswith(".") for p in parts) or parts[0].lower() in STAYS:
        return ""
    return "/".join(parts)


def words(counts: dict) -> str:
    """"2 macros, 1 profile, your settings and your statistics\""""
    def many(n, one, more):
        return [f"{n} {one if n == 1 else more}"] if n else []
    parts = many(counts.get("macros", 0), "macro", "macros") + many(counts.get("profiles", 0), "profile", "profiles") \
        + many(counts.get("pictures", 0), "picture", "pictures") + many(counts.get("sounds", 0), "sound", "sounds") + (["your settings"] if counts.get("settings") else []) \
        + (["your statistics"] if counts.get("stats") else [])
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def _count(names, settings, stats) -> dict:
    """What is in a data folder: its file names, and its settings and statistics as they were read."""
    macros = settings.get("macros") if isinstance(settings, dict) else None
    macros = [m for m in (macros.get("list") if isinstance(macros, dict) and isinstance(macros.get("list"), list) else []) if isinstance(m, dict)]
    return {"macros": sum(1 for m in macros if str(m.get("code") or "").strip()), "settings": isinstance(settings, dict) and bool(settings),
            "profiles": sum(1 for n in names if re.fullmatch(r"profiles/[^/]+/[^/]+\.json", n)),
            "pictures": sum(1 for n in names if re.fullmatch(r"images/library/[^/]+\.(png|jpe?g|bmp|gif|webp)", n, re.I)),
            "sounds": sum(1 for n in names if re.fullmatch(r"sounds/[^/]+\.npy", n)),
            "stats": isinstance(stats, dict) and bool(stats.get("tools"))}


def _data_in(z: zipfile.ZipFile) -> dict:
    """{name in the data folder: its entry}. In a backup that AutoKit made they are in "AutoKit data". A .zip of the
    data folder that you made in Windows has them at the top, or in one folder."""
    infos = {i.filename.replace("\\", "/"): i for i in z.infolist() if not i.is_dir()}
    where = [DATA] if any(n.startswith(DATA) for n in infos) else [n[:-len("settings.json")] for n in infos if re.fullmatch(r"([^/]+/)?settings\.json", n)]
    if len(where) != 1:
        return {}
    data = {_safe(n[len(where[0]):]): i for n, i in infos.items() if n.startswith(where[0])}
    data.pop("", None)
    return data


def look(path) -> dict:
    """What is in a backup: {"name", "size", "day", "version", "all": everything or only macros and profiles,
    "words", "files", "unpacked"}. Nothing is written. BackupError: it is not one."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            head = z.read("Read me.txt")[:400].decode("utf-8", "replace") if "Read me.txt" in names and z.getinfo("Read me.txt").file_size < 100_000 else ""
            ours = "Your things from AutoKit" in head
            data = _data_in(z)
            files = [n for n in names if n.startswith(("Macros/", "Profiles/")) and not n.endswith("/") and _safe(n)] if ours else []
            if not files and "settings.json" not in data:
                raise BackupError(f"{path.name} is not a backup of AutoKit.")
            big = sum(i.file_size for i in data.values())
            if big > BIGGEST:
                raise BackupError(f"{path.name} is too big for a backup of AutoKit.")

            def read(name):
                try:
                    return json.loads(z.read(data[name]).decode("utf-8")) if name in data and data[name].file_size < 200_000_000 else None
                except ValueError:
                    return None
            settings = read("settings.json")
            if data and not isinstance(settings, dict):
                raise BackupError(f"The settings in {path.name} are damaged, so it cannot be loaded.")
            if data and not ours and not {"tools", "hotkeys", "appearance"} <= settings.keys():       # (many apps have a settings.json)
                raise BackupError(f"{path.name} is not a backup of AutoKit.")
            saved = "{:04}-{:02}-{:02}".format(*data["settings.json"].date_time) if data else ""
            counts = _count(data, settings, read("stats.json")) if data else \
                {"macros": sum(n.startswith("Macros/") for n in files), "profiles": sum(n.startswith("Profiles/") for n in files)}
    except BackupError:
        raise
    except DAMAGED as exc:
        raise BackupError(f"{path.name} is damaged, or it is not a .zip file.") from exc
    except OSError as exc:
        raise BackupError(f"{path.name} could not be read: {exc.strerror or exc}") from exc
    made = re.search(r"AutoKit (V[\d.]+), saved on (\d{4}-\d\d-\d\d)", head)
    return {"name": path.name, "size": path.stat().st_size, "version": made[1].rstrip(".") if made else "", "day": made[2] if made else saved,
            "all": bool(data), "words": words(counts) or "nothing but an empty AutoKit", "files": files, "unpacked": big}


def now_there() -> str:
    """The same words for what AutoKit has now."""
    data = paths.data_dir()
    names = [p.relative_to(data).as_posix() for part in ("profiles", "images", "sounds") for p in (data / part).rglob("*") if p.is_file()]
    return words(_count(names, storage.read_json(data / "settings.json", {}), storage.read_json(data / "stats.json", {})))


def add_files(ctl, path, files) -> tuple:
    """A backup with only macros and profiles: they are added to what is there. Gives back (how many, the problems)."""
    from . import share
    count, problems = 0, []
    with zipfile.ZipFile(path) as z:
        for name in files:
            try:
                if z.getinfo(name).file_size > share.MAX_TEXT:
                    raise ValueError("too big")
                r = ctl.loop.call(share.add, ctl, z.read(name).decode("utf-8"), name.rsplit("/", 1)[1])
                if r["kind"] == "code":
                    ctl.loop.call(ctl.shelf.new, r["name"], r["code"])
                count += 1
            except (ValueError, KeyError, OSError, *DAMAGED) as exc:
                log.warning("A file of a backup could not be added: %s", exc)
                problems.append(name.rsplit("/", 1)[1])
    return count, problems


def load(path, delete: bool = False) -> dict:
    """Step 1: everything in the file is unpacked next to the data folder and checked. Nothing is changed yet."""
    info = look(path)
    data = paths.data_dir()
    place = _next_to(data, "load")
    shutil.rmtree(place, ignore_errors=True)
    if shutil.disk_usage(data).free < info["unpacked"] * 1.1 + 50_000_000:
        raise BackupError(f"There is not enough free space: it needs {info['unpacked'] / 1e6 + 50:.0f} MB.")
    try:
        with zipfile.ZipFile(path) as z:
            for name, i in _data_in(z).items():
                target = place / "data" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(target, "wb") as dst:             # (it checks the sum of every file)
                    shutil.copyfileobj(src, dst, 1 << 20)
        storage.write_json_atomic(place / MARK, {"what": "backup", "name": info["name"], "words": info["words"], "delete": str(Path(path).resolve()) if delete else ""})
    except DAMAGED as exc:
        shutil.rmtree(place, ignore_errors=True)
        raise BackupError(f"{info['name']} is damaged, so nothing was changed.") from exc
    except OSError as exc:
        shutil.rmtree(place, ignore_errors=True)
        raise BackupError(f"It could not be unpacked, so nothing was changed: {exc.strerror or exc}") from exc
    return info


def undo() -> bool:
    """What was there before the last backup comes back (the next start finishes it)."""
    data = paths.data_dir()
    before, place = _next_to(data, "before"), _next_to(data, "load")
    if not can_undo():
        return False
    since = storage.read_json(before / "before.json", {}).get("time")
    shutil.rmtree(place, ignore_errors=True)
    place.mkdir(parents=True)
    _patient(os.rename, before / "data", place / "data")
    storage.write_json_atomic(place / MARK, {"what": "undo", "name": "", "words": "", "delete": "", "time": since})
    shutil.rmtree(before, ignore_errors=True)
    return True


def undo_until() -> int:
    """So long "Undo" is there (the time in seconds since 1970). 0: there is nothing to undo."""
    before = _next_to(paths.data_dir(), "before")
    info = storage.read_json(before / "before.json", {})
    since = info.get("time") if isinstance(info, dict) and isinstance(info.get("time"), (int, float)) else 0
    return int(since + UNDO_TIME) if (before / "data").is_dir() and 0 <= time.time() - since < UNDO_TIME else 0


def can_undo() -> bool:
    return bool(undo_until())


def forget() -> None:
    """The day is over: what was there before is deleted."""
    shutil.rmtree(_next_to(paths.data_dir(), "before"), ignore_errors=True)


def _patient(what, *args, seconds: float = 6):
    """Windows' search or a virus scanner may hold a file for a moment."""
    end = time.monotonic() + seconds
    while True:
        try:
            return what(*args)
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.2)


def _put_back(data: Path, before: Path) -> None:
    """The last start could not load a backup, and something could not go back to its place: now it goes."""
    try:
        for item in sorted((before / "data").iterdir()):
            target = data / item.name
            if target.exists():                                                # (AutoKit made a new one in the meantime)
                (before / "instead").mkdir(exist_ok=True)
                _patient(os.rename, target, before / "instead" / item.name)
            _patient(os.rename, item, target)
    except OSError:
        log.exception("What was there before the backup could not go back")
        return
    shutil.rmtree(before, ignore_errors=True)
    log.info("What was there before the backup is back in its place")


def finish() -> dict | None:
    """Step 2, at the start of AutoKit (the only one with this data folder, and before it reads anything from it).
    None: there was nothing to do. {"ok", "what": "backup" or "undo", "name", "words", "problem",
    "zip": what happened to the .zip file: "" (it stays), "bin", "deleted" or "not deleted"}"""
    data = paths.data_dir()
    place, before = _next_to(data, "load"), _next_to(data, "before")
    if (before / BACK).exists():
        _put_back(data, before)
    elif before.exists() and not place.exists() and not can_undo():
        forget()
    if not place.exists():
        return None
    mark = storage.read_json(place / MARK, None)
    if not isinstance(mark, dict) or not (place / "data").is_dir():             # (it was not unpacked completely)
        shutil.rmtree(place, ignore_errors=True)
        return None
    out = {"ok": True, "what": "undo" if mark.get("what") == "undo" else "backup", "name": str(mark.get("name") or ""), "words": str(mark.get("words") or ""),
           "zip": "", "problem": ""}
    shutil.rmtree(before, ignore_errors=True)
    moved = []                                                                 # [(from, to)]: to put it all back if something goes wrong
    try:
        (before / "data").mkdir(parents=True, exist_ok=True)
        for source, target in ((data, before / "data"), (place / "data", data)):
            for item in sorted(source.iterdir()):
                if item.name.lower() not in STAYS:
                    _patient(os.rename, item, target / item.name)
                    moved.append((item, target / item.name))
    except OSError as exc:
        log.exception("The backup could not be loaded")
        end = "Everything is as it was."
        for source, target in reversed(moved):
            try:
                _patient(os.rename, target, source)
            except OSError:
                log.exception("%s could not go back to its place", source.name)
                storage.write_json_atomic(before / BACK, {"time": time.time()})
                end = "AutoKit puts everything back the next time it starts."
        if out["what"] == "undo" and not (before / BACK).exists():              # (you can click Undo again)
            shutil.rmtree(before / "data", ignore_errors=True)
            os.rename(place / "data", before / "data")
            storage.write_json_atomic(before / "before.json", {"time": mark.get("time")})
        shutil.rmtree(place, ignore_errors=True)
        return dict(out, ok=False, problem=f"Windows did not let AutoKit change a file ({exc.strerror or exc}). {end}")
    storage.write_json_atomic(before / "before.json", {"time": time.time()})
    shutil.rmtree(place, ignore_errors=True)
    if mark.get("delete"):
        out["zip"] = delete_zip(mark["delete"])
    log.info("%s: %s", "What was there before the backup is back" if out["what"] == "undo" else "A backup was loaded", out["words"])
    return out


def has_bin(path) -> bool:
    """Is there a recycle bin for this file? (Not on a USB stick or in the network: there it is deleted for good.)"""
    if os.name != "nt":
        return True
    import ctypes
    return ctypes.WinDLL("kernel32").GetDriveTypeW(ctypes.c_wchar_p(Path(path).resolve().anchor)) == 3       # DRIVE_FIXED


def delete_zip(path) -> str:
    """"bin", "deleted" (there is no recycle bin for it) or "not deleted"."""
    there = has_bin(path)
    return ("bin" if there else "deleted") if to_recycle_bin(path) else "not deleted"


def to_recycle_bin(path) -> bool:
    """Like the Del key in a folder."""
    path = Path(path)
    if not path.is_file():
        return False
    if os.name != "nt":
        path.unlink()
        return True
    import ctypes
    from ctypes import wintypes as w

    class OPERATION(ctypes.Structure):
        _fields_ = [("owner", w.HWND), ("what", w.UINT), ("source", w.LPCWSTR), ("target", w.LPCWSTR), ("flags", w.WORD), ("stopped", w.BOOL),
                    ("names", w.LPVOID), ("title", w.LPCWSTR)]
    names = ctypes.create_unicode_buffer(str(path) + "\0")                     # (it ends with two zeros)
    job = OPERATION(what=3, source=ctypes.cast(names, w.LPCWSTR), flags=0x40 | 0x10 | 0x4 | 0x400)      # delete | to the bin, no question, no window, no error
    result = ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(job))
    if result:
        log.warning("The file could not be deleted (%s)", result)
    return not path.exists()
