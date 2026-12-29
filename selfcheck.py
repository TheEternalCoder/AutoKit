"""AutoKit_V2.5.1_App.exe --check: does the built .exe have everything it needs?

"Build App.bat" runs it right after building. It does not open the window: it checks that
every part of the app and every library loads inside the .exe, that the page files are in
it, that the data folder can be written, that a helper process starts and answers, and
that Microsoft Edge is there, that the hidden web browser starts and that Windows' text reader
works. The result goes into a text file next to the .exe ("AutoKit_V2.5.1_App check.txt");
the exit code is 0 when everything is fine.

From the source files:  python main_web.py --check [--out FILE]
"""
from __future__ import annotations

import importlib
import platform
import re
import sys
import time
import traceback
from pathlib import Path

# Every module of the app (a test compares this list with the files, so it never misses one).
MODULES = [
    "core.activity", "core.blip", "core.clock", "core.discord", "core.discordbot", "core.display", "core.engines.clicker", "core.engines.detector",
    "core.engines.finder", "core.engines.finder_actions", "core.engines.presser", "core.events", "core.front",
    "core.hiddenweb", "core.hotkeys", "core.imagelib", "core.inputs", "core.installed", "core.keys", "core.macro.appcmds",
    "core.macro.appcmds2", "core.macro.webcmds", "core.macro.textcmds", "core.ocr",
    "core.macro.checker", "core.macro.commands", "core.macro.debug", "core.macro.examples",
    "core.macro.lexer", "core.macro.parser", "core.macro.recorder", "core.macro.reference",
    "core.macro.runtime", "core.macro.screen", "core.macro.tips", "core.macro.values",
    "core.macro.windows", "core.macrofmt", "core.paths", "core.private", "core.profiles", "core.runner",
    "core.settings", "core.sound", "core.state", "core.storage", "core.timefmt", "core.tools",
    "core.validation", "core.taskdialog", "core.versions", "core.vision", "core.winapi", "core.winutil", "core.wsclient", "webapp.afk", "webapp.backup", "webapp.bridge",
    "webapp.controller", "webapp.desktop", "webapp.detectorenv", "webapp.guard", "webapp.hud",
    "webapp.instance", "webapp.keyservice", "webapp.loop", "webapp.macrolink", "webapp.macros",
    "webapp.overlay", "webapp.server", "webapp.share", "webapp.sharesheet", "webapp.stats", "webapp.timing",
    "webapp.tools", "webapp.tray", "webapp.update",
]
LIBRARIES = [("pynput", "pynput"), ("PIL", "pillow"), ("numpy", "numpy"), ("cv2", "opencv-python"),
             ("mss", "mss"), ("soundcard", "soundcard"), ("tkinter", "tkinter (comes with Python)")]


def run(out: str | None = None) -> int:
    from core import paths
    lines: list = []
    fails = 0
    started = time.perf_counter()

    def item(name, fn):
        nonlocal fails
        try:
            detail = fn()
            lines.append(f"[OK]   {name}" + (f"  - {detail}" if detail else ""))
        except Exception as exc:             # noqa: BLE001
            fails += 1
            lines.append(f"[FAIL] {name}  - {exc.__class__.__name__}: {exc}")
            if not isinstance(exc, ImportError):
                lines.extend("         " + l for l in traceback.format_exc().splitlines()[-4:])

    def files():
        web = paths.RES_DIR / "webui"
        page = (web / "index.html").read_text(encoding="utf-8")
        wanted = re.findall(r'(?:src|href)="([\w.-]+\.(?:js|css|ico|png))"', page)      # everything the page loads
        missing = [f for f in [*wanted, "app.css", "icon.ico", "icon.png"] if not (web / f).is_file()]
        if missing:
            raise FileNotFoundError("missing: " + ", ".join(missing))
        return f"{sum(1 for _ in web.iterdir())} files in webui, {len(wanted)} loaded by the page"

    def modules():
        for name in MODULES:
            importlib.import_module(name)
        return f"{len(MODULES)} modules"

    def library(module, pip_name):
        def fn():
            if module == "soundcard":            # (loaded the way the app does it, see core/sound.py)
                from core import sound
                m = sound._soundcard()
                try:
                    speaker = m.default_speaker().name
                except Exception:                # a computer without sound: the library itself is fine
                    speaker = "none"
                return f"{getattr(m, '__version__', '')} | speaker: {speaker}".lstrip(" |")
            m = importlib.import_module(module)
            v = getattr(m, "__version__", "") or getattr(m, "TkVersion", "")
            if module == "pynput":
                from pynput import keyboard, mouse
                keyboard.Controller(), mouse.Controller()
            elif module == "mss":
                from core import vision
                with vision.ScreenGrabber() as g:
                    box = g.main_box()
                    g.grab({"left": box["left"], "top": box["top"], "width": 8, "height": 8})
                v = f"{v} | the screen can be read".lstrip(" |")
            elif module == "tkinter":
                root = m.Tk()
                root.withdraw()
                root.destroy()
            return str(v or "loaded")
        item(f"library {pip_name}", fn)

    def data():
        folder = paths.data_dir()
        probe = folder / "check.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return str(folder)

    def hotkeys():                   # the real keyboard hook, after every part of the app was loaded
        from core.hotkeys import HotkeyManager
        m = HotkeyManager()
        if not m.start():
            raise RuntimeError(f"the keyboard hook could not start: {m.error}")
        time.sleep(0.2)
        alive = m.listening
        m.stop()
        if not alive:
            raise RuntimeError("the keyboard hook stopped at once")
        return "the keyboard hook runs"

    def helper():
        import logging
        import threading
        from webapp import desktop
        got = threading.Event()
        said: list = []

        class Catch(logging.Handler):              # what the helper wrote on its way out
            def emit(self, record):
                said.append(record.getMessage())
        catch = Catch()
        logging.getLogger("webapp.desktop").addHandler(catch)
        logging.getLogger("webapp.desktop").propagate = False
        hud = desktop.Hud(lambda ev: got.set() if ev.get("ev") == "pong" else None)
        try:
            if not hud.start():
                raise RuntimeError("it could not start")
            end = time.perf_counter() + 20
            while not got.is_set() and time.perf_counter() < end:
                hud.send({"op": "ping"})
                got.wait(0.5)
                if not hud.alive and not got.is_set():
                    time.sleep(0.3)
                    raise RuntimeError("it stopped at once: " + (" | ".join(said[-3:]) or "no message"))
            if not got.is_set():
                raise TimeoutError("it started but did not answer within 20 seconds")
        finally:
            hud.stop()
            logging.getLogger("webapp.desktop").removeHandler(catch)
            logging.getLogger("webapp.desktop").propagate = True
        return f"the screen-overlay process answered ({' '.join(desktop.child_command('webapp.hud')[1:])})"

    def https():                     # for "a new version is out" and for Discord messages
        import ssl
        import urllib.request
        urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        return ssl.OPENSSL_VERSION

    def share_window():              # (its library is small, but it is there only for Python 3.11 and newer)
        import threading
        got: dict = {}

        def ask():                   # (on a thread of its own: Windows wants to be asked on a fresh one)
            try:
                from winrt.runtime import ApartmentType, init_apartment
                init_apartment(ApartmentType.MULTI_THREADED)
                import winrt.windows.applicationmodel.datatransfer.interop  # noqa: F401
                from winrt.windows.applicationmodel.datatransfer import DataTransferManager
                from winrt.windows.storage import StorageFile  # noqa: F401
                got["text"] = "Windows has it" if DataTransferManager.is_supported() else "not on this Windows (Copy file is there)"
            except ImportError as exc:
                got["missing"] = exc
            except Exception as exc:     # noqa: BLE001  (an older Windows)
                got["text"] = f"not on this Windows ({type(exc).__name__}), Copy file is there"
        t = threading.Thread(target=ask, daemon=True)
        t.start()
        t.join(15)
        if "missing" in got and paths.FROZEN:
            raise got["missing"]
        return got.get("text") or "its library is not installed: pip install -r requirements.txt (Copy file works without it)"

    def edge():
        from webapp import server
        exe = server.find_browser()
        if not exe:
            raise FileNotFoundError("Microsoft Edge was not found (it comes with Windows 10 and 11)")
        return str(exe)

    def hidden_web():                # V2.4.0: the Web page, the Web commands and the website detector
        from core import hiddenweb
        web = hiddenweb.Web(idle=60)
        folder, private, again = None, False, False
        try:
            tab = web.tab()
            folder, private, again = web._browser.folder, web._browser.context is not None, web._browser.again
            got = tab.js("6 * 7")
            if got != 42:
                raise RuntimeError(f"it answered {got!r} to 6 * 7")
        finally:
            web.shutdown()
        for _ in range(20):          # (Windows lets go of the folder a moment after Edge closed)
            if folder is None or not folder.exists():
                break
            time.sleep(0.2)
        return ("it starts with no window, answers and closes" + ("" if private else " (no private context)")
                + (" (Edge started itself once more)" if again else "")
                + (" (its temporary folder is left)" if folder is not None and folder.exists() else ""))

    def text_reader():               # V2.5.0: Screen Finder "A text", FindText ..., the detector "A text shows up"
        from core import ocr
        return ocr.check()

    item("the page files are inside", files)
    item("every part of the app loads", modules)
    for module, pip_name in LIBRARIES:
        library(module, pip_name)
    item("the hotkeys work", hotkeys)
    item("the data folder can be written", data)
    item("a helper process starts and answers", helper)
    item("safe connections to the internet (https) work", https)
    if sys.platform == "win32":
        item("Windows' Share window can open", share_window)
        item("Microsoft Edge is there (it draws the window)", edge)
        item("the hidden web browser starts (the Web page)", hidden_web)
        item("Windows' text reader works (the text finder)", text_reader)

    head = [f"AutoKit {paths.VERSION} - check of the {'.exe' if paths.FROZEN else 'source files'}",
            "=" * 50, "",
            f"File: {sys.executable if paths.FROZEN else paths.APP_DIR}",
            f"Python {sys.version.split()[0]} | {platform.platform()} | {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"Checked in {time.perf_counter() - started:.1f} s", "",
            f"RESULT: {'ALL FINE' if not fails else f'{fails} PROBLEM(S)'}", ""]
    text = "\n".join(head + lines) + "\n"
    target = Path(out) if out else paths.APP_DIR / (f"{Path(sys.executable).stem} check.txt" if paths.FROZEN else "check report.txt")
    try:
        target.write_text(text, encoding="utf-8")
    except OSError:
        pass
    if sys.stdout is not None:
        try:
            print(text)
        except Exception:
            pass
    return 0 if not fails else 1
