"""AutoKit v2 - the new window (drawn by WebView2, the Chromium engine of Edge).

Start it with:  "Run AutoKit.bat" or a double-click on AutoKit.pyw (no terminal window),
or:  python main_web.py
"""
import os
import re
import sys
import threading
import time

T0 = time.perf_counter()  # for the start-up time

REQUIRED = (("pynput", "pynput"), ("PIL", "pillow"))
TITLE = "AutoKit"
EMPTY = "#0C111B"          # the window before its page is there (no theme has this color on its left side)
AGAIN = 77                 # (inside this file only) AutoKit closed to open again: a backup was loaded


def show_error(title: str, message: str) -> None:
    print(f"{title}\n\n{message}", file=sys.stderr)
    if sys.platform == "win32":
        try:
            from core.winapi import windll
            windll.user32.MessageBoxW(None, message, title, 0x10)
        except Exception:
            pass


def setup_logging() -> None:
    import logging
    from logging.handlers import RotatingFileHandler
    from core import paths
    handler = RotatingFileHandler(paths.sub_dir("logs") / "app.log", maxBytes=500_000,
                                  backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def ask_yes_no(message: str) -> bool:
    if sys.platform != "win32":
        return False
    from core.winapi import windll
    return windll.user32.MessageBoxW(None, message, TITLE, 0x34) == 6      # Yes / No, a warning sign


def find_own_window(any_process: bool = False, but=()):
    """The handle of our window (so the tools never click on it). In Edge app mode the
    window belongs to Edge: there it is the window with our title that a browser shows. (A
    File Explorer window of a folder called AutoKit has the same title.) `but`: windows that
    were there before we opened ours (another version of AutoKit)."""
    if sys.platform != "win32":
        return None
    if any_process:
        from core import winutil
        return next((h for h in winutil.autokit_windows() if h not in but), None)
    import ctypes
    from ctypes import wintypes
    from core.winapi import windll
    user32 = windll.user32
    found = []
    pid = os.getpid()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == TITLE:
                found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def show_as_autokit(hwnd, log) -> None:
    """The taskbar shows our window as AutoKit, with its icon (not as Microsoft Edge), and
    "Pin to taskbar" pins AutoKit itself."""
    from webapp import desktop
    try:
        ok = desktop.set_taskbar_identity(hwnd)
        log.info("Taskbar identity: %s", "set" if ok else "not set")
    except Exception:
        log.warning("Could not set the taskbar identity", exc_info=True)


def pywebview_problem():
    """None if pywebview can show its window here, otherwise the reason (text)."""
    try:
        import webview  # noqa: F401
    except ImportError:
        return "pywebview is not installed (pip install pywebview)"
    if sys.platform != "win32":
        return None
    try:
        import clr
        clr.AddReference("System.Windows.Forms")
        import System.Windows.Forms  # noqa: F401  (this is what failed on Python 3.14)
    except Exception as exc:
        return f"pythonnet does not work here: {exc.__class__.__name__}: {exc}"
    return None


def choose_mode(log) -> str:
    wanted = os.environ.get("BAT_WINDOW", "").lower()   # "edge" or "webview" to force one
    if wanted in ("edge", "webview"):
        return wanted
    problem = pywebview_problem()
    if problem:
        log.warning("Using Edge app mode, because %s", problem)
        return "edge"
    return "webview"


def look_of(settings) -> str:
    """The colors and the sidebar of the last time, for the address of the page: it has them
    before it draws anything (without a flash of other colors)."""
    parts = {"theme": settings.get("appearance.theme"), "accent": settings.get("appearance.accent"), "nav": settings.get("ui.sidebar")}
    return "".join(f"&{name}={value}" for name, value in parts.items() if isinstance(value, str) and re.fullmatch("[a-z]{1,20}", value))


def wait_next_to_the_clock(ctl, one, log) -> bool:
    """Windows started AutoKit (Settings > Start with Windows): no window yet, only the small icon. The hotkeys work.
    True: you want the window now. False: you chose Quit."""
    ctl.loop.call(ctl.wait_hidden, True)
    ctl.loop.call(ctl.start_hotkeys)
    one.window_is(0, waiting=True)
    log.info("AutoKit waits next to the clock (ready after %.0f ms, its icon: %s)", (time.perf_counter() - T0) * 1000,
             "there" if ctl.tray is not None and ctl.tray.ok else "not yet")
    while not ctl.wake.wait(0.5):
        ctl.look_for_file()
        if ctl.tray is not None and not ctl.tray.ok:
            ctl.loop.call(ctl.tray.try_again)
    ctl.loop.call(ctl.wait_hidden, False)
    return not ctl.quit


def page_comes(server, edge, open_it, window, log, seconds: float = 30, lost: float = 3) -> bool:
    """Waits until the page in Edge's window is there. AutoKit was closed only a moment ago, and its Edge is still
    closing? Then the new window can get lost: Edge has ended, and there is no window. So it is opened once more."""
    end, gone, more = time.monotonic() + seconds, None, 2
    while not server.first_client.wait(0.1):
        now = time.monotonic()
        if now > end:
            return False
        if not more or not hasattr(edge, "poll") or edge.poll() is None or window():
            gone = None
        elif gone is None:
            gone = now
        elif now - gone > lost:
            log.warning("Edge ended without a window (%s): once more", edge.returncode)
            edge, gone, more = open_it(), None, more - 1
    return True


def run_edge(pusher, log, one, open_file="", waiting=False, loaded=None) -> int:
    """The window in Microsoft Edge's app mode, talking to Python over a private local
    connection (webapp/server.py). Edge needs a moment until its window is there: the rest of
    AutoKit is loaded meanwhile, and the page waits for it."""
    global T0
    from types import SimpleNamespace

    from core import paths, winutil
    from core.settings import Settings
    from webapp import desktop
    from webapp.server import LocalServer, open_app_window
    gone = threading.Event()
    settings, ctl = Settings(), None

    def end() -> int:
        try:
            ctl.loop.call(ctl.shutdown, timeout=5)
        finally:
            pusher.close()
            ctl.loop.stop()
        return AGAIN if ctl.again else 0
    if waiting:
        from webapp.controller import AppController
        ctl = AppController(pusher, T0, settings=settings)
        ctl.start()
        if not wait_next_to_the_clock(ctl, one, log):
            return end()
        T0 = ctl.t0 = time.perf_counter()
    server = LocalServer(None, pusher, on_gone=gone.set)
    server.start()
    place = WindowPlace(SimpleNamespace(settings=settings), "window_edge")
    others = winutil.autokit_windows()          # (an AutoKit with other data, or an older version)

    def open_it():
        return open_app_window(server.url + look_of(settings), paths.sub_dir("edge"), place.edge_args())
    try:
        edge = open_it()
    except Exception as exc:
        log.exception("Edge could not start")
        show_error("The window could not open",
                   f"{exc}\n\nIs Microsoft Edge installed? It comes with Windows 10 and 11.")
        return 1
    try:
        from webapp.bridge import Api
        if ctl is None:
            from webapp.controller import AppController
            ctl = AppController(pusher, T0, settings=settings)
            ctl.start()
    except Exception:
        desktop.close(find_own_window(any_process=True, but=others))       # (an empty window helps nobody)
        raise
    place.ctl, ctl.loaded = ctl, loaded
    if open_file:
        ctl.open_later(open_file)
    server.api = Api(ctl)
    log.info("AutoKit itself is ready after %.0f ms", (time.perf_counter() - T0) * 1000)
    if not page_comes(server, edge, open_it, lambda: find_own_window(any_process=True, but=others), log):
        show_error("The window did not open", "Edge did not open the page within 30 seconds.\n\n"
                   "Try again; if it keeps happening, details are in data/logs/app.log")
        return 1

    def found(hwnd):
        ctl.inputs.set_own_window(hwnd)         # (to never click on it)
        ctl.set_window(hwnd)
        one.window_is(hwnd)
        place.put(hwnd)
        show_as_autokit(hwnd, log)
    hwnd = None
    for _ in range(80):
        hwnd = find_own_window(any_process=True, but=others)
        if hwnd:
            found(hwnd)
            threading.Thread(target=desktop.show, args=(hwnd,), name="show-window", daemon=True).start()      # (in front: it may take a moment)
            break
        time.sleep(0.05)
    ctl.loop.call(ctl.apply_tray if waiting else ctl.start_hotkeys)
    ctl.loop.call(ctl.updates.start)         # (a few seconds later: is there a newer AutoKit?)
    log.info("Edge app window shown after %.0f ms", (time.perf_counter() - T0) * 1000)
    if others:
        ctl.toast("Another AutoKit is open too. Both react to the same hotkeys: close one of them.", "warn", 12000)
    try:
        beat = 0
        while not gone.wait(0.25):
            if hwnd and not desktop.exists(hwnd):
                if not server.connected:
                    log.info("The window was closed")
                    time.sleep(0.3)              # (what the page saved in its last moment is still on its way)
                    break
                hwnd = find_own_window(any_process=True, but=others)       # the page moved into another window
                if hwnd:
                    found(hwnd)
            beat += 1
            if beat % 2 == 0:
                place.follow()
                ctl.look_for_file()
    except KeyboardInterrupt:
        pass
    place.save()
    try:
        return end()
    finally:
        server.stop()


class WindowPlace:
    """Where our window is, for the next start (settings: window_edge, or window_web when
    pywebview draws it). Everything is in real pixels; Edge and pywebview count in Windows'
    scaled ones (125% ...)."""
    SIZE = (1180, 780)            # the first time (scaled pixels)

    def __init__(self, ctl, key: str):
        self.ctl, self.key = ctl, key
        saved = ctl.settings.get(key)
        saved = saved if isinstance(saved, dict) else {}
        rect, scale = saved.get("rect"), saved.get("scale")
        if rect is None and all(isinstance(saved.get(k), int) for k in "whxy"):      # from V2
            rect = [saved["x"], saved["y"], saved["x"] + saved["w"], saved["y"] + saved["h"]]
        good = (isinstance(rect, list) and len(rect) == 4 and all(isinstance(v, int) for v in rect)
                and 400 <= rect[2] - rect[0] <= 20_000 and 300 <= rect[3] - rect[1] <= 20_000 and self._on_screen(rect))
        self.rect = rect if good else None
        self.scale = scale if isinstance(scale, (int, float)) and 0.5 <= scale <= 5 else 1.0
        self.maximized = bool(saved.get("maximized"))
        self.hwnd = None
        self._saved = (self.rect, self.maximized)
        self._seen = None

    @staticmethod
    def _on_screen(rect) -> bool:
        """Can its title bar be seen on one of the screens (one may be unplugged now)?"""
        from core import display
        return any(min(rect[2], s["right"]) - max(rect[0], s["left"]) >= 150 and s["top"] - 10 <= rect[1] <= s["bottom"] - 60
                   for s in display.monitors())

    def scaled(self) -> tuple:
        """(width, height, x, y) in scaled pixels: about the right size and place at once, so the
        window does not jump. x and y are None the first time."""
        if self.rect is None:
            return (*self.SIZE, None, None)
        left, top, right, bottom = (int(round(v / self.scale)) for v in self.rect)
        return right - left, bottom - top, left, top

    def edge_args(self) -> list:
        w, h, x, y = self.scaled()
        return [f"--window-size={w},{h}"] + ([f"--window-position={x},{y}"] if x is not None else []) + \
            (["--start-maximized"] if self.maximized else [])

    def put(self, hwnd) -> None:
        """The window is there: exactly where it was."""
        from webapp import desktop
        self.hwnd = hwnd
        now = desktop.placement(hwnd)
        if self.rect is not None and now is not None and not (now["maximized"] or now["minimized"] or self.maximized) \
                and now["rect"] != self.rect:
            desktop.move_window(hwnd, self.rect)

    def follow(self) -> None:
        """Twice a second: you moved or sized it? It is saved when it is still again."""
        from webapp import desktop
        now = desktop.placement(self.hwnd)
        if now is None or now["minimized"]:
            return
        if not now["maximized"]:
            self.rect, self.scale = now["rect"], desktop.window_scale(self.hwnd)
        self.maximized = now["maximized"]
        state = (self.rect, self.maximized)
        if state != self._saved and state == self._seen:
            self.save()
        self._seen = state

    def save(self) -> None:
        if self.rect is not None and (self.rect, self.maximized) != self._saved:
            self._saved = (self.rect, self.maximized)
            value = {"rect": list(self.rect), "scale": self.scale, "maximized": self.maximized}
            self.ctl.loop.after(0, self.ctl.settings.set, self.key, value)       # (never waits: see on_closing)


def browser_part(window):
    """The part of pywebview's window that shows the page."""
    return next(c for c in window.native.Controls if c.GetType().Name == "WebView2")


class PageWaker:
    """Now and then the window of pywebview comes back from the taskbar without its page: the page
    goes on, but its picture is not on the screen (or it sleeps), and the window is black. This
    looks at it whenever the window comes back, and repairs it."""

    def __init__(self, window, place, log):
        self.window, self.place, self.log = window, place, log
        self._look = threading.Event()
        for name in ("restored", "maximized"):
            event = getattr(window.events, name, None)
            if event is not None:
                event.__iadd__(self.back)
        self._thread = threading.Thread(target=self._run, name="page-waker", daemon=True)
        self._thread.start()

    def back(self) -> None:
        """The window is back, or in front again."""
        self._look.set()

    def _run(self) -> None:
        while True:
            self._look.wait()
            self._look.clear()
            try:
                self.check()
            except Exception:
                self.log.debug("Could not look at the page", exc_info=True)

    def check(self) -> bool:
        """True when the page is on the screen (perhaps after a repair)."""
        time.sleep(0.35)                     # (Windows shows the window coming back for a moment)
        for repair in (self._nudge, self._switch, self._nudge, None):
            if self._hidden() or (self._seen() and self._draws()):
                return True
            if repair is None:
                break
            self.log.info("The window is back but its page is not: repairing it (%s)", repair.__name__.strip("_"))
            repair()
            time.sleep(0.15)
        self.log.warning("The page does not come back")
        return False

    def _hidden(self) -> bool:
        """Minimized (again): it may sleep."""
        from webapp import desktop
        now = desktop.placement(self.place.hwnd)
        return now is None or now["minimized"]

    def _seen(self) -> bool:
        """Is there more on the screen than the color of the empty window? (On its left side, where
        the page never has this color. Where another window is over it, nobody can tell.)"""
        from core import display, inputs
        from webapp import desktop
        hwnd, empty = self.place.hwnd, False
        left, top, _right, bottom = desktop.inside(hwnd)
        for part in (0.3, 0.5, 0.7):
            x, y = left + 6, int(top + (bottom - top) * part)
            if inputs.root_window_at(x, y) != hwnd:
                continue
            if "#%02X%02X%02X" % display.get_pixel(x, y) != EMPTY:
                return True
            empty = True
        return not empty

    def _draws(self) -> bool:
        """Does the page get a frame to draw within a quarter of a second?"""
        self.window.evaluate_js("window.__drew = 0; requestAnimationFrame(() => { window.__drew = 1; }); 0")
        end = time.perf_counter() + 0.25
        while time.perf_counter() < end:
            time.sleep(0.03)
            if self.window.evaluate_js("window.__drew"):
                return True
        return False

    def _nudge(self) -> None:
        """One pixel bigger and back."""
        from webapp import desktop
        left, top, right, bottom = desktop.placement(self.place.hwnd)["rect"]
        for more in (1, 0):
            desktop.move_window(self.place.hwnd, [left, top, right + more, bottom])
            time.sleep(0.05)

    def _switch(self) -> None:
        """The browser part gets its place in the window again, and is hidden and shown once, on the
        window's own thread."""
        from System import Action
        form, part = self.window.native, browser_part(self.window)

        def off_and_on():
            form.PerformLayout()
            part.Visible = False
            part.Visible = True
        form.Invoke(Action(off_and_on))


def main(open_file: str = "", waiting: bool = False, again: bool = False) -> int:
    """open_file: a file that was double-clicked (Name.aka, Name.akc ...). waiting: Windows started AutoKit, it waits
    next to the clock. again: AutoKit closed to open again."""
    from core import paths
    missing = []
    for module, pip_name in REQUIRED if not paths.FROZEN else ():
        try:
            __import__(module)
        except ImportError:
            missing.append(pip_name)
    if missing:
        show_error("Some libraries are missing",
                   "Install them with this command, then start the app again:\n\n"
                   "pip install " + " ".join(missing))
        return 1

    setup_logging()
    import logging
    log = logging.getLogger("main_web")
    from core import display
    display.enable_dpi_awareness()

    from webapp.instance import only_one
    one = only_one(ask_yes_no, open_file, quiet=waiting, again=again)
    if one is None:
        return 0                      # it is open already: its window is in front now
    from webapp import backup
    loaded = backup.finish()          # (a backup that you loaded: before anything reads the data)

    from webapp.bridge import Api, Pusher
    pusher = Pusher()
    if choose_mode(log) == "edge":
        return run_edge(pusher, log, one, open_file, waiting, loaded)
    from webapp.controller import AppController
    ctl = AppController(pusher, T0)
    ctl.start()
    ctl.loaded = loaded
    ctl.open_later(open_file)
    import webview
    place = WindowPlace(ctl, "window_web")
    closing = {"ready": False, "asked": False}
    gone = threading.Event()

    class WindowApi(Api):
        def close_now(self):
            """The page saved everything: close for real."""
            close_for_real()
            return True

    def close_for_real():
        if not closing["ready"]:
            closing["ready"] = True
            pusher.disconnect()                  # (nothing is sent to a window that is gone)
            later = threading.Timer(0.1, window.destroy)       # (first the page gets its answer)
            later.daemon = True
            later.start()

    api = WindowApi(ctl)
    index = str(paths.RES_DIR / "webui" / "index.html")
    w, h, x, y = place.scaled()
    window = webview.create_window(
        TITLE, url=index, js_api=api, width=w, height=h, x=x, y=y, min_size=(900, 600),
        background_color=EMPTY, maximized=place.maximized, text_select=True)
    waker = PageWaker(window, place, log)

    def send(js: str) -> None:
        runner = getattr(window, "run_js", None) or window.evaluate_js
        runner(js)

    def on_loaded():
        pusher.connect(send)

    def on_shown():
        hwnd = find_own_window()
        if hwnd:
            ctl.inputs.set_own_window(hwnd)
            ctl.set_window(hwnd)
            one.window_is(hwnd)
            place.put(hwnd)
            show_as_autokit(hwnd, log)
            from webapp import desktop
            if again and not desktop.in_front(hwnd):
                desktop.show(hwnd)
        ctl.loop.call(ctl.start_hotkeys)
        ctl.loop.call(ctl.updates.start)         # (a few seconds later: is there a newer AutoKit?)
        log.info("Window shown after %.0f ms", (time.perf_counter() - T0) * 1000)
        if hwnd:
            threading.Thread(target=follow, args=(hwnd,), name="window-place", daemon=True).start()

    def follow(hwnd):
        """Twice a second: where is the window, and did it come to the front?"""
        from webapp import desktop
        was_front = True
        while not gone.wait(0.5):
            place.follow()
            ctl.look_for_file()
            front = desktop.in_front(hwnd)
            if front and not was_front:
                waker.back()
            was_front = front

    def on_closing():
        """Never waits: it runs on the window's own thread, and the page needs that thread to answer."""
        if closing["ready"]:
            return True
        if not closing["asked"]:
            closing["asked"] = True
            threading.Thread(target=ask_page, daemon=True).start()
            later = threading.Timer(1.5, close_for_real)       # the page did not answer: close anyway
            later.daemon = True
            later.start()
        return False

    def ask_page():
        """Let the page save the code you typed in the last moment, then it closes."""
        place.follow()
        place.save()
        try:
            send("window.bat && bat.prepareClose()")
        except Exception:
            close_for_real()

    def on_closed():
        gone.set()
        try:
            ctl.loop.call(ctl.shutdown, timeout=5)
        finally:
            pusher.close()
            ctl.loop.stop()

    ev = window.events
    ev.loaded += on_loaded
    ev.shown += on_shown
    ev.closing += on_closing
    ev.closed += on_closed

    try:
        webview.start(gui="edgechromium" if sys.platform == "win32" else None, debug=False)
    except Exception as exc:
        log.exception("The window could not start")
        text = str(exc)
        if "WebView2" in text or "edgechromium" in text.lower() or "Edge" in text:
            show_error("WebView2 is missing",
                       "The new window needs the Microsoft Edge WebView2 Runtime (it comes with "
                       "Windows 11). Install it from:\n\nhttps://developer.microsoft.com/microsoft-edge/webview2/"
                       "\n\nOr uninstall pywebview: then AutoKit opens in Microsoft Edge's app mode.")
        else:
            show_error("AutoKit could not start", text + "\n\nDetails are in data/logs/app.log")
        return 1
    return AGAIN if ctl.again else 0


def run(open_file: str = "", waiting: bool = False, again: bool = False) -> int:
    """main(), but an unexpected error is shown in a message box: with pythonw (no terminal)
    it would otherwise vanish without a word."""
    try:
        return main(open_file, waiting, again)
    except SystemExit:
        raise
    except BaseException as exc:      # noqa: BLE001
        import traceback
        try:
            import logging
            logging.getLogger("main_web").exception("AutoKit stopped")
        except Exception:
            pass
        show_error("AutoKit stopped", f"{exc.__class__.__name__}: {exc}\n\n"
                   + "".join(traceback.format_exc().splitlines(True)[-6:])
                   + "\nDetails are in data/logs/app.log")
        return 1


def _std_handles() -> None:
    """A helper process talks to the app through stdin/stdout. Without a console (pythonw,
    or the .exe) Python may leave them as None even though the app gave it pipes: open
    them from Windows' own handles then."""
    if sys.platform != "win32":
        return
    import ctypes
    import msvcrt
    from core.winapi import windll
    k32 = windll.kernel32
    k32.GetStdHandle.restype = ctypes.c_void_p
    for name, which, flags, mode in (("stdin", -10, os.O_RDONLY, "r"), ("stdout", -11, os.O_WRONLY, "w"),
                                     ("stderr", -12, os.O_WRONLY, "w")):
        if getattr(sys, name) is not None:
            continue
        handle = k32.GetStdHandle(which)
        if not handle or handle == ctypes.c_void_p(-1).value:
            continue
        try:
            fd = msvcrt.open_osfhandle(handle, flags)
            setattr(sys, name, open(fd, mode, encoding="utf-8", errors="replace",
                                    **({"line_buffering": True} if mode == "w" else {})))
        except OSError:
            pass


def run_child(argv: list) -> int:
    """--child MODULE [ARGS]: one of the app's helper processes (the .exe starts itself
    like this; from the source files they start with python -m MODULE)."""
    _std_handles()
    module, args = (argv[0] if argv else ""), argv[1:]
    if module == "webapp.overlay":
        from webapp import overlay
        overlay.main(args[0] if args and args[0] in ("area", "pixel") else "pixel")
    elif module == "webapp.hud":
        from webapp import hud
        hud.main()
    elif module == "webapp.sharesheet" and len(args) >= 2:
        from webapp import sharesheet
        sharesheet.main(args[0], args[1], int(args[2]) if args[2:] and args[2].isdigit() else 0)
    else:
        return 2
    return 0


def entry(argv: list) -> int:
    """The start of the app (main_web.py, AutoKit.pyw and the .exe all come here)."""
    if argv[:1] == ["--child"]:
        return run_child(argv[1:])
    if argv[:1] == ["--export"] and len(argv) >= 2:
        setup_logging()
        from webapp import backup
        return backup.main(argv[1], argv[2:3] != ["files"])
    if argv[:1] == ["--check"]:
        import selfcheck
        out = argv[argv.index("--out") + 1] if "--out" in argv[:-1] else None
        return selfcheck.run(out)
    files = [a for a in argv if not a.startswith("-")]
    code = run(files[0] if len(files) == 1 else "", "--wait" in argv, "--again" in argv)       # (a file: a double-click on Name.aka)
    if code == AGAIN:
        from webapp import desktop
        desktop.start_again()
        code = 0
    return code


if __name__ == "__main__":
    sys.exit(entry(sys.argv[1:]))
