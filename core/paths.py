"""Where the app lives and where it saves its data."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "AutoKit"
VERSION = "V2.2.2"
SETUP_EXE = f"AutoKit_{VERSION}_App.exe"     # the file that people download ("Build App.bat" makes it)
AUTHOR = "TheEternalCoder"
PROJECT_URL = f"https://github.com/{AUTHOR}/AutoKit"
LICENSE_NAME = "CC BY-NC-SA 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by-nc-sa/4.0/"

# FROZEN: running as the .exe (built with PyInstaller), not from the source files.
FROZEN = bool(getattr(sys, "frozen", False))
# The app's own files (webui, icons): inside the .exe they are unpacked to a temporary folder.
RES_DIR = Path(getattr(sys, "_MEIPASS", "") or Path(__file__).resolve().parent.parent)
# The folder of the app itself: the source folder, or the folder the .exe is in.
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else RES_DIR

_data_dir: Path | None = None


def data_dir() -> Path:
    """Folder for settings, profiles and logs.

    From the source files: a `data` folder next to the app (so the app is portable).
    As the .exe: AppData\\Roaming\\AutoKit (a single .exe is often kept in Downloads or on
    the desktop, where a data folder next to it would be in the way).
    If the first choice cannot be written, the next one is used.
    """
    global _data_dir
    if _data_dir is not None:
        return _data_dir
    appdata = os.environ.get("APPDATA")
    roaming = [Path(appdata) / APP_NAME] if appdata else []
    if FROZEN:
        candidates = roaming + [APP_DIR / "AutoKit data"]
    else:
        candidates = [APP_DIR / "data"] + roaming
    candidates.append(Path.home() / ("." + APP_NAME.lower()))
    for folder in candidates:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".write_test"
            probe.write_text("ok")
            probe.unlink()
            _data_dir = folder
            return folder
        except OSError:
            continue
    raise RuntimeError("No writable folder was found for the app data.")


def sub_dir(*names: str) -> Path:
    folder = data_dir().joinpath(*names)
    folder.mkdir(parents=True, exist_ok=True)
    return folder
