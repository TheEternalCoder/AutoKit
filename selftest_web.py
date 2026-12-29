"""Self-test of AutoKit V2 on a real computer (the real window, the real mouse and keyboard).

Run "Run SelfTest.bat". Do not touch the mouse or keyboard for about five minutes. It uses
its own temporary settings, so your code, profiles and layout are not changed. At the end
it saves data/selftest_web_report.zip - send that file.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from pathlib import Path

T0 = time.perf_counter()
HERE = Path(__file__).resolve().parent
REPORT_DIR = HERE / "data"
ONLY = [x.strip() for x in os.environ.get("BAT_ONLY", "").split(",") if x.strip()]     # (a short test: only these parts of v21_tests)
results: list = []
shots: list = []


def check(name, ok, detail="", warn=False):
    level = "PASS" if ok else ("WARN" if warn else "FAIL")
    results.append((level, name, str(detail)))
    print(f"[{level}] {name}  {detail}")


def info(name, detail):
    results.append(("INFO", name, str(detail)))
    print(f"[INFO] {name}  {detail}")


class WebviewDriver:
    """Runs JavaScript in the pywebview window."""
    def __init__(self, window, place):
        self.window, self.place = window, place
        self.mode = "pywebview"
        self._n = 0

    def js(self, code, timeout=10):
        """The value of the code. If it is a promise (a question to Python): what it becomes."""
        self._n += 1
        box = f"window.__st[{self._n}]"
        self.window.evaluate_js(
            "window.__st = window.__st || {}; (() => { let v; "
            f"try {{ v = (0, eval)({json.dumps(code)}); }} catch (e) {{ {box} = {{error: String(e && e.stack || e)}}; return; }} "
            f"Promise.resolve(v).then(v => {{ {box} = {{value: v === undefined ? null : v}}; }}, e => {{ {box} = {{error: String(e)}}; }}); }})(); 0")
        end = time.perf_counter() + timeout
        while True:
            got = self.window.evaluate_js(f"JSON.stringify({box} || null)")
            got = json.loads(got) if isinstance(got, str) else got
            if got:
                break
            if time.perf_counter() > end:
                raise TimeoutError("the page did not answer: " + code[:60])
            time.sleep(0.01)
        self.window.evaluate_js(f"delete {box}; 0")
        if "error" in got:
            raise RuntimeError(got["error"])
        return got["value"]

    def resize(self, w, h):
        self.window.resize(w, h)


class EdgeDriver:
    """Runs JavaScript in the Edge app window: the code goes down the event stream and
    the page sends the answer back (only possible in this self-test)."""
    def __init__(self, pusher):
        self.pusher = pusher
        self.mode = "Edge app mode"
        self._n = 0
        self._waiting = {}

    def answer(self, n, value, error):
        box = self._waiting.get(n)
        if box is not None:
            box["value"], box["error"] = value, error
            box["done"].set()

    def js(self, code, timeout=10):
        self._n += 1
        box = {"done": threading.Event()}
        self._waiting[self._n] = box
        self.pusher.push({"t": "eval", "id": self._n, "code": code})
        if not box["done"].wait(timeout):
            raise TimeoutError("the page did not answer: " + code[:60])
        self._waiting.pop(self._n, None)
        if box.get("error"):
            raise RuntimeError(box["error"])
        return box["value"]

    def resize(self, w, h):
        import ctypes
        if own_window():
            l, t, _r, _b = frame_bounds()
            ctypes.windll.user32.MoveWindow(ctypes_ptr(own_window()), l, t, w, h, True)


# ---------------------------------------------------------------------------- whose window is it?
OWN = {"hwnd": None, "edge": False, "others": (), "target": None, "notes": 0}


def own_window():
    """The AutoKit window of this test (never the one of another AutoKit that is open)."""
    import main_web
    if not OWN["hwnd"]:
        OWN["hwnd"] = main_web.find_own_window(any_process=OWN["edge"], but=OWN["others"])
    return OWN["hwnd"]


def _family() -> set:
    """The process numbers of this test and of everything it started."""
    import ctypes
    from ctypes import wintypes

    class ENTRY(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("prio", wintypes.LONG),
                    ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]
    k = ctypes.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    snap, parents = k.CreateToolhelp32Snapshot(2, 0), {}
    e = ENTRY()
    e.size = ctypes.sizeof(ENTRY)
    more = k.Process32FirstW(snap, ctypes.byref(e))
    while more:
        parents[e.pid] = e.parent
        more = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    family, grew = {os.getpid()}, True
    while grew:
        new = {pid for pid, parent in parents.items() if parent in family and pid not in family}
        family |= new
        grew = bool(new)
    return family


def whose(p) -> str:
    """Whose window is at this place of the screen: "app", "target", "helper" (the picking layer, an
    overlay), or the name of another program. "" where it cannot be told (not Windows)."""
    from core import inputs, winutil
    if sys.platform != "win32":
        return ""
    root = inputs.root_window_at(*p)
    if root and root == own_window():
        return "app"
    if root and OWN["target"] is not None and root == OWN["target"].hwnd:
        return "target"
    if root:
        import ctypes
        from ctypes import wintypes
        pid = wintypes.DWORD()
        ctypes.WinDLL("user32").GetWindowThreadProcessId(ctypes_ptr(root), ctypes.byref(pid))
        if pid.value in _family():
            return "helper"
    return winutil.program_of(root) or "another program"


def note(what, detail):
    """Something is not where the test needs it (at most 12 lines of them)."""
    OWN["notes"] += 1
    if OWN["notes"] <= 12:
        info(what, detail)


class Hand:
    """The real mouse. Its buttons only go down on a window of this test: never in another program,
    whatever happened to the windows in the meantime."""

    def __init__(self, mouse):
        self._mouse, self._held = mouse, False

    @property
    def position(self):
        return self._mouse.position

    @position.setter
    def position(self, p):
        self._mouse.position = p

    def _mine(self) -> bool:
        owner = whose(self.position)
        if owner in ("app", "target", "helper", ""):
            return True
        note("a click was left out", f"at {self.position} there is another program: {owner}")
        return False

    def press(self, button):
        if self._mine():
            self._held = True
            self._mouse.press(button)

    def release(self, button):
        if self._held:
            self._held = False
            self._mouse.release(button)

    def click(self, button, count=1):
        if self._mine():
            self._mouse.click(button, count)


def bring_back() -> None:
    """AutoKit and the blue window are where the test needs them (or they are brought back)."""
    if sys.platform != "win32":
        return
    from webapp import desktop
    hwnd, target = own_window(), OWN["target"]
    if hwnd and _user32().IsIconic(ctypes_ptr(hwnd)):
        note("AutoKit was minimized", "it is brought back")
        desktop.show(hwnd)
        time.sleep(0.8)
    if target is not None and target.rect and whose(target.point(0.5, 0.75)) not in ("target", "helper"):
        note("the blue window was not on the screen", f"in front: {_front_program()}. It is brought back")
        target.send("raise")
        time.sleep(0.8)


def _save_window() -> bool:
    """Is a "Save as" window of this test in front?"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    hwnd, name, pid = u.GetForegroundWindow(), ctypes.create_unicode_buffer(80), wintypes.DWORD()
    if not hwnd:
        return False
    u.GetClassNameW(ctypes_ptr(hwnd), name, 80)
    u.GetWindowThreadProcessId(ctypes_ptr(hwnd), ctypes.byref(pid))
    return name.value == "#32770" and pid.value == os.getpid()


def _keyboard_in():
    """The part of the window in front that gets the keys now (a text box, the web page), or None."""
    import ctypes
    from ctypes import wintypes

    class INFO(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD)] + [(n, wintypes.HWND) for n in ("active", "focus", "capture", "menu", "move", "caret")] + [("rect", wintypes.RECT)]
    u, info = ctypes.WinDLL("user32"), INFO(size=ctypes.sizeof(INFO))
    u.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.c_void_p]
    return info.focus if u.GetGUIThreadInfo(0, ctypes.byref(info)) else None               # (0: the window in front)


def _name_box(text: str = None) -> str:
    """What is in the "File name" box of Windows' window in front ("" if the keyboard is not in a text box).
    With a text: that is written straight into the box first, without any keys."""
    import ctypes
    from ctypes import wintypes
    u, box = ctypes.WinDLL("user32"), _keyboard_in()
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p]
    kind, now = ctypes.create_unicode_buffer(80), ctypes.create_unicode_buffer(1000)
    if not box or not u.GetClassNameW(wintypes.HWND(box), kind, 80) or kind.value != "Edit":
        return ""
    if text is not None:
        u.SendMessageW(box, 0x000C, 0, ctypes.cast(ctypes.c_wchar_p(text), ctypes.c_void_p))                   # WM_SETTEXT
    u.SendMessageW(box, 0x000D, 1000, now)                                                                     # WM_GETTEXT
    return now.value


def _close_save_windows() -> None:
    """None of them stays open (the page waits for it), wherever it is."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        name, pid = ctypes.create_unicode_buffer(80), wintypes.DWORD()
        u.GetClassNameW(ctypes_ptr(hwnd), name, 80)
        u.GetWindowThreadProcessId(ctypes_ptr(hwnd), ctypes.byref(pid))
        if name.value == "#32770" and pid.value == os.getpid() and u.IsWindowVisible(ctypes_ptr(hwnd)):
            u.PostMessageW(ctypes_ptr(hwnd), 0x0111, 2, 0)            # its Cancel button
        return True
    u.EnumWindows(visit, 0)


def _front_program() -> str:
    import ctypes
    from core import winutil
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    return winutil.program_of(u.GetForegroundWindow()) or "nothing"


def _front_kind() -> str:
    """The window in front: its program, its kind, and if it can be seen. (Not its title: that can be a name.)"""
    import ctypes
    u, name = ctypes.WinDLL("user32"), ctypes.create_unicode_buffer(120)
    u.GetForegroundWindow.restype = ctypes.c_void_p
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return "nothing"
    u.GetClassNameW(ctypes_ptr(hwnd), name, 120)
    return f"{_front_program()} ({name.value}, {'can be seen' if _seen(hwnd) else 'hidden'})"


def _seen(hwnd) -> bool:
    """Can this window be seen? (Windows hides some of its own windows and does not close them.)"""
    import ctypes
    u, cloaked = ctypes.WinDLL("user32"), ctypes.c_int(0)
    ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(ctypes_ptr(hwnd), 14, ctypes.byref(cloaked), 4)
    return bool(u.IsWindow(ctypes_ptr(hwnd)) and u.IsWindowVisible(ctypes_ptr(hwnd)) and not cloaked.value)


def focus_on(target, ms, button) -> None:
    """A real click into the blue window: the keys go there now."""
    spot = target.point(0.5, 0.75)
    ms.position = spot
    time.sleep(0.15)
    if whose(spot) not in ("target", "helper", ""):
        bring_back()
    ms.click(button)
    time.sleep(0.4)


def click_page(window, ms, button, selector, fx=0.5, fy=0.5, block="nearest"):
    """A real click on something in the page. Gives back where it was, or None."""
    js(window, f"(e => e && e.scrollIntoView({{block: '{block}', behavior: 'instant'}}))(document.querySelector({json.dumps(selector)}))")
    time.sleep(0.15)
    p = screen_point(window, selector, fx, fy)
    if p is None:
        return None
    if whose(p) not in ("app", ""):
        from webapp import desktop
        note("AutoKit was not in front", f"at {p} there is: {whose(p)}. It is brought back")
        desktop.show(own_window())
        time.sleep(0.8)
        p = screen_point(window, selector, fx, fy)
    ms.position = p
    time.sleep(0.15)
    ms.click(button)
    time.sleep(0.3)
    return p


def drawn_again(window, after) -> None:
    """The window came back: is its page really on the screen (not one dark area), and awake?"""
    if sys.platform != "win32":
        return
    from PIL import ImageGrab
    colors, awake, end = 0, False, time.perf_counter() + 3
    while time.perf_counter() < end:
        js(window, "window.__again = 0; requestAnimationFrame(() => { window.__again = 1; }); 0")
        _hwnd, x, y = client_origin()
        w, h = js(window, "[innerWidth * devicePixelRatio, innerHeight * devicePixelRatio]")
        small = ImageGrab.grab(bbox=(x + 5, y + 5, x + int(w) - 5, y + int(h) - 5), all_screens=True).convert("RGB").resize((80, 50)).tobytes()
        colors, awake = len({small[i:i + 3] for i in range(0, len(small), 3)}), bool(js(window, "window.__again"))
        if colors > 40 and awake:
            break
        time.sleep(0.2)
    check(f"... and the page is drawn again ({after})", colors > 40 and awake,
          f"{colors} colors, awake: {awake}, the page says: {js(window, 'document.visibilityState')}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bat-selftest-web-"))
    from core import paths
    paths._data_dir = tmp                       # the test never touches your real settings
    import main_web
    main_web.setup_logging()
    import logging
    log = logging.getLogger("selftest_web")
    from core import display
    display.enable_dpi_awareness()
    from webapp.bridge import Api, Pusher
    from webapp.controller import AppController

    mode = main_web.choose_mode(log)
    problem = main_web.pywebview_problem()
    pusher = Pusher()
    ctl = AppController(pusher, T0)
    ctl.no_tour = True            # the first-run tour would cover the page the test clicks
    ctl.no_open = True            # Settings > About's buttons are checked without opening Explorer / a browser
    ctl.start()
    if problem:
        info("pywebview", problem)
        try:
            import check_webview
            info("pythonnet details", check_webview.collect())
        except Exception as exc:
            info("pythonnet details", f"could not be collected: {exc}")
    info("window mode", "pywebview (WebView2)" if mode == "webview" else "Edge app mode")

    if mode == "edge":
        from core import winutil
        from webapp.server import LocalServer, open_app_window
        OWN.update(edge=True, others=winutil.autokit_windows())
        driver = EdgeDriver(pusher)

        class TestApi(Api):
            def test_result(self, n, value=None, error=None):
                driver.answer(n, value, error)
                return True

        server = LocalServer(TestApi(ctl), pusher)
        server.start()
        loaded = server.first_client
        open_app_window(server.url + "&test=1", tmp / "edge", ("--window-size=1100,760",))
        try:
            tests(driver, ctl, loaded)
        except Exception:
            check("the test itself", False, traceback.format_exc())
        finally:
            write_report(tmp)
            try:
                driver.js("window.close()", timeout=2)
            except Exception:
                pass
            ctl.loop.call(ctl.shutdown, timeout=5)
            server.stop()
            close_edge_window()
        return 0

    import webview
    api = Api(ctl)
    index = str(HERE / "webui" / "index.html")
    window = webview.create_window(main_web.TITLE, url=index, js_api=api, width=1100, height=760,
                                   min_size=(900, 600), background_color=main_web.EMPTY, text_select=True)
    loaded = threading.Event()

    def send(js):
        (getattr(window, "run_js", None) or window.evaluate_js)(js)

    def on_loaded():
        pusher.connect(send)
        loaded.set()
    window.events.loaded += on_loaded
    place = main_web.WindowPlace(ctl, "window_web")
    main_web.PageWaker(window, place, log)                  # (as the app does)

    def run():
        try:
            tests(WebviewDriver(window, place), ctl, loaded)
        except Exception:
            check("the test itself", False, traceback.format_exc())
        finally:
            write_report(tmp)
            try:
                ctl.loop.call(ctl.shutdown, timeout=5)
            except Exception:
                pass
            window.destroy()

    webview.start(run, gui="edgechromium" if sys.platform == "win32" else None, debug=False)
    return 0


def close_edge_window():
    try:
        import ctypes
        if own_window():
            ctypes.windll.user32.PostMessageW(ctypes_ptr(own_window()), 0x0010, 0, 0)  # WM_CLOSE
    except Exception:
        pass


# ---------------------------------------------------------------------------- helpers
def js(window, code):
    return window.js(code)


def wait_js(window, code, timeout=5.0):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        try:
            if js(window, code):
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


def client_origin():
    """Where the PAGE starts on the screen. Chromium draws the page in a child window
    (class Chrome_RenderWidgetHostHWND); Edge draws its own title bar above it, inside
    the window, so the window's client area is NOT where the page starts."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    hwnd = own_window()
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(child, _lparam):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(child, buf, 64)
        if buf.value == "Chrome_RenderWidgetHostHWND" and user32.IsWindowVisible(child):
            found.append(child)
        return True

    if hwnd:
        user32.EnumChildWindows(ctypes_ptr(hwnd), visit, 0)
    if found:
        rect = wintypes.RECT()
        user32.GetWindowRect(found[0], ctypes.byref(rect))
        return hwnd, rect.left, rect.top
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(ctypes_ptr(hwnd), ctypes.byref(pt))
    return hwnd, pt.x, pt.y


def screen_point(window, selector, fx=0.5, fy=0.5):
    """Where an element of the page is on the screen (real pixels)."""
    r = js(window, f"""(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return null;
        const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height, devicePixelRatio] }})()""")
    if not r:
        return None
    _hwnd, ox, oy = client_origin()
    x, y, w, h, dpr = r
    return round(ox + (x + w * fx) * dpr), round(oy + (y + h * fy) * dpr)


def frame_bounds():
    import ctypes
    from ctypes import wintypes
    hwnd, _x, _y = client_origin()
    rect = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)):
        ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def shot(name):
    try:
        from PIL import ImageGrab
        box = frame_bounds()
        img = ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
        path = Path(tempfile.gettempdir()) / f"bat_web_{len(shots) + 1:02d}_{name}.jpg"
        img.save(path, quality=88)
        shots.append(path)
    except Exception as exc:
        info("screenshot " + name, f"could not be taken: {exc}")


# ---------------------------------------------------------------------------- the tests
def _caps_lock_on() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetKeyState(0x14) & 1)
    except Exception:
        return False


def tests(window, ctl, loaded):
    """Caps Lock would turn every typed letter into a capital: it is turned off for the
    test, and back on at the end."""
    from pynput import keyboard
    kb = keyboard.Controller()
    caps = _caps_lock_on()
    if caps:
        kb.press(keyboard.Key.caps_lock); kb.release(keyboard.Key.caps_lock)
        time.sleep(0.2)
        info("Caps Lock", "was on: turned off for the test, and turned on again at the end")
    try:
        _tests(window, ctl, loaded)
    finally:
        if caps and not _caps_lock_on():
            kb.press(keyboard.Key.caps_lock); kb.release(keyboard.Key.caps_lock)


def _tests(window, ctl, loaded):
    from pynput import keyboard, mouse
    kb, ms = keyboard.Controller(), Hand(mouse.Controller())
    import main_web

    ok = loaded.wait(30) and wait_js(window, "!!(window.bat && bat.data && document.querySelector('#nav-tools .nav-item'))", 15)
    check("the new window opens and talks to Python", ok, f"{(time.perf_counter() - T0) * 1000:.0f} ms after the start")
    if not ok:
        return
    engine = js(window, "navigator.userAgent")
    check("it is drawn by WebView2 (Chromium)", "Edg/" in engine or "Chrome/" in engine, engine)
    hwnd = own_window()
    if hwnd:
        ctl.inputs.set_own_window(hwnd)
        ctl.set_window(hwnd)
        if hasattr(window, "place"):
            window.place.hwnd = hwnd
        import logging
        main_web.show_as_autokit(hwnd, logging.getLogger("selftest_web"))     # as the app does
    ctl.loop.call(ctl.start_hotkeys)
    info("window", f"shown in {window.mode}")
    time.sleep(0.6)
    shot("home")
    if ONLY:
        def short_tap(key):
            kb.press(key); kb.release(key); time.sleep(0.05)
        info("a short test", "only: " + ", ".join(ONLY))
        return tool_tests(window, ctl, kb, ms, keyboard, mouse, short_tap)

    # -- the Macro page with the real mouse
    p = screen_point(window, '.nav-item[data-page="macro"]')
    ms.position = p
    time.sleep(0.15)
    ms.click(mouse.Button.left)
    ok = wait_js(window, "bat.current === 'macro'", 3)
    check("a real click on the sidebar opens the Macro page", ok, f"clicked at {p}")
    if not ok:
        js(window, "bat.show('macro')")   # carry on with the other tests anyway
    time.sleep(0.5)
    shot("macro")

    # -- real typing in the editor
    js(window, "bat.pages.macro.apply({code: '', repeat: 'Once'}, false)")
    p = screen_point(window, '[data-page="macro"] .ed-scroll', 0.5, 0.3)
    ms.position = p
    time.sleep(0.15)
    ms.click(mouse.Button.left)
    time.sleep(0.2)

    def type_text(text):
        for ch in text:
            kb.press(ch); kb.release(ch); time.sleep(0.02)

    def tap(key):
        kb.press(key); kb.release(key); time.sleep(0.05)

    type_text("repeat 2:"); tap(keyboard.Key.enter); type_text("Wait(10)"); tap(keyboard.Key.enter)
    for _ in range(4):
        tap(keyboard.Key.backspace)
    type_text("end"); tap(keyboard.Key.enter); tap(keyboard.Key.tab); type_text("LeftClik()")
    time.sleep(0.9)
    code = js(window, "bat.pages.macro.editor.value")
    check("Enter after 'repeat 2:' indents, Tab adds 4 spaces", code == "repeat 2:\n    Wait(10)\nend\n    LeftClik()", repr(code))
    label = js(window, "document.querySelector('[data-page=\"macro\"] .check-label').textContent")
    check("the typo is found while typing", label == "1 error", label)
    hl = js(window, "document.querySelector('[data-page=\"macro\"] .ed-hl').textContent")
    check("the colored text lines up with the typed text", hl.rstrip("\n") == code)
    shot("macro_typo")

    # -- run a macro (only logs and waits: it does not click anything)
    js(window, "bat.pages.macro.apply({code: 'repeat 3:\\n    Log(\"hello\")\\n    Wait(250)\\nend', repeat: 'Once'}, false)")
    time.sleep(0.5)
    p = screen_point(window, '[data-page="macro"] .runbar .btn-big')
    ms.position = p
    time.sleep(0.15)
    ms.click(mouse.Button.left)
    started = wait_js(window, "bat.tools.macro.running", 3)
    time.sleep(0.35)
    marked = js(window, "document.querySelectorAll('[data-page=\"macro\"] .ed-mark.run').length") == 1
    shot("macro_running")
    finished = wait_js(window, "!bat.tools.macro.running && document.querySelector('[data-page=\"macro\"] .runbar .status').textContent.startsWith('Finished')", 5)
    js(window, "bat.pages.macro.showTab('Log')")
    log = js(window, "document.querySelector('[data-page=\"macro\"] .panel.log').innerText")
    check("Start runs the macro, the running line is marked, it finishes",
          started and marked and finished, f"started {started}, marked {marked}, finished {finished}")
    check("Log(...) lines reach the page", log.count("hello") == 3, log.replace("\n", " | ")[-120:])

    # -- F4 and Esc (the real keyboard hook)
    js(window, "bat.pages.macro.apply({code: 'loop:\\n    Wait(20)\\nend', repeat: 'Once'}, false)")
    time.sleep(0.4)
    tap(keyboard.Key.f4)
    ok1 = wait_js(window, "bat.tools.macro.running", 3)
    time.sleep(0.4)
    tap(keyboard.Key.esc)
    ok2 = wait_js(window, "!bat.tools.macro.running", 3)
    check("F4 starts the macro, Esc stops it", ok1 and ok2, f"started {ok1}, stopped {ok2}")

    # -- dragging with the real mouse: the panel below the code, and the gap between two cards
    def drag_by(selector, dx, dy, fx=0.5, fy=0.5):
        dpr = js(window, "devicePixelRatio")
        gx, gy = screen_point(window, selector, fx, fy)
        ms.position = (gx, gy)
        time.sleep(0.2)
        ms.press(mouse.Button.left)
        for i in range(1, 21):
            ms.position = (gx + round(dx * i / 20 * dpr), gy + round(dy * i / 20 * dpr))
            time.sleep(0.016)
        time.sleep(0.1)
        ms.release(mouse.Button.left)
        time.sleep(0.3)
    high = lambda: js(window, "bat.pages.macro.out.offsetHeight")        # noqa: E731
    h0 = high()
    drag_by(".macro-out .out-grip", 0, -60)
    check("dragging the top of the Log 60 px up makes it 60 px higher", abs(high() - h0 - 60) <= 3, f"{h0} -> {high()}")
    shot("macro_dragged")
    js(window, "bat.pages.macro.out.style.height = ''; bat.pages.macro.showTab('', true); bat.show('autoclicker')")
    time.sleep(0.4)
    side = lambda: js(window, "Math.round(document.querySelector('[data-page=\"autoclicker\"] .split.h > .card:last-of-type').getBoundingClientRect().width)")     # noqa: E731
    w0 = side()
    drag_by('[data-page="autoclicker"] .split.h > .gutter.gx', -60, 0)
    check("dragging the gap between two cards 60 px makes the right one 60 px wider", abs(side() - w0 - 60) <= 3, f"{w0} -> {side()}")
    js(window, "bat.pages.autoclicker.board.resetAll(); bat.show('macro')")
    time.sleep(0.3)

    # -- smoothness while the window is resized (frames measured inside the page)
    js(window, """window.__frames = []; (function tick(t) { window.__frames.push(t); if (window.__frames.length < 2000 && !window.__stopFrames) requestAnimationFrame(tick); })(performance.now());""")
    left, top, right, bottom = frame_bounds()
    gx, gy = right + 3, (top + bottom) // 2
    ms.position = (gx, gy)
    time.sleep(0.3)
    lags = []
    ms.press(mouse.Button.left)
    time.sleep(0.1)
    for i in range(1, 61):
        x = gx + 4 * i if i <= 40 else gx + 160 - 8 * (i - 40)
        ms.position = (x, gy)
        time.sleep(0.016)
        lags.append(abs(x - (frame_bounds()[2] + 3)))
    time.sleep(0.1)
    ms.release(mouse.Button.left)
    time.sleep(0.4)
    js(window, "window.__stopFrames = true")
    frames = js(window, "window.__frames")
    gaps = [b - a for a, b in zip(frames, frames[1:])]
    if lags and max(lags[:5]) < 150:
        avg = sum(lags) / len(lags)
        check("the window edge follows the mouse", avg < 25 and max(lags) < 90,
              f"{avg:.0f} px on average, at most {max(lags)} px behind the mouse", warn=True)
    else:
        info("edge drag", "the window edge could not be grabbed (another window in front?)")
    if gaps:
        gaps.sort()
        slow = sum(1 for g in gaps if g > 50)
        check("the page stays smooth while resizing (frames)", gaps[len(gaps) // 2] < 25 and slow <= 3,
              f"median frame {gaps[len(gaps) // 2]:.0f} ms, {slow} frames slower than 50 ms, slowest {gaps[-1]:.0f} ms",
              warn=True)
    window.resize(1100, 760)
    time.sleep(0.5)

    # -- light theme
    js(window, "bat.show('settings')")
    time.sleep(0.3)
    js(window, "document.querySelector('[data-page=\"settings\"] .theme-tile[data-pick=\"light\"]').click()")
    time.sleep(0.3)
    shot("settings_light")
    js(window, "bat.show('macro')")
    time.sleep(0.4)
    shot("macro_light")
    js(window, "bat.show('settings'); document.querySelector('[data-page=\"settings\"] .theme-tile[data-pick=\"dark\"]').click()")

    # -- the tools with the real mouse and keyboard
    try:
        tool_tests(window, ctl, kb, ms, keyboard, mouse, tap)
    except Exception:
        check("the tool tests", False, traceback.format_exc())

    # -- CPU while idle (Python side)
    js(window, "bat.show('home')")
    time.sleep(1.0)
    c0, t0 = time.process_time(), time.perf_counter()
    time.sleep(6.0)
    cpu = (time.process_time() - c0) / (time.perf_counter() - t0) * 100
    check("idle CPU of the Python side is near zero", cpu < 1.0, f"{cpu:.2f}% of one core", warn=True)
    errors = js(window, "window.__pageErrors || []")
    check("no errors inside the page", not errors, str(errors)[:300])


class Target:
    """The self-test target window (selftest_target.py, its own process). It reports every
    mouse button and key that really reaches it."""

    def __init__(self, x, y, w, h, color="#3366CC"):
        import subprocess
        self.events: list = []
        self.rect = self.hwnd = None
        flags = 0x08000000 if sys.platform == "win32" else 0
        self.proc = subprocess.Popen([sys.executable, str(HERE / "selftest_target.py"), str(x), str(y), str(w), str(h), color],
                                     stdout=subprocess.PIPE, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=flags)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            try:
                self.events.append(json.loads(line))
            except ValueError:
                pass

    def wait_ready(self, timeout=10.0, after=0):
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            for e in self.events[after:]:
                if e["k"] == "ready":
                    self.rect = (e["x"], e["y"], e["w"], e["h"])
                    self.pattern = tuple(e.get("pattern") or (0, 0, 0, 0))
                    self.hwnd = e.get("hwnd")
                    return True
            time.sleep(0.05)
        return False

    def move(self, x, y):
        """Move the target window (it reports where it is again)."""
        mark = self.mark()
        self.proc.stdin.write(f"move {x} {y}\n".encode())
        self.proc.stdin.flush()
        return self.wait_ready(5, mark)

    def text(self, timeout=1.5) -> str:
        """What is in the target's text box (the real result of typing, in any keyboard layout)."""
        mark = self.mark()
        self.send("text?")
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            got = self.since(mark, "text")
            if got:
                return got[-1].get("v", "")
            time.sleep(0.03)
        return "(no answer)"

    def clear(self) -> None:
        mark = self.mark()
        self.send("clear")
        end = time.perf_counter() + 1.5
        while time.perf_counter() < end and not self.since(mark, "cleared"):
            time.sleep(0.03)

    def send(self, line):
        """Change the target: "color #33CC66" or "title SOME TEXT" (it says "changed")."""
        self.proc.stdin.write((line + "\n").encode())
        self.proc.stdin.flush()

    def pattern_center(self):
        x, y, w, h = self.pattern
        return x + w // 2, y + h // 2

    def point(self, fx=0.5, fy=0.5):
        x, y, w, h = self.rect
        return x + int(w * fx), y + int(h * fy)

    def mark(self):
        return len(self.events)

    def since(self, mark, kind):
        return [e for e in self.events[mark:] if e["k"] == kind]

    def close(self):
        try:
            self.proc.kill()
        except OSError:
            pass


def tool_tests(window, ctl, kb, ms, keyboard, mouse, tap):
    import ctypes
    user32 = ctypes.windll.user32
    sw, sh = ctl.screen
    target = OWN["target"] = Target(sw - 400, sh - 380, 330, 250)
    if not target.wait_ready():
        check("the self-test target window opens", False, "it did not open within 10 seconds")
        target.close()
        return
    info("target window", f"at {target.rect}")
    info("keyboard layout", f"{keyboard_layout()} - keys are checked by their key code and typing by the "
                            f"text it really typed, so any layout works")
    tx, ty = target.point()

    def click(selector):
        return click_page(window, ms, mouse.Button.left, selector, block="center") is not None

    def status(tid):
        return js(window, f"document.querySelector('[data-page=\"{tid}\"].page .runbar .status span').textContent")

    def setup(tid, data):
        js(window, f"bat.show('{tid}'); bat.pages.{tid}.applyData(Object.assign(bat.pages.{tid}.collect(), {json.dumps(data)}), true)")
        time.sleep(0.4)

    rules = lambda count: {"mode": "Number of times" if count else "Until stopped", "count": str(count or 10), "minutes": "0", "delay": "0"}
    if ONLY:
        try:
            return v21_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        finally:
            target.close()
    try:
        # -- every tool page opens in the new window
        click('.nav-item[data-page="autoclicker"]')
        ok = wait_js(window, "bat.current === 'autoclicker' && !(bat.pages.autoclicker instanceof PlaceholderPage)", 3)
        check("AutoClicker opens in the new window (real click)", ok)
        for tid in ("autopress", "screenfinder", "screeninfo"):
            js(window, f"bat.show('{tid}')")
            time.sleep(0.35)
            ok = js(window, f"!(bat.pages.{tid} instanceof PlaceholderPage)")
            check(f"{js(window, f'bat.tools.{tid}.name')} opens in the new window", ok)
            shot(tid)

        # -- AutoClicker: pick the spot with the real F9, then click it 5 times
        setup("autoclicker", {"position": "Fixed spot", "spot": None, "interval": ["0", "0", "0", "60"], "mode": "Toggle",
                              "rules": rules(5), "offset": "0", "type": "Single", "button": "Left", "burst": {"on": False, "clicks": "10", "pause": "500"}})
        shot("autoclicker")
        click('[data-page="autoclicker"] .btn.pick')
        ms.position = (tx, ty)
        time.sleep(0.4)
        tap(keyboard.Key.f9)
        ok = wait_js(window, f"JSON.stringify(bat.pages.autoclicker.spot) === '[{tx},{ty}]'", 3)
        check("F9 picks the spot (real key)", ok, f"page spot {js(window, 'JSON.stringify(bat.pages.autoclicker.spot)')}, mouse at {(tx, ty)}")
        time.sleep(0.4)
        mark = target.mark()
        click('[data-page="autoclicker"] .runbar .btn-big')
        done = wait_js(window, "!bat.tools.autoclicker.running && document.querySelector('[data-page=\"autoclicker\"] .runbar .status span').textContent.startsWith('Finished')", 6)
        time.sleep(0.3)
        downs = target.since(mark, "down")
        near = [d for d in downs if abs(d["x"] - tx) <= 2 and abs(d["y"] - ty) <= 2]
        check("AutoClicker clicks the spot 5 times and finishes", done and len(near) == 5,
              f"{status('autoclicker')} | {len(downs)} clicks reached the target, {len(near)} on the spot")

        # -- hold mode: it clicks only while F6 is held down
        setup("autoclicker", {"mode": "Hold", "interval": ["0", "0", "0", "40"], "rules": rules(0)})
        mark = target.mark()
        kb.press(keyboard.Key.f6)
        on = wait_js(window, "bat.tools.autoclicker.running", 2)
        time.sleep(0.5)
        kb.release(keyboard.Key.f6)
        off = wait_js(window, "!bat.tools.autoclicker.running", 2)
        clicks = len(target.since(mark, "down"))
        check("Hold mode: clicks while F6 is held, stops on release", on and off and clicks >= 4,
              f"running {on}, stopped {off}, {clicks} clicks")
        setup("autoclicker", {"mode": "Toggle"})

        # -- AutoPress: F7 presses B three times into the focused window
        setup("autopress", {"keys": ["b"], "together": False, "interval": ["0", "0", "0", "80"], "mode": "Toggle", "rules": rules(3),
                            "hold": "30", "gap": "20"})
        shot("autopress")
        ms.position = target.point(0.5, 0.3)
        time.sleep(0.15)
        ms.click(mouse.Button.left)   # the target gets the keyboard
        time.sleep(0.4)
        mark = target.mark()
        tap(keyboard.Key.f7)
        done = wait_js(window, "!bat.tools.autopress.running && document.querySelector('[data-page=\"autopress\"] .runbar .status span').textContent.startsWith('Finished')", 6)
        time.sleep(0.3)
        keys = [key_of(e) for e in target.since(mark, "key")]
        check("AutoPress (F7) presses B 3 times", done and keys.count("b") == 3, f"{status('autopress')} | keys: {keys[:10]}")

        # -- Screen Info: the live position and color, F9 copies
        js(window, "bat.show('screeninfo')")
        ms.position = (tx, ty)
        ok = wait_js(window, f"document.querySelector('[data-page=\"screeninfo\"] .big-pos').textContent.split(/\\s+/).join(' ') === 'X {tx} Y {ty}'", 3)
        color = wait_js(window, "document.querySelector('[data-page=\"screeninfo\"].page').innerText.includes('#3366CC')", 1)
        text = js(window, "document.querySelector('[data-page=\"screeninfo\"].page').innerText")
        check("Screen Info shows the real mouse position live", ok, js(window, "document.querySelector('[data-page=\"screeninfo\"] .big-pos').textContent"))
        check("... and the color under it", color, text[:120].replace("\n", " | "))
        tap(keyboard.Key.f9)
        ok = wait_js(window, f"document.getElementById('status-msg').textContent === 'Copied: {tx}x{ty}'", 3)
        check("F9 on Screen Info copies the position", ok, js(window, "document.getElementById('status-msg').textContent"))
        shot("screeninfo")

        # -- the full-screen picking layer (a real drag)
        js(window, "bat.call('overlay_pick', 'screeninfo', 'area', 'area')")
        time.sleep(1.5)
        x0, y0 = target.point(0.15, 0.15)
        x1, y1 = target.point(0.65, 0.55)
        ms.position = (x0, y0)
        time.sleep(0.2)
        ms.press(mouse.Button.left)
        for i in range(1, 11):
            ms.position = (x0 + (x1 - x0) * i // 10, y0 + (y1 - y0) * i // 10)
            time.sleep(0.03)
        ms.release(mouse.Button.left)
        ok = wait_js(window, f"JSON.stringify(bat.pages.screeninfo.area) === '{json.dumps([x0, y0, x1, y1]).replace(' ', '')}'", 4)
        check("Select area on screen: a real drag on the picking layer", ok,
              f"page {js(window, 'JSON.stringify(bat.pages.screeninfo.area)')}, dragged {[x0, y0, x1, y1]}")
        js(window, "bat.show('screenfinder'); bat.pages.screenfinder.mode.set('A pixel color'); bat.pages.screenfinder.sync(); bat.pages.screenfinder.color.value = '#000000'")
        js(window, "bat.call('overlay_pick', 'screenfinder', 'pixel', 'color')")
        time.sleep(1.5)
        ms.position = (tx, ty)
        time.sleep(0.2)
        ms.click(mouse.Button.left)
        ok = wait_js(window, "bat.pages.screenfinder.color.value.toUpperCase() === '#3366CC'", 4)
        check("Pick from screen: the real pixel color", ok, js(window, "bat.pages.screenfinder.color.value"))

        # -- Screen Finder: find the target's color, minimize while watching, click it
        if not js(window, "bat.data.finder_libs"):
            info("Screen Finder run", "skipped: opencv-python, numpy and mss are not installed")
        else:
            x, y, w, h = target.rect
            setup("screenfinder", {"mode": "A pixel color", "color": "#3366CC", "tolerance": "8", "area_mode": "Custom area",
                                   "area": [str(x), str(y), str(x + w), str(y + h - 30)], "gap": "100", "minimize": True,
                                   "actions": [{"kind": "Left click on spot", "value": ""}], "stop_after": True,
                                   "move_mode": "Teleport (instant)", "hold": "0"})
            shot("screenfinder")
            ms.position = (x - 40, y - 40)
            time.sleep(0.3)
            mark = target.mark()
            hwnd = ctl.window_hwnd
            tap(keyboard.Key.f3)
            minimized = False
            end = time.perf_counter() + 4
            while time.perf_counter() < end and not minimized:
                minimized = bool(hwnd and user32.IsIconic(hwnd))
                time.sleep(0.03)
            done = wait_js(window, "!bat.tools.screenfinder.running", 8)
            time.sleep(0.6)
            text = status("screenfinder")
            downs = target.since(mark, "down")
            check("Screen Finder (F3) finds the color and clicks it", done and text.startswith("Finished. Found at") and len(downs) == 1,
                  f"{text} | {len(downs)} clicks reached the target")
            check("... the window minimizes while watching and comes back", minimized and not user32.IsIconic(hwnd),
                  f"minimized {minimized}, restored {not user32.IsIconic(hwnd)}")
            drawn_again(window, "after the Screen Finder")
        # -- Stage 5: record the real mouse and keyboard, then play it back
        js(window, "bat.show('macro'); bat.pages.macro.apply({code: 'Wait(1)', repeat: 'Once', "
                   "record: {moves: true, clicks: true, keys: true, type_text: true, waits: true, minimize: true}}, true); "
                   "bat.pages.macro.lastRecorded = bat.pages.macro.editor.value")
        time.sleep(0.5)
        hwnd = ctl.window_hwnd
        sx, sy = target.point(0.3, 0.4)
        ms.position = (sx - 120, sy - 60)
        time.sleep(0.3)
        tap(keyboard.Key.f2)
        on = wait_js(window, "bat.pages.macro.recording", 3)
        time.sleep(0.4)
        minimized = bool(hwnd and user32.IsIconic(hwnd))
        for i in range(1, 13):            # a real mouse movement to the target
            ms.position = (sx - 120 + 10 * i, sy - 60 + 5 * i)
            time.sleep(0.015)
        time.sleep(0.25)
        ms.click(mouse.Button.left)       # it also gives the target the keyboard
        time.sleep(0.4)
        for ch in "ab":
            kb.press(ch); kb.release(ch); time.sleep(0.12)
        time.sleep(0.3)
        tap(keyboard.Key.f2)
        got = wait_js(window, "!bat.pages.macro.recording && bat.pages.macro.editor.value.startsWith('# Recorded')", 4)
        time.sleep(0.5)
        code = js(window, "bat.pages.macro.editor.value")
        body = [l.strip() for l in code.splitlines() if l.strip() and not l.startswith("#")]
        clicked = any(l == "LeftClick()" or l.startswith("LeftClick(1,") for l in body)
        moved = [l for l in body if l.startswith(f"MoveMouse({sx}x{sy}")]
        check("Recording (F2): the real mouse and keys become code", on and got and clicked and moved and any(l.startswith('Type("ab"') for l in body),
              " | ".join(body[:12]))
        check("... the window minimizes while recording and comes back", minimized and not user32.IsIconic(hwnd),
              f"minimized {minimized}, restored {not user32.IsIconic(hwnd)}")
        drawn_again(window, "after a recording")
        problems = js(window, "bat.pages.macro.problemsList.filter(p => p.level === 'error').length")
        check("... and the recorded code has no errors", problems == 0, f"{problems} errors")
        shot("macro_recorded")
        # play it back: the target must get the same click and keys
        ms.position = (sx - 200, sy - 100)
        time.sleep(0.3)
        target.clear()
        mark = target.mark()
        tap(keyboard.Key.f4)
        done = wait_js(window, "bat.tools.macro.running", 2) and wait_js(window, "!bat.tools.macro.running", 10)
        time.sleep(0.4)
        downs = target.since(mark, "down")
        text = target.text()
        check("Playing the recording (F4) clicks the same spot and types ab", done and len(downs) == 1
              and abs(downs[0]["x"] - sx) <= 2 and abs(downs[0]["y"] - sy) <= 2 and text == "ab",
              f"{status('macro')} | clicks {[(d['x'], d['y']) for d in downs]}, typed {text!r} "
              f"(keys {[key_of(e) for e in target.since(mark, 'key')]})")
        # the Insert menu: a position picked with the real F9
        js(window, "const ta = bat.pages.macro.editor.ta; ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); "
                   "bat.pages.macro.menu.open(); bat.pages.macro.menu.choose(bat.pages.macro.menu.all.find(i => i.pick === 'position'))")
        ms.position = (tx, ty)
        time.sleep(0.4)
        tap(keyboard.Key.f9)
        ok = wait_js(window, f"bat.pages.macro.editor.value.includes('{tx}x{ty}')", 3)
        check("Insert > Position (F9) writes the real mouse position", ok, js(window, "bat.pages.macro.editor.value.slice(-40)"))
        bring_back()
        stage6_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, user32)
        bring_back()
        stage7_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status)
        bring_back()
        stage8_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status)
        bring_back()
        stage9_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        bring_back()
        stage10_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status)
        bring_back()
        stage10_5_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        bring_back()
        stage11_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        stage11_5_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        stage12_tests(window, ctl)
        stage12_2_tests(window, ctl, target)
        release_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        v21_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup)
        text = js(window, "bat.call('macro_reference_text')")
        check("the command list for people and AI is complete", isinstance(text, str) and "MoveMouseBy(" in text and "THE BASICS" in text,
              f"{len(text or '')} characters")
    finally:
        target.close()
        js(window, "bat.show('home')")


def stage6_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, user32):
    """The Image Library and the screen commands, on the real screen."""
    if not js(window, "bat.data.finder_libs"):
        info("Stage 6 screen tests", "skipped: opencv-python, numpy and mss are not installed")
        return
    px, py, pw, ph = target.pattern
    cx, cy = target.pattern_center()
    before = len(ctl.library.items())
    # -- take a picture of the pattern with the picking layer (a real drag)
    js(window, "bat.show('imagelibrary'); bat.call('library_capture', 'imagelibrary', 'add')")
    time.sleep(1.5)
    ms.position = (px, py)
    time.sleep(0.2)
    ms.press(mouse.Button.left)
    for i in range(1, 9):
        ms.position = (px + pw * i // 8, py + ph * i // 8)
        time.sleep(0.03)
    ms.release(mouse.Button.left)
    end = time.perf_counter() + 5
    while time.perf_counter() < end and len(ctl.library.items()) == before:
        time.sleep(0.1)
    items = ctl.library.items()
    new = items[-1] if len(items) > before else None
    check("Image Library: a real picture taken from the screen", new is not None and abs(new["w"] - pw) <= 2 and abs(new["h"] - ph) <= 2,
          f"{new}")
    if new is None:
        return
    tap(keyboard.Key.esc)   # leave the name as it is
    time.sleep(0.4)
    name = "Selftest pattern"
    r = ctl.loop.call(ctl.library_rename, new["id"], name)
    check("... renamed", r["ok"], str(r))
    shot("imagelibrary")
    # -- Find now (the window steps aside, then comes back)
    hwnd = ctl.window_hwnd
    js(window, f"window.__lt = null; bat.call('library_test', {new['id']})")
    ok = wait_js(window, f"(() => {{ const t = document.querySelector('[data-page=\"imagelibrary\"] .pic[data-id=\"{new['id']}\"] .pic-result'); return t && t.textContent.startsWith('Found at') }})()", 8)
    res = js(window, f"document.querySelector('[data-page=\"imagelibrary\"] .pic[data-id=\"{new['id']}\"] .pic-result').textContent")
    check("Find now finds it on the real screen", ok and f"{cx}x{cy}" in res or ok and _near(res, cx, cy), res)
    time.sleep(0.5)
    check("... and the window comes back after looking", not (hwnd and user32.IsIconic(hwnd)))

    def run_code(code, timeout=10):
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps({"code": code, "repeat": "Once"}) + ", true); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.6)
        mark = target.mark()
        tap(keyboard.Key.f4)
        started = wait_js(window, "bat.tools.macro.running", 3)
        wait_js(window, "!bat.tools.macro.running", timeout)
        time.sleep(0.4)
        log = js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)")
        return started, mark, log, status("macro")

    # -- a macro finds the picture and clicks it
    ms.position = (cx - 150, cy + 150)
    started, mark, log, st = run_code(f'Found = WaitForImage("{name}", 3000)\nif Found:\n    MoveMouse(Found)\n    LeftClick()\nend\nLog(Found)')
    downs = target.since(mark, "down")
    check("SearchForImage/WaitForImage + click: the macro clicks the picture's middle",
          started and len(downs) == 1 and abs(downs[0]["x"] - cx) <= 3 and abs(downs[0]["y"] - cy) <= 3,
          f"{st} | log {log} | clicks {[(d['x'], d['y']) for d in downs]} | middle {cx}x{cy}")
    # -- colors
    tx, ty = target.point(0.5, 0.6)
    x, y, w, h = target.rect
    started, mark, log, st = run_code(
        f"Log(GetPixelColor({tx}x{ty}))\nLog(CheckPixel({tx}x{ty}, #3366CC, 6))\n"
        f"Log(SearchForColor(#3366CC, {x}x{y}, {x + w}x{y + h}, 4) != false)\nLog(WaitForColor(#3366CC, 1000) != false)")
    check("GetPixelColor, CheckPixel, SearchForColor and WaitForColor on the real screen",
          log[:4] == ["#3366CC", "true", "true", "true"], f"{st} | {log}")
    # -- smart recording: record a click on the pattern, move the window, play it back
    js(window, "bat.show('macro'); bat.pages.macro.apply({code: 'Wait(1)', repeat: 'Once', record: {moves: true, clicks: true, keys: true, "
               "type_text: true, waits: true, minimize: true, pictures: true}}, true); bat.pages.macro.lastRecorded = bat.pages.macro.editor.value")
    time.sleep(0.5)
    ms.position = (cx - 60, cy + 60)
    time.sleep(0.2)
    tap(keyboard.Key.f2)
    wait_js(window, "bat.pages.macro.recording", 3)
    time.sleep(0.5)
    ms.position = (cx, cy)
    time.sleep(0.3)
    ms.click(mouse.Button.left)
    time.sleep(0.5)
    tap(keyboard.Key.f2)
    got = wait_js(window, "!bat.pages.macro.recording && bat.pages.macro.editor.value.includes('WaitForImage(\"Click')", 5)
    code = js(window, "bat.pages.macro.editor.value")
    check("Smart recording: the click becomes WaitForImage + click", got, " | ".join(l for l in code.splitlines() if l.strip())[:300])
    ox, oy = target.rect[0], target.rect[1]
    moved = target.move(ox - 260, oy - 120)
    ncx, ncy = target.pattern_center()
    time.sleep(0.5)
    ms.position = (ncx + 200, ncy + 150)
    time.sleep(0.3)
    mark = target.mark()
    tap(keyboard.Key.f4)
    wait_js(window, "bat.tools.macro.running", 3)
    wait_js(window, "!bat.tools.macro.running", 12)
    time.sleep(0.4)
    downs = target.since(mark, "down")
    check("... played back after the window moved: it finds the picture in its new place",
          moved and len(downs) == 1 and abs(downs[0]["x"] - ncx) <= 4 and abs(downs[0]["y"] - ncy) <= 4,
          f"moved {moved} | {status('macro')} | clicks {[(d['x'], d['y']) for d in downs]} | pattern now at {ncx}x{ncy}")
    target.move(ox, oy)
    time.sleep(0.3)


def stage7_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status):
    """Windows, the clipboard, MoveUntilTouch, always and together: on the real computer."""
    def prepare(code):
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps({"code": code, "repeat": "Once"}) +
           ", true); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.6)

    def finish(timeout=10):
        wait_js(window, "bat.tools.macro.running", 3)
        wait_js(window, "!bat.tools.macro.running", timeout)
        time.sleep(0.4)
        return js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)")

    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    # -- windows and the clipboard (started with F4 while the target is in front)
    prepare('Log(WindowActive("self-test target"), WindowExists("self-test target"), WindowExists("no such window 4711"))\n'
            'SetClipboard("BAT clipboard 123")\nLog(GetClipboard())\nLog(Window.Title)')
    focus_target()
    tap(keyboard.Key.f4)
    log = finish()
    check("WindowActive / WindowExists / Window.Title on real windows", log[:1] == ["true true false"] and
          log[2:3] == ["AutoKit self-test target"], f"{status('macro')} | {log}")
    check("SetClipboard / GetClipboard", log[1:2] == ["BAT clipboard 123"], f"{log}")
    # -- FocusWindow (started from the app's own Start button: the app is in front)
    prepare('Log(FocusWindow("self-test target"))\nWait(300)\nLog(WindowActive("self-test target"))')
    js(window, "bat.pages.macro.start()")
    log = finish()
    check("FocusWindow brings the target to the front", log == ["true", "true"], f"{status('macro')} | {log}")
    # -- MoveUntilTouch with the mouse pointer itself (raw movements, pointer acceleration and all)
    cx, cy = target.pattern_center()
    if js(window, "bat.data.finder_libs") and ctl.library.resolve("Selftest pattern"):
        prepare('Hit = MoveUntilTouch("Selftest pattern", 40, 4000, mouse)\nLog(Hit)\nif Hit:\n    LeftClick()\nend')
        ms.position = (cx + 130, cy + 100)
        time.sleep(0.3)
        mark = target.mark()
        tap(keyboard.Key.f4)
        log = finish()
        downs = target.since(mark, "down")
        px, py, pw, ph = target.pattern
        inside = [d for d in downs if px - 3 <= d["x"] <= px + pw + 3 and py - 3 <= d["y"] <= py + ph + 3]
        check("MoveUntilTouch(..., mouse) brings the pointer onto the picture with raw moves", log == ["true"] and len(inside) == 1,
              f"{status('macro')} | {log} | clicks {[(d['x'], d['y']) for d in downs]} | picture {target.pattern}")
    # -- always (background) and together: (at the same time)
    tx, ty = target.point(0.5, 0.55)
    prepare('always(30, once).if WindowActive("self-test target"):\n    Log("target is in front")\nend\n'
            f'together:\n    Press("x", 400)\n    MoveMouse({tx}x{ty}, 600)\nend\nWait(200)\nLog(Mouse.Position)')
    ms.position = (tx - 150, ty - 60)
    focus_target()
    ms.position = (tx - 150, ty - 60)
    time.sleep(0.2)
    mark = target.mark()
    t0 = time.perf_counter()
    tap(keyboard.Key.f4)
    log = finish()
    spent = time.perf_counter() - t0
    keys = [key_of(e) for e in target.since(mark, "key")]
    moves = target.since(mark, "move")
    check("always(..., once).if notices the target in front, in the background", "target is in front" in log, f"{log}")
    check("together: a key is held while the mouse moves (at the same time)", "x" in keys and moves and log[-1:] == [f"{tx}x{ty}"],
          f"keys {keys[:6]} | {len(moves)} moves | {log} | {spent:.1f} s")


def stage8_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status):
    """Functions, Pause (F10) / Next line / Continue, and the test mode, with the real mouse and keyboard."""
    def prepare(code, test=False):
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps({"code": code, "repeat": "Once", "test": test}) +
           ", true); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.6)

    def log_rows():
        return js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)")

    def finish(timeout=10):
        wait_js(window, "bat.tools.macro.running", 3)
        wait_js(window, "!bat.tools.macro.running", timeout)
        time.sleep(0.4)
        return log_rows()

    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    tx, ty = target.point(0.3, 0.6)
    # -- a function that clicks, used twice
    prepare(f"function ClickAt(Spot):\n    MoveMouse(Spot)\n    LeftClick()\nend\nClickAt({tx}x{ty})\nWait(150)\n"
            f"ClickAt({tx + 20}x{ty})\nLog(Twice(21))\nfunction Twice(N):\n    return N * 2\nend")
    focus_target()
    mark = target.mark()
    tap(keyboard.Key.f4)
    log = finish()
    downs = [(d["x"], d["y"]) for d in target.since(mark, "down")]
    check("a function clicks the real mouse (used twice), and gives back a value",
          len(downs) == 2 and log == ["42"] and abs(downs[1][0] - downs[0][0] - 20) <= 2,
          f"{status('macro')} | clicks {downs} | {log}")
    # -- F10 pauses, Next line runs one line, Continue goes on
    prepare(f"Wait(800)\nMoveMouse({tx}x{ty})\nLeftClick()\nLeftClick()\nLog(\"done\")")
    focus_target()
    mark = target.mark()
    tap(keyboard.Key.f4)
    time.sleep(0.3)
    tap(keyboard.Key.f10)
    paused = wait_js(window, "bat.pages.macro.paused", 3)
    check("F10 pauses the running macro (inside its Wait)", paused and "Paused at line 1" in status("macro"), status("macro"))
    for _ in range(3):
        js(window, "bat.call('macro_step')")
        time.sleep(0.9)
    downs = target.since(mark, "down")
    check("Next line three times: the Wait ends, the mouse moves, ONE click", len(downs) == 1 and
          "Paused at line 4" in status("macro"), f"{status('macro')} | {len(downs)} clicks")
    vars_ok = js(window, "bat.pages.macro.varsRows !== undefined")
    tap(keyboard.Key.f10)
    log = finish()
    downs = target.since(mark, "down")
    check("F10 again continues: the second click and the end", len(downs) == 2 and log == ["done"],
          f"{status('macro')} | {len(downs)} clicks | {log} | {vars_ok}")
    # -- Stop (Esc) while paused
    prepare("loop:\n    Wait(50)\nend")
    focus_target()
    tap(keyboard.Key.f4)
    time.sleep(0.4)
    tap(keyboard.Key.f10)
    wait_js(window, "bat.pages.macro.paused", 3)
    tap(keyboard.Key.esc)
    stopped = wait_js(window, "!bat.tools.macro.running", 3)
    check("Esc stops a paused macro", stopped, status("macro"))
    # -- test mode: nothing real happens
    prepare(f"MoveMouse({tx}x{ty})\nLeftClick()\nPress(\"x\")\nType(\"hi\")", test=True)
    focus_target()
    start = ms.position
    mark = target.mark()
    tap(keyboard.Key.f4)
    log = finish()
    real = target.since(mark, "down") + [e for e in target.since(mark, "key") if e.get("sym", "").lower() != "f4"]
    check("test mode: no real click, key or move", not real and _near(f"{ms.position[0]}x{ms.position[1]}", *start, slack=2),
          f"{len(real)} real events | mouse {ms.position} (was {start})")
    check("test mode: the Log lists what it would do", any("Left click at" in r for r in log) and any("Type" in r for r in log),
          f"{status('macro')} | {log}")
    prepare("Log(1)")      # test mode off again


def stage9_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup):
    """Every key (the real keyboard hook), unknown keys, game mode, Caps Lock + Type, and the
    AutoClicker's double-click delay, with the real mouse and keyboard."""
    from core import inputs, keys

    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    def send(name):
        info = keys.parse(name)[0]
        inputs.send_key(info, False)
        time.sleep(0.03)
        inputs.send_key(info, True)
        time.sleep(0.25)

    def test_text():
        return js(window, "document.querySelector('[data-page=\"settings\"] .key-test').textContent")

    # -- the key test in Settings: the real keyboard hook names every key
    js(window, "bat.show('settings')")
    time.sleep(0.8)
    focus_target()
    results = {}
    for name, label in (("num_enter", "Num Enter"), ("enter", "Enter"), ("shift_r", "Right Shift"), ("f13", "F13"),
                        ("num_multiply", "Num *"), ("pause", "Pause / Break")):
        send(name)
        results[label] = label in test_text()
    check("the keyboard hook names every key (Num Enter is not Enter, Right Shift, F13, Num *, Pause)",
          all(results.values()), str({k: v for k, v in results.items() if not v}) + " | " + test_text())
    send("vk136")   # a key code no key uses: like a special key the app does not know
    check("a key the app does not know is seen (and asks for a name)", "no name for this key yet" in test_text(), test_text())

    # -- AutoPress: Add key + that unknown key -> name it -> it is pressed
    js(window, "bat.show('autopress'); bat.pages.autopress.keys = []; bat.pages.autopress.renderChips()")
    time.sleep(0.5)
    js(window, "bat.pages.autopress.capture()")
    time.sleep(0.3)
    focus_target()
    kb.press(keyboard.KeyCode.from_vk(136))              # (like a key of yours: AutoKit's own keys do not count here)
    kb.release(keyboard.KeyCode.from_vk(136))
    asked = wait_js(window, "!!document.querySelector('.dialog input')", 3)
    if asked:
        js(window, "const i = document.querySelector('.dialog input'); i.value = 'Selftest Key'; "
                   "i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}))")
        time.sleep(0.8)
    chips = js(window, "[...document.querySelectorAll('[data-page=\"autopress\"] .keychip span')].map(s => s.textContent)")
    check("AutoPress: Add key, then a key with no name -> it asks for a name -> the key is added",
          asked and chips == ["Selftest Key"], f"asked {asked} | {chips}")
    js(window, "bat.call('key_capture_cancel')")
    ctl.loop.call(ctl.keys.update, {"op": "remove_custom", "name": "selftestkey"})
    time.sleep(0.3)

    # -- game mode: the key is sent as a hardware scan code and still arrives
    ctl.loop.call(ctl.keys.update, {"op": "game", "name": "g", "on": True})
    time.sleep(0.3)
    setup("autopress", {"keys": ["g"], "together": False, "interval": ["0", "0", "0", "120"], "hold": "30", "gap": "20",
                        "mode": "Toggle", "rules": {"mode": "Number of times", "count": "3", "minutes": "0", "delay": "0"}})
    focus_target()
    mark = target.mark()
    tap(keyboard.Key.f7)
    wait_js(window, "bat.tools.autopress.running", 2)
    wait_js(window, "!bat.tools.autopress.running", 6)
    time.sleep(0.3)
    got = [key_of(e) for e in target.since(mark, "key") if e["sym"].lower() != "f7"]
    check("game mode (scan codes): AutoPress presses G 3 times and the window gets them", got.count("g") == 3,
          f"{status('autopress')} | {got}")
    ctl.loop.call(ctl.keys.update, {"op": "game", "name": "g", "on": False})

    # -- Caps Lock on: Type("ab") still types "ab"
    caps_before = _caps_lock_on()
    if not caps_before:
        tap(keyboard.Key.caps_lock)
        time.sleep(0.2)
    js(window, "bat.show('macro'); bat.pages.macro.apply({code: 'Type(\"aB\")', repeat: 'Once', test: false}, true)")
    time.sleep(0.6)
    focus_target()
    target.clear()
    mark = target.mark()
    tap(keyboard.Key.f4)
    wait_js(window, "bat.tools.macro.running", 2)
    wait_js(window, "!bat.tools.macro.running", 5)
    time.sleep(0.3)
    got = target.text()
    caps_on = _caps_lock_on()
    if not caps_before and caps_on:
        tap(keyboard.Key.caps_lock)
        time.sleep(0.2)
    check("Caps Lock on: Type(\"aB\") still types aB", caps_on and got == "aB", f"Caps Lock on: {caps_on} | typed {got!r}")
    # ... and with Caps Lock off: real keys (Shift + H), a symbol (Shift + 1)
    js(window, "bat.pages.macro.apply({code: 'Type(\"Hi! 7\")', repeat: 'Once', test: false}, true)")
    time.sleep(0.6)
    focus_target()
    target.clear()
    mark = target.mark()
    tap(keyboard.Key.f4)
    wait_js(window, "bat.tools.macro.running", 2)
    wait_js(window, "!bat.tools.macro.running", 5)
    time.sleep(0.3)
    events = [e for e in target.since(mark, "key") if e["sym"] != "F4"]
    got = target.text()
    check("Type(\"Hi! 7\") types it (real keys where the keyboard layout has them)", got == "Hi! 7",
          f"typed {got!r} | keys {[key_of(e) for e in events]} | layout {keyboard_layout()}")

    # -- AutoClicker: a double click with 80 ms between its clicks, then 300 ms after it
    setup("autoclicker", {"position": "Fixed spot", "spot": list(target.point(0.3, 0.6)), "interval": ["0", "0", "0", "300"],
                          "type": "Double", "gap": "80", "hold": "0", "mode": "Toggle", "offset": "0",
                          "rules": {"mode": "Number of times", "count": "3", "minutes": "0", "delay": "0"},
                          "burst": {"on": False, "clicks": "10", "pause": "500"}})
    focus_target()
    mark = target.mark()
    tap(keyboard.Key.f6)
    wait_js(window, "bat.tools.autoclicker.running", 2)
    wait_js(window, "!bat.tools.autoclicker.running", 6)
    time.sleep(0.3)
    downs = [e["t"] for e in target.since(mark, "down")]
    gaps = [round((b - a) * 1000) for a, b in zip(downs, downs[1:])]
    good = len(downs) == 6 and all(65 <= gaps[i] <= 110 for i in (0, 2, 4)) and all(280 <= gaps[i] <= 360 for i in (1, 3))
    check("AutoClicker: double click with 80 ms between its clicks, the next one 300 ms after it ends", good,
          f"{status('autoclicker')} | gaps {gaps} ms")

    # -- AutoClicker Left + Right, one after another (right first, 120 ms apart)
    setup("autoclicker", {"position": "Fixed spot", "spot": list(target.point(0.3, 0.6)), "interval": ["0", "0", "0", "400"],
                          "type": "Single", "button": "Left + Right", "both": {"together": False, "first": "Right first", "gap": "120"},
                          "rules": {"mode": "Number of times", "count": "2", "minutes": "0", "delay": "0"}})
    focus_target()
    mark = target.mark()
    tap(keyboard.Key.f6)
    wait_js(window, "bat.tools.autoclicker.running", 2)
    wait_js(window, "!bat.tools.autoclicker.running", 6)
    time.sleep(0.3)
    downs = target.since(mark, "down")
    order = [d["b"] for d in downs]
    gap = round((downs[1]["t"] - downs[0]["t"]) * 1000) if len(downs) > 1 else None
    check("AutoClicker Left + Right: right, then left 120 ms later (twice)", order == [3, 1, 3, 1] and gap is not None and 100 <= gap <= 160,
          f"{status('autoclicker')} | buttons {order} | {gap} ms")
    setup("autoclicker", {"button": "Left", "type": "Single"})

    # -- AutoPress: each key its own wait (a, then b 250 ms later), double press
    setup("autopress", {"keys": [{"key": "a", "hold": "30", "wait": "250"}, {"key": "b", "hold": "30", "wait": "20"}],
                        "together": False, "type": "Double", "multigap": "60", "interval": ["0", "0", "0", "100"],
                        "rules": {"mode": "Number of times", "count": "1", "minutes": "0", "delay": "0"}})
    focus_target()
    mark = target.mark()
    tap(keyboard.Key.f7)
    wait_js(window, "bat.tools.autopress.running", 2)
    wait_js(window, "!bat.tools.autopress.running", 6)
    time.sleep(0.3)
    keys_seen = [e for e in target.since(mark, "key") if key_of(e) in ("a", "b")]
    syms = [key_of(e) for e in keys_seen]
    t = [e["t"] for e in keys_seen]
    good = syms == ["a", "a", "b", "b"] and 0.07 <= t[1] - t[0] <= 0.13 and 0.26 <= t[2] - t[1] <= 0.34
    check("AutoPress: double press (60 ms apart), then the next key after its own 250 ms wait", good,
          f"{status('autopress')} | {syms} | " + ", ".join(f"{(b - a) * 1000:.0f}" for a, b in zip(t, t[1:])) + " ms")


def screen_pixel(x, y):
    """(r, g, b) of one pixel on the screen, overlays included."""
    try:
        from core.vision import new_mss
        with new_mss() as m:
            raw = m.grab({"left": int(x), "top": int(y), "width": 1, "height": 1}).raw
            return raw[2], raw[1], raw[0]
    except Exception:
        from PIL import ImageGrab
        return ImageGrab.grab(bbox=(x, y, x + 1, y + 1), all_screens=True).getpixel((0, 0))[:3]


_VK_LETTERS = {65 + i: chr(97 + i) for i in range(26)}
_VK_LETTERS.update({48 + i: str(i) for i in range(10)})


def key_of(e) -> str:
    """A pressed key by its Windows key code: the B key is "b" in every keyboard layout
    (Tk's own name for it depends on the layout)."""
    return _VK_LETTERS.get(e.get("vk"), e.get("sym", ""))


def typed(events) -> str:
    """The text the key events typed (what a text box would show), in any keyboard layout."""
    return "".join(e.get("ch") or "" for e in events if (e.get("ch") or "").isprintable())


def layout_name(layout: int) -> str:
    """Like "Russian (0419)"."""
    import ctypes
    buf = ctypes.create_unicode_buffer(100)
    ctypes.windll.kernel32.GetLocaleInfoW(layout & 0xFFFF, 0x1001, buf, 100)       # LOCALE_SENGLANGUAGE
    return f"{buf.value or 'unknown'} ({layout & 0xFFFF:04X})"


def keyboard_layout() -> str:
    """The keyboard layout of the window in front."""
    try:
        import ctypes
        u = ctypes.windll.user32
        return layout_name(u.GetKeyboardLayout(u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)))
    except Exception as exc:
        return f"unknown ({exc})"


def _pixel_text(x, y) -> str:
    try:
        return "#%02X%02X%02X" % tuple(screen_pixel(x, y))
    except Exception as exc:
        return f"unknown ({exc})"


def _close(c1, c2, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(c1, c2))


def stage10_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status):
    """The stopwatch with the real F8 keys, and the screen overlays really on the screen:
    visible, click-through, dragged in move mode, the big flash message."""
    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    def combo(mod, key):
        kb.press(mod); time.sleep(0.03); tap(key); time.sleep(0.03); kb.release(mod)

    t = ctl.timing
    js(window, "bat.show('timing')")
    time.sleep(0.6)
    ctl.loop.call(t.sw_reset)
    focus_target()
    tap(keyboard.Key.f8)
    time.sleep(0.8)
    running = t.sw_running
    combo(keyboard.Key.shift, keyboard.Key.f8)
    time.sleep(0.3)
    laps = len(t.laps)
    tap(keyboard.Key.f8)
    time.sleep(0.3)
    paused, ms_ = not t.sw_running, t.sw_elapsed()
    shown = js(window, "document.querySelector('[data-page=\"timing\"] .big-time').textContent")
    combo(keyboard.Key.ctrl, keyboard.Key.f8)
    time.sleep(0.3)
    check("stopwatch with the real keys: F8 starts, Shift+F8 laps, F8 pauses, Ctrl+F8 resets",
          running and laps == 1 and paused and 900 <= ms_ <= 1600 and t.sw_elapsed() == 0,
          f"running {running} | laps {laps} | paused {paused} at {ms_:.0f} ms (page: {shown}) | after reset {t.sw_elapsed():.0f}")

    # -- an overlay on the screen, over the target window
    tx, ty = target.point(0.5, 0.35)
    ov = {"id": "selftest", "name": "Self-test", "on": True, "items": [{"kind": "text", "text": "SELF-TEST"}],
          "anchor": "free", "x": tx - 70, "y": ty - 25, "margin": 0, "font": "Arial", "size": 16, "bold": True,
          "color": "#000000", "bg": "#FF00FF", "bg_on": True, "opacity": 100, "radius": 0, "pad": 16, "align": "center",
          "click_through": True, "window": ""}
    data = t.load()
    old_overlays = data.get("overlays") or []
    data["overlays"] = [ov]
    ctl.loop.call(t.save, data)
    seen, end = None, time.perf_counter() + 6
    while time.perf_counter() < end:
        seen = screen_pixel(tx - 64, ty - 20)
        if _close(seen, (255, 0, 255)):
            break
        time.sleep(0.2)
    visible = _close(seen, (255, 0, 255))
    check("an overlay is on the screen (magenta box over the target)", visible, f"pixel {seen} | overlay process: {t.hud is not None and t.hud.alive}")
    shot("overlay")
    if visible:
        mark = target.mark()
        ms.position = (tx - 60, ty - 18)
        time.sleep(0.2)
        ms.click(mouse.Button.left)
        time.sleep(0.4)
        downs = target.since(mark, "down")
        check("click-through: a click on the overlay reaches the window under it", len(downs) == 1, f"{len(downs)} clicks reached the target")
        # move mode: drag it 120 px to the right
        ctl.loop.call(t.overlay_move, True)
        time.sleep(0.8)
        mark = target.mark()
        ms.position = (tx - 60, ty - 18)
        time.sleep(0.15)
        ms.click(mouse.Button.left)
        time.sleep(0.4)
        caught = not target.since(mark, "down")
        check("move mode: the overlay catches the mouse (not click-through while moving)", caught,
              "the click went through to the target" if not caught else "")
        ms.position = (tx - 60, ty - 18)
        time.sleep(0.15)
        ms.press(mouse.Button.left)
        for i in range(1, 13):
            ms.position = (tx - 60 + 10 * i, ty - 18)
            time.sleep(0.02)
        ms.release(mouse.Button.left)
        time.sleep(0.8)
        ctl.loop.call(t.overlay_move, False)
        moved = (t.overlays() or [{}])[0]
        check("move mode: the overlay is dragged with the real mouse and keeps its place",
              moved.get("anchor") == "free" and 100 <= moved.get("x", 0) - (tx - 70) <= 140,
              f"x {moved.get('x')} (was {tx - 70}), anchor {moved.get('anchor')}")
    # -- the big flash message
    ctl.loop.call(t.hud_flash, "Self-test message")
    time.sleep(0.8)
    sw, sh = ctl.screen
    px = screen_pixel(sw // 2, sh // 4 + 6)
    check("the big flash message shows in the middle of the screen", _close(px, (15, 118, 110), 50), f"pixel {px}")
    data = t.load()
    data["overlays"] = old_overlays
    ctl.loop.call(t.save, data)
    time.sleep(0.5)


def stage10_5_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup):
    """The Detector on the real computer: what it can read (programs, CPU, battery, idle
    time, the sound), then 8 detectors running at once with the real F11, each one fired
    for real: a pixel turns green, a window title, the stopwatch event, a key combo, the
    clipboard, a new file, a running program, a beep."""
    import os
    import shutil
    import tempfile
    import winsound
    from core import sound
    from webapp.detectorenv import DetectorEnv

    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    def fired(name):
        rows = js(window, "[...document.querySelectorAll('[data-page=\"detector\"] .det-log .log-row.fired')].map(e => e.textContent)") or []
        return [r for r in rows if f"  {name}" in r]

    def wait_fired(name, timeout, before=0):
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            if len(fired(name)) > before:
                return True
            time.sleep(0.1)
        return False

    # -- what it can read on this computer
    env = DetectorEnv(ctl, threading.Event())
    exe = os.path.basename(sys.executable).lower()
    try:
        idle = env.idle_seconds()
        env.cpu_percent()
        env.online()
        time.sleep(1.0)
        cpu = env.cpu_percent()
        procs = env.process_names()
        battery = env.battery()
        time.sleep(1.5)
        online = env.online()
        check("Detector: it reads the computer (idle time, CPU, programs, battery, internet)",
              0 <= idle < 7200 and 0 <= cpu <= 100 and exe in procs and (battery is None or 0 <= battery[0] <= 100),
              f"idle {idle:.1f} s | CPU {cpu:.0f}% | {len(procs)} programs, {exe} {'found' if exe in procs else 'NOT found'} | "
              f"battery {battery if battery else 'none (a desktop PC)'} | internet {'yes' if online else 'no'}")
    except Exception:
        check("Detector: it reads the computer", False, traceback.format_exc()[-400:])

    # -- the computer's sound (Windows' own meter, no library)
    try:
        meter = sound.OutputMeter()
        quiet = max(meter.peak() for _ in range(5))
        beep = threading.Thread(target=winsound.Beep, args=(880, 700))
        beep.start()
        peaks = []
        end = time.perf_counter() + 1.0
        while time.perf_counter() < end:
            peaks.append(meter.peak())
            time.sleep(0.02)
        beep.join()
        meter.close()
        check("Detector: it hears the computer's sound (a beep; no extra library)", max(peaks) > 0.01,
              f"loudest {max(peaks) * 100:.1f}% (before: {quiet * 100:.1f}%) - this needs the sound on (not muted)", warn=True)
    except Exception:
        check("Detector: the computer's sound level can be read", False, traceback.format_exc()[-400:])

    # -- a recorded sound is found again (needs: pip install soundcard)
    problem = []

    def load():
        try:
            sound._soundcard()
        except Exception as exc:
            problem.append(str(exc))
    loader = threading.Thread(target=load)
    loader.start()
    loader.join()
    if problem == [sound.NEEDS_SOUNDCARD]:
        info("Detector: recorded sounds and the microphone", "skipped: the soundcard library is not installed (pip install soundcard)")
    elif problem:
        check("Detector: the sound library starts (on a new thread, like in the app)", False, problem[0])
    else:
        def tune():
            winsound.Beep(1200, 250)
            winsound.Beep(700, 250)
        try:
            later = threading.Timer(0.4, tune)
            later.start()
            clip = sound.record_clip(1.6)
            later.join()
            same = other = 0.0
            if len(clip) > sound.FRAME * 4:
                lis = sound.Listener(clip)
                time.sleep(0.6)
                lis.best_since_last()
                tune()
                time.sleep(0.4)
                same = lis.best_since_last()
                time.sleep(0.8)
                lis.best_since_last()
                winsound.Beep(400, 500)
                time.sleep(0.4)
                other = lis.best_since_last()
                lis.close()
            check("Detector: a recorded sound is found again (and a different one is not)",
                  len(clip) > sound.FRAME * 4 and same >= 0.8 and other < 0.8,
                  f"recorded {len(clip) / sound.RATE:.2f} s | the same sound {same * 100:.0f}% | another sound {other * 100:.0f}%", warn=True)
        except Exception:
            check("Detector: recording a sound", False, traceback.format_exc()[-400:], warn=True)

    # -- 8 detectors at once, started with the real F11
    folder = tempfile.mkdtemp(prefix="bat_selftest_")
    px, py = target.point(0.25, 0.45)
    silent = lambda: [{"type": "notify", "text": "{rule}", "sound": "None", "flash": "no"}]  # noqa: E731
    rules = [
        {"name": "ST pixel", "on": True, "cooldown": "0", "trigger": {"type": "pixel", "point": [px, py], "color": "#33CC66",
         "mode": "is this color", "tolerance": 30},
         "actions": [{"type": "click", "where": "where it was found", "button": "left", "move": "teleport"},
                     {"type": "key", "key": "x", "hold": "30"}]},
        {"name": "ST window", "on": True, "trigger": {"type": "window", "title": "SELFTEST-DET", "mode": "opens"},
         "actions": [{"type": "stopwatch", "do": "start"}]},
        {"name": "ST app event", "on": True, "trigger": {"type": "app", "event": "the stopwatch starts", "tool": "any"}, "actions": silent()},
        {"name": "ST key", "on": True, "trigger": {"type": "key", "key": "ctrl+shift+f12"},
         "actions": [{"type": "wait", "ms": "300"}, {"type": "type", "text": "ok"}]},
        {"name": "ST clipboard", "on": True, "trigger": {"type": "clipboard", "contains": "BAT-SELFTEST"}, "actions": silent()},
        {"name": "ST file", "on": True, "trigger": {"type": "file", "folder": folder, "pattern": "*.txt", "mode": "appears"}, "actions": silent()},
        {"name": "ST program", "on": True, "trigger": {"type": "process", "name": exe, "mode": "starts"}, "actions": silent()},
        {"name": "ST sound", "on": True, "cooldown": "0", "trigger": {"type": "loud", "level": 3, "for_ms": 0}, "actions": silent()},
    ]
    old_clip = None
    try:
        from core.winutil import get_clipboard
        old_clip = get_clipboard()
    except Exception:
        pass
    sw = ctl.timing
    if sw.sw_running:
        ctl.loop.call(sw.sw_toggle)
    ctl.loop.call(sw.sw_reset)
    try:
        setup("detector", {"rules": rules})
        js(window, "document.querySelector('[data-page=\"detector\"] .det-log').replaceChildren()")
        shot("detector")
        focus_target()
        c0, t0 = time.process_time(), time.perf_counter()
        tap(keyboard.Key.f11)
        running = wait_js(window, "bat.tools.detector.running", 3)
        check("F11 starts the Detector (real key), with 8 detectors", running and status("detector").startswith("Watching 8"),
              status("detector"))
        if not running:
            return
        check("Detector: a program that is running (python) is seen at the start", wait_fired("ST program", 4),
              f"looked for {exe}")
        time.sleep(max(0.0, 2.5 - (time.perf_counter() - t0)))
        cpu = (time.process_time() - c0) / (time.perf_counter() - t0) * 100
        check("Detector: CPU while 8 detectors watch", cpu < 20, f"{cpu:.1f}% of one core (the whole app)", warn=True)

        # a pixel turns green: click there and press X
        mark = target.mark()
        target.send("color #33CC66")
        ok = wait_fired("ST pixel", 3)
        time.sleep(0.5)
        downs = [d for d in target.since(mark, "down") if abs(d["x"] - px) <= 2 and abs(d["y"] - py) <= 2]
        keys = [key_of(e) for e in target.since(mark, "key")]
        check("Detector: a pixel turns green -> it clicks there and presses X", ok and len(downs) == 1 and keys == ["x"],
              f"fired {ok} | clicks on the spot {len(downs)} | keys {keys} | color there now {_pixel_text(px, py)}")
        # a window title -> start the stopwatch -> the app event
        target.send("title SELFTEST-DET window")
        ok = wait_fired("ST window", 3)
        ok2 = wait_fired("ST app event", 2)
        check("Detector: a window title appears -> the stopwatch starts -> 'the stopwatch starts' fires too",
              ok and ok2 and sw.sw_running, f"window {ok} | stopwatch running {sw.sw_running} | app event {ok2}")
        # a key combo from any window -> wait, then type "ok"
        focus_target()
        target.clear()
        mark = target.mark()
        kb.press(keyboard.Key.ctrl)
        kb.press(keyboard.Key.shift)
        time.sleep(0.03)
        tap(keyboard.Key.f12)
        time.sleep(0.03)
        kb.release(keyboard.Key.shift)
        kb.release(keyboard.Key.ctrl)
        ok = wait_fired("ST key", 2)
        time.sleep(0.8)
        text = target.text()
        check("Detector: Ctrl+Shift+F12 (real keys) -> waits, then types ok", ok and text == "ok", f"fired {ok} | typed {text!r}")
        # the clipboard, a new file
        try:
            ctl.clipboard(f"BAT-SELFTEST {time.time():.0f}")
            ok = wait_fired("ST clipboard", 3)
        except Exception as exc:
            ok = f"could not copy: {exc}"
        check("Detector: something is copied (with BAT-SELFTEST in it)", ok is True, "" if ok is True else str(ok))
        with open(os.path.join(folder, "new file.txt"), "w") as f:
            f.write("x")
        check("Detector: a new file in a folder", wait_fired("ST file", 3))
        # a beep
        before = len(fired("ST sound"))
        threading.Thread(target=winsound.Beep, args=(1000, 500), daemon=True).start()
        ok = wait_fired("ST sound", 2.5, before)
        check("Detector: the computer plays a sound (a beep) -> it fires", ok,
              "" if ok else "no beep was heard (is the sound muted? another sound playing all the time?)", warn=True)
        shot("detector_running")
        # stop with F11
        tap(keyboard.Key.f11)
        stopped = wait_js(window, "!bat.tools.detector.running", 3)
        check("F11 stops the Detector; the keyboard is no longer watched",
              stopped and getattr(ctl.hotkeys, "_observer", None) is None, status("detector"))
    finally:
        if js(window, "bat.tools.detector.running"):
            js(window, "bat.call('tool_stop', 'detector')")
        if sw.sw_running:
            ctl.loop.call(sw.sw_toggle)
        ctl.loop.call(sw.sw_reset)
        target.send("color #3366CC")
        target.send("title AutoKit self-test target")
        if old_clip:
            try:
                ctl.clipboard(old_clip)
            except Exception:
                pass
        shutil.rmtree(folder, ignore_errors=True)
        setup("detector", {"rules": []})
        time.sleep(0.5)


def stage11_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup):
    """Macros drive the Timing and Detector pages (real macro runs with F4), the Detector's
    checks inside a macro (real keys, a real beep, a real new file), and Settings > Hotkeys
    with real keys: AutoClicker moved to F12, and F12 starts it."""
    import os
    import shutil
    import tempfile
    import winsound

    def start(code, test=False):
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps({"code": code, "repeat": "Once", "test": test}) +
           ", true); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.6)
        tap(keyboard.Key.f4)
        return wait_js(window, "bat.tools.macro.running", 3)

    def finish(timeout=10):
        wait_js(window, "!bat.tools.macro.running", timeout)
        time.sleep(0.4)
        return js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)") or []

    def focus_target():                 # keys go to the target (F12 in the app's window would open its DevTools)
        focus_on(target, ms, mouse.Button.left)

    t = ctl.timing
    if t.sw_running:
        ctl.loop.call(t.sw_toggle)
    ctl.loop.call(t.sw_reset)
    focus_target()
    # -- the Timing page from a macro
    start("StopwatchStart()\nWait(500)\nStopwatchLap()\nStopwatchPause()\nLog(StopwatchTime())\nFlash(\"Macro flash\", 2000)")
    log = finish()
    time.sleep(0.4)
    sw, sh = ctl.screen
    px = screen_pixel(sw // 2, sh // 4 + 6)
    ms_ = t.sw_elapsed()
    check("a macro uses the stopwatch: start, a lap, pause (about 500 ms)", not t.sw_running and len(t.laps) == 1 and 480 <= ms_ <= 700
          and log[:1] == [str(round(ms_))], f"{ms_:.0f} ms | laps {len(t.laps)} | log {log}")
    check("... and Flash(...) shows the big message", _close(px, (15, 118, 110), 50), f"pixel {px}")
    ctl.loop.call(t.sw_reset)
    start("TimerStart(1s)\nLog(WaitForTimer(5s))")
    log = finish()
    check("TimerStart(1s) + WaitForTimer: the macro goes on when the timer ends", log == ["true"], f"{log} | {status('macro')}")
    ctl.loop.call(t.timer_reset)

    # -- the computer, from a macro
    exe = os.path.basename(sys.executable)
    start(f'Log(IdleTime() < 60000, ProgramRunning("{exe}"), CPU() >= 0, Battery(), Online())')
    log = finish()
    check("IdleTime, ProgramRunning, CPU, Battery and Online in a macro", log[:1] and log[0].startswith("true true true"),
          f"{log} | {status('macro')}")
    # real keys: WaitForKey and IsKeyDown
    focus_target()
    started = start('Log(WaitForKey("F12", 5s))\nLog(IsKeyDown("Shift"))')
    time.sleep(0.5)
    kb.press(keyboard.Key.shift)
    time.sleep(0.1)
    tap(keyboard.Key.f12)
    log = finish(6)
    kb.release(keyboard.Key.shift)
    check("WaitForKey(\"F12\") and IsKeyDown(\"Shift\") with the real keys", started and log == ["true", "true"], f"{log} | {status('macro')}")
    # a real beep: WaitForSound
    started = start("Log(WaitForSound(3, 5s), SoundLevel() >= 0)")
    time.sleep(0.6)
    winsound.Beep(1000, 500)
    log = finish(6)
    check("WaitForSound hears a beep (no extra library)", started and log[:1] == ["true true"], f"{log} | {status('macro')}"
          " - this needs the sound on", warn=True)
    # a new file
    folder = tempfile.mkdtemp(prefix="bat_selftest_")
    try:
        started = start(f'Log(WaitForFile("{folder.replace(chr(92), "/")}", "*.txt", 5s))')
        time.sleep(0.8)
        with open(os.path.join(folder, "report.txt"), "w") as f:
            f.write("x")
        log = finish(7)
        check("WaitForFile: a new file in a folder", log == ["report.txt"], f"{log} | {status('macro')}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    # the Detector from a macro
    setup("detector", {"rules": [{"id": "st11", "name": "ST11 every", "on": False, "trigger": {"type": "every", "minutes": 60},
                                  "actions": [{"type": "notify", "sound": "None", "flash": "no"}]}]})
    start('DetectorOn("ST11 every")\nDetectorStart()\nWait(500)\nLog(DetectorFired())\nDetectorStop()')
    log = finish()
    det_on = js(window, "bat.pages.detector.rules[0].on")
    check("DetectorOn + DetectorStart + DetectorStop from a macro", log == ["0"] and det_on and not js(window, "bat.tools.detector.running"),
          f"{log} | switch on: {det_on} | {status('macro')}")
    setup("detector", {"rules": []})

    # -- Settings > Hotkeys with the real keyboard: AutoClicker on F12
    try:
        js(window, "bat.show('settings')")
        time.sleep(0.5)
        js(window, "document.querySelector('.hk-row[data-name=\"tool:autoclicker\"] .hk-key').click()")
        time.sleep(0.2)
        focus_target()
        tap(keyboard.Key.f12)
        moved = wait_js(window, "document.querySelector('.hk-row[data-name=\"tool:autoclicker\"] .hk-key').textContent.trim() === 'F12'", 3)
        shot("hotkeys")
        check("Settings > Hotkeys: click AutoClicker's key, press F12 (real key)", moved,
              js(window, "document.querySelector('.hk-row[data-name=\"tool:autoclicker\"] .hk-key').textContent"))
        spot = list(target.point(0.35, 0.6))
        setup("autoclicker", {"position": "Fixed spot", "spot": spot, "interval": ["0", "0", "0", "100"], "type": "Single", "gap": "15",
                              "hold": "0", "mode": "Toggle", "offset": "0", "button": "Left",
                              "rules": {"mode": "Number of times", "count": "3", "minutes": "0", "delay": "0"},
                              "burst": {"on": False, "clicks": "10", "pause": "500"}})
        js(window, "bat.show('settings')")
        focus_target()
        mark = target.mark()
        tap(keyboard.Key.f12)
        done = wait_js(window, "bat.tools.autoclicker.running", 2) and wait_js(window, "!bat.tools.autoclicker.running", 5)
        time.sleep(0.3)
        downs = [d for d in target.since(mark, "down") if abs(d["x"] - spot[0]) <= 2 and abs(d["y"] - spot[1]) <= 2]
        check("... now F12 starts the AutoClicker (3 clicks on the target)", done and len(downs) == 3, f"{status('autoclicker')} | {len(downs)} clicks")
        mark = target.mark()
        tap(keyboard.Key.f6)
        time.sleep(0.8)
        check("... and F6 does nothing any more", not js(window, "bat.tools.autoclicker.running") and not target.since(mark, "down"))
    finally:
        r = ctl.loop.call(ctl.hotkey_set, "tool:autoclicker", "f6")
        if not r.get("ok"):
            info("hotkeys", f"could not put F6 back: {r.get('message')}")


def stage11_5_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup):
    """The tray icon (a real one: its window, a menu choice starts the AutoClicker), the
    stats of that run, and the macro language text (made from the code)."""
    import ctypes
    from webapp import tray
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    t = ctl.tray
    hwnd = u.FindWindowW("AutoKitTray", None)
    check("the tray icon is in the taskbar corner (its window answers)", t is not None and t.ok and hwnd and hwnd == t.hwnd,
          f"tray {'on' if t is not None and t.ok else 'off'} | window {hwnd}")
    if t is not None and t.ok:
        spot = list(target.point(0.3, 0.6))
        setup("autoclicker", {"position": "Fixed spot", "spot": spot, "interval": ["0", "0", "0", "80"], "type": "Single",
                              "hold": "0", "mode": "Toggle", "offset": "0", "button": "Left",
                              "rules": {"mode": "Number of times", "count": "4", "minutes": "0", "delay": "0"},
                              "burst": {"on": False, "clicks": "10", "pause": "500"}})
        index = next(i for i, x in enumerate(tray_tools()) if x == "autoclicker")
        mark = target.mark()
        u.PostMessageW(ctypes.c_void_p(t.hwnd), 0x0111, tray.ID_TOOL + index, 0)      # the menu's "Start AutoClicker"
        running = wait_js(window, "bat.tools.autoclicker.running", 2)
        tip = t._nid.szTip if t._nid is not None else ""
        done = wait_js(window, "!bat.tools.autoclicker.running", 5)
        time.sleep(0.3)
        downs = [d for d in target.since(mark, "down") if abs(d["x"] - spot[0]) <= 2 and abs(d["y"] - spot[1]) <= 2]
        check("the tray menu's \"Start AutoClicker\" starts it (4 clicks on the target)", running and done and len(downs) == 4,
              f"{status('autoclicker')} | {len(downs)} clicks")
        check("... the tray's tooltip said it was running", "running: AutoClicker" in tip, tip)
        time.sleep(0.3)
        row = next((r for r in ctl.stats.state()["rows"] if r["tool"] == "autoclicker"), {})
        recent = (ctl.stats.state()["recent"] or [{}])[0]
        check("Home > Your stats counted that run (4 clicks) and Recent runs shows it",
              row.get("today", 0) >= 4 and recent.get("tool") == "autoclicker" and "4 clicks" in recent.get("text", ""),
              f"today {row.get('today')} clicks | recent: {recent.get('text')}")
    text = ctl.macro_reference_text()
    button = js(window, "!!document.querySelector('[data-page=\"macro\"] .code-card .lang, [data-page=\"macro\"] .lang')")
    check("the macro language for people and AI: made from the code, saved with the Macro page's Language .txt button",
          "== Detector ==" in text and "== Anti-AFK ==" in text and button, f"{len(text):,} characters | button {button}")


def stage12_tests(window, ctl):
    """AutoKit: the window's name and icon, and its own place on the taskbar (not Edge's)."""
    import ctypes
    from webapp import desktop
    hwnd = ctl.window_hwnd
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
    check("the window is called AutoKit", buf.value == "AutoKit", buf.value)
    app_id = desktop.taskbar_value(hwnd, "id")
    name = desktop.taskbar_value(hwnd, "relaunch_name")
    command = desktop.taskbar_value(hwnd, "relaunch_command") or ""
    check("the taskbar knows it as AutoKit (its own button, not Microsoft Edge's)", app_id == desktop.APP_ID and name == "AutoKit"
          and "main_web.py" in command, f"id {app_id} | name {name} | Pin to taskbar starts: {command}")
    u = ctypes.windll.user32
    u.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_uint,
                                      ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
    icon = ctypes.c_size_t(0)
    u.SendMessageTimeoutW(hwnd, 0x007F, 1, 0, 0x0002, 1000, ctypes.byref(icon))     # WM_GETICON, ICON_BIG
    page_icon = js(window, "!!document.querySelector('link[rel=icon]') && !!document.querySelector('.brand-mark svg')")
    check("the window has the AutoKit icon (the page's icon and the window's)", bool(icon.value) and page_icon,
          f"window icon {'set' if icon.value else 'missing'} | page icon {page_icon}")


def stage12_2_tests(window, ctl, target):
    """The themes, and "the whole screen" = every monitor (a real search on the real screens)."""
    from core import display, vision
    looks = {}
    for theme in ("midnight", "nord", "sand", "light", "dark"):
        js(window, f"bat.show('settings'); document.querySelector('.theme-tile[data-pick=\"{theme}\"]').click()")
        time.sleep(0.25)
        looks[theme] = js(window, "getComputedStyle(document.body).backgroundColor + ' ' + document.documentElement.dataset.theme")
    saved = ctl.settings.get("appearance.theme")
    colors = {v.rsplit(" ", 1)[0] for v in looks.values() if v}
    check("5 themes, each with its own colors (and the choice is saved)", len(colors) == 5 and saved == "dark", f"{looks} | saved {saved}")
    with vision.ScreenGrabber() as g:
        main, every = g.main_box(), g.virtual_box()
        monitors = len(g._sct.monitors) - 1
    info("screens", f"{monitors} screen(s) | main {main} | all of them {every}")
    js(window, "bat.call('set_setting', 'ui.whole_screen', 'all')")
    time.sleep(0.4)
    try:
        js(window, "bat.show('macro'); bat.pages.macro.apply({code: 'Log(SearchForColor(#3366CC))', repeat: 'Once', test: false}, true); "
                   "bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.5)
        js(window, "bat.call('tool_start', 'macro')")
        wait_js(window, "bat.tools.macro.running", 2)
        wait_js(window, "!bat.tools.macro.running", 8)
        time.sleep(0.3)
        log = js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)") or []
        x, y, w, h = target.rect
        found = log[:1] and "x" in log[0] and all(c.lstrip("-").isdigit() for c in log[0].split("x"))
        fx, fy = (int(c) for c in log[0].split("x")) if found else (0, 0)
        check("Settings > Screens > All screens: a search with no area looks at every screen (and finds the target)",
              display.WHOLE_SCREEN == "all" and found and x <= fx < x + w and y <= fy < y + h, f"{log} | target {target.rect}")
    finally:
        js(window, "bat.call('set_setting', 'ui.whole_screen', 'main')")
        time.sleep(0.3)


def _user32():
    import ctypes
    return ctypes.windll.user32


def _memory_mb() -> float:
    """The working set of this (Python) process in MB."""
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                           "PagefileUsage", "PeakPagefileUsage")]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(k32.GetCurrentProcess()), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / 1048576


def release_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup):
    """AutoKit V2, the release: every page and every example, the credit and the license,
    the pieces the .exe needs (its check, its helper process), more mouse buttons and keys,
    profiles, saved settings, the tray's Show and Stop, the tour, speed and memory."""
    import subprocess
    from core import paths
    user32 = _user32()

    def part(name, fn):
        try:
            bring_back()
            fn()
        except Exception:
            check(name, False, traceback.format_exc()[-700:])

    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    def spot_clicks(mark, spot, button=None):
        return [d for d in target.since(mark, "down") if abs(d["x"] - spot[0]) <= 2 and abs(d["y"] - spot[1]) <= 2
                and (button is None or d.get("b") == button)]

    def clicker(spot, **extra):
        data = {"position": "Fixed spot", "spot": list(spot), "interval": ["0", "0", "0", "80"], "type": "Single", "gap": "15",
                "hold": "0", "mode": "Toggle", "offset": "0", "button": "Left", "variation": "0",
                "rules": {"mode": "Number of times", "count": "3", "minutes": "0", "delay": "0"},
                "burst": {"on": False, "clicks": "10", "pause": "500"}}
        data.update(extra)
        setup("autoclicker", data)

    def run_tool(tid, timeout=8):
        """Start a tool from its page and wait for its end: True when it finished (a short run
        may be over before "running" could be seen, so its status line is watched)."""
        sel = json.dumps(f'[data-page="{tid}"].page .runbar .status span')
        js(window, f"document.querySelector({sel}).textContent = ''")
        js(window, f"bat.call('tool_start', '{tid}')")
        done = wait_js(window, f"!bat.tools.{tid}.running && /^(Finished|Stopped)/.test(document.querySelector({sel}).textContent)", timeout)
        time.sleep(0.3)
        return done and status(tid).startswith("Finished")

    # -- the credit and the license (Settings > About)
    def about():
        js(window, "bat.show('settings')")
        time.sleep(0.4)
        text = js(window, "(document.querySelector('[data-page=\"settings\"] .about-text') || {}).innerText || ''")
        check("Settings > About: AutoKit V2, made by " + paths.AUTHOR + ", the license, where your data is",
              f"AutoKit {paths.VERSION}" in text and f"Made by {paths.AUTHOR}" in text and paths.LICENSE_NAME in text
              and str(paths.data_dir()) in text, text.replace("\n", " | ")[:300])
        r1 = js(window, "bat.call('open_place', 'project')")
        got1 = getattr(ctl, "opened", None)
        r2 = js(window, "bat.call('open_place', 'C:/Windows')")
        check("... its link goes to the project page (and nothing else can be opened from the page)",
              (r1 or {}).get("ok") and got1 == paths.PROJECT_URL and not (r2 or {}).get("ok"), f"{got1} | {r2}")
        check("the sidebar shows the version", js(window, "document.getElementById('brand-version').textContent") == paths.VERSION)
    part("Settings > About", about)

    # -- every page opens, with no error
    def pages():
        ids = [t for t in (js(window, "bat.data.tools.filter(t => t.web).map(t => t.id)") or [])] + ["home", "settings"]
        bad = []
        for tid in ids:
            js(window, f"bat.show('{tid}')")
            time.sleep(0.3)
            ok = js(window, f"bat.current === '{tid}' && !!document.querySelector('[data-page=\"{tid}\"].page') "
                            f"&& !(bat.pages['{tid}'] instanceof PlaceholderPage)")
            if not ok:
                bad.append(tid)
        errors = js(window, "window.__pageErrors || []")
        check(f"every page opens ({len(ids)} pages), with no error inside the page", ids and not bad and not errors,
              f"{', '.join(ids)} | did not open: {bad} | errors: {str(errors)[:200]}")
    part("every page opens", pages)

    # -- the macro language: every command's example and every ready-made example is correct code
    def language():
        from core.macro.checker import check as check_code
        from core.macro.commands import COMMANDS
        from core.macro.examples import EXAMPLES
        errs = lambda code: [p.text for p in check_code(code, screen=tuple(ctl.screen)) if p.level == "error"]
        bad = [f"{c.name}: {errs(c.example)[0]}" for c in COMMANDS.values() if errs(c.example)]
        bad_ex = [f"{e['name']}: {errs(e['code'])[0]}" for e in EXAMPLES if errs(e["code"])]
        check(f"every macro command's example ({len(COMMANDS)}) and every ready-made example ({len(EXAMPLES)}) is correct code",
              not bad and not bad_ex and len(EXAMPLES) >= 8, "; ".join(bad + bad_ex)[:400])
    part("the macro language", language)

    # -- the Examples menu puts an example in the editor, and every example starts (test mode: no real input)
    def examples():
        js(window, "bat.show('macro'); bat.pages.macro.apply(Object.assign(bat.pages.macro.collect(), {code: '', repeat: 'Once', test: true}), true)")
        time.sleep(0.5)
        js(window, "document.querySelector('[data-page=\"macro\"].page .examples').click()")
        time.sleep(0.3)
        js(window, "document.querySelector('.examples-menu .im-row[data-i=\"0\"]').click()")
        first = js(window, "bat.data.macro_examples[0]")
        ok = wait_js(window, "bat.pages.macro.editor.value.trim() === bat.data.macro_examples[0].code.trim()", 3)
        clean = wait_js(window, "bat.pages.macro.problemsList.filter(p => p.level === 'error').length === 0", 3)
        check(f"Macro > Examples: one click puts \"{first['name']}\" in the editor, with no errors", ok and clean)
        names = js(window, "bat.data.macro_examples.map(e => e.name)") or []
        bad = []
        for i, name in enumerate(names):
            js(window, f"bat.pages.macro.apply(Object.assign(bat.pages.macro.collect(), {{code: bat.data.macro_examples[{i}].code, repeat: 'Once', test: true}}), true); "
                       "bat.pages.macro.logEl.replaceChildren()")
            time.sleep(0.35)
            js(window, "bat.call('tool_start', 'macro')")
            started = wait_js(window, "bat.tools.macro.running || /^(Finished|Ran)/.test(document.querySelector('[data-page=\"macro\"] .runbar .status span').textContent)", 3)
            time.sleep(1.2)
            text = status("macro")
            js(window, "bat.call('tool_stop', 'macro')")
            wait_js(window, "!bat.tools.macro.running", 3)
            if not started or text.startswith("Stopped:"):              # "Stopped: <the error>"
                bad.append(f"{name}: {text}")
        check(f"every example ({len(names)}) starts and runs in test mode without an error", names and not bad, "; ".join(bad)[:400])
        js(window, "bat.pages.macro.apply(Object.assign(bat.pages.macro.collect(), {code: '', test: false}), true)")
    part("the examples", examples)

    # -- more mouse buttons (AutoClicker), Esc for a tool, and fast clicking
    def buttons():
        spot = target.point(0.25, 0.55)
        clicker(spot, button="Right")
        mark = target.mark()
        done = run_tool("autoclicker")
        got = spot_clicks(mark, spot)
        check("AutoClicker with the right button: 3 right clicks on the spot", done and len(got) == 3 and all(d.get("b") == 3 for d in got),
              f"{status('autoclicker')} | buttons {[d.get('b') for d in got]}")
        clicker(spot, button="Middle", rules={"mode": "Number of times", "count": "2", "minutes": "0", "delay": "0"})
        mark = target.mark()
        done = run_tool("autoclicker")
        got = spot_clicks(mark, spot)
        check("AutoClicker with the middle button: 2 middle clicks", done and len(got) == 2 and all(d.get("b") == 2 for d in got),
              f"{status('autoclicker')} | buttons {[d.get('b') for d in got]}")
        # until stopped, then the real Esc
        clicker(spot, interval=["0", "0", "0", "50"], rules={"mode": "Until stopped", "count": "10", "minutes": "0", "delay": "0"})
        focus_target()
        mark = target.mark()
        tap(keyboard.Key.f6)
        on = wait_js(window, "bat.tools.autoclicker.running", 2)
        time.sleep(0.7)
        tap(keyboard.Key.esc)
        off = wait_js(window, "!bat.tools.autoclicker.running", 2)
        time.sleep(0.3)
        n1 = len(spot_clicks(mark, spot))
        time.sleep(0.5)
        n2 = len(spot_clicks(mark, spot))
        check("AutoClicker until stopped: F6 starts it, the real Esc stops it, and no click comes after", on and off and n1 >= 5 and n1 == n2,
              f"running {on}, stopped {off}, {n1} clicks, {n2 - n1} after Esc")
        # fast: 60 clicks 10 ms apart
        clicker(spot, interval=["0", "0", "0", "10"], rules={"mode": "Number of times", "count": "60", "minutes": "0", "delay": "0"})
        mark = target.mark()
        done = run_tool("autoclicker", 10)
        got = spot_clicks(mark, spot)
        span = (got[-1]["t"] - got[0]["t"]) if len(got) > 1 and "t" in got[0] else 0
        rate = (len(got) - 1) / span if span > 0 else 0
        check("fast clicking: 60 clicks 10 ms apart all arrive (at least 40 clicks a second)", done and len(got) == 60 and rate >= 40,
              f"{len(got)} clicks in {span:.2f} s = {rate:.0f} a second", warn=True)
    part("AutoClicker buttons", buttons)

    # -- AutoPress: two keys together (Shift + A types a capital A)
    def together():
        setup("autopress", {"keys": [{"key": "shift", "hold": "40", "wait": "20"}, {"key": "a", "hold": "40", "wait": "20"}], "together": True,
                            "interval": ["0", "0", "0", "100"], "mode": "Toggle", "type": "Single",
                            "rules": {"mode": "Number of times", "count": "1", "minutes": "0", "delay": "0"}})
        focus_target()
        target.clear()
        mark = target.mark()
        done = run_tool("autopress")
        keys = target.since(mark, "key")
        a = [e for e in keys if e.get("vk") == 65]
        shift_first = any(e.get("vk") == 16 for e in keys[:max(1, keys.index(a[0]) if a else 1)])
        check("AutoPress with two keys together: Shift + A types a capital letter", done and len(a) == 1 and shift_first
              and (a[0].get("ch") or "").upper() == (a[0].get("ch") or "x") and (a[0].get("ch") or "").isprintable() and (a[0].get("ch") or "") != "",
              f"{status('autopress')} | keys {[(e.get('vk'), e.get('ch')) for e in keys][:8]} | typed {target.text()!r}")
    part("AutoPress together", together)

    # -- a macro: right and middle click, and the mouse wheel
    def macro_mouse():
        x, y = target.point(0.7, 0.6)
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps(
            {"code": f"MoveMouse({x}x{y})\nRightClick()\nWait(100)\nMiddleClick()\nWait(100)\nScroll(-3)\nWait(200)", "repeat": "Once", "test": False})
           + ", true)")
        time.sleep(0.5)
        mark = target.mark()
        done = run_tool("macro")
        downs = [d.get("b") for d in target.since(mark, "down")]
        wheel = sum(e.get("d", 0) for e in target.since(mark, "wheel"))
        check("a macro: RightClick, MiddleClick and Scroll(-3) reach the window under the mouse", done and downs == [3, 2] and wheel < 0,
              f"{status('macro')} | buttons {downs} | wheel {wheel}")
    part("macro mouse", macro_mouse)

    # -- the macro language is fast
    def speed():
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps(
            {"code": "x = 0\nrepeat 20000:\n    x = x + 1\nend\nLog(x)", "repeat": "Once", "test": False}) + ", true); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.5)
        t0 = time.perf_counter()
        done = run_tool("macro", 30)
        took = time.perf_counter() - t0 - 0.3
        log = js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)") or []
        check("the macro language is fast: 20,000 loops in under 5 seconds", done and log[-1:] == ["20000"] and took < 5,
              f"{took:.2f} s | {log[-1:]}", warn=True)
    part("macro speed", speed)

    # -- profiles: save, find, load, delete (a real file in the data folder)
    def profiles():
        data = {"interval": ["0", "0", "1", "500"], "button": "Right", "type": "Double", "mode": "Toggle"}
        saved = js(window, "bat.call('profile_save', 'autoclicker', 'Self-test profile', " + json.dumps(data) + ")") or {}
        listed = js(window, "bat.call('profile_list', 'autoclicker')") or []
        loaded = js(window, "bat.call('profile_load', 'autoclicker', 'Self-test profile')") or {}
        folder = paths.data_dir() / "profiles"
        files = [f for f in folder.rglob("*") if f.is_file()] if folder.exists() else []
        left = js(window, "bat.call('profile_delete', 'autoclicker', 'Self-test profile')") or []
        check("Profiles: save, list, load (the same settings come back) and delete",
              saved.get("ok") and "Self-test profile" in listed and loaded.get("button") == "Right" and loaded.get("interval") == data["interval"]
              and files and "Self-test profile" not in left,
              f"saved {saved.get('ok')} | listed {listed} | loaded {loaded.get('button')} {loaded.get('interval')} | after delete {left}")
    part("profiles", profiles)

    # -- a setting is really saved in the settings file
    def settings_file():
        js(window, "bat.call('set_setting', 'appearance.accent', 'pink')")
        time.sleep(0.3)
        ctl.loop.call(ctl.settings.flush)
        try:
            on_disk = json.loads(Path(ctl.settings.path).read_text(encoding="utf-8")).get("appearance", {}).get("accent")
        finally:
            js(window, "bat.call('set_setting', 'appearance.accent', 'turquoise')")
        check("a changed setting is written to the settings file", on_disk == "pink", f"{ctl.settings.path}: accent {on_disk}")
    part("settings file", settings_file)

    # -- Settings > Hotkeys > Reset: F6 works again (real key)
    def reset():
        ctl.loop.call(ctl.hotkey_set, "tool:autoclicker", "f12")
        table = js(window, "bat.call('hotkeys_reset')") or {}
        time.sleep(0.4)
        spot = target.point(0.4, 0.5)
        clicker(spot, rules={"mode": "Number of times", "count": "2", "minutes": "0", "delay": "0"})
        js(window, "bat.show('home')")
        focus_target()
        sel = json.dumps('[data-page="autoclicker"].page .runbar .status span')
        js(window, f"document.querySelector({sel}).textContent = ''")
        mark = target.mark()
        tap(keyboard.Key.f6)
        done = wait_js(window, f"!bat.tools.autoclicker.running && /^Finished/.test(document.querySelector({sel}).textContent)", 6)
        time.sleep(0.3)
        got = spot_clicks(mark, spot)
        check("Settings > Hotkeys > Reset: AutoClicker is back on F6 (2 clicks with the real F6)", done and len(got) == 2,
              f"{status('autoclicker')} | {len(got)} clicks | {str(table)[:120]}")
    part("hotkeys reset", reset)

    # -- the tray: Stop everything, and Show AutoKit brings a minimized window back
    def tray_more():
        from webapp import tray
        t = ctl.tray
        if t is None or not t.ok:
            info("tray", "the tray icon is off: Stop everything and Show were not checked")
            return
        spot = target.point(0.6, 0.5)
        clicker(spot, interval=["0", "0", "0", "100"], rules={"mode": "Until stopped", "count": "10", "minutes": "0", "delay": "0"})
        js(window, "bat.call('tool_start', 'autoclicker')")
        on = wait_js(window, "bat.tools.autoclicker.running", 2)
        time.sleep(0.3)
        user32.PostMessageW(ctypes_ptr(t.hwnd), 0x0111, tray.ID_STOP, 0)
        off = wait_js(window, "!bat.tools.autoclicker.running", 3)
        check("the tray menu's \"Stop everything\" stops a running tool", on and off, f"running {on}, stopped {off}")
        hwnd = ctl.window_hwnd
        user32.ShowWindow(ctypes_ptr(hwnd), 6)                    # minimize
        time.sleep(0.6)
        small = bool(user32.IsIconic(ctypes_ptr(hwnd)))
        user32.PostMessageW(ctypes_ptr(t.hwnd), 0x0111, tray.ID_SHOW, 0)
        end = time.perf_counter() + 4
        while time.perf_counter() < end and user32.IsIconic(ctypes_ptr(hwnd)):
            time.sleep(0.05)
        back = not user32.IsIconic(ctypes_ptr(hwnd))
        check("the tray menu's \"Show AutoKit\" brings the minimized window back", small and back, f"minimized {small}, back {back}")
        time.sleep(0.5)
        drawn_again(window, "after the tray's Show")
    part("the tray", tray_more)

    # -- the tour: the real button, then the real Esc
    def tour():
        js(window, "bat.show('settings')")
        time.sleep(0.4)
        sel = '[data-page="settings"] .about-btns .btn'
        click_page(window, ms, mouse.Button.left, sel, block="center")
        visible = "(e => !!e && e.getClientRects().length > 0)(document.querySelector('.tour-box'))"
        shown = wait_js(window, visible, 3)
        shot("tour")
        time.sleep(0.3)
        tap(keyboard.Key.esc)
        gone = wait_js(window, "!" + visible, 3)
        check("Settings > About > Show the tour again (real click), and the real Esc ends it", shown and gone, f"shown {shown}, ended {gone}")
    part("the tour", tour)

    # -- the helper process (the .exe starts its helpers the same way) answers
    def helper():
        import threading
        from webapp import desktop
        got = threading.Event()
        hud = desktop.Hud(lambda ev: got.set() if ev.get("ev") == "pong" else None)
        started = hud.start()
        try:
            end = time.perf_counter() + 10
            while started and not got.is_set() and time.perf_counter() < end:
                hud.send({"op": "ping"})
                got.wait(0.5)
        finally:
            hud.stop()
        check("a helper process (screen overlays) starts and answers", started and got.is_set(), " ".join(desktop.child_command("webapp.hud")[1:]))
    part("the helper process", helper)

    # -- the check that "Build App.bat" runs on the .exe, here on the source files
    def selfcheck():
        out = Path(tempfile.gettempdir()) / "autokit_check.txt"
        try:
            r = subprocess.run([sys.executable, str(HERE / "main_web.py"), "--check", "--out", str(out)], cwd=str(HERE),
                               capture_output=True, timeout=90, creationflags=0x08000000 if sys.platform == "win32" else 0)
            text = out.read_text(encoding="utf-8") if out.exists() else (r.stdout + r.stderr).decode("utf-8", "replace")
        finally:
            out.unlink(missing_ok=True)
        check("the .exe's check (main_web.py --check): every part, every library, the helper and Edge are fine",
              "RESULT: ALL FINE" in text, "\n".join(l for l in text.splitlines() if l.startswith(("RESULT", "[FAIL]"))) or text[-300:])
    part("the .exe's check", selfcheck)

    # -- the files of the release are all there
    def files():
        need = ["README.md", "LICENSE.txt", "Guide.txt", "CHANGES.txt", "requirements.txt", "Build App.bat", "AutoKit_V2_App.spec",
                "setup_app.py", "Run AutoKit.bat", "Run SelfTest.bat", "webui/icon.ico"]
        missing = [n for n in need if not (HERE / n).exists()]
        check("the release files are there (README, LICENSE, the guide, the .exe build files)", not missing, f"missing: {missing}")
    part("the release files", files)

    # -- the taskbar id belongs to this copy only (an old, moved copy cannot take over its button)
    def own_id():
        from webapp import desktop
        here = desktop.app_id_for(str(HERE))
        other = desktop.app_id_for(str(HERE.parent / "another AutoKit copy"))
        now = desktop.taskbar_value(ctl.window_hwnd, "id")
        check("the taskbar id belongs to this copy of AutoKit only (old copies cannot take over its button)",
              now == desktop.APP_ID == here and here != other and here.startswith("AutoKit.App."), f"{now} | another copy: {other}")
    part("the taskbar id", own_id)

    # -- memory, and what the app's log says
    def memory():
        mb = _memory_mb()
        check("memory: the Python side uses less than 400 MB", 0 < mb < 400, f"{mb:.0f} MB", warn=True)
        log = Path(paths.data_dir()) / "logs" / "app.log"
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else []
        errors = [l for l in lines if " ERROR " in l]
        info("the app's log", f"{len(lines)} lines, {len(errors)} errors" + (": " + " || ".join(e[20:160] for e in errors[:3]) if errors else ""))
    part("memory", memory)


def v21_tests(window, ctl, kb, ms, keyboard, mouse, tap, target, status, setup):
    """Version 2.1 and 2.2: the important fixes (Esc while Shift is held, Space and the Start button,
    the cooldown, emoji, the smooth mouse) and the new things (macro blocks with a real drag,
    several macros with their own hotkeys, AFK mode, "only while this window is in front",
    the Test button, Share and Import, the games list, the chart on Home; the button for the
    sidebar, the big code, Windows' Share window, files that are double-clicked; V2.2.2: backups,
    what AutoKit opens is in front, AutoKit next to the clock, the name tags and the sounds)."""
    TITLE = "self-test target"

    def part(name, fn):
        if ONLY and name not in ONLY:
            return
        try:
            bring_back()
            fn()
        except Exception:
            check(name, False, traceback.format_exc()[-700:])

    def focus_target():
        focus_on(target, ms, mouse.Button.left)

    def keys_since(mark, name):
        return [e for e in target.since(mark, "key") if key_of(e) == name]

    def click_on(selector, fx=0.5, fy=0.5):
        return click_page(window, ms, mouse.Button.left, selector, fx, fy)

    def drag(a, b):
        ms.position = a
        time.sleep(0.15)
        ms.press(mouse.Button.left)
        for i in range(1, 16):
            ms.position = (a[0] + (b[0] - a[0]) * i // 15, a[1] + (b[1] - a[1]) * i // 15)
            time.sleep(0.02)
        time.sleep(0.15)
        ms.release(mouse.Button.left)
        time.sleep(0.4)

    times = lambda n: {"mode": "Number of times", "count": str(n), "minutes": "0", "delay": "0"}     # noqa: E731
    forever = {"mode": "Until stopped", "count": "10", "minutes": "0", "delay": "0"}
    code_now = lambda: js(window, "bat.pages.macro.editor.value")        # noqa: E731

    # -- Esc and the hotkeys while Shift is held down
    def held():
        setup("autopress", {"keys": [{"key": "x", "hold": "20", "wait": "20"}], "together": False, "type": "Single",
                            "interval": ["0", "0", "0", "80"], "mode": "Toggle", "rules": forever})
        focus_target()
        tap(keyboard.Key.f7)
        on = wait_js(window, "bat.tools.autopress.running", 2)
        time.sleep(0.3)
        kb.press(keyboard.Key.shift)
        time.sleep(0.15)
        tap(keyboard.Key.esc)
        off = wait_js(window, "!bat.tools.autopress.running", 2)
        kb.release(keyboard.Key.shift)
        check("Esc stops a tool while Shift is held down (real keys)", on and off, f"running {on}, stopped {off}")
        if not off:
            js(window, "bat.call('emergency_stop')")
        focus_target()
        kb.press(keyboard.Key.shift)
        time.sleep(0.1)
        tap(keyboard.Key.f7)
        on = wait_js(window, "bat.tools.autopress.running", 2)
        kb.release(keyboard.Key.shift)
        time.sleep(0.2)
        kb.press(keyboard.Key.ctrl)
        time.sleep(0.1)
        tap(keyboard.Key.f7)
        off = wait_js(window, "!bat.tools.autopress.running", 2)
        kb.release(keyboard.Key.ctrl)
        check("F7 starts AutoPress while Shift is held down, and stops it while Ctrl is", on and off, f"running {on}, stopped {off}")
        if not off:
            js(window, "bat.call('emergency_stop')")
    part("hotkeys while a key is held", held)

    # -- a tool that presses Space, started with its Start button, does not stop itself
    def own_space():
        setup("autopress", {"keys": [{"key": "space", "hold": "20", "wait": "20"}], "together": False, "type": "Single",
                            "interval": ["0", "0", "0", "120"], "mode": "Toggle", "rules": times(5)})
        click_on('[data-page="autopress"] .runbar .btn-big')
        done = wait_js(window, "!bat.tools.autopress.running && /^(Finished|Stopped)/.test(document.querySelector("
                               "'[data-page=\"autopress\"].page .runbar .status span').textContent)", 6)
        text = status("autopress")
        check("AutoPress with Space, started by a real click on Start: it does not press its own Stop button",
              done and text.startswith("Finished") and "5" in text, text)
    part("Space and the Start button", own_space)

    # -- an emoji, typed for real
    def emoji():
        js(window, "bat.show('macro'); bat.pages.macro.apply(" + json.dumps({"code": 'Type("Hi \U0001F600")', "repeat": "Once", "test": False}) + ", true)")
        time.sleep(0.6)
        focus_target()
        target.clear()
        tap(keyboard.Key.f4)
        wait_js(window, "bat.tools.macro.running", 2)
        wait_js(window, "!bat.tools.macro.running", 4)
        time.sleep(0.3)
        got = target.text().encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        check("Type(\"Hi \U0001F600\") types the emoji", got == "Hi \U0001F600", ascii(got), warn=True)
    part("emoji", emoji)

    # -- the Detector: a color that comes back during the cooldown, and "only while this window is in front"
    def detector():
        x, y, w, h = target.rect                # (not the top: its pattern has a green of its own)
        rule = {"name": "ST21 color", "on": True, "cooldown": "1.5", "repeat": "once when it starts", "max_times": "0", "only": "",
                "trigger": {"type": "color", "color": "#33CC66", "area": [x, y + 80, x + w, y + h - 60], "tolerance": 8},
                "actions": [{"type": "key", "key": "x", "hold": "20"}]}
        setup("detector", {"rules": [rule]})
        focus_target()
        mark = target.mark()
        tap(keyboard.Key.f11)
        on = wait_js(window, "bat.tools.detector.running", 3)
        time.sleep(0.5)
        target.send("color #33CC66")
        time.sleep(0.8)
        first = len(keys_since(mark, "x"))
        target.send("color #3366CC")             # away ...
        time.sleep(0.35)
        target.send("color #33CC66")             # ... and back while it still cools down
        time.sleep(2.2)
        both = len(keys_since(mark, "x"))
        check("Detector: a color that comes back during the cooldown is not missed", on and first == 1 and both == 2,
              f"first {first}, then {both} (1, then 2 is right) | {status('detector')}")
        # a change while it runs, and "only while this window is in front"
        target.send("color #3366CC")
        time.sleep(0.6)
        setup("detector", {"rules": [dict(rule, only=TITLE, cooldown="0")]})
        click_on('[data-page="detector"].page h1')              # AutoKit itself is in front now
        mark = target.mark()
        target.send("color #33CC66")
        time.sleep(1.0)
        quiet = len(keys_since(mark, "x"))
        seen = len(js(window, "[...document.querySelectorAll('[data-page=\"detector\"] .det-log .log-row.fired')].map(e => e.textContent)") or [])
        target.send("color #3366CC")
        focus_target()
        time.sleep(0.6)
        mark = target.mark()
        target.send("color #33CC66")
        time.sleep(1.0)
        now = len(keys_since(mark, "x"))
        check("Detector: \"Only while this window is in front\" (changed while it runs)", quiet == 0 and now == 1,
              f"another window in front: {quiet} keys; the target in front: {now} keys | fired {seen} times before")
        tap(keyboard.Key.f11)
        wait_js(window, "!bat.tools.detector.running", 3)
        # the Test button: AutoKit steps aside, looks, and answers
        js(window, "bat.pages.detector.open = bat.pages.detector.rules[0].id; bat.pages.detector.render()")
        time.sleep(0.3)
        js(window, "document.querySelector('[data-page=\"detector\"] .det-test button').click()")
        sel = "document.querySelector('[data-page=\"detector\"] .det-test-text').textContent"
        ok = wait_js(window, sel + ".includes('would fire now')", 8)
        time.sleep(2.6)
        check("Detector > Test: it says what it sees right now (the green target)", ok and not _user32().IsIconic(ctypes_ptr(ctl.window_hwnd)),
              js(window, sel))
        target.send("color #3366CC")
        setup("detector", {"rules": []})
    part("the Detector in 2.1", detector)

    # -- Screen Finder: the smooth mouse, with Windows' own pointer speed-up
    def smooth():
        if not js(window, "bat.data.finder_libs"):
            return info("Smooth mouse", "skipped: opencv-python, numpy and mss are not installed")
        x, y, w, h = target.rect
        good, text = 0, []
        for i, start in enumerate(((x - 420, y - 260), (x - 90, y + 40), (x + w // 2, y - 330))):
            setup("screenfinder", {"mode": "A pixel color", "color": "#3366CC", "tolerance": "8", "area_mode": "Custom area",
                                   "area": [str(x), str(y), str(x + w), str(y + h - 30)], "gap": "100", "minimize": True, "stop_after": True,
                                   "actions": [{"kind": "Left click on spot", "value": ""}], "move_mode": "Smooth",
                                   "speed": ("1500", "3000", "9000")[i], "hold": "0"})
            ms.position = (max(5, start[0]), max(5, start[1]))
            time.sleep(0.3)
            mark = target.mark()
            tap(keyboard.Key.f3)
            wait_js(window, "bat.tools.screenfinder.running", 2)
            wait_js(window, "!bat.tools.screenfinder.running", 10)
            time.sleep(0.5)
            downs = target.since(mark, "down")
            good += status("screenfinder").startswith("Finished") and len(downs) == 1
            text.append(f"{status('screenfinder')[:60]} ({len(downs)} clicks)")
        check("Screen Finder > Smooth: it reaches the target at 1500, 3000 and 9000 pixels a second", good == 3, " | ".join(text))
    part("the smooth mouse", smooth)

    # -- macro blocks, with the real mouse
    def blocks():
        js(window, "bat.show('macro'); bat.pages.macro.apply({code: '', repeat: 'Once', test: false}, true); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.4)
        click_on('.macro-view button[data-v="Blocks"]')
        opened = wait_js(window, "!document.querySelector('.bk-wrap').hidden", 2)
        item = lambda name: js(window, "(n => { const e = [...document.querySelectorAll('.bk-item')].find(x => x.textContent === n); "      # noqa: E731
                                       "e.id = 'st21'; document.querySelectorAll('#st21').forEach(x => { if (x !== e) x.removeAttribute('id'); }); "
                                       f"e.scrollIntoView({{block: 'center'}}); return true; }})({json.dumps(name)})")
        item("Write in the log")
        click_on("#st21")
        one = code_now()
        item("Repeat")
        time.sleep(0.2)
        a, space = screen_point(window, "#st21"), screen_point(window, ".bk-space", 0.3, 0.7)
        drag(a, space)
        two = code_now()
        a, hole = screen_point(window, ".bk-tree > .bk .bk-say"), screen_point(window, ".bk-empty", 0.5, 0.5)
        if a and hole:
            drag(a, hole)
        three = code_now()
        check("Macro blocks: a real click adds a block, a real drag adds one, a real drag puts one into the other",
              opened and one == 'Log("Hello")' and two == 'Log("Hello")\nrepeat 10:\nend' and three == 'repeat 10:\n    Log("Hello")\nend',
              f"{one!r} -> {two!r} -> {three!r}")
        shot("blocks")
        time.sleep(0.6)
        focus_target()
        tap(keyboard.Key.f4)
        wait_js(window, "bat.tools.macro.running", 2)
        wait_js(window, "!bat.tools.macro.running", 5)
        time.sleep(0.4)
        log = js(window, "[...document.querySelectorAll('[data-page=\"macro\"] .panel.log .log-row:not(.sep)')].map(r => r.lastChild.textContent)") or []
        check("... F4 runs the blocks (Hello, 10 times)", log == ["Hello"] * 10, f"{len(log)} lines | {status('macro')}")
        click_on('.macro-view button[data-v="Code"]')
        check("... and Code shows the same macro", code_now() == three and not js(window, "document.querySelector('.editor').hidden"), repr(code_now()))
    part("macro blocks", blocks)

    # -- several macros: each one has its own hotkey
    def tabs():
        first = js(window, "bat.pages.macro.macros.current")
        js(window, "bat.pages.macro.newMacro('Log(\"second macro\")', 'Self-test 2')")
        wait_js(window, "bat.pages.macro.macros.list.length === 2", 3)
        second = js(window, "bat.pages.macro.macros.current")
        r = ctl.loop.call(ctl.hotkey_set, f"macro:{second}", "ctrl+f12")
        js(window, f"bat.pages.macro.openMacro({json.dumps(first)}); bat.pages.macro.logEl.replaceChildren()")
        time.sleep(0.6)
        focus_target()
        kb.press(keyboard.Key.ctrl)
        time.sleep(0.05)
        tap(keyboard.Key.f12)
        kb.release(keyboard.Key.ctrl)
        ok = wait_js(window, "document.querySelector('[data-page=\"macro\"] .panel.log').textContent.includes('second macro')", 4)
        names = js(window, "bat.pages.macro.macros.list.map(m => m.name)")
        check("Several macros: Ctrl+F12 (its own hotkey) runs the second macro while the first one is open", r.get("ok") and ok, f"{names} | {r}")
        js(window, f"bat.call('macro_delete', {json.dumps(second)}).then(r => {{ bat.pages.macro.macros = r.macros; bat.pages.macro.renderTabs(); }})")
        time.sleep(0.5)
        check("... after Delete its hotkey is free again", ctl.reserved_owner("ctrl+f12") is None, str(ctl.reserved_owner("ctrl+f12")))
    part("several macros", tabs)

    # -- AFK mode: only while the chosen window is in front
    def afk():
        setup("autopress", {"keys": [{"key": "x", "hold": "20", "wait": "20"}], "together": False, "type": "Single", "interval": ["0", "0", "0", "100"],
                            "mode": "Toggle", "rules": forever, "afk": {"on": True, "window": TITLE, "awake": True, "tell": False}})
        focus_target()
        mark = target.mark()
        tap(keyboard.Key.f7)
        wait_js(window, "bat.tools.autopress.running", 2)
        time.sleep(1.0)
        n1 = len(keys_since(mark, "x"))
        click_on('[data-page="autopress"].page h1')                  # AutoKit is in front: it waits
        time.sleep(0.3)
        mark = target.mark()
        time.sleep(1.2)
        n2, text = len(keys_since(mark, "x")), status("autopress")
        focus_target()
        mark = target.mark()
        time.sleep(1.0)
        n3 = len(keys_since(mark, "x"))
        tap(keyboard.Key.esc)
        off = wait_js(window, "!bat.tools.autopress.running", 2)
        check("AFK mode: it works only while the chosen window is in front, and waits meanwhile", n1 >= 4 and n2 == 0 and n3 >= 4 and off,
              f"in front: {n1} keys | behind: {n2} ({text}) | in front again: {n3} | stopped {off}")
        setup("autopress", {"afk": {"on": False, "window": "", "awake": True, "tell": True}})
    part("AFK mode", afk)

    # -- how long YOU were away: AutoKit's own keys do not count
    def own_input():
        from core.activity import Activity
        act = Activity(ctl.hotkeys)
        setup("autopress", {"keys": [{"key": "x", "hold": "20", "wait": "20"}], "together": False, "type": "Single", "interval": ["0", "0", "0", "100"],
                            "mode": "Toggle", "rules": times(20)})
        focus_target()
        act.idle()
        tap(keyboard.Key.f7)
        wait_js(window, "bat.tools.autopress.running", 2)
        time.sleep(1.6)
        mine, every = act.idle(), act.idle_for_windows()
        wait_js(window, "!bat.tools.autopress.running", 5)
        check("\"You are away\" does not count AutoKit's own keys", mine >= 1.2 and every < 0.6,
              f"you: {mine:.1f} s without input | for Windows: {every:.1f} s")
    part("your own input", own_input)

    # -- a game on the list: no tool starts while it is in front
    def games():
        js(window, "bat.call('games_set', ['AutoKit self-test target'])")
        setup("autopress", {"keys": [{"key": "x", "hold": "20", "wait": "20"}], "rules": times(3)})
        time.sleep(0.3)
        focus_target()
        mark = target.mark()
        tap(keyboard.Key.f7)
        time.sleep(0.8)
        n = len(keys_since(mark, "x"))
        started = js(window, "bat.tools.autopress.running")
        js(window, "bat.call('games_set', [])")
        time.sleep(0.2)
        tap(keyboard.Key.f7)
        wait_js(window, "bat.tools.autopress.running", 2)
        wait_js(window, "!bat.tools.autopress.running", 4)
        time.sleep(0.3)
        check("Games where AutoKit stays off: nothing starts while one is in front; without the list it does",
              n == 0 and not started and len(keys_since(mark, "x")) == 3, f"on the list: {n} keys | off the list: {len(keys_since(mark, 'x'))} keys")
    part("the games list", games)

    # -- Share and Import, the chart
    def share():
        data = {"code": 'Press("win+r")\nLog("shared")', "repeat": "Loop", "count": "3"}
        r = js(window, "bat.call('profile_share', 'macro', 'Self-test share', " + json.dumps(data) + ")") or {}
        look = js(window, "bat.call('share_look', " + json.dumps(r.get("text", "")) + ")") or {}
        back = js(window, "bat.call('share_add', " + json.dumps(r.get("text", "")) + ")") or {}
        loaded = js(window, "bat.call('profile_load', 'macro', " + json.dumps(back.get("name", "")) + ")") or {}
        js(window, "bat.call('profile_delete', 'macro', " + json.dumps(back.get("name", "")) + ")")
        check("Share and Import: one file, what it can do is told first, and the same macro comes back",
              r.get("ok") and r.get("filename") == "Self-test share.akm" and any("Windows key" in w for w in look.get("warn", []))
              and loaded.get("code") == data["code"], f"{r.get('inside')} | {look.get('does')} | {look.get('warn')}")
        js(window, "bat.show('home')")
        time.sleep(0.4)
        bar = js(window, "(() => { const c = document.querySelector('.dc-col:last-child i'); return c ? c.getBoundingClientRect().height : 0 })()")
        check("Home > The last 31 days: today has its column", bar and bar >= 1.5, f"{bar} pixels | {js(window, 'bat.pages.home.chart.sum.textContent')}")
        shot("home_chart")
    part("Share, Import and the chart", share)

    # -- the button at the top left: only the icons, or the names too, and it glides there
    def sidebar():
        wide = lambda: js(window, "Math.round(document.getElementById('sidebar').getBoundingClientRect().width)")        # noqa: E731
        js(window, "bat.data.sidebar = 'names'; bat.applyNav(); 0")
        time.sleep(0.6)
        js(window, "window.__wide = []; window.__wideEnd = false; (function tick(t) { __wide.push([t, document.getElementById('sidebar').getBoundingClientRect().width]);"
                   " if (!__wideEnd && __wide.length < 5000) requestAnimationFrame(tick); })(performance.now()); 0")
        before = wide()
        click_on("#nav-size")
        time.sleep(0.3)
        small = wide()
        shot("only_icons")
        click_on("#nav-size")
        time.sleep(0.3)
        again = wide()
        rows = js(window, "window.__wideEnd = true; window.__wide") or []
        check("the button at the top left: only the icons, and the names again (real clicks)", before > 200 and small < 80 and again == before, f"{before} -> {small} -> {again} px")
        gaps = [b[0] - a[0] for a, b in zip(rows, rows[1:]) if small < b[1] < before]
        if js(window, "matchMedia('(prefers-reduced-motion: reduce)').matches"):
            info("... without an animation", "Windows is set to show none (Settings > Accessibility > Visual effects)")
        else:
            check("... and it glides there smoothly", len(gaps) >= 8 and max(gaps) < 60, f"{len(gaps)} frames on the way there and back, the longest {max(gaps, default=0):.0f} ms", warn=True)
    part("the sidebar", sidebar)

    # -- the code gets the page, and full size makes the window as big as the screen
    def big_code():
        js(window, "bat.show('macro'); bat.pages.macro.setView('Code'); bat.pages.macro.showTab('')")
        time.sleep(0.4)
        share_of = lambda: js(window, "(() => { const r = bat.pages.macro.editor.el.getBoundingClientRect(); return r.width * r.height / innerWidth / innerHeight })()")       # noqa: E731
        usual = share_of()
        check("the code gets nearly half of the window or more (a quarter in V2.1)", usual > 0.42, f"{usual:.0%}")
        if sys.platform != "win32":
            return
        u, hwnd = _user32(), ctypes_ptr(ctl.window_hwnd)
        click_on(".macro-tools .full")
        time.sleep(1.0)
        big, full = bool(u.IsZoomed(hwnd)), share_of()
        drawn_again(window, "in full size")
        shot("full_size")
        click_on(".macro-tools .full")
        time.sleep(1.0)
        check("Full size: the window gets as big as the screen, the code nearly fills it, and both go back", big and full > 0.7 and not u.IsZoomed(hwnd) and abs(share_of() - usual) < 0.05,
              f"as big as the screen: {big}, the code {full:.0%}; after it: {bool(u.IsZoomed(hwnd))}, {share_of():.0%}")
    part("the big code", big_code)

    # -- a macro's code as a file: Copy file (the real clipboard), and opening it with a double-click
    def code_files():
        from core import winutil
        code = 'Log("from a file")'
        old = winutil.get_clipboard() if sys.platform == "win32" else ""
        f = js(window, "bat.call('profile_share', 'macro', 'Self-test code', " + json.dumps({"code": code}) + ", true)") or {}
        r = js(window, f"bat.call('share_copy', {json.dumps(f.get('filename', ''))}, {json.dumps(f.get('text', ''))})") or {}
        there = _clipboard_files()
        check("Copy file: a file Name.akc is on the clipboard, like after Ctrl+C in a folder", f.get("filename") == "Self-test code.akc" and r.get("ok") and len(there) == 1
              and there[0].endswith("Self-test code.akc") and Path(there[0]).read_text(encoding="utf-8").strip() == code, f"{f.get('filename')} | {r} | {there}")
        if sys.platform == "win32":
            winutil.set_clipboard(old or "")
        if there:
            ctl.open_file(there[0])
            asked = wait_js(window, "!!document.querySelector('.dialog.facts') && document.querySelector('.dialog.facts h3').textContent.includes('Self-test code')", 4)
            shot("open_file")
            js(window, "(b => b && b.click())(document.querySelector('.dialog.facts .btn:not(.btn-primary)'))")
            check("a file that is double-clicked: AutoKit asks first what to do with it", asked)
    part("the code as a file", code_files)

    # -- Windows' own Share window
    def share_window():
        if sys.platform != "win32":
            return
        js(window, "bat.show('macro')")
        time.sleep(0.4)
        click_on('[data-page="macro"].page h1')               # AutoKit is in front, like after a click on Share
        events = []
        real = ctl._share_event
        ctl._share_event = lambda ev: (events.append(ev), real(ev))
        ctl._share = None
        try:
            t0 = time.perf_counter()
            r = ctl.share_window("Self-test share.akc", 'Log("shared")\n')
            took = time.perf_counter() - t0
            if not r.get("ok"):
                return check("Share: Windows' own Share window opens", False, f"{r.get('message')} {('| needs: pip install ' + r['need']) if r.get('need') else ''}", warn=True)
            time.sleep(2.0)                                   # (no picture of it: it can show the names of people)
            autokit = lambda: _user32().GetForegroundWindow() & 0xFFFFFFFF == ctl.window_hwnd & 0xFFFFFFFF      # noqa: E731
            sheet, there, closed_by = _user32().GetForegroundWindow(), "" if autokit() else _front_kind(), ""
            for way, close in (("Esc", lambda: tap(keyboard.Key.esc)), ("a click next to it", lambda: click_on("#sidebar .nav-section"))):
                if there and not closed_by:
                    close()
                    time.sleep(1.5)
                    closed_by = "" if _seen(sheet) else way
            check("Share: Windows' own Share window opens and closes again, and the keyboard is back in AutoKit", there and closed_by and autokit(),
                  f"after {took:.1f} s | in front then: {there or 'AutoKit'} | closed by: {closed_by or 'nothing'} | in front after it: "
                  f"{'AutoKit' if autokit() else _front_kind()} | it said: {[e.get('ev') for e in events]}", warn=True)
        finally:
            ctl._share_event = real
            if ctl._share is not None:
                ctl._share.stop()
    part("the Share window", share_window)

    def choose_there(place) -> bool:
        """One of Windows' own "Save as" or "Open" windows comes: this file. Gives back if it came (in front)."""
        end = time.perf_counter() + 6
        while time.perf_counter() < end and not _save_window():
            time.sleep(0.1)
        if not _save_window():
            return False
        time.sleep(0.6)
        from core import winutil
        old = winutil.get_clipboard()
        winutil.set_clipboard(str(place))                     # (pasted, like a user: the same in every keyboard language)
        ctrl("A")
        ctrl("V")
        end = time.perf_counter() + 1
        while time.perf_counter() < end and _name_box() != str(place):
            time.sleep(0.05)
        winutil.set_clipboard(old or "")
        if _name_box() != str(place):
            note("the name of the file could not be pasted, so it is written straight into the box", f"{_name_box()!r} -> {_name_box(str(place))!r}")
        time.sleep(0.2)
        if _save_window():
            tap(keyboard.Key.enter)
        return True

    def ctrl(letter) -> None:
        """Ctrl and a key, by the code of the key: a keyboard in another language may have no letter "a"."""
        key = keyboard.KeyCode.from_vk(ord(letter))
        kb.press(keyboard.Key.ctrl); kb.press(key); kb.release(key); kb.release(keyboard.Key.ctrl)
        time.sleep(0.15)

    def in_front() -> bool:
        return _user32().GetForegroundWindow() & 0xFFFFFFFF == own_window() & 0xFFFFFFFF

    # -- Ctrl+D and Ctrl+S on the Macro page, with every keyboard language of this PC (in some, the key S is another letter)
    def ctrl_keys():
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        u.GetKeyboardLayout.restype = ctypes.c_void_p
        u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
        installed = (ctypes.c_void_p * 20)()
        count = u.GetKeyboardLayoutList(20, installed)
        page = lambda: _keyboard_in() or own_window()                                               # noqa: E731 (the part with the web page)
        now = lambda: u.GetKeyboardLayout(u.GetWindowThreadProcessId(page(), None)) or 0            # noqa: E731

        def switch(language) -> bool:
            """Like Alt+Shift, in AutoKit's window."""
            if now() != language:
                u.PostMessageW(page(), 0x0050, None, language)                                      # WM_INPUTLANGCHANGEREQUEST
            end = time.perf_counter() + 1.5
            while time.perf_counter() < end and now() != language:
                time.sleep(0.05)
            return now() == language
        js(window, "bat.show('macro'); bat.pages.macro.setView('Code'); bat.pages.macro.showTab('')")
        time.sleep(0.4)
        before = js(window, "bat.pages.macro.editor.value")
        click_on('[data-page="macro"] .ed-scroll', 0.5, 0.3)
        time.sleep(0.2)
        mine, works, left_out = now(), {}, []
        try:
            for language in dict.fromkeys([mine] + [h for h in installed[:count] if h]):
                if not in_front() or not switch(language):
                    left_out.append(layout_name(language))
                    continue
                js(window, "(() => { const e = bat.pages.macro.editor; e.value = 'Wait(1)\\nWait(2)'; e.ta.focus(); e.ta.setSelectionRange(0, 0); document.getElementById('status-msg').textContent = ''; })()")
                time.sleep(0.1)
                ctrl("D")
                doubled = (js(window, "bat.pages.macro.editor.value") or "").count("Wait(1)") == 2
                ctrl("S")
                saved = wait_js(window, "document.getElementById('status-msg').textContent === 'Saved.'", 2)
                works[layout_name(language)] = doubled and saved
        finally:
            back = switch(mine)
            js(window, f"bat.pages.macro.editor.value = {json.dumps(before or '')}; void bat.pages.macro.saveNow(false)")
        check("Ctrl+D and Ctrl+S on the Macro page work with each of your keyboard languages", bool(works) and all(works.values()),
              ", ".join(f"{k}: {'yes' if v else 'NO'}" for k, v in works.items()) + (f" | not tried: {', '.join(left_out)}" if left_out else "") + ("" if back else " | your keyboard language could not be set back"))
    part("the Ctrl keys", ctrl_keys)

    # -- only the icons: the name of a tool appears next to it at once. And the links at the top of Settings
    def tags():
        js(window, "bat.data.sidebar = 'icons'; bat.applyNav(); bat.show('home')")
        time.sleep(0.6)
        seen = []
        for page in ("autoclicker", "timing"):
            ms.position = screen_point(window, f'.nav-item[data-page="{page}"]')
            time.sleep(0.3)
            seen.append(js(window, "(() => { const t = document.querySelector('.nav-tag'); return t && !t.hidden ? t.innerText.replace(/\\s+/g, ' ') : '' })()"))
        shot("name_tag")
        click_on('.nav-item[data-page="settings"]')
        time.sleep(0.5)
        gone = js(window, "document.querySelector('.nav-tag').hidden")
        check("only the icons: the name and the hotkey of a tool are next to its icon at once", seen[0].startswith("AutoClicker") and seen[1].startswith("Timing") and gone, f"{seen}, after a click: {'gone' if gone else 'still there'}")
        click_on(".jump button:nth-child(5)")
        time.sleep(0.6)
        where = js(window, "(() => { const r = document.querySelector('.set-row.load').getBoundingClientRect(); return [r.top, r.bottom, innerHeight]; })()") or [0, 0, 0]
        shot("settings_backup")
        check("the links at the top of Settings go to their card", 40 < where[0] and where[1] < where[2], f"Load a backup is at {where[0]:.0f} to {where[1]:.0f} of {where[2]:.0f} px")
        js(window, "bat.data.sidebar = 'names'; bat.applyNav(); 0")
        time.sleep(0.4)
    part("the name tags", tags)

    # -- the short sounds
    def sounds():
        if sys.platform != "win32":
            return
        import winsound
        from core import blip
        took = []
        for which in ("start", "stop"):
            t0 = time.perf_counter()
            try:
                winsound.PlaySound(blip.sound(which), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            except RuntimeError as exc:
                return info("the sounds for the start and the stop of a tool", f"Windows could not play them (no speaker?): {exc}")
            took.append(time.perf_counter() - t0)
            time.sleep(0.4)
        check("the sounds for the start and the stop of a tool can be played (you hear them now)", all(0.1 < t < 3 for t in took), f"{took[0]:.2f} s and {took[1]:.2f} s", warn=True)
    part("the sounds", sounds)

    # -- what AutoKit opens is in front: you see it over AutoKit's window, and it has the keyboard. (Windows lets a program do
    #    much more after a click of a program than after a click of yours. So this test cannot see everything: click yourself, too)
    def order_now(*names) -> str:
        """The windows from the top to the bottom (only their programs, no titles)."""
        from core import front, winutil
        known = {own_window(): "AutoKit", **dict(names)}
        return " > ".join(known.get(h) or winutil.program_of(h) or "?" for h in front.shown_windows()[:5]) + f" | keyboard: {known.get(front.foreground()) or winutil.program_of(front.foreground()) or 'nothing'}"

    def small_window(start):
        """A small window of another program, in the middle of AutoKit's. start(open it). Gives back (its handle, the program)."""
        import subprocess
        from core import winutil
        left, top, right, bottom = frame_bounds()
        code = (f"import tkinter; r = tkinter.Tk(); r.title('A window of the self-test'); r.geometry('360x160+{(left + right) // 2 - 180}+{(top + bottom) // 2 - 80}'); "
                "r.after(15000, r.destroy); r.mainloop()")
        made = []
        start(lambda: made.append(subprocess.Popen([sys.executable, "-c", code], creationflags=0x08000000)))
        end, hit = time.perf_counter() + 8, None
        while time.perf_counter() < end and not hit:
            hit = winutil.Desktop().find("A window of the self-test")
            time.sleep(0.05)
        return (hit[0] if hit else 0), (made[0] if made else None)

    def windows_in_front():
        if sys.platform != "win32":
            return
        from core import front
        from webapp import desktop
        js(window, "bat.show('settings')")
        time.sleep(0.4)

        def gone(program):
            if program is not None:
                program.kill()
                program.wait(10)
            time.sleep(0.4)
            desktop.show(own_window())
            time.sleep(0.4)
        click_on(".page.shown .page-head h1")
        how = []
        hwnd, program = small_window(lambda open_it: how.append(front.open_in_front(open_it, own_window())))
        time.sleep(0.5)
        good, how_it_is = front.in_front(hwnd), order_now((hwnd, "the new window"))
        gone(program)
        check("a window that AutoKit opens is in front: you see it over AutoKit, and it has the keyboard", good, f"{how} | {how_it_is}")
        # and AutoKit's own window, from behind another one
        click_on(".page.shown .page-head h1")
        hwnd, program = small_window(lambda open_it: front.open_in_front(open_it, own_window()))
        ms.position = ((frame_bounds()[0] + frame_bounds()[2]) // 2, (frame_bounds()[1] + frame_bounds()[3]) // 2)
        time.sleep(0.15)
        ms.click(mouse.Button.left)
        time.sleep(0.2)
        behind = not front.in_front(own_window())
        desktop.show(own_window())
        time.sleep(0.3)
        good, how_it_is = front.in_front(own_window()), order_now((hwnd, "the other window"))
        gone(program)
        check("AutoKit's own window comes to the front from behind another program", good, f"it was behind: {behind} | {how_it_is}")
    part("windows in front", windows_in_front)

    # -- the same for real: "Open the data folder" (that window is closed again)
    def data_folder():
        if sys.platform != "win32":
            return
        from core import front
        from webapp import desktop
        how, real, before = [], front.open_in_front, set(front.shown_windows())
        front.open_in_front = lambda *a, **k: how.append(real(*a, **k)) or how[-1]
        js(window, "bat.show('settings')")
        time.sleep(0.4)
        ctl.no_open = False
        try:
            click_on('[data-page="settings"] .open-data')
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < 12 and not how:
                time.sleep(0.05)
            took = time.perf_counter() - t0
            time.sleep(0.5)
            there = front.foreground()
            check("the data folder opens in front: you see it over AutoKit, and it has the keyboard", bool(there) and front.is_folder_window(there) and front.in_front(there), f"{how} after {took:.1f} s | {order_now()}")
        finally:
            ctl.no_open, front.open_in_front = True, real
            for hwnd in front.shown_windows():
                if hwnd not in before and front.is_folder_window(hwnd):
                    _user32().PostMessageW(ctypes_ptr(hwnd), 0x0010, 0, 0)            # WM_CLOSE: only the one that this test opened
            time.sleep(0.6)
            desktop.show(own_window())
            time.sleep(0.4)
    part("the data folder", data_folder)

    # -- Settings > Backup with Windows' own "Save as" and "Open" windows
    def backup_windows():
        if sys.platform != "win32":
            return
        from webapp import backup
        place = Path(tempfile.mkdtemp(prefix="bat_selftest_backup_")) / "Self-test backup.zip"
        js(window, "bat.show('settings')")
        time.sleep(0.4)
        try:
            click_on('[data-page="settings"] .set-row.save .btn')
            shown = choose_there(place)
            end = time.perf_counter() + 6
            while time.perf_counter() < end and not place.is_file():
                time.sleep(0.1)
            time.sleep(0.6)
            look = backup.look(place) if place.is_file() else {}
            check("Save a backup: Windows' \"Save as\" window is in front, and everything is in the file", shown and look.get("all"), f"the window came: {shown} | in front after it: {'AutoKit' if in_front() else _front_kind()} | {look.get('words')}")
            if not look:
                return
            click_on('[data-page="settings"] .set-row.load .btn')
            shown = choose_there(place)
            asked = wait_js(window, "!!document.querySelector('.dialog.facts') && document.querySelector('.dialog.facts h3').textContent.includes('Load this backup')", 5)
            time.sleep(0.4)
            front_again = in_front()
            shot("load_backup")
            js(window, "(b => b && b.click())(document.querySelector('.dialog.facts .btn:not(.btn-primary)'))")
            check("Load a backup: Windows' \"Open\" window is in front, then AutoKit asks first", shown and asked, f"the window came: {shown} | AutoKit asked: {asked} | in front after it: {'AutoKit' if front_again else _front_kind()}")
        finally:
            _close_save_windows()
            time.sleep(0.3)
            shutil.rmtree(place.parent, ignore_errors=True)
    part("the backup windows", backup_windows)

    # -- Cancel in the uninstall window changes nothing. (Up to V2.2.3 the app's folder was deleted a few seconds later.)
    #    The window runs here with a pretend app in a folder of its own: your real AutoKit is not touched.
    def uninstall_cancel():
        if sys.platform != "win32":
            return
        import subprocess
        top = Path(tempfile.mkdtemp(prefix="bat_selftest_uninstall_")).resolve()
        app = top / "local" / "Programs" / "AutoKit"
        files = ["AutoKit.exe", "Uninstall AutoKit.exe", "_internal/base_library.zip", "webui/index.html"]
        for name in files:
            (app / name).parent.mkdir(parents=True, exist_ok=True)
            (app / name).write_bytes(b"pretend")
        code = ("import sys, threading, time\n"
                f"sys.path.insert(0, {str(HERE)!r})\n"
                "import setup_app\n"
                "from core import installed, paths, taskdialog\n"
                "paths.FROZEN = True\n"                                  # (like the real uninstall window, an .exe)
                "installed.entry = lambda: {}\n"                         # (not the entry of the AutoKit of this PC)
                "real_run = taskdialog.Dialog.run\n"
                "def run(self, page):\n"
                "    threading.Thread(target=lambda: (time.sleep(1.5), self.press(taskdialog.CANCEL)), daemon=True).start()\n"
                "    return real_run(self, page)\n"
                "taskdialog.Dialog.run = run\n"
                "start = time.perf_counter()\n"
                "code = setup_app.uninstall_window()\n"
                "print('folder:', installed.folder(), '| open for', round(time.perf_counter() - start, 1), 's | code', code)\n")
        env = dict(os.environ, LOCALAPPDATA=str(top / "local"), APPDATA=str(top / "roaming"))
        try:
            run = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, creationflags=0x08000000)
            time.sleep(6)                                                   # (the old way deleted it a few seconds after the window closed)
            there = [n for n in files if (app / n).is_file()]
            said = run.stdout.strip()
            shown = "open for" in said and float(said.split("open for")[1].split()[0]) >= 1.2
            check("Cancel in the uninstall window changes nothing: the app's files are all still there",
                  run.returncode == 0 and shown and str(app).lower() in said.lower() and len(there) == len(files),
                  f"{len(there)} of {len(files)} files are there | {said[-200:]} {run.stderr.strip()[-400:]}")
        finally:
            shutil.rmtree(top, ignore_errors=True)
    part("the uninstall window", uninstall_cancel)

    # -- V2.3.1: a color copied in Windows goes into a detector with Ctrl+V, and the new macro commands work in the
    #    real app (they add and remove a detector, take a picture and a screenshot of a small corner: nothing is clicked)
    def new_in_23():
        from core.macro.runtime import run_macro
        from webapp.macrolink import MacroLink
        js(window, "bat.show('detector'); bat.pages.detector.addRule('color'); 0")
        time.sleep(0.7)
        ctl.clipboard("rgb(26, 43, 60)")
        spot = click_on(".det-editor .color-text")
        ctrl("A")                                              # (by the keys' codes: any keyboard language)
        ctrl("V")
        time.sleep(0.6)
        got = js(window, "[document.querySelector('.det-editor .color-text').value, bat.pages.detector.rules.at(-1).trigger.color]")
        check("a copied color, rgb(26, 43, 60), is pasted into a detector with Ctrl+V: #1A2B3C", bool(spot) and got == ["#1A2B3C", "#1A2B3C"], str(got))
        js(window, "bat.pages.detector.rules.pop(); bat.pages.detector.render(); bat.pages.detector.saveNow(); 0")
        time.sleep(0.4)
        # a position pasted into a pixel detector (what Screen Info copies)
        js(window, "bat.pages.detector.addRule('pixel'); 0")
        time.sleep(0.6)
        got = js(window, "(() => { const e = document.querySelector('.det-editor .xy-text'); const d = new DataTransfer(); "
                         "d.setData('text', 'X 750 Y 550'); e.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, "
                         "cancelable: true})); return [e.value, bat.pages.detector.rules.at(-1).trigger.point]; })()")
        check("a position pasted into a detector (X 750 Y 550): 750x550", got == ["750x550", [750, 550]], str(got))
        js(window, "bat.pages.detector.rules.pop(); bat.pages.detector.render(); bat.pages.detector.saveNow(); 0")
        time.sleep(0.4)

        class Rep:
            def __init__(self):
                self.lines = []

            def log(self, line, text):
                self.lines.append(text)

            def __getattr__(self, name):
                return lambda *a, **k: None
        rep = Rep()
        code = ('DetectorAddKey("Self-test key", "F6", "Log(1)")\nLog(DetectorExists("self-test key"))\n'
                'Log(DetectorRemove("Self-test key"))\nLog(Clock())\nP = TakePicture("Self-test picture", 0x0, 40x30)\nLog(P)\n'
                'F = Screenshot(0x0, 40x30)\nLog(F)\nLog(ToolRunning("AutoClicker"))')
        problem = ""
        try:
            run_macro({"source": code, "repeat": "once", "screen": tuple(ctl.screen), "images": ctl.library.paths_by_key(),
                       "app": MacroLink(ctl)}, threading.Event(), ctl.inputs.session(), rep)
        except Exception as exc:
            problem = f"{type(exc).__name__}: {exc}"
        lines = rep.lines
        shot_file = Path(lines[4]) if len(lines) > 4 else None
        good = (not problem and lines[:3] == ["true", "true", lines[2]] and len(lines) == 6 and lines[3] == "Self-test picture"
                and "self-test picture" in ctl.library.names() and shot_file is not None and shot_file.is_file() and lines[5] == "false"
                and not ctl.tools["detector"].has_rule("Self-test key"))
        check("the new macro commands in the real app: DetectorAddKey, DetectorExists, DetectorRemove, Clock, TakePicture, "
              "Screenshot, ToolRunning", good, f"{problem} | {lines}")
        if shot_file is not None and shot_file.is_file() and shot_file.parent.name == "screenshots":
            shot_file.unlink()
    part("the new things in 2.3", new_in_23)

    def new_in_24():
        """The hidden web browser (Microsoft Edge with no window) on a small website on this PC: the Web page,
        the Web commands of a macro and the website detector. Your mouse and keyboard are not used."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from core import winutil
        from core.engines.detector import look_once
        from core.macro.runtime import run_macro
        from webapp.detectorenv import DetectorEnv
        from webapp.macrolink import MacroLink
        page = ('<!doctype html><title>AutoKit self-test site</title><body style="font: 20px sans-serif"><h1>Self-test shop</h1>'
                '<p id="price">Price: 1,299.50 coins</p><button style="width:200px;height:60px" onclick="document.getElementById(\'out\')'
                '.textContent=\'Bought!\'">Buy</button><div id="out"></div><p><input id="name" placeholder="your name"></p></body>')

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                try:
                    self.wfile.write(page.encode("utf-8"))
                except OSError:
                    pass

            def log_message(self, *args):
                pass
        site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{site.server_address[1]}/"
        titles = lambda: {t for t, _p in winutil.open_windows()}       # (only compared here: no title is written anywhere)
        try:
            before = titles()
            mouse = ctl.inputs.position()
            # the Web page
            js(window, "bat.show('web'); (p => { p.url.value = %s; p.open(); })(bat.pages.web); 0" % json.dumps(url))
            end = time.perf_counter() + 30
            while time.perf_counter() < end and not js(window, "bat.pages.web.view.classList.contains('has')"):
                time.sleep(0.3)
            status = js(window, "bat.pages.web.status.textContent")
            check("the Web page opens a website in the hidden browser and shows it", "AutoKit self-test site" in str(status), str(status)[:120])
            hit = ctl.web.tab("main").find("Buy")
            if hit:
                js(window, "bat.pages.web.act('click', [%d, %d]); 0" % (hit["x"], hit["y"]))
                time.sleep(1.5)
            got = ctl.web.tab("main").text("#out") if hit else "(no Buy button)"
            check("a click on the Web page's picture clicks in the website (not with your mouse)",
                  got == "Bought!" and ctl.inputs.position() == mouse, f"{got} | the mouse moved: {ctl.inputs.position() != mouse}")

            # the Web commands in a macro (the same hidden page)
            class Rep:
                def __init__(self):
                    self.lines = []

                def log(self, line, text):
                    self.lines.append(text)

                def __getattr__(self, name):
                    return lambda *a, **k: None
            rep = Rep()
            code = (f'WebOpen("{url}")\nLog(WebTitle())\nLog(WebHas("self-test SHOP"))\nLog(WebNumber("#price"))\n'
                    'WebReload()\nLog(WebClick("Buy"))\nLog(WebText("#out"))\nLog(WebType("Robot", "your name"))\n'
                    'Log(WebScript("document.getElementById(\'name\').value"))\nF = WebScreenshot()\nLog(F)')
            problem = ""
            try:
                run_macro({"source": code, "repeat": "once", "screen": tuple(ctl.screen), "images": ctl.library.paths_by_key(),
                           "app": MacroLink(ctl)}, threading.Event(), ctl.inputs.session(), rep)
            except Exception as exc:
                problem = f"{type(exc).__name__}: {exc}"
            lines = rep.lines
            shot = Path(lines[-1]) if len(lines) == 8 else None
            size = None
            if shot is not None and shot.is_file():
                import cv2
                import numpy as np
                img = cv2.imdecode(np.frombuffer(shot.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                size = None if img is None else img.shape[:2]
            check("the Web commands: WebOpen, WebTitle, WebHas, WebNumber, WebReload, WebClick, WebText, WebType, WebScript, "
                  "WebScreenshot", not problem and lines[:7] == ["AutoKit self-test site", "true", "1299.5", "true", "Bought!", "true", "Robot"]
                  and size == (800, 1280) and ctl.inputs.position() == mouse, f"{problem} | {lines[:7]} | {size}")
            if shot is not None and shot.is_file() and shot.parent.name == "screenshots":
                shot.unlink()

            # the website detector (its Test button)
            rule = {"id": "selftest-web", "name": "Self-test website", "on": True, "actions": [{"type": "wait", "ms": 1}],
                    "trigger": {"type": "web", "url": url, "mode": "shows this text", "text": "Self-test shop", "minutes": 5}}
            seen = look_once(rule, DetectorEnv(ctl, threading.Event()))
            check('the detector "A website shows a text" sees the text', seen.get("yes") is True, str(seen.get("text"))[:150])
            check("no window of the hidden browser can be seen", not any("AutoKit self-test site" in t or "Self-test shop" in t
                                                                          for t in titles() - before), "a new window has the website's title")
        finally:
            folder = ctl.web._browser.folder if ctl.web.is_open() else None
            js(window, "bat.pages.web.act('close'); bat.show('home'); 0")
            end = time.perf_counter() + 10
            while time.perf_counter() < end and (ctl.web.is_open() or (folder is not None and folder.exists())):
                time.sleep(0.2)
            site.shutdown()
            site.server_close()
        check("Close closes the hidden browser, and its temporary folder is deleted", not ctl.web.is_open()
              and (folder is None or not folder.exists()), f"open: {ctl.web.is_open()} | folder left: {folder is not None and folder.exists()}")
    part("the new things in 2.4", new_in_24)

    def new_in_25():
        """The text finder (Windows' own text reader) on a big message on the screen; pictures into the Image
        Library from a detector and from a website; the detector for a number on a website."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from core.engines.detector import Rule, look_once
        from core.macro.runtime import run_macro
        from webapp.detectorenv import DetectorEnv
        from webapp.macrolink import MacroLink

        class Rep:
            def __init__(self):
                self.lines = []

            def log(self, line, text):
                self.lines.append(text)

            def __getattr__(self, name):
                return lambda *a, **k: None

        def macro(code):
            rep, problem = Rep(), ""
            try:
                run_macro({"source": code, "repeat": "once", "screen": tuple(ctl.screen), "images": ctl.library.paths_by_key(),
                           "app": MacroLink(ctl)}, threading.Event(), ctl.inputs.session(), rep)
            except Exception as exc:
                problem = f"{type(exc).__name__}: {exc}"
            return rep.lines, problem

        def forget(name):                                   # (the self-test leaves no pictures behind)
            item = ctl.library.resolve(name)
            if item is not None:
                ctl.loop.call(ctl.library_delete, item["id"])

        # 1. the text finder: a big message on the screen (AutoKit's window steps aside)
        minimized = ctl.window_minimize()
        try:
            time.sleep(0.5)
            lines, problem = macro('Flash("AutoKit 4729 test", 5000)\nS = WaitForText("4729", 6s)\nLog(S != false)\nLog(S)')
        finally:
            if minimized:
                ctl.window_restore()
        check("the text finder reads a big message on the screen (WaitForText with Windows' own text reader)",
              not problem and lines[:1] == ["true"], f"{problem} | {lines}")
        time.sleep(1.0)

        # 2. a detector takes a picture of an area into the Image Library (and replaces it the next time)
        name = "Self-test picture 2.5"
        forget(name)
        rule = {"id": "selftest25", "name": "Self-test 2.5", "on": True, "trigger": {"type": "every", "minutes": 5},
                "actions": [{"type": "screenshot", "of": "an area", "area": [0, 0, 200, 100], "to": "in the Image Library",
                             "name": name, "keep": "replace that picture"}] * 2}
        rep = Rep()
        env = DetectorEnv(ctl, threading.Event())
        env.run_actions(Rule(rule, env), ctl.inputs.session(), threading.Event(), rep)
        item = ctl.library.resolve(name)
        same = [i for i in ctl.library.items() if i["name"].startswith(name)]
        check("a detector saves a picture of an area in the Image Library (twice: the same picture is replaced)",
              item is not None and (item["w"], item["h"]) == (200, 100) and len(same) == 1, f"{item} | {rep.lines}")
        forget(name)

        # 3. a website: a picture of a part into the Image Library, a list box, counting, a number detector
        page = ('<!doctype html><title>AutoKit self-test shop</title><body style="font: 20px sans-serif"><h1>Self-test shop</h1>'
                '<p id="price">Price: 25.50 coins</p><label>Size <select name="size"><option>Small</option><option>Large</option>'
                '</select></label><div class="item">a</div><div class="item">b</div></body>')

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                try:
                    self.wfile.write(page.encode("utf-8"))
                except OSError:
                    pass

            def log_message(self, *args):
                pass
        site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{site.server_address[1]}/"
        web_name = "Self-test website 2.5"
        forget(web_name)
        try:
            lines, problem = macro(f'WebOpen("{url}")\nLog(WebTakePicture("{web_name}", 0x0, 300x200))\nLog(WebSelect("Large", "Size"))\n'
                                   'Log(WebCount(".item"))')
            item = ctl.library.resolve(web_name)
            check("a picture of a website into the Image Library; a list box; counting (WebTakePicture, WebSelect, WebCount)",
                  not problem and lines == [web_name, "true", "2"] and item is not None and (item["w"], item["h"]) == (300, 200),
                  f"{problem} | {lines} | {item}")
            forget(web_name)
            seen = look_once({"id": "selftest25n", "name": "Self-test number", "on": True, "actions": [{"type": "wait", "ms": 1}],
                              "trigger": {"type": "web_number", "url": url, "part": "#price", "mode": "is below", "value": 30,
                                          "minutes": 5}}, DetectorEnv(ctl, threading.Event()))
            check('the detector "A number on a website goes up or down" reads 25.5 (below 30)', seen.get("yes") is True,
                  str(seen.get("text"))[:150])
        finally:
            ctl.web.close()
            site.shutdown()
            site.server_close()
    part("the new things in 2.5", new_in_25)

    def new_in_251():
        """V2.5.1: a hidden Edge that was left over (an AutoKit that crashed, or an Edge that started itself once
        more without AutoKit seeing it) is closed at the next start: one that tells its DevTools address, and one
        that does not (found by Edge's message window). The pages of the hidden browser are private."""
        import subprocess
        from core import hiddenweb
        exe = hiddenweb.find_browser()
        if not exe:
            check("a hidden Edge that was left over is closed at the next start", False, "Microsoft Edge was not found")
            return
        left = []

        def leftover(name, debug):
            folder = Path(tempfile.gettempdir()) / (hiddenweb.PREFIX + name)
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            args = [exe, "--headless=new", f"--user-data-dir={folder}", "--no-first-run", "--no-default-browser-check",
                    "--disable-extensions", "--disable-sync", "--disable-component-update", "about:blank"]
            if debug:
                args.insert(2, "--remote-debugging-port=0")
            if sys.platform != "win32" and hasattr(os, "geteuid") and os.geteuid() == 0:
                args.insert(1, "--no-sandbox")           # (Linux as root: the tests of this self-test)
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            left.append((folder, proc))
            end = time.monotonic() + 20
            while time.monotonic() < end and not (folder / ("DevToolsActivePort" if debug else "Local State")).exists():
                time.sleep(0.2)
            time.sleep(1.5)
            return folder, proc

        def ended(proc, folder):
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                pass
            for _ in range(20):
                if not folder.exists():
                    break
                time.sleep(0.2)
            return proc.poll() is not None and not folder.exists()

        age = hiddenweb._age
        try:
            f1, p1 = leftover("self-test left 1", True)
            f2, p2 = leftover("self-test left 2", False)
            hiddenweb._age = lambda p: 600.0               # (as if they were made 10 minutes ago)
            n = hiddenweb.clean_leftovers()
            hiddenweb._age = age
            one = ended(p1, f1)
            check("a hidden Edge that was left over is closed at the next start (it tells its DevTools address)", one,
                  f"closed: {n} | it runs: {p1.poll() is None} | folder left: {f1.exists()}")
            two = ended(p2, f2)
            check("... and one that does not tell it (found by Edge's message window)", two,
                  f"it runs: {p2.poll() is None} | folder left: {f2.exists()}", warn=True)
            tab = ctl.web.tab("main")
            browser = ctl.web._browser
            targets = browser.cdp.call("Target.getTargets")["targetInfos"]
            mine = [t for t in targets if t.get("targetId") == tab.target]
            check("the pages of the hidden browser are private (like InPrivate)",
                  browser.context is not None and bool(mine) and mine[0].get("browserContextId") == browser.context,
                  f"context: {browser.context} | Edge started itself once more: {browser.again}")
            if sys.platform == "win32" and shutil.which("icacls"):    # (V2.5.2: for Edge when AutoKit runs as administrator)
                folder = hiddenweb._new_folder()
                try:
                    out = subprocess.run(["icacls", str(folder)], capture_output=True, text=True,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or ""
                finally:
                    shutil.rmtree(folder, ignore_errors=True)
                check("the hidden browser's folder has the rights of the temporary folder (for an Edge that "
                      "starts itself again as you when AutoKit runs as administrator)", "(I)" in out,
                      f"inherited rights: {out.count('(I)')}")
        finally:
            hiddenweb._age = age
            ctl.web.close()
            for folder, proc in left:
                if proc.poll() is None:
                    proc.kill()
                shutil.rmtree(folder, ignore_errors=True)
    part("the new things in 2.5.1", new_in_251)

    # -- a copy of AutoKit with data of its own: a backup is loaded and AutoKit opens again by itself, and the start with Windows
    def copy_of_autokit(settings) -> Path:
        top = Path(tempfile.mkdtemp(prefix="bat_selftest_copy_")).resolve() / "AutoKit"
        shutil.copytree(HERE, top, ignore=shutil.ignore_patterns("data", "build", "dist", "__pycache__", ".git", "*.zip", "screenshots", "AutoKit_*"))
        (top / "data").mkdir()
        (top / "data" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        return top

    def new_window(before, seconds=25):
        from core import winutil
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            hwnd = next((h for h in winutil.autokit_windows() if h not in before), None)
            if hwnd:
                return hwnd
            time.sleep(0.1)
        return None

    def it_ended(top, seconds=12) -> bool:
        """Nobody has the data folder of the copy any more."""
        from webapp import instance
        one, end = instance.OnlyOne(top / "data"), time.perf_counter() + seconds
        while time.perf_counter() < end:
            if one.take():
                import ctypes
                ctypes.WinDLL("kernel32").CloseHandle(ctypes_ptr(one._handle))
                return True
            time.sleep(0.1)
        return False

    def read(path) -> dict:
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def errors_of(top) -> list:
        log = top / "data" / "logs" / "app.log"
        return [x for x in (log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []) if " ERROR " in x][:2]

    def run_copy(top, *args):
        import subprocess
        return subprocess.Popen([sys.executable, *args], cwd=str(top), creationflags=0x08000000, env=dict(os.environ, BAT_WINDOW="edge" if window.mode != "pywebview" else "webview"))

    def real_backup():
        if sys.platform != "win32":
            return
        from core import paths, winutil
        from webapp import backup
        settings = {"version": 2, "ui": {"tour_done": True, "sidebar": "icons"}, "updates": {"on": False, "seen": paths.VERSION}, "appearance": {"theme": "dark", "accent": "blue"}}
        top, before = copy_of_autokit(settings), set(winutil.autokit_windows())
        zf = top.parent / "AutoKit self-test (you can delete this).zip"
        with zipfile.ZipFile(zf, "w") as z:
            z.writestr("Read me.txt", backup.README.format(version=paths.VERSION, day=time.strftime("%Y-%m-%d"), more=""))
            z.writestr("AutoKit data/settings.json", json.dumps(dict(settings, appearance={"theme": "sand", "accent": "blue"})))
            z.writestr("AutoKit data/stats.json", json.dumps({"tools": {"autoclicker": {"runs": 3, "seconds": 60, "count": 4321}}}))
        code = (f"import sys, threading, time; sys.path.insert(0, {str(top)!r})\n"
                "import main_web\nfrom webapp import controller\nreal = controller.AppController.set_window\n"
                "def set_window(self, hwnd):\n    real(self, hwnd)\n    if hwnd and not hasattr(self, 'went'):\n        self.went = True\n        threading.Thread(target=go, args=(self,), daemon=True).start()\n"
                f"def go(self):\n    time.sleep(2.5)\n    self.ask_open = lambda *a: {str(zf)!r}\n    self.backup_open()\n    self.backup_load(True)\n"
                "controller.AppController.set_window = set_window\nsys.exit(main_web.entry([]))\n")
        first = second = None
        app = run_copy(top, "-c", code)
        try:
            first = new_window(before)
            end = time.perf_counter() + 20
            while first and time.perf_counter() < end and _user32().IsWindow(ctypes_ptr(first)):
                time.sleep(0.05)
            closed = time.perf_counter()
            second = new_window(before | {first}) if first else None
            took = time.perf_counter() - closed
            time.sleep(2.5)
            front = bool(second) and _user32().GetForegroundWindow() & 0xFFFFFFFF == second & 0xFFFFFFFF
            shot("backup_loaded")
            if second:
                _user32().PostMessageW(ctypes_ptr(second), 0x0010, 0, 0)          # WM_CLOSE: what its X does
            ended = bool(second) and it_ended(top)
            theme = read(top / "data" / "settings.json").get("appearance", {}).get("theme")
            count = read(top / "data" / "stats.json").get("tools", {}).get("autoclicker", {}).get("count")
            check("a backup is loaded: AutoKit closes, opens again by itself, and everything from the file is there", first and second and ended and theme == "sand" and count == 4321 and not errors_of(top),
                  f"first window: {bool(first)} | the new one {f'after {took:.1f} s' if second else 'did NOT come'}, in front: {front} | theme: {theme}, clicks: {count} (after it was closed) | ended: {ended} | errors: {errors_of(top)}")
            check("... and the .zip file went to the recycle bin", not zf.exists(), "AutoKit self-test (you can delete this).zip")
        finally:
            for hwnd in (first, second):
                if hwnd and _user32().IsWindow(ctypes_ptr(hwnd)):
                    _user32().PostMessageW(ctypes_ptr(hwnd), 0x0010, 0, 0)
            if app.poll() is None:
                app.kill()
            it_ended(top, 5)
            shutil.rmtree(top.parent, ignore_errors=True)
    part("a backup for real", real_backup)

    # -- Start with Windows: no window, only the small icon next to the clock. A second start opens the window
    def next_to_the_clock():
        if sys.platform != "win32" or window.mode == "pywebview":          # (only the installed app does it, and Edge draws its window)
            return
        from core import paths, winutil
        before = set(winutil.autokit_windows())
        top = copy_of_autokit({"version": 2, "ui": {"tour_done": True}, "updates": {"on": False, "seen": paths.VERSION}})
        app = run_copy(top, "main_web.py", "--wait")
        hwnd, info_file = None, top / "data" / "instance.json"
        try:
            end = time.perf_counter() + 20
            while time.perf_counter() < end and not read(info_file).get("waiting"):
                time.sleep(0.1)
            waits = bool(read(info_file).get("waiting"))
            time.sleep(1.5)
            quiet = not [h for h in winutil.autokit_windows() if h not in before]
            log = (top / "data" / "logs" / "app.log").read_text(encoding="utf-8", errors="replace") if waits else ""
            line = next((x.split("main_web: ", 1)[-1] for x in log.splitlines() if "next to the clock" in x), "")
            t0 = time.perf_counter()
            other = run_copy(top, "main_web.py")
            hwnd = new_window(before, 15)
            took = time.perf_counter() - t0
            time.sleep(2.0)
            front = bool(hwnd) and _user32().GetForegroundWindow() & 0xFFFFFFFF == hwnd & 0xFFFFFFFF
            alone = other.poll() == 0
            if hwnd:
                _user32().PostMessageW(ctypes_ptr(hwnd), 0x0010, 0, 0)
            ended = it_ended(top)
            check("Start with Windows: AutoKit waits without a window, a second start opens it, and its X ends it", waits and quiet and hwnd and alone and ended and not errors_of(top),
                  f"it waits: {waits}, no window: {quiet} | {line} | its window {f'after {took:.1f} s' if hwnd else 'did NOT come'}, in front: {front} | the second start ended by itself: {alone} | the X ended it: {ended} | errors: {errors_of(top)}")
        finally:
            if hwnd and _user32().IsWindow(ctypes_ptr(hwnd)):
                _user32().PostMessageW(ctypes_ptr(hwnd), 0x0010, 0, 0)
            if not it_ended(top, 5) and app.poll() is None:
                app.kill()
            shutil.rmtree(top.parent, ignore_errors=True)
    part("next to the clock", next_to_the_clock)

    # -- the microphone (only how loud it is right now: nothing is kept)
    def microphone():
        from core import sound
        mic = None
        try:
            mic, t0 = sound.MicMeter(), time.perf_counter()
            while mic._stream.total < sound.RATE // 2 and time.perf_counter() - t0 < 4:       # (a Bluetooth headset needs a moment)
                time.sleep(0.05)
                mic.peak()
            took = time.perf_counter() - t0
            check("Detector: the microphone can be heard", mic._stream.total >= sound.RATE // 2, f"half a second of sound after {took:.1f} s", warn=True)
        except sound.SoundError as exc:
            if "no microphone" in str(exc) or str(exc) == sound.NEEDS_SOUNDCARD:
                info("Detector: the microphone", str(exc))
            else:
                check("Detector: the microphone can be heard", False, str(exc), warn=True)
        finally:
            if mic is not None:
                mic.close()
    part("the microphone", microphone)

    # -- a file is saved with Windows' own "Save as" window, and a text box has its right-click menu (pywebview)
    def save_as():
        if window.mode != "pywebview":
            return
        place = Path(tempfile.mkdtemp(prefix="bat_selftest_save_")) / "language.txt"
        js(window, "bat.show('macro')")
        time.sleep(0.4)
        click_on('[data-page="macro"].page h1')               # AutoKit is in front: so the new window comes in front too
        js(window, "saveLanguageFile(); 0")
        shown = choose_there(place)
        end = time.perf_counter() + 5
        while time.perf_counter() < end and not place.is_file():
            time.sleep(0.1)
        size = place.stat().st_size if place.is_file() else 0
        _close_save_windows()
        time.sleep(0.4)
        check("a file is saved with the real \"Save as\" window (Macro > Language .txt)", shown and size > 10000, f"window shown: {shown} | {size:,} bytes")
        shutil.rmtree(place.parent, ignore_errors=True)
        js(window, "bat.show('macro'); bat.pages.macro.apply({code: 'Log(1)', repeat: 'Once', test: false}, true)")
        time.sleep(0.5)
        spot = click_on('[data-page="macro"] .ed-scroll', 0.4, 0.6)
        ms.click(mouse.Button.right)
        time.sleep(0.5)
        menu = js(window, "[...document.querySelectorAll('.text-menu .im-name')].map(x => x.textContent)") or []
        tap(keyboard.Key.esc)
        time.sleep(0.3)
        check("a right click in the code has a menu (Copy, Paste ...)", spot and "Paste" in menu and "Select all" in menu, f"there is: {menu}")
    part("saving a file", save_as)

    # -- AutoKit as you start it (its own process, with empty settings): it opens, and its X closes it
    def whole_app():
        if sys.platform != "win32":
            return
        import subprocess
        from core import winutil
        folder = tempfile.mkdtemp(prefix="bat_selftest_app_")
        code = (f"import sys, pathlib; sys.path.insert(0, {str(HERE)!r}); from core import paths; paths._data_dir = pathlib.Path({folder!r}); "
                "import main_web; sys.exit(main_web.main())")
        before = set(winutil.autokit_windows())
        app = subprocess.Popen([sys.executable, "-c", code], cwd=str(HERE), creationflags=0x08000000)
        try:
            hwnd, end = None, time.perf_counter() + 25
            while time.perf_counter() < end and hwnd is None:
                time.sleep(0.2)
                hwnd = next((h for h in winutil.autokit_windows() if h not in before), None)
            time.sleep(3.0)
            opened = hwnd is not None and app.poll() is None
            t0 = time.perf_counter()
            if hwnd:
                _user32().PostMessageW(ctypes_ptr(hwnd), 0x0010, 0, 0)          # WM_CLOSE: what its X does
            try:
                ended = app.wait(12)
            except subprocess.TimeoutExpired:
                ended = None
            took = time.perf_counter() - t0
            log = Path(folder) / "logs" / "app.log"
            errors = [x for x in (log.read_text(encoding="utf-8").splitlines() if log.is_file() else []) if " ERROR " in x]
            check("AutoKit as you start it: it opens, and its X closes it", opened and ended == 0 and took < 4 and not errors,
                  f"opened {opened} | " + (f"closed after {took:.1f} s" if ended is not None else "it did NOT close within 12 s") + f" | errors in its log: {errors[:2]}")
        finally:
            if app.poll() is None:
                app.kill()
            time.sleep(0.5)
            shutil.rmtree(folder, ignore_errors=True)
    part("AutoKit itself", whole_app)

    # -- is there a newer version? (needs the internet)
    def version():
        from core import paths
        from webapp import update
        try:
            latest = update.fetch()
            info("the newest version on GitHub", f"{latest} (this one: {paths.VERSION}) | a note would show: {update.newer(latest, paths.VERSION)}")
        except Exception as exc:
            info("the newest version on GitHub", f"could not be read: {type(exc).__name__}: {exc}")
    part("the newest version", version)


def _clipboard_files() -> list:
    """The files that Ctrl+V would put somewhere now."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes as w
    u, sh = ctypes.WinDLL("user32"), ctypes.WinDLL("shell32")
    u.GetClipboardData.restype = w.HANDLE
    sh.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
    out = []
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return []
    try:
        drop = u.GetClipboardData(15)                          # CF_HDROP
        for i in range(sh.DragQueryFileW(drop, 0xFFFFFFFF, None, 0) if drop else 0):
            buf = ctypes.create_unicode_buffer(1024)
            sh.DragQueryFileW(drop, i, buf, 1024)
            out.append(buf.value)
    finally:
        u.CloseClipboard()
    return out


def ctypes_ptr(value):
    import ctypes
    return ctypes.c_void_p(value)


def tray_tools() -> list:
    from core import tools as _tools
    return [x.id for x in _tools.TOOLS]


def _near(text, x, y, slack=3):
    import re
    m = re.search(r"(\d+)x(\d+)", text or "")
    return bool(m) and abs(int(m.group(1)) - x) <= slack and abs(int(m.group(2)) - y) <= slack


def write_report(tmp):
    REPORT_DIR.mkdir(exist_ok=True)
    counts = {k: sum(1 for r in results if r[0] == k) for k in ("PASS", "FAIL", "WARN", "INFO")}
    from core import paths
    lines = [f"AutoKit {paths.VERSION} - self-test", "=" * 38, "",
             f"App version: {paths.VERSION}", f"Python: {sys.version.split()[0]}",
             f"Finished: {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             f"RESULT: {counts['PASS']} passed, {counts['FAIL']} FAILED, {counts['WARN']} warnings, {counts['INFO']} notes", ""]
    for level, name, detail in results:
        lines.append(f"[{level}] {name}")
        if detail:
            lines += ["      " + d for d in detail.splitlines()]
    text = "\n".join(lines)
    path = REPORT_DIR / "selftest_web_report.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.txt", text)
        for s in shots:
            z.write(s, "screenshots/" + s.name.replace("bat_web_", ""))
        log = Path(tmp) / "logs" / "app.log"
        if log.exists():
            z.write(log, "app.log")
    print("\n" + text + f"\n\nSaved: {path}")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
