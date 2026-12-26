"""The hidden web browser: Microsoft Edge without a window ("headless"), driven through the DevTools
protocol (a WebSocket that only this computer can reach).

The Web page, the Web... macro commands and the detector "A website shows a text" use it. It never
touches your mouse, keyboard or windows: its clicks and keys go only into the hidden page. It starts
with an empty profile in a temporary folder (no sign-ins, no history, downloads are off) and forgets
everything when it closes: after IDLE seconds without use, with WebClose(), and when AutoKit closes.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .wsclient import WebSocket

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 1280, 800
IDLE = 300.0                   # seconds without use: it closes (and starts again by itself when needed)
LOAD_TIMEOUT = 30.0
PREFIX = "AutoKit web "        # its temporary folder (deleted when it closes; old ones at the next start)
ERRORS = {"ERR_NAME_NOT_RESOLVED": "that address does not exist (or the internet is off)",
          "ERR_INTERNET_DISCONNECTED": "the internet is off", "ERR_CONNECTION_REFUSED": "the website did not answer",
          "ERR_CONNECTION_TIMED_OUT": "the website did not answer in time", "ERR_ADDRESS_UNREACHABLE": "the website cannot be reached",
          "ERR_CONNECTION_RESET": "the connection was cut", "ERR_TOO_MANY_REDIRECTS": "the website sends you around in circles",
          "ERR_ABORTED": "the website stopped the loading (a download?)", "ERR_BLOCKED_BY_CLIENT": "it was blocked"}
KEYS = {"enter": ("Enter", "Enter", 13, "\r"), "tab": ("Tab", "Tab", 9, ""), "escape": ("Escape", "Escape", 27, ""),
        "esc": ("Escape", "Escape", 27, ""), "backspace": ("Backspace", "Backspace", 8, ""), "delete": ("Delete", "Delete", 46, ""),
        "space": (" ", "Space", 32, " "), "up": ("ArrowUp", "ArrowUp", 38, ""), "down": ("ArrowDown", "ArrowDown", 40, ""),
        "left": ("ArrowLeft", "ArrowLeft", 37, ""), "right": ("ArrowRight", "ArrowRight", 39, ""),
        "pageup": ("PageUp", "PageUp", 33, ""), "pagedown": ("PageDown", "PageDown", 34, ""), "home": ("Home", "Home", 36, ""),
        "end": ("End", "End", 35, "")}


class WebError(Exception):
    user_error = True


def find_browser():
    """Microsoft Edge (it comes with Windows 10 and 11), or Chrome. BAT_WEB_BROWSER: another one (tests)."""
    own = os.environ.get("BAT_WEB_BROWSER")
    if own:
        return own if Path(own).is_file() else None
    candidates = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]) / "Google" / "Chrome" / "Application" / "chrome.exe")
    return next((str(p) for p in candidates if p.is_file()), None)


def clean_url(text) -> str:
    """'example.com' -> 'https://example.com'. Only websites (http and https)."""
    t = str(text or "").strip()
    if not t:
        raise WebError("Write the address of a website, like https://www.example.com.")
    if t.lower() == "about:blank":
        return t
    if "://" not in t:
        scheme = re.match(r"([a-z][a-z0-9+.-]*):(?!\d)", t, re.I)      # (javascript:, file: ... but not localhost:8080)
        if scheme:
            raise WebError("Only websites can be opened: an address that starts with https:// or http://.")
        t = "https://" + t
    if t.split("://", 1)[0].lower() not in ("http", "https") or len(t) > 4000:
        raise WebError("Only websites can be opened: an address that starts with https:// or http://.")
    return t


def _why(error_text: str) -> str:
    code = str(error_text).replace("net::", "").strip()
    if code.startswith("ERR_CERT"):
        return "the website's security certificate is not right"
    return ERRORS.get(code, code or "an unknown problem")


# ------------------------------------------------------------------------------------------ the connection
class _CDP:
    """The DevTools connection: calls wait for their answer; events go to the tab they belong to."""

    def __init__(self, url: str):
        self.ws = WebSocket(url, timeout=10)
        self._id = 0
        self._lock = threading.Lock()
        self._waiting: dict = {}
        self.handlers: dict = {}            # session -> fn(method, params) (it runs on the reading thread)
        self.alive = True
        threading.Thread(target=self._read, name="hidden-web", daemon=True).start()

    def _read(self) -> None:
        try:
            while self.alive:
                got = self.ws.recv(0.5)
                if got is None:
                    continue
                if got[0] == "close":
                    break
                if got[0] != "text":
                    continue
                try:
                    m = json.loads(got[1])
                except ValueError:
                    continue
                if "id" in m:
                    w = self._waiting.pop(m["id"], None)
                    if w is not None:
                        w[1], w[2] = m.get("result"), m.get("error")
                        w[0].set()
                elif "method" in m:
                    fn = self.handlers.get(m.get("sessionId", ""))
                    if fn is not None:
                        try:
                            fn(m["method"], m.get("params") or {})
                        except Exception:
                            log.exception("A hidden web event failed")
        except Exception as exc:
            log.info("The hidden browser's connection ended (%s)", type(exc).__name__)
        finally:
            self.alive = False
            for w in list(self._waiting.values()):
                w[2] = {"message": "the hidden browser closed"}
                w[0].set()
            self._waiting.clear()

    def call(self, method: str, params=None, session=None, timeout: float = 30.0) -> dict:
        if not self.alive:
            raise WebError("The hidden browser is closed.")
        with self._lock:
            self._id += 1
            n = self._id
        w = [threading.Event(), None, None]
        self._waiting[n] = w
        msg = {"id": n, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        try:
            self.ws.send_text(json.dumps(msg))
        except OSError:
            self._waiting.pop(n, None)
            raise WebError("The hidden browser does not answer.") from None
        if not w[0].wait(timeout):
            self._waiting.pop(n, None)
            raise WebError(f"The hidden browser did not answer in {timeout:g} seconds.")
        if w[2]:
            raise WebError(str(w[2].get("message") if isinstance(w[2], dict) else w[2]))
        return w[1] or {}

    def close(self) -> None:
        self.alive = False
        self.ws.close()


class Browser:
    """The hidden Edge (one process, with tabs)."""

    def __init__(self, exe=None, start_timeout: float = 25.0):
        self.exe = exe or find_browser()
        if not self.exe:
            raise WebError("Microsoft Edge was not found (it comes with Windows 10 and 11).")
        self.folder = Path(tempfile.mkdtemp(prefix=PREFIX))
        args = [self.exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.folder}", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio", "--hide-scrollbars",
                f"--window-size={WIDTH},{HEIGHT}", "--disable-features=Translate,msEdgeSidebarV2,msHubApps,MediaRouter,BackForwardCache",
                "--disable-background-networking", "--disable-component-update", "--disable-default-apps", "about:blank"]
        if sys.platform != "win32" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")             # (Linux, as root: the tests)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         creationflags=flags)
        except Exception as exc:                   # (OSError mostly: then no folder is left behind either)
            shutil.rmtree(self.folder, ignore_errors=True)
            raise WebError(f"The hidden browser could not start ({type(exc).__name__}).") from None
        port_file = self.folder / "DevToolsActivePort"
        end = time.monotonic() + start_timeout
        lines = []
        while len(lines) < 2:
            if self.proc.poll() is not None:
                self._gone()
                raise WebError(f"The hidden browser stopped right after its start (code {self.proc.returncode}).")
            if time.monotonic() > end:
                self.close()
                raise WebError(f"The hidden browser did not start in {start_timeout:g} seconds.")
            time.sleep(0.05)
            try:
                lines = port_file.read_text().split()
            except OSError:
                lines = []
        try:
            self.cdp = _CDP(f"ws://127.0.0.1:{int(lines[0])}{lines[1]}")
            self.cdp.call("Browser.setDownloadBehavior", {"behavior": "deny"})
            self.product = str(self.cdp.call("Browser.getVersion").get("product", ""))
        except (WebError, OSError, ValueError) as exc:
            self.close()
            raise WebError(f"The hidden browser does not answer ({type(exc).__name__}).") from None

    def alive(self) -> bool:
        return self.proc.poll() is None and getattr(self, "cdp", None) is not None and self.cdp.alive

    def close(self) -> None:
        cdp = getattr(self, "cdp", None)
        if cdp is not None and cdp.alive:
            try:
                cdp.call("Browser.close", timeout=3)
            except WebError:
                pass
            cdp.close()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
        self._gone()

    def _gone(self) -> None:
        for _ in range(10):                        # (Edge may still hold its files for a moment)
            shutil.rmtree(self.folder, ignore_errors=True)
            if not self.folder.exists():
                return
            time.sleep(0.3)


# ------------------------------------------------------------------------------------------ a tab
_SELECT = r"""(([want, into]) => {
  const norm = s => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
  const shown = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const lists = [...document.querySelectorAll("select")].filter(shown);
  const names = e => [[...(e.labels || [])].map(l => l.innerText).join(" "), e.getAttribute("aria-label"), e.name, e.id, e.title]
    .map(norm).filter(Boolean);
  let e = null;
  if (into) {
    const w = norm(into);
    e = lists.find(x => names(x).includes(w)) || lists.find(x => names(x).some(n => n.includes(w)));
    if (!e) { try { e = document.querySelector(into); } catch (x) { e = null; } }
  } else {
    const f = document.activeElement;
    e = f && f.tagName === "SELECT" ? f : (lists.length === 1 ? lists[0] : null);
  }
  if (!e || e.tagName !== "SELECT") return "nolist";
  const w = norm(want);
  const o = [...e.options].find(x => norm(x.text) === w) || [...e.options].find(x => norm(x.text).includes(w))
    || [...e.options].find(x => norm(x.value) === w);
  if (!o) return "nooption";
  e.value = o.value;
  e.dispatchEvent(new Event("input", {bubbles: true}));
  e.dispatchEvent(new Event("change", {bubbles: true}));
  return "ok";
})"""

_FIND = r"""(([want, kind]) => {
  const norm = s => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
  const w = norm(want);
  const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
  const name = e => norm(e.innerText || e.value || e.getAttribute("aria-label") || e.title || e.alt || e.placeholder);
  let hit = null;
  if (kind === "box") {               // a box to type in: by its label, placeholder, name or id
    const boxes = [...document.querySelectorAll("input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]), textarea, [contenteditable=''], [contenteditable=true]")].filter(shown);
    const names = e => [[...(e.labels || [])].map(l => l.innerText).join(" "), e.getAttribute("aria-label"), e.placeholder, e.name, e.id, e.title]
      .map(norm).filter(Boolean);
    hit = boxes.find(e => names(e).includes(w)) || boxes.find(e => names(e).some(n => n.includes(w)));
  } else {                             // a button, a link ... by its text
    const sel = "a, button, input[type=button], input[type=submit], input[type=reset], input[type=checkbox], input[type=radio], " +
      "[role=button], [role=link], [role=tab], [role=menuitem], [role=checkbox], [onclick], summary, label, option, select";
    const all = [...document.querySelectorAll(sel)].filter(shown);
    hit = all.find(e => name(e) === w) || all.find(e => name(e).includes(w));
    if (!hit && w) hit = [...document.querySelectorAll("body *")].filter(e => shown(e) && name(e).includes(w))
      .sort((a, b) => name(a).length - name(b).length)[0] || null;
  }
  if (!hit) { try { hit = document.querySelector(want); } catch (e) { hit = null; } }     // a CSS selector, like #buy
  if (!hit) return null;
  const a = hit.closest("a");
  if (a) a.removeAttribute("target");                     // (a link opens here, not in a new tab)
  hit.scrollIntoView({block: "center", inline: "center"});
  const r = hit.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, tag: hit.tagName.toLowerCase(), text: name(hit).slice(0, 60)};
})"""


class Tab:
    """One hidden page."""

    def __init__(self, browser: Browser, name: str = "main"):
        self.browser, self.name = browser, name
        cdp = browser.cdp
        self.target = cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        self.session = cdp.call("Target.attachToTarget", {"targetId": self.target, "flatten": True})["sessionId"]
        self._events: list = []
        self._cond = threading.Condition()
        self.crashed = False
        self.dialogs: list = []                   # alert() and the others: answered by themselves (the last 10)
        cdp.handlers[self.session] = self._event
        self.call("Page.enable")
        self.call("Page.setLifecycleEventsEnabled", {"enabled": True})
        self.call("Emulation.setDeviceMetricsOverride", {"width": WIDTH, "height": HEIGHT, "deviceScaleFactor": 1, "mobile": False})
        self.frame = self.call("Page.getFrameTree")["frameTree"]["frame"]["id"]

    def call(self, method: str, params=None, timeout: float = 30.0) -> dict:
        if self.crashed:
            raise WebError("The page crashed. Open it again.")
        return self.browser.cdp.call(method, params, self.session, timeout)

    def alive(self) -> bool:
        return self.browser.alive() and not self.crashed and self.session in self.browser.cdp.handlers

    def _event(self, method: str, p: dict) -> None:
        if method == "Page.lifecycleEvent":
            with self._cond:
                self._events.append((p.get("name"), p.get("loaderId"), p.get("frameId")))
                del self._events[:-200]
                self._cond.notify_all()
        elif method == "Page.javascriptDialogOpening":       # (not on this thread: it reads the answers)
            self.dialogs = (self.dialogs + [f'{p.get("type")}: {str(p.get("message", ""))[:200]}'])[-10:]
            accept = p.get("type") in ("alert", "beforeunload")
            threading.Thread(target=self._dialog, args=(accept,), daemon=True).start()
        elif method == "Inspector.targetCrashed":
            self.crashed = True
            with self._cond:
                self._cond.notify_all()

    def _dialog(self, accept: bool) -> None:
        try:
            self.call("Page.handleJavaScriptDialog", {"accept": accept}, timeout=5)
        except WebError:
            pass

    # -- loading
    def _wait_load(self, loader=None, frame=None, timeout: float = LOAD_TIMEOUT) -> None:
        def seen(names):
            return any(n in names and (loader is None or lo == loader) and (frame is None or fr == frame) for n, lo, fr in self._events)
        end = time.monotonic() + timeout
        with self._cond:
            while not seen({"load"}):
                left = end - time.monotonic()
                if self.crashed:
                    raise WebError("The page crashed.")
                if left <= 0:
                    raise WebError(f"The website did not finish loading in {timeout:g} seconds.")
                self._cond.wait(min(left, 0.5))
            quiet = min(time.monotonic() + 3.0, end)           # then up to 3 s for what its scripts load
            while not seen({"networkIdle", "networkAlmostIdle"}) and time.monotonic() < quiet:
                self._cond.wait(0.1)

    def _clear(self) -> None:
        with self._cond:
            self._events.clear()

    def _after_input(self, timeout: float) -> None:
        """A click or Enter may start loading another page: then wait until it is there."""
        end = time.monotonic() + 0.5
        loader = None
        with self._cond:
            while time.monotonic() < end and loader is None:
                loader = next((lo for n, lo, fr in self._events if n == "init" and fr == self.frame), None)
                if loader is None:
                    self._cond.wait(0.05)
        if loader is not None:
            self._wait_load(loader=loader, timeout=timeout)

    def open(self, url, timeout: float = LOAD_TIMEOUT) -> None:
        url = clean_url(url)
        self._clear()
        start = time.monotonic()
        try:
            r = self.call("Page.navigate", {"url": url}, timeout=timeout)       # (it answers when the website answers)
        except WebError as exc:
            if "did not answer in" in str(exc):
                self._stop_loading()
                raise WebError(f"The website did not answer in {timeout:g} seconds.") from None
            raise
        if r.get("errorText"):
            raise WebError(f"The website could not be opened: {_why(r['errorText'])}.")
        if r.get("loaderId"):
            try:
                self._wait_load(loader=r["loaderId"], timeout=max(0.5, timeout - (time.monotonic() - start)))
            except WebError:
                self._stop_loading()
                raise

    def _stop_loading(self) -> None:
        """After a timeout: the page stops loading (else the next website would wait for it)."""
        try:
            self.call("Page.stopLoading", timeout=5)
        except WebError:
            pass

    def reload(self, timeout: float = LOAD_TIMEOUT) -> None:
        self._clear()
        self.call("Page.reload", {"ignoreCache": True}, timeout=timeout)
        self._wait_load(frame=self.frame, timeout=timeout)

    def back(self, timeout: float = LOAD_TIMEOUT) -> bool:
        h = self.call("Page.getNavigationHistory")
        i = int(h.get("currentIndex", 0))
        entries = h.get("entries") or []
        if i <= 0 or i >= len(entries) or entries[i - 1].get("url") == "about:blank":
            return False
        self._clear()
        self.call("Page.navigateToHistoryEntry", {"entryId": entries[i - 1]["id"]})
        try:
            self._after_input(timeout)              # (a page that does not load again: at once)
        except WebError:
            pass
        return True

    # -- reading
    def js(self, expression: str, timeout: float = 15.0):
        r = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True,
                                           "userGesture": True}, timeout=timeout)
        ex = r.get("exceptionDetails")
        if ex:
            text = ((ex.get("exception") or {}).get("description") or ex.get("text") or "an error").splitlines()[0]
            raise WebError(f"JavaScript: {text[:200]}")
        return (r.get("result") or {}).get("value")

    def text(self, css: str = "") -> str:
        if css:
            got = self.js(f"(() => {{ let e = null; try {{ e = document.querySelector({json.dumps(css)}); }} catch (x) {{}} "
                          "return e ? (e.innerText || e.value || e.textContent || '') : null; })()")
            if got is None:
                raise WebError(f'There is no "{css}" on the page.')
            return str(got)
        return str(self.js("document.body ? document.body.innerText : ''") or "")

    def where(self) -> tuple:
        got = self.js("[location.href, document.title]") or ["", ""]
        return str(got[0]), str(got[1])

    def picture(self, kind: str = "png", quality: int = 70) -> bytes:
        p = {"format": kind}
        if kind == "jpeg":
            p["quality"] = int(quality)
        return base64.b64decode(self.call("Page.captureScreenshot", p, timeout=20)["data"])

    # -- doing (only in the hidden page)
    def click_at(self, x: float, y: float, timeout: float = LOAD_TIMEOUT) -> None:
        self._clear()
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            p = {"type": kind, "x": float(x), "y": float(y), "button": "left" if kind != "mouseMoved" else "none"}
            if kind != "mouseMoved":
                p["clickCount"] = 1
            self.call("Input.dispatchMouseEvent", p)
        self._after_input(timeout)

    def find(self, what: str, kind: str = "click"):
        return self.js(f"{_FIND}({json.dumps([str(what), kind])})")

    def click(self, what: str, timeout: float = LOAD_TIMEOUT):
        """A button, a link ... by its text (or a CSS selector). None if there is none."""
        hit = self.find(what)
        if not hit:
            return None
        self.click_at(hit["x"], hit["y"], timeout)
        return hit

    def type(self, text: str, into: str = "") -> bool:
        """Types into a box (by its label, placeholder, name or id; empty: the one with the cursor).
        What was in the box is replaced."""
        if into:
            hit = self.find(into, "box")
            if not hit:
                return False
            self.click_at(hit["x"], hit["y"])
        ok = self.js("(() => { const e = document.activeElement; if (!e || e === document.body) return false; "
                     "if (e.select) e.select(); else document.execCommand('selectAll'); return true; })()")
        if not ok:
            return False
        self.call("Input.insertText", {"text": str(text)})
        return True

    def count(self, css: str) -> int:
        """How many parts of the page fit a CSS selector (V2.5.0)."""
        got = self.js(f"(() => {{ try {{ return document.querySelectorAll({json.dumps(str(css))}).length; }} catch (e) {{ return -1; }} }})()")
        if got == -1:
            raise WebError(f'"{css}" is not a CSS selector (like #price, .item or button).')
        return int(got or 0)

    def select(self, option: str, into: str = "") -> bool:
        """Chooses an option of a list box (a <select>) by its text (V2.5.0). into: the list's label, name or a CSS
        selector (empty: the list with the cursor, or the only list of the page). False if there is no such list
        or option."""
        return self.js(f"{_SELECT}({json.dumps([str(option), str(into)])})") == "ok"

    def press(self, key: str, timeout: float = LOAD_TIMEOUT) -> None:
        k = KEYS.get(str(key).lower().replace(" ", "").replace("arrow", ""))
        if k is None:
            raise WebError("The key is one of: Enter, Tab, Escape, Backspace, Delete, Space, Up, Down, Left, Right, "
                           "PageUp, PageDown, Home, End.")
        name, code, vk, text = k
        down = {"type": "keyDown" if text else "rawKeyDown", "key": name, "code": code, "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk}
        if text:
            down.update(text=text, unmodifiedText=text)
        self._clear()
        self.call("Input.dispatchKeyEvent", down)
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": name, "code": code, "windowsVirtualKeyCode": vk,
                                             "nativeVirtualKeyCode": vk})
        self._after_input(timeout)

    def insert(self, text: str) -> None:
        """Types at the cursor (the Web page: what you type over its picture)."""
        self.call("Input.insertText", {"text": str(text)})

    def scroll(self, dy: float) -> None:
        self.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": WIDTH / 2, "y": HEIGHT / 2, "deltaX": 0, "deltaY": float(dy)})
        time.sleep(0.15)

    def close(self) -> None:
        self.browser.cdp.handlers.pop(self.session, None)
        try:
            self.browser.cdp.call("Target.closeTarget", {"targetId": self.target}, timeout=5)
        except WebError:
            pass


# ------------------------------------------------------------------------------------------ the app's browser
class Web:
    """The app's hidden browser: it starts when something needs it, and closes after `idle` seconds
    without use. Tabs by name: "main" (the Web page and the macros: the page shows what a macro does)
    and one for each web detector."""

    def __init__(self, exe=None, idle: float = IDLE):
        self.exe = exe
        self.idle = idle
        self._lock = threading.RLock()
        self._browser = None
        self._tabs: dict = {}
        self._used = time.monotonic()
        self._stop = threading.Event()
        self.on_change = None                    # (the page: the browser opened or closed)
        threading.Thread(target=self._clean_old, name="hidden-web-clean", daemon=True).start()

    def is_open(self) -> bool:
        b = self._browser
        return b is not None and b.alive()

    def tab(self, name: str = "main") -> Tab:
        """The tab (it opens the browser and the tab when needed)."""
        with self._lock:
            self._used = time.monotonic()
            t = self._tabs.get(name)
            if t is not None and t.alive():
                return t
            if not self.is_open():
                self._start()
            t = Tab(self._browser, name)
            self._tabs[name] = t
            return t

    def has(self, name: str = "main") -> bool:
        t = self._tabs.get(name)
        return t is not None and t.alive()

    def touch(self) -> None:
        self._used = time.monotonic()

    def close_tab(self, name: str) -> None:
        with self._lock:
            t = self._tabs.pop(name, None)
        if t is not None:
            t.close()

    def close_page(self, name: str = "main") -> bool:
        """Closes one page, and the whole browser when no other page is open (a detector's).
        True if the browser closed (then it forgot everything)."""
        with self._lock:
            others = any(n != name for n in self._tabs)
        if others:
            self.close_tab(name)
            return False
        self.close()
        return True

    def close(self) -> None:
        """Closes the browser: it forgets everything (the next use starts a new, empty one)."""
        with self._lock:
            b, self._browser, self._tabs = self._browser, None, {}
        if b is not None:
            b.close()
            self._changed()

    def shutdown(self) -> None:
        self._stop.set()
        self.close()

    def _start(self) -> None:
        old = self._browser
        if old is not None:
            old.close()
        self._tabs = {}
        self._browser = Browser(self.exe)
        threading.Thread(target=self._watch, args=(self._browser,), name="hidden-web-idle", daemon=True).start()
        self._changed()

    def _watch(self, browser) -> None:
        while not self._stop.wait(2.0):
            if self._browser is not browser:
                return
            if not browser.alive():
                with self._lock:
                    if self._browser is browser:
                        self._browser, self._tabs = None, {}
                browser.close()
                self._changed()
                return
            if time.monotonic() - self._used > self.idle:
                with self._lock:
                    if self._browser is browser and time.monotonic() - self._used > self.idle:
                        self._browser, self._tabs = None, {}
                    else:
                        continue
                browser.close()
                self._changed()
                return

    def _changed(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                log.exception("The page could not be told about the hidden browser")

    @staticmethod
    def _clean_old() -> None:
        """Folders of a hidden browser that did not close well (AutoKit crashed): older than a day."""
        try:
            base = Path(tempfile.gettempdir())
            for p in base.glob(PREFIX + "*"):
                if p.is_dir() and time.time() - p.stat().st_mtime > 86400:
                    shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass
