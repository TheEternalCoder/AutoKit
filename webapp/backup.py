"""Your things in one .zip file: what the uninstall window saves before it deletes everything.

  AutoKit.exe --export FILE.zip files      your macros (Name.akc) and profiles (Name.aka, .akp ...)
  AutoKit.exe --export FILE.zip all        ... and your pictures, and all the data as AutoKit keeps it

The link to your Discord channel is like a password: it is never in the file.
"""
from __future__ import annotations

import logging
import os
import time
import zipfile
from pathlib import Path

from core import paths, profiles

log = logging.getLogger(__name__)
NOT_DATA = ("edge", "logs", "instance.json", "private.json", "app.ico")       # (the browser part, and what belongs to this PC)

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
                install AutoKit, close it, press Win + R, write  %APPDATA%\\AutoKit  and press Enter.
                Then copy everything from the folder "AutoKit data" into that folder.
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
