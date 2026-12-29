"""The hidden web browser: Microsoft Edge without a window ("headless"), driven through the DevTools
protocol (a WebSocket that only this computer can reach).

The Web page, the Web... macro commands and the website detectors use it. It never touches your
mouse, keyboard or windows: its clicks and keys go only into the hidden page. It starts with an empty
profile in a temporary folder, and its pages open in a private context (like InPrivate: no history,
and websites do not get the Microsoft account that Edge may connect to a new profile); downloads are
off. It forgets everything when it closes: after IDLE seconds without use, with WebClose(), and when
AutoKit closes.

Edge may end at once and start itself once more through Windows: when AutoKit runs as administrator
(Edge starts again as a normal program), or when it would get compatibility settings of Windows from
AutoKit (for blurry or scaled windows; AutoKit does not give them to Edge any more). That new Edge uses
the same folder, so AutoKit waits for it and uses it. A hidden Edge that is left over (AutoKit crashed)
is closed at the next start; a note in its folder (OWNER) tells which AutoKit it belongs to, so another
AutoKit that still runs keeps its own.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import installed
from .wsclient import WebSocket

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 1280, 800
IDLE = 300.0                   # seconds without use: it closes (and starts again by itself when needed)
LOAD_TIMEOUT = 30.0
PREFIX = "AutoKit web "        # its temporary folder (deleted when it closes; old ones at the next start)
OWNER = "AutoKit owner.json"   # in that folder: which AutoKit started it (its process and when that began)
_MINE: set = set()             # the folders of the hidden browsers this AutoKit started (until they are gone)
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

    def __init__(self, url: str, timeout: float = 10):
        self.ws = WebSocket(url, timeout=timeout)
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


# ------------------------------------------------------------------------------------------ processes
def _started(pid) -> int | None:
    """When a process began (so a later process with the same number is not taken for it), or None."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32")
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(ctypes.c_ulonglong),) * 4
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            h = k.OpenProcess(0x1000, False, int(pid))           # (PROCESS_QUERY_LIMITED_INFORMATION)
            if not h:
                return None
            try:
                times = [ctypes.c_ulonglong() for _ in range(4)]
                ok = k.GetProcessTimes(h, *[ctypes.byref(t) for t in times])
                return int(times[0].value) if ok else None
            finally:
                k.CloseHandle(h)
        with open(f"/proc/{int(pid)}/stat", encoding="ascii", errors="replace") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError, AttributeError, TypeError):
        return None


def _alive(pid) -> bool | None:
    """Does this process still run? None: Windows does not tell it (the process belongs to another account:
    when AutoKit runs as administrator with Windows' Administrator protection, Edge runs as you)."""
    if not pid:
        return False
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            h = k.OpenProcess(0x1000, False, int(pid))
            if not h:
                return None if ctypes.get_last_error() == 5 else False         # (5: ERROR_ACCESS_DENIED)
            try:
                code = wintypes.DWORD()
                return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259     # (STILL_ACTIVE)
            finally:
                k.CloseHandle(h)
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except (OSError, ValueError, AttributeError, TypeError):
        return False
    try:                                            # (Linux: a process that ended, but nobody asked about it yet)
        with open(f"/proc/{int(pid)}/stat", encoding="ascii", errors="replace") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _end(pid) -> None:
    """Ends a process (a hidden Edge that does not close by itself)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32")
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            h = k.OpenProcess(0x0001, False, int(pid))           # (PROCESS_TERMINATE)
            if h:
                try:
                    k.TerminateProcess(h, 1)
                finally:
                    k.CloseHandle(h)
        else:
            os.kill(int(pid), 9)
    except (OSError, ValueError, AttributeError, TypeError):
        pass


def _wait_end(pid, seconds: float) -> bool:
    """Waits until the process ends. (When Windows does not tell whether it runs, it does not wait.)"""
    end = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


def _edge_of(folder: Path) -> int | None:
    """The process of the Edge that uses this folder, or None (Windows: Edge's hidden message window is
    named after its folder)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        u.FindWindowExW.restype = wintypes.HWND
        u.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
        u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        hwnd = u.FindWindowExW(wintypes.HWND(-3), None, "Chrome_MessageWindow", str(folder))   # (-3: HWND_MESSAGE)
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None
    except (OSError, AttributeError, ValueError, TypeError):
        return None


def _admin() -> bool:
    """Does AutoKit run as administrator?"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


def _why_again() -> str:
    """For the log: what may make Edge start itself once more (administrator, Windows' compatibility
    settings for AutoKit, a job of Windows that AutoKit runs in)."""
    found = ["AutoKit runs as administrator"] if _admin() else []
    layer = os.environ.get("__COMPAT_LAYER")
    if layer:
        found.append(f"Windows' compatibility settings for AutoKit: {layer.strip()[:80]}")
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32")
            k.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
            inside = wintypes.BOOL()
            if k.IsProcessInJob(wintypes.HANDLE(-1), None, ctypes.byref(inside)) and inside.value:
                found.append("AutoKit runs in a job of Windows")
        except (OSError, AttributeError):
            pass
    return f" ({'; '.join(found)})" if found else ""


def _browser_pid(cdp) -> int | None:
    """The process of the browser behind this connection (it tells it itself)."""
    try:
        found = cdp.call("SystemInfo.getProcessInfo", timeout=5).get("processInfo") or []
    except WebError:
        return None
    return next((int(p["id"]) for p in found if isinstance(p, dict) and p.get("type") == "browser" and p.get("id")), None)


def _mark(folder: Path) -> None:
    """The note in the folder: this AutoKit started it."""
    try:
        (folder / OWNER).write_text(json.dumps({"pid": os.getpid(), "started": _started(os.getpid())}), encoding="utf-8")
    except OSError:
        pass


def _owner_runs(folder: Path) -> bool | None:
    """True: the AutoKit that started this hidden browser still runs. False: it is gone. None: there is no note
    (an older AutoKit, or the folder is just being made)."""
    try:
        note = json.loads((folder / OWNER).read_text(encoding="utf-8"))
        pid, started = int(note["pid"]), note.get("started")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    state = _alive(pid)
    if state is False:
        return False
    if state is None:
        return True                                    # (Windows does not tell it: it stays)
    return started is None or _started(pid) in (None, started)


def _age(folder: Path) -> float:
    """Seconds since the folder was made."""
    try:
        st = folder.stat()
        born = getattr(st, "st_birthtime", None)
        if born is None:
            lock = folder / "lockfile"
            born = lock.stat().st_mtime if lock.exists() else st.st_mtime
        return time.time() - born
    except OSError:
        return 0.0


def _new_folder() -> Path:
    """A new folder for a hidden Edge, in the temporary folder. Not tempfile.mkdtemp(): on Windows its folder
    is only for the account that makes it, and when AutoKit runs as administrator with Windows' Administrator
    protection, that is another account than the one Edge starts itself again as (Edge does not run as
    administrator): that Edge could not use its folder. This folder gets the rights of the temporary folder
    (you and the administrators)."""
    base = Path(tempfile.gettempdir())
    for _ in range(50):
        folder = base / (PREFIX + secrets.token_hex(4))
        try:
            folder.mkdir(mode=0o777 if sys.platform == "win32" else 0o700)
            return folder
        except FileExistsError:
            continue
    raise FileExistsError(str(base / PREFIX))


def _delete(folder: Path, tries: int = 10) -> bool:
    """Deletes the folder (Edge may still hold its files for a moment). True if it is gone."""
    for _ in range(tries):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        time.sleep(0.3)
    return False


def close_leftover(folder: Path, quick: bool = False) -> bool:
    """Closes a hidden Edge that was left over, and deletes its folder. True if the folder is gone.
    quick: shorter waits (when AutoKit closes)."""
    pid, cdp = None, None
    try:
        lines = (folder / "DevToolsActivePort").read_text().split()
        cdp = _CDP(f"ws://127.0.0.1:{int(lines[0])}{lines[1]}", timeout=1 if quick else 3)
    except (OSError, ValueError, IndexError, WebError):
        cdp = None
    if cdp is not None:
        try:
            pid = _browser_pid(cdp)
            cdp.call("Browser.close", timeout=1 if quick else 3)
        except WebError:
            pass
        finally:
            cdp.close()
    pid = pid or _edge_of(folder)
    if pid and not _wait_end(pid, 1 if quick else 4):
        _end(pid)
        _wait_end(pid, 0.5 if quick else 3)
    gone = _delete(folder, 2 if quick else 5)
    if gone:
        _MINE.discard(folder)
        log.info("A hidden browser that was left over is closed")
    return gone


def clean_leftovers(mine: bool = False, budget: float | None = None) -> int:
    """Closes the hidden browsers that were left over: mine=False: those of an AutoKit that is gone (it
    crashed) or of an older AutoKit; mine=True: this AutoKit's own (when it closes). budget: at most so many
    seconds (the rest waits for the next start). How many it closed."""
    n, end = 0, (None if budget is None else time.monotonic() + budget)
    if mine:
        folders = [p for p in list(_MINE) if p.exists()]
        _MINE.intersection_update(folders)
    else:
        try:
            folders = [p for p in Path(tempfile.gettempdir()).glob(PREFIX + "*") if p.is_dir() and p not in _MINE]
        except OSError:
            folders = []
    for p in folders:
        if end is not None and time.monotonic() > end:
            break
        if not mine:
            owner = _owner_runs(p)
            if owner or (owner is None and _age(p) < 60):
                continue                            # (another AutoKit's, or it is just being made)
        try:
            n += close_leftover(p, quick=end is not None)
        except Exception:
            log.exception("A hidden browser that was left over could not be closed")
    return n


class Browser:
    """The hidden Edge (one process, with tabs)."""
    told = False                                       # (the log has the compatibility settings already)

    def __init__(self, exe=None, start_timeout: float = 25.0, stop: threading.Event | None = None):
        self.exe = exe or find_browser()
        if not self.exe:
            raise WebError("Microsoft Edge was not found (it comes with Windows 10 and 11).")
        self.stop = stop                                   # (set when AutoKit closes: a start stops at once)
        try:
            self.folder = _new_folder()
        except OSError as exc:
            raise WebError(f"The hidden browser could not make its folder ({type(exc).__name__}).") from None
        _MINE.add(self.folder)
        _mark(self.folder)
        self.pid, self.again, self.context, self.proc = None, False, None, None
        args = [self.exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.folder}", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio", "--hide-scrollbars",
                f"--window-size={WIDTH},{HEIGHT}", "--disable-features=Translate,msEdgeSidebarV2,msHubApps,MediaRouter,BackForwardCache",
                "--disable-background-networking", "--disable-component-update", "--disable-default-apps", "about:blank"]
        if sys.platform != "win32" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")             # (Linux, as root: the tests)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        if os.environ.get("__COMPAT_LAYER") and not Browser.told:
            Browser.told = True
            log.info("AutoKit has compatibility settings of Windows (%s): Edge does not get them",
                     os.environ["__COMPAT_LAYER"].strip()[:80])
        try:                                           # (without them: else Edge starts itself once more)
            self.proc = subprocess.Popen(args, cwd=tempfile.gettempdir(), env=installed.child_env(), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        except Exception as exc:                   # (OSError mostly: then no folder is left behind either)
            self._gone()
            raise WebError(f"The hidden browser could not start ({type(exc).__name__}).") from None
        self.pid = self.proc.pid
        url = self._address(start_timeout)
        try:
            self.cdp = _CDP(url)
            if self.again:
                self.pid = _browser_pid(self.cdp) or _edge_of(self.folder)
            self.cdp.call("Browser.setDownloadBehavior", {"behavior": "deny"})
            self.product = str(self.cdp.call("Browser.getVersion").get("product", ""))
            try:                                       # (its pages: in a private context, like InPrivate)
                self.context = self.cdp.call("Target.createBrowserContext").get("browserContextId")
                self.cdp.call("Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": self.context})
            except WebError:
                self.context = None
        except (WebError, OSError, ValueError) as exc:
            self.close()
            raise WebError(f"The hidden browser does not answer ({type(exc).__name__}).") from None

    def _address(self, timeout: float) -> str:
        """The address of its DevTools connection, from the file Edge writes into its folder. Edge may end at once
        and start itself once more with the same folder (see the top of this file): then the new Edge writes it,
        and AutoKit uses that one."""
        port_file = self.folder / "DevToolsActivePort"
        end = time.monotonic() + timeout
        ended = None
        while True:
            try:
                lines = port_file.read_text().split()
                if len(lines) >= 2:
                    return f"ws://127.0.0.1:{int(lines[0])}{lines[1]}"
            except (OSError, ValueError):
                pass
            code = self.proc.poll()
            if code is not None and ended is None:
                ended, self.again = time.monotonic(), True
                log.info("Edge ended at once (code %s)%s: AutoKit waits for the Edge it starts once more", code, _why_again())
            if code not in (None, 0) and time.monotonic() - ended > 5:
                self.close()                           # (it stopped with an error, and no other Edge came)
                raise WebError(f"The hidden browser stopped right after its start (code {code}).")
            if self.stop is not None and self.stop.is_set():
                self.close()
                raise WebError("AutoKit is closing.")
            if time.monotonic() > end:
                self.close()
                if not self.again:
                    raise WebError(f"The hidden browser did not start in {timeout:g} seconds.")
                raise WebError(f"Edge started itself once more, but it did not answer in {timeout:g} seconds."
                               + (" AutoKit runs as administrator: start AutoKit the normal way and try again."
                                  if _admin() else ""))
            time.sleep(0.05)

    def alive(self) -> bool:
        cdp = getattr(self, "cdp", None)
        if cdp is None or not cdp.alive:
            return False
        if self.again:                                 # (the Edge that started itself once more)
            return self.pid is None or _alive(self.pid) is not False
        return self.proc.poll() is None

    def close(self) -> None:
        cdp = getattr(self, "cdp", None)
        if cdp is not None and cdp.alive:
            try:
                cdp.call("Browser.close", timeout=3)
            except WebError:
                pass
            cdp.close()
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    pass
        if self.again:
            pid = self.pid if self.pid != getattr(proc, "pid", None) else None
            pid = pid or _edge_of(self.folder)
            if pid and not _wait_end(pid, 5):
                _end(pid)
                _wait_end(pid, 3)
        self._gone()

    def _gone(self) -> None:
        if _delete(self.folder) and (not self.again or getattr(self, "cdp", None) is not None):
            _MINE.discard(self.folder)              # (else: the Edge it started once more may still come; see Web.shutdown)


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
        where = {"url": "about:blank"}
        if browser.context:
            where["browserContextId"] = browser.context          # (the private context)
        self.target = cdp.call("Target.createTarget", where)["targetId"]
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

    def shutdown(self, wait: float = 3.0) -> None:
        """AutoKit closes: the hidden browser closes, and this AutoKit's left-over ones (an Edge that started
        itself once more too late). It waits at most `wait` seconds, so that AutoKit's end is never stuck (a
        browser that is just starting stops at once); what is not closed then is closed at the next start."""
        self._stop.set()

        def end():
            try:
                self.close()
                clean_leftovers(mine=True, budget=1.5)
            except Exception:
                log.exception("The hidden browser could not close")
        t = threading.Thread(target=end, name="hidden-web-end", daemon=True)
        t.start()
        t.join(wait)

    def _start(self) -> None:
        old = self._browser
        if old is not None:
            old.close()
        self._tabs = {}
        self._browser = Browser(self.exe, stop=self._stop)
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
        """Hidden browsers that were left over (an AutoKit crashed, or an older AutoKit did not see that Edge
        started itself once more): closed, and their folders deleted."""
        try:
            n = clean_leftovers()
            if n:
                log.info("%d hidden browser(s) that were left over are closed", n)
        except Exception:
            log.exception("The hidden browsers that were left over could not be closed")
