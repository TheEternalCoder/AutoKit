"""The setup of AutoKit, and its uninstall window. One small program does both:

  AutoKit_V2.5.1_App.exe  this program, with the whole app packed at its end: it installs AutoKit.
  Uninstall AutoKit.exe   this program alone, in the folder of the installed app: it removes AutoKit.
                          Windows' Settings > Apps and the button in AutoKit both start it.

Why AutoKit is installed and not just one .exe: a single .exe has to unpack itself (200 MB) at every
start, and that takes 2 to 3 seconds. Installed, it is unpacked once. No admin rights are needed:
everything goes into your own Windows account (see core/installed.py).

For scripts and tests:  --quiet (no window)  --no-start  --check [--out FILE]
                        and for uninstalling  --save FILE.zip  --only-files (macros and profiles)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from core import installed, paths
from core.installed import EXE, MARK, UNINSTALL_EXE, start_program

ICON = str(paths.RES_DIR / "webui" / "icon.ico")
SHARE_FOLDER = "AutoKit share"            # (in the temporary folder, see webapp/desktop.py)
UPDATE_FOLDER = "AutoKit update"          # (... and webapp/update.py)
log: list = []                            # what was done, for the report when something went wrong


class SetupError(Exception):
    """Something the user should read (shown as it is)."""


class Stopped(Exception):
    """Cancel was pressed."""


def note(text: str) -> None:
    log.append(f"{time.strftime('%H:%M:%S')} {text}")


# ============================================================================== the running AutoKit
def _kernel():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    return ctypes, w, k


def running() -> dict | None:
    """The AutoKit that is open with the data of this account: {"pid", "window"}, or None."""
    try:
        data = json.loads((installed.data_folder() / "instance.json").read_text(encoding="utf-8"))
        pid, window = int(data["pid"]), int(data.get("window") or 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    ctypes, w, k = _kernel()
    handle = k.OpenProcess(0x00101000, False, pid)              # SYNCHRONIZE, PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = w.DWORD(1024)
        name = ctypes.create_unicode_buffer(size.value)
        k.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
        ours = os.path.basename(name.value).lower().startswith("autokit")       # (the number may belong to another program by now)
        return {"pid": pid, "window": window} if ours and k.WaitForSingleObject(handle, 0) == 0x102 else None
    finally:
        k.CloseHandle(handle)


def close_running(seconds: float = 20) -> None:
    """Closes AutoKit like the X of its window does: it saves your last changes first."""
    app = running()
    if app is None:
        return
    note(f"closing the running AutoKit ({app['pid']})")
    ctypes, w, k = _kernel()
    user = ctypes.WinDLL("user32")
    user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    if app["window"]:
        user.PostMessageW(app["window"], 0x0010, 0, 0)          # WM_CLOSE
    else:                                                       # it waits next to the clock: it looks for this file twice a second
        from core import storage
        storage.write_json_atomic(installed.data_folder() / "open.json", {"quit": True, "time": time.time()})
    handle = k.OpenProcess(0x00100000, False, app["pid"])
    if handle:
        ended = k.WaitForSingleObject(handle, int(seconds * 1000)) == 0
        k.CloseHandle(handle)
        if not ended:
            raise SetupError("AutoKit is still open. Close it, then try again.\n\n(Does its window not answer? End \"AutoKit\" in the Task Manager.)")
    time.sleep(0.3)


# ============================================================================== files
def patient(what, *args, seconds: float = 10):
    """Does something with files. A virus scanner or a program that is just closing may hold them for a moment."""
    end = time.monotonic() + seconds
    while True:
        try:
            return what(*args)
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.25)


def remove_folder(folder: Path, seconds: float = 12) -> list:
    """Deletes a folder with everything in it. Gives back what could not be deleted."""
    import stat
    end = time.monotonic() + seconds
    while folder.exists():
        left: list = []

        def again(_function, path, _exc):
            try:
                os.chmod(path, stat.S_IWRITE)                    # (a file that is only for reading)
                os.unlink(path) if not os.path.isdir(path) else os.rmdir(path)
            except OSError:
                left.append(str(path))
        shutil.rmtree(folder, **({"onexc": again} if sys.version_info >= (3, 12) else {"onerror": again}))
        if not left or time.monotonic() > end:
            return left
        time.sleep(0.4)
    return []


# ============================================================================== the packed app
class Payload:
    """The app at the end of this .exe: a zip archive."""

    def __init__(self, file: str):
        self.zip = zipfile.ZipFile(file)                         # (an archive may have something in front of it)
        if not self.zip.comment.startswith(MARK):
            raise zipfile.BadZipFile("not AutoKit's")
        self.version = self.zip.comment[len(MARK):].decode("ascii", "replace").strip()
        self.files = [i for i in self.zip.infolist() if not i.is_dir()]
        self.size = sum(i.file_size for i in self.files)

    @classmethod
    def here(cls) -> "Payload | None":
        try:
            return cls(sys.executable)
        except (OSError, zipfile.BadZipFile):
            return None

    def is_in(self, folder: Path) -> bool:
        """Is this app in the folder, complete?"""
        try:
            return all((folder / i.filename).stat().st_size == i.file_size for i in self.files)
        except OSError:
            return False

    def unpack(self, folder: Path, progress, stopped) -> None:
        from concurrent.futures import ThreadPoolExecutor
        for sub in {(folder / i.filename).parent for i in self.files}:
            sub.mkdir(parents=True, exist_ok=True)
        done = [0]
        lock = threading.Lock()

        def one(info):
            with self.zip.open(info) as src, open(folder / info.filename, "wb") as dst:
                while True:
                    if stopped():
                        raise Stopped()
                    part = src.read(1 << 20)
                    if not part:
                        return
                    dst.write(part)
                    with lock:
                        done[0] += len(part)
                    progress(done[0] / max(1, self.size))
        with ThreadPoolExecutor(4) as pool:
            for result in [pool.submit(one, i) for i in sorted(self.files, key=lambda i: -i.file_size)]:
                result.result()


# ============================================================================== installing
def install(payload: Payload, on_desktop: bool, progress=lambda part: None, stopped=lambda: False, setup_file: str = "") -> Path:
    """Puts the app into its folder. The old version stays until the new one is complete."""
    where = installed.folder()
    new, old = where.with_name("AutoKit.new"), where.with_name("AutoKit.old")
    where.parent.mkdir(parents=True, exist_ok=True)
    for rest in (new, old):
        remove_folder(rest)
    free = shutil.disk_usage(where.parent).free
    if free < payload.size * 1.1 + 50_000_000:
        raise SetupError(f"There is not enough free space: AutoKit needs {payload.size / 1e6 + 50:.0f} MB, and there are {free / 1e6:.0f} MB.")
    try:
        note(f"unpacking {len(payload.files)} files to {new}")
        payload.unpack(new, lambda part: progress(part * 0.94), stopped)
        close_running()
        if stopped():
            raise Stopped()
        if where.exists():
            try:
                patient(os.rename, where, old)
            except OSError as exc:
                raise SetupError("The old version is still in use. Close AutoKit and the folder windows that show its files, then try again.") from exc
        try:
            patient(os.rename, new, where)
        except OSError:
            if old.exists() and not where.exists():
                os.rename(old, where)                           # (back to how it was)
            raise
    except BaseException:
        remove_folder(new, 3)
        raise
    progress(0.96)
    remove_folder(old, 5)
    note("shortcuts, file types, the entry in Settings > Apps")
    from webapp.desktop import app_id_for
    places = installed.shortcut_places()
    for what, place in places.items():
        if what == "menu" or on_desktop:
            try:
                installed.make_shortcut(place, where / EXE, "Clicks, presses keys, watches the screen and runs macros for you", app_id_for(str(where / EXE)))
            except OSError as exc:
                note(f"shortcut {place}: {exc}")
                if what == "menu":
                    raise SetupError(f"AutoKit is installed, but its shortcut could not be made.\n\nStart it here: {where / EXE}") from exc
    installed.register_files(where)
    installed.write_entry(where, payload.version, payload.size // 1024, setup_file)
    progress(1.0)
    return where


def start_app(where: Path, wait: float = 15) -> None:
    """Starts AutoKit and waits for its window (so the setup does not go away before something is there)."""
    marker = installed.data_folder() / "instance.json"
    before = marker.stat().st_mtime if marker.exists() else 0
    start_program([str(where / EXE)], str(where))
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            if marker.stat().st_mtime > before:
                return
        except OSError:
            pass
        time.sleep(0.1)


# ============================================================================== uninstalling
def what_is_there(data: Path) -> dict:
    """How much AutoKit has saved here (for the question)."""
    found = {"macro": 0, "profile": 0, "picture": 0, "sound": 0}
    try:
        settings = json.loads((data / "settings.json").read_text(encoding="utf-8"))
        shelf = settings.get("macros") if isinstance(settings, dict) else None
        macros = shelf.get("list") if isinstance(shelf, dict) else None
        macros = macros if isinstance(macros, list) else [((settings.get("tools") or {}).get("macro") or {})]
        found["macro"] = sum(1 for m in macros if isinstance(m, dict) and str(m.get("code") or "").strip())
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    for what, pattern in (("profile", "profiles/*/*.json"), ("picture", "images/library/*.*"), ("sound", "sounds/*.npy")):
        found[what] = sum(1 for p in data.glob(pattern) if p.suffix.lower() != ".json" or what == "profile")
    return found


def in_words(found: dict) -> str:
    parts = [f"{n} {what}{'' if n == 1 else 's'}" for what, n in found.items() if n]
    return ", ".join(parts + ["your settings and stats"])


def save_things(target: Path, everything: bool) -> None:
    """Your things in one .zip file. The app itself writes it (it knows how a profile becomes a file). If
    that does not work, the whole data folder goes into it as it is: nothing may get lost."""
    data = installed.data_folder()
    target = Path(target)
    app = installed.folder() / EXE
    target.unlink(missing_ok=True)
    if app.is_file():
        note("the app saves your things")
        try:
            start_program([str(app), "--export", str(target), "all" if everything else "files"], tempfile.gettempdir(), creationflags=0x08000000).wait(180)
        except (OSError, subprocess.TimeoutExpired) as exc:
            note(f"export: {exc}")
    if _good_zip(target):
        return
    target.with_name(target.name + ".part").unlink(missing_ok=True)
    note("the app could not do it: a copy of the data folder instead")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(data.rglob("*")):
            part = p.relative_to(data)
            if p.is_file() and part.parts[0] not in ("edge", "logs", "instance.json", "private.json"):
                z.write(p, "AutoKit data/" + part.as_posix())
    if not _good_zip(target):
        raise SetupError("Your things could not be saved, so nothing was deleted.")


def _good_zip(file: Path) -> bool:
    try:
        with zipfile.ZipFile(file) as z:
            return bool(z.namelist()) and z.testzip() is None
    except (OSError, zipfile.BadZipFile):
        return False


def is_our_setup(file: str) -> bool:
    """Is the file that was downloaded still there (and still AutoKit's setup)?"""
    if not file or not os.path.isfile(file):
        return False
    try:
        Payload(file).zip.close()
        return True
    except (OSError, zipfile.BadZipFile):
        return False


def is_inside(file, folder) -> bool:
    try:
        return Path(os.path.realpath(folder)) in Path(os.path.realpath(file)).parents
    except OSError:
        return False


def is_leftover(file: str) -> bool:
    """Does the downloaded file lie where downloads lie (Downloads, the desktop)? Then it can go without a
    second thought. A copy in a folder of your own may be there on purpose."""
    places = [installed.known_folder("downloads"), installed.known_folder("desktop")]
    return any(p is not None and os.path.normcase(str(Path(file).parent)) == os.path.normcase(str(p)) for p in places)


def uninstall(save_to: Path | None, everything: bool, setup_file: str, step=lambda text: None) -> list:
    """Removes AutoKit from this PC. Gives back what could not be deleted."""
    where, data = installed.folder(), installed.data_folder()
    os.chdir(tempfile.gettempdir())                             # (a folder that a program is "in" cannot be deleted)
    step("Closing AutoKit...")
    close_running()
    if save_to is not None:
        step("Saving your things...")
        save_things(save_to, everything)
    step("Deleting the app...")
    _deleting.append(where)
    installed.unregister_files()
    try:
        installed.set_start_with_windows(False)
    except OSError as exc:
        note(f"start with Windows: {exc}")
    for place in installed.shortcut_places().values():
        try:
            place.unlink(missing_ok=True)
        except OSError as exc:
            note(f"{place}: {exc}")
    move_away()
    left = remove_folder(where)
    installed.remove_entry()
    step("Deleting its settings and files...")
    left += remove_folder(data, 20)                             # (Microsoft Edge lets go of its part after a few seconds)
    for rest in ("load", "before"):                             # (webapp/backup.py: what was there before a backup was loaded)
        left += remove_folder(data.with_name(f"{data.name}.{rest}"), 4)
    for rest in (SHARE_FOLDER, UPDATE_FOLDER):
        remove_folder(Path(tempfile.gettempdir()) / rest, 2)
    for rest in ("AutoKit.new", "AutoKit.old"):
        remove_folder(where.with_name(rest), 2)
    if setup_file and is_our_setup(setup_file):
        try:
            patient(os.unlink, setup_file, seconds=4)
        except OSError:
            left.append(setup_file)
    note(f"left: {left}")
    return left


_moved: list = []
_deleting: list = []          # the folder of the app that uninstall() has begun to delete (clean_up may finish that job)


def move_away() -> None:
    """This program runs from the folder that it deletes. Windows does not delete the file of a running
    program, but it lets it move: out of the way, and clean_up deletes it at the very end."""
    me = Path(sys.executable)
    if not paths.FROZEN or me.parent != installed.folder():
        return
    place = Path(tempfile.mkdtemp(prefix="AutoKit-uninstall-"))
    try:
        patient(os.rename, me, place / me.name, seconds=3)
        _moved.append(place)
    except OSError as exc:
        note(f"move away: {exc}")
        _moved.append(me.parent)
        shutil.rmtree(place, ignore_errors=True)


def clean_up() -> None:
    """Once this program has ended, its own file goes too (a hidden command waits for that). And if the
    folder of the app is still there, because something held a file in it: one more try.
    Only after uninstall() has begun to delete: Cancel in the uninstall window must change nothing.
    (Up to V2.2.3 this deleted the app's folder after Cancel too, while your data stayed.)"""
    places = [str(p) for p in dict.fromkeys([*_moved, *_deleting]) if paths.FROZEN and p.exists()]
    if not places:
        return
    once = "ping -n 2 127.0.0.1 >nul" + "".join(f' & rmdir /s /q "{p}" 2>nul' for p in places)
    start_program(f'cmd.exe /d /s /c "{" & ".join([once] * 3)}"', tempfile.gettempdir(), creationflags=0x08000000)


# ============================================================================== the windows
class Work:
    """Something that takes a while, on a thread of its own, while the window shows how far it is."""

    def __init__(self, what):
        self.part, self.text, self.result, self.problem, self.stop = 0.0, "", None, None, False

        def go():
            try:
                import ctypes
                try:
                    ctypes.OleDLL("ole32").CoInitializeEx(None, 2)
                except OSError:
                    pass
                self.result = what(self)
            except BaseException as exc:      # noqa: BLE001  (the window shows it)
                self.problem = exc
                import traceback
                note(traceback.format_exc())
        self.thread = threading.Thread(target=go, daemon=True)
        self.thread.start()

    @property
    def done(self) -> bool:
        return not self.thread.is_alive()


def problem_text(exc) -> str:
    if isinstance(exc, SetupError):
        return str(exc)
    report = Path(tempfile.gettempdir()) / "AutoKit setup problem.txt"
    try:
        report.write_text(f"AutoKit {paths.VERSION}\n{sys.getwindowsversion() if sys.platform == 'win32' else sys.platform}\n\n" + "\n".join(log), encoding="utf-8")
    except OSError:
        report = None
    return f"{type(exc).__name__}: {exc}" + (f"\n\nThe details are in this file:\n{report}" if report else "")


def setup_window(payload: Payload, at_once: bool = False) -> int:
    """at_once: "Update now" in AutoKit started this (webapp/update.py). You said yes there already."""
    from core.taskdialog import CANCEL, Dialog, Page
    have = installed.entry()
    where = installed.folder()
    mine = payload.version
    if have and have["version"] == mine.lstrip("Vv") and payload.is_in(where):
        start_app(where, 0)                                     # it is here already: just start it
        return 0
    from core.versions import newer
    box = Dialog("AutoKit", ICON)
    used_before = (installed.data_folder() / "settings.json").is_file()
    keeps = "\n\nYour settings, macros and profiles stay as they are." if used_before else ""
    update = bool(have) and newer(mine, f"V{have['version']}")
    big = f"It needs {payload.size / 1e6:.0f} MB."

    def begin(dialog) -> None:
        on_desktop = dialog.checked or bool(have) and installed.shortcut_places().get("desktop", Path("-")).exists()
        from_file = have["setup"] if at_once and have else sys.executable        # (the file of "Update now" is gone afterwards)
        work = Work(lambda w: install(payload, on_desktop, lambda part: setattr(w, "part", part), lambda: w.stop, from_file))
        state = {"starting": None}

        def tick(d):
            if state["starting"] is not None:
                if state["starting"].done:
                    d.press(CANCEL)
            elif not work.done:
                d.set_progress(work.part * 100)
            elif isinstance(work.problem, Stopped):
                d.go(Page("AutoKit was not installed", "You stopped it. Nothing was changed.", close="Close"))
            elif work.problem is not None:
                d.go(Page("AutoKit could not be installed", problem_text(work.problem), buttons=["Try again"], on_button=lambda dd, b: again(dd, b)))
            else:
                d.set_progress(100)
                d.set_text("Starting AutoKit...")
                state["starting"] = Work(lambda w: start_app(work.result))

        def pressed(_d, button):
            if state["starting"] is not None:
                return True
            work.stop = True                                    # (the window stays until it has really stopped)
            return False
        head, text = (f"Updating AutoKit to {mine}...", "This takes a few seconds.") if update else (f"Installing AutoKit {mine}...", "This takes a few seconds, and only this one time.")
        dialog.go(Page(head, text, progress=0, on_tick=tick, on_button=pressed))

    def again(dialog, button):
        if button != 100:
            return True
        begin(dialog)
        return False

    if at_once and update:
        first = Page(f"Updating AutoKit to {mine}...", "One moment.", progress="busy", on_tick=begin, on_button=lambda _d, _b: True)
    elif have and newer(f"V{have['version']}", mine):
        def choose(dialog, button):
            if button == 100:
                start_app(where, 0)
                return True
            return again(dialog, 100 if button == 101 else button)
        first = Page(f"You have a newer AutoKit (V{have['version']})", f"This file installs the older version {mine}.", buttons=["Open my AutoKit", "Install the older one"],
                     on_button=choose)
    elif have:
        same = have["version"] == mine.lstrip("Vv")
        first = Page(f"Repair AutoKit {mine}?" if same else f"Update AutoKit to {mine}?",
                     ("Some of its files are missing or not the same as in this file. This puts the right ones in." if same else f"You have V{have['version']}.") + keeps, buttons=["Repair" if same else "Update"], on_button=again)
    else:
        first = Page(f"Install AutoKit {mine}?", "AutoKit gets its own place on this PC, and a shortcut in the Start menu. Then it opens much faster. "
                     f"You do not need admin rights. {big}" + keeps + "\n\nYou can uninstall it whenever you want: in AutoKit's Settings, or in Windows' Settings > Apps.",
                     buttons=["Install"], check="Also put AutoKit on the desktop", checked=True, on_button=again)
    box.run(first)
    return 0


def uninstall_window() -> int:
    from core.taskdialog import CANCEL, Dialog, Page
    data = installed.data_folder()
    have = installed.entry() or {}
    setup_file = have.get("setup", "")
    setup_there = is_our_setup(setup_file)
    words = in_words(what_is_there(data))
    box = Dialog("Uninstall AutoKit", ICON)
    result = {"code": 1}

    def question(radio: int = 0) -> Page:
        return Page(f"Uninstall AutoKit {paths.VERSION}?", "This deletes the app and everything it saved on this PC:\n" + words + ".\n\nDo you want to save something first?",
                    buttons=["Uninstall"], radios=["Yes, everything (macros, profiles, pictures, settings ...)", "Only my macros and profiles", "No, delete everything"],
                    radio=radio, check=f"Also delete the file it was installed from:\n{setup_file}" if setup_there else "",
                    checked=setup_there and is_leftover(setup_file),
                    default=CANCEL, on_button=answer)

    def answer(dialog, button):
        if button != 100:
            return True
        choice, target = dialog.radio, None
        if choice < 2:
            from webapp.desktop import ask_where_to_save
            target = ask_where_to_save(dialog.hwnd, f"AutoKit backup {time.strftime('%Y-%m-%d')}.zip", "AutoKit backup", ".zip", installed.known_folder("documents"))
            if target is None:
                return False                                    # (Cancel there: back to the question)
            if is_inside(target, data) or is_inside(target, installed.folder()):
                dialog.go(Page("Choose another folder", "That folder belongs to AutoKit, so it is deleted too.", buttons=["OK"], close="", on_button=retry))
                return False
        also = setup_file if setup_there and dialog.checked else ""
        work = Work(lambda w: uninstall(Path(target) if target else None, choice == 0, also, lambda text: setattr(w, "text", text)))
        shown = [""]

        def tick(d):
            if work.text != shown[0]:
                shown[0] = work.text
                d.set_text(work.text)
            if work.done:
                end(d, work, target)
        dialog.go(Page("Uninstalling AutoKit...", "One moment.", progress="busy", on_tick=tick, on_button=lambda _d, _b: False, on_open=lambda d: d._send(111, CANCEL, None)))
        return False

    def end(dialog, work, target):
        if work.problem is not None:
            dialog.go(Page("AutoKit could not be uninstalled", problem_text(work.problem), buttons=["Try again"], on_button=retry))
            return
        result["code"] = 0
        text = "The app and everything it saved are deleted." if not work.result else \
            "These files are still there, because another program uses them. You can delete them yourself:\n" + "\n".join(work.result[:6]) + ("\n..." if len(work.result) > 6 else "")
        if target:
            text += f"\n\nYour things are in this file:\n{target}"

        def show(_d, button):
            if button == 100:
                start_program(f'explorer.exe /select,"{target}"', tempfile.gettempdir())
            return True
        dialog.go(Page("AutoKit is uninstalled", text, buttons=["Show the file"] if target else [], close="Close", default=8, on_button=show))

    def retry(dialog, button):
        if button != 100:
            return True
        dialog.go(question())
        return False
    box.run(question())
    clean_up()
    return result["code"]


# ============================================================================== start
def check(out: str | None) -> int:
    """--check: is everything in this file, and does the app in it work? (Build App.bat does this.)"""
    payload = Payload.here()
    lines = [f"AutoKit {paths.VERSION} - check of the setup", "=" * 38, ""]
    code = 0
    folder = Path(tempfile.mkdtemp(prefix="AutoKit-check-"))
    try:
        if payload is None:
            raise SetupError("The app is not in this file.")
        started = time.perf_counter()
        payload.unpack(folder / "AutoKit", lambda part: None, lambda: False)
        lines.append(f"OK    the packed app: {payload.version}, {len(payload.files)} files, {payload.size / 1e6:.0f} MB, unpacked in {time.perf_counter() - started:.1f} s")
        if payload.version != paths.VERSION or not payload.is_in(folder / "AutoKit"):
            raise SetupError(f"The packed app is not complete, or it is another version ({payload.version}).")
        report = folder / "check.txt"
        code = start_program([str(folder / "AutoKit" / EXE), "--check", "--out", str(report)], str(folder / "AutoKit")).wait(300)
        lines += ["", report.read_text(encoding="utf-8") if report.is_file() else "FAIL  the packed app did not start"]
        code = code if report.is_file() else 1
    except Exception as exc:      # noqa: BLE001
        lines.append(f"FAIL  {type(exc).__name__}: {exc}")
        code = 1
    finally:
        remove_folder(folder, 5)
    target = Path(out) if out else Path(sys.executable).with_name(Path(sys.executable).stem + " check.txt")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return code


def main(argv: list) -> int:
    def value(name):
        return argv[argv.index(name) + 1] if name in argv[:-1] else None
    if "--check" in argv:
        return check(value("--out"))
    payload = Payload.here()
    if "--quiet" in argv:
        try:
            if payload is not None:
                where = install(payload, "--desktop" in argv, setup_file=sys.executable)
                if "--no-start" not in argv:
                    start_app(where, 0)
            else:
                left = uninstall(Path(value("--save")) if value("--save") else None, "--only-files" not in argv, value("--setup-file") or "")
                clean_up()
                return 1 if left else 0
            return 0
        except Exception as exc:      # noqa: BLE001
            problem_text(exc if not isinstance(exc, SetupError) else RuntimeError(str(exc)))        # (writes the report)
            return 1
    from core import display, taskdialog
    display.enable_dpi_awareness()
    try:
        if not taskdialog.available():
            raise SetupError("This Windows is too old: AutoKit needs Windows 10 or 11.")
        return setup_window(payload, "--update" in argv) if payload is not None else uninstall_window()
    except Exception as exc:      # noqa: BLE001
        import traceback
        note(traceback.format_exc())
        taskdialog.message("AutoKit", problem_text(exc), 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
