"""AutoKit as an app of Windows: the folder it is installed in, its entry in Windows' Settings > Apps,
its shortcuts and its file types. The setup (setup_app.py) and the app itself use this.

Everything belongs to your Windows account only: no admin rights are needed, and other accounts of
this PC are not touched.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import paths

IS_WINDOWS = sys.platform == "win32"
EXE = "AutoKit.exe"
UNINSTALL_EXE = "Uninstall AutoKit.exe"
MARK = b"AutoKit setup "                  # (the comment of the archive at the end of a setup file, with its version)
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoKit"
CLASSES = r"Software\Classes"
FILE_TYPES = {                            # the ending -> (the name of the type, in words)
    ".aka": ("AutoKit.Profile", "AutoKit profile"), ".akp": ("AutoKit.Profile", "AutoKit profile"),
    ".akf": ("AutoKit.Profile", "AutoKit profile"), ".akd": ("AutoKit.Profile", "AutoKit profile"),
    ".akm": ("AutoKit.Profile", "AutoKit profile"), ".autokit": ("AutoKit.Profile", "AutoKit profile"),
    ".akc": ("AutoKit.Macro", "AutoKit macro code"),
}
_KNOWN = {"desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "programs": "A77F5D77-2E2B-44C3-A6A2-ABA601054A51",
          "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "downloads": "374DE290-123F-4565-9164-39C4925E467B"}


# ------------------------------------------------------------------------------ places
def folder() -> Path:
    """Where AutoKit is installed (or would be)."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / "AutoKit"


def data_folder() -> Path:
    """The data of the installed AutoKit: settings, profiles, pictures ... (it is not made here)."""
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / paths.APP_NAME


def is_installed_copy() -> bool:
    """Does this AutoKit run from an installed folder (and not from the source files)?"""
    return paths.FROZEN and (paths.APP_DIR / UNINSTALL_EXE).is_file()


def known_folder(name: str) -> Path | None:
    """"desktop", "programs" (of the Start menu), "documents" or "downloads": where they really are (OneDrive may have moved them)."""
    if not IS_WINDOWS:
        return None
    import ctypes
    out = ctypes.c_wchar_p()
    shell = ctypes.WinDLL("shell32")
    shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
    if shell.SHGetKnownFolderPath(_guid(_KNOWN[name]), 0, None, ctypes.byref(out)) != 0 or not out.value:
        return None
    place = Path(out.value)
    ctypes.WinDLL("ole32").CoTaskMemFree(out)
    return place


def shortcut_places() -> dict:
    """{"menu": the shortcut in the Start menu, "desktop": the one on the desktop}."""
    out = {}
    for what, known in (("menu", "programs"), ("desktop", "desktop")):
        base = known_folder(known)
        if base is not None:
            out[what] = base / "AutoKit.lnk"
    return out


def child_env() -> dict:
    """The environment for another program: without PyInstaller's settings for AutoKit itself, and without
    AutoKit's compatibility settings of Windows (__COMPAT_LAYER, for example for blurry or scaled windows):
    the other program gets only its own. (Edge does not accept such a setting from the program that starts
    it: it starts itself once more through Windows, without it.)"""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("_PYI", "_MEI", "TCL_", "TK_")) and k.upper() != "__COMPAT_LAYER"}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def start_program(command, folder: str, **more):
    """Starts another program. An .exe made with PyInstaller has its libraries in its own folder: the
    other program must not look for its libraries there (and see child_env)."""
    import subprocess
    env = child_env()
    if not IS_WINDOWS:
        more.pop("creationflags", None)
        return subprocess.Popen(command, cwd=folder, env=env, close_fds=True, **more)
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    mine = ctypes.create_unicode_buffer(4096)
    kernel.GetDllDirectoryW(4096, mine)
    kernel.SetDllDirectoryW(None)
    try:
        return subprocess.Popen(command, cwd=folder, env=env, close_fds=True, **more)
    finally:
        kernel.SetDllDirectoryW(mine.value or None)


# ------------------------------------------------------------------------------ the entry in Settings > Apps
def entry() -> dict | None:
    """What Windows knows about the installed AutoKit: {"version", "folder", "setup"}, or None when it is not
    installed (an entry whose program is gone does not count)."""
    if not IS_WINDOWS:
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            def value(name):
                try:
                    return str(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    return ""
            found = {"version": value("DisplayVersion"), "folder": value("InstallLocation"), "setup": value("SetupFile")}
    except OSError:
        return None
    return found if found["folder"] and (Path(found["folder"]) / EXE).is_file() else None


def write_entry(where: Path, version: str, size_kb: int, setup_file: str = "") -> None:
    """AutoKit in Windows' Settings > Apps. Its Uninstall button there starts our own small window."""
    import time
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_WRITE) as key:
        for name, value in {
            "DisplayName": "AutoKit", "DisplayVersion": version.lstrip("Vv"), "Publisher": paths.AUTHOR,
            "DisplayIcon": f"{where / EXE},0", "InstallLocation": str(where), "UninstallString": f'"{where / UNINSTALL_EXE}"',
            "InstallDate": time.strftime("%Y%m%d"), "URLInfoAbout": paths.PROJECT_URL, "HelpLink": paths.PROJECT_URL + "/issues",
            "SetupFile": setup_file,
        }.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name, value in {"EstimatedSize": size_kb, "NoModify": 1, "NoRepair": 1}.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)


def remove_entry() -> None:
    _delete_tree(KEY)


def _delete_tree(path: str) -> None:
    """A key of this account with everything in it. (Only AutoKit's own keys.)"""
    import winreg
    if "autokit" not in path.lower() and not path.lower().endswith(tuple(FILE_TYPES)):
        raise ValueError(path)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
            names = []
            while True:
                try:
                    names.append(winreg.EnumKey(key, len(names)))
                except OSError:
                    break
        for name in names:
            _delete_tree(path + "\\" + name) if "autokit" in path.lower() else winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path + "\\" + name)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except OSError:
        pass


# ------------------------------------------------------------------------------ "Start with Windows"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_OFF = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"        # (the Task Manager can switch it off)


def _run_value(path: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, "AutoKit")[0]
    except OSError:
        return None


def starts_with_windows() -> bool:
    if not IS_WINDOWS or not _run_value(RUN):
        return False
    off = _run_value(RUN_OFF)
    return not (isinstance(off, bytes) and off and off[0] & 1)


def set_start_with_windows(on: bool) -> bool:
    """Puts AutoKit on Windows' own list of the programs that start with it, or takes it away. Started like that it
    waits as the small icon next to the clock (main_web.py --wait). True: it is how you want it."""
    import winreg
    if on:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "AutoKit", 0, winreg.REG_SZ, f'"{folder() / EXE}" --wait')
    for path in (RUN_OFF,) if on else (RUN, RUN_OFF):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_WRITE) as key:
                winreg.DeleteValue(key, "AutoKit")
        except OSError:
            pass
    return starts_with_windows() == bool(on)


# ------------------------------------------------------------------------------ the file types
def register_files(where: Path) -> None:
    """A double-click on Name.aka, Name.akc ... opens it in AutoKit (which asks first, see webapp/share.py)."""
    import winreg
    here = winreg.HKEY_CURRENT_USER

    def put(path, value, name=""):
        with winreg.CreateKeyEx(here, f"{CLASSES}\\{path}", 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    for kind, words in set(FILE_TYPES.values()):
        put(kind, words)
        put(kind + r"\DefaultIcon", f"{where / EXE},0")
        put(kind + r"\shell\open\command", f'"{where / EXE}" "%1"')
    for ending, (kind, _words) in FILE_TYPES.items():
        put(ending, kind)
    _tell_explorer()


def unregister_files() -> None:
    import winreg
    for ending, (kind, _words) in FILE_TYPES.items():
        try:          # (only when it is still ours: another program may have taken the ending)
            mine = winreg.QueryValue(winreg.HKEY_CURRENT_USER, f"{CLASSES}\\{ending}") == kind
        except OSError:
            mine = False
        if mine:
            _delete_tree(f"{CLASSES}\\{ending}")
    for kind in {k for k, _ in FILE_TYPES.values()}:
        _delete_tree(f"{CLASSES}\\{kind}")
    _tell_explorer()


def _tell_explorer() -> None:
    """The icons of the files change at once."""
    import ctypes
    ctypes.WinDLL("shell32").SHChangeNotify(0x08000000, 0, None, None)          # SHCNE_ASSOCCHANGED


# ------------------------------------------------------------------------------ shortcuts
def _guid(text: str):
    import ctypes
    import uuid
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def make_shortcut(place: Path, target: Path, about: str, app_id: str = "") -> None:
    """A shortcut (.lnk). app_id: the window of the app has the same one, so the taskbar keeps them together."""
    import ctypes
    from ctypes import c_int, c_long, c_ulong, c_ushort, c_void_p, c_wchar_p
    ole = ctypes.OleDLL("ole32")
    try:
        ole.CoInitializeEx(None, 2)
    except OSError:
        pass

    def call(obj, index, *args, types=()):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
        result = ctypes.WINFUNCTYPE(c_long, c_void_p, *types)(table[index])(obj, *args)
        if result < 0:
            raise OSError(f"A shortcut could not be made (0x{result & 0xFFFFFFFF:08X})")

    def other(obj, iid):
        out = c_void_p()
        call(obj, 0, _guid(iid), ctypes.byref(out), types=(c_void_p, c_void_p))
        return out
    link = c_void_p()
    ole.CoCreateInstance(_guid("00021401-0000-0000-C000-000000000046"), None, 1, _guid("000214F9-0000-0000-C000-000000000046"), ctypes.byref(link))
    things = [link]
    try:
        call(link, 20, str(target), types=(c_wchar_p,))                       # SetPath
        call(link, 9, str(target.parent), types=(c_wchar_p,))                 # SetWorkingDirectory
        call(link, 7, about, types=(c_wchar_p,))                              # SetDescription
        call(link, 17, str(target), 0, types=(c_wchar_p, c_int))              # SetIconLocation
        if app_id:
            try:
                store = other(link, "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")     # IPropertyStore
                things.append(store)
                key = ctypes.create_string_buffer(_guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3").raw + (5).to_bytes(4, "little"), 20)

                class VALUE(ctypes.Structure):
                    _fields_ = [("kind", c_ushort), ("a", c_ushort), ("b", c_ushort), ("c", c_ushort), ("text", c_wchar_p), ("d", c_void_p)]
                value = VALUE(kind=31, text=app_id)                           # VT_LPWSTR
                call(store, 6, key, ctypes.byref(value), types=(c_void_p, c_void_p))
                call(store, 7)
            except OSError:
                pass                                                          # (the shortcut works without it)
        file = other(link, "0000010B-0000-0000-C000-000000000046")            # IPersistFile
        things.append(file)
        place.parent.mkdir(parents=True, exist_ok=True)
        call(file, 6, str(place), 1, types=(c_wchar_p, c_int))                # Save
    finally:
        for obj in reversed(things):
            table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
            ctypes.WINFUNCTYPE(c_ulong, c_void_p)(table[2])(obj)              # Release
