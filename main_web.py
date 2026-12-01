"""AutoKit v2 - the new window (drawn by WebView2, the Chromium engine of Edge).

Start it with:  "Run AutoKit.bat" or a double-click on AutoKit.pyw (no terminal window),
or:  python main_web.py
"""
import os
import sys
import threading
import time

T0 = time.perf_counter()  # for the start-up time

REQUIRED = (("pynput", "pynput"), ("PIL", "pillow"))
TITLE = "AutoKit"


def show_error(title: str, message: str) -> None:
    print(f"{title}\n\n{message}", file=sys.stderr)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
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


def find_own_window(any_process: bool = False):
    """The handle of our window (so the tools never click on it). In Edge app mode the
    window belongs to Edge, so any process is accepted there."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []
    pid = os.getpid()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if (any_process or owner.value == pid) and user32.IsWindowVisible(hwnd):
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


def run_edge(ctl, pusher, log) -> int:
    """The window in Microsoft Edge's app mode, talking to Python over a private local
    connection (webapp/server.py)."""
    from core import paths
    from webapp.bridge import Api
    from webapp.server import LocalServer, open_app_window
    gone = threading.Event()
    server = LocalServer(Api(ctl), pusher, on_gone=gone.set)
    server.start()
    state = WindowState(ctl)
    try:
        open_app_window(server.url, paths.sub_dir("edge"), (state.geo[0], state.geo[1]))
    except Exception as exc:
        log.exception("Edge could not start")
        show_error("The window could not open",
                   f"{exc}\n\nIs Microsoft Edge installed? It comes with Windows 10 and 11.")
        return 1
    if not server.first_client.wait(30):
        show_error("The window did not open", "Edge did not open the page within 30 seconds.\n\n"
                   "Try again; if it keeps happening, details are in data/logs/app.log")
        return 1
    for _ in range(40):  # find our window (to never click on it)
        hwnd = find_own_window(any_process=True)
        if hwnd:
            ctl.inputs.set_own_window(hwnd)
            ctl.set_window(hwnd)
            show_as_autokit(hwnd, log)
            break
        time.sleep(0.1)
    ctl.loop.call(ctl.start_hotkeys)
    log.info("Edge app window shown after %.0f ms", (time.perf_counter() - T0) * 1000)
    try:
        while not gone.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    try:
        ctl.loop.call(ctl.shutdown, timeout=5)
    finally:
        pusher.close()
        server.stop()
        ctl.loop.stop()
    return 0


class WindowState:
    """Remembers where the window was (saved as window_web.* in the settings)."""

    def __init__(self, ctl):
        self.ctl = ctl
        s = ctl.settings
        self.geo = [s.get("window_web." + k) for k in ("w", "h", "x", "y")]
        if not all(isinstance(v, int) for v in self.geo) or self.geo[0] < 600 or self.geo[1] < 400:
            self.geo = [1180, 780, None, None]
        self.maximized = bool(s.get("window_web.maximized", False))

    def save(self) -> None:
        w, h, x, y = self.geo
        def write():
            s = self.ctl.settings
            for key, value in (("w", w), ("h", h), ("x", x), ("y", y)):
                if isinstance(value, int):
                    s.set("window_web." + key, value)
            s.set("window_web.maximized", self.maximized)
        self.ctl.loop.call(write)


def main() -> int:
    missing = []
    for module, pip_name in REQUIRED:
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

    from webapp.bridge import Api, Pusher
    from webapp.controller import AppController

    mode = choose_mode(log)
    pusher = Pusher()
    ctl = AppController(pusher, T0)
    ctl.start()
    if mode == "edge":
        return run_edge(ctl, pusher, log)
    import webview
    state = WindowState(ctl)
    closing = {"ready": False, "asked": False}

    class WindowApi(Api):
        def close_now(self):
            """The page saved everything: close for real."""
            closing["ready"] = True
            threading.Thread(target=window.destroy, daemon=True).start()
            return True

    api = WindowApi(ctl)
    from core import paths
    index = str(paths.RES_DIR / "webui" / "index.html")
    w, h, x, y = state.geo
    window = webview.create_window(
        TITLE, url=index, js_api=api, width=w, height=h, x=x, y=y, min_size=(900, 600),
        background_color="#0C111B", maximized=state.maximized, text_select=True)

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
            show_as_autokit(hwnd, log)
        ctl.loop.call(ctl.start_hotkeys)
        log.info("Window shown after %.0f ms", (time.perf_counter() - T0) * 1000)

    def on_resized(width, height):
        if not state.maximized:
            state.geo[0], state.geo[1] = int(width), int(height)

    def on_moved(x, y):
        if not state.maximized and x > -10000:
            state.geo[2], state.geo[3] = int(x), int(y)

    def on_maximized():
        state.maximized = True

    def on_restored():
        state.maximized = False

    def on_closing():
        if closing["ready"]:
            return True
        state.save()
        if not closing["asked"]:
            # let the page save the code you typed in the last moment, then close
            closing["asked"] = True
            try:
                send("window.bat && bat.prepareClose()")
            except Exception:
                closing["ready"] = True
                return True

            def fallback():  # the page did not answer: close anyway
                time.sleep(1.5)
                if not closing["ready"]:
                    closing["ready"] = True
                    window.destroy()
            threading.Thread(target=fallback, daemon=True).start()
        return False

    def on_closed():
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
    for name, handler in (("resized", on_resized), ("moved", on_moved),
                          ("maximized", on_maximized), ("restored", on_restored)):
        if hasattr(ev, name):
            getattr(ev, name).__iadd__(handler)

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
    return 0


def run() -> int:
    """main(), but an unexpected error is shown in a message box: with pythonw (no terminal)
    it would otherwise vanish without a word."""
    try:
        return main()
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
    k32 = ctypes.windll.kernel32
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
    else:
        return 2
    return 0


def entry(argv: list) -> int:
    """The start of the app (main_web.py, AutoKit.pyw and the .exe all come here)."""
    if argv[:1] == ["--child"]:
        return run_child(argv[1:])
    if argv[:1] == ["--check"]:
        import selfcheck
        out = argv[argv.index("--out") + 1] if "--out" in argv[:-1] else None
        return selfcheck.run(out)
    return run()


if __name__ == "__main__":
    sys.exit(entry(sys.argv[1:]))
