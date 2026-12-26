"""The app's icon in the taskbar corner (the "tray", Windows): a click shows the window, a
right-click opens a menu - start or stop a tool, stop everything, quit. Plain Windows calls
through ctypes (no extra library). It runs on its own thread with its own little window."""
from __future__ import annotations

import logging
import sys
import threading

from core import tools
from core.winapi import windll

log = logging.getLogger(__name__)
AVAILABLE = sys.platform == "win32"
ID_SHOW, ID_STOP, ID_QUIT, ID_TOOL = 1, 50, 99, 100
WM_TRAY = 0x8000 + 1          # WM_APP + 1: what the icon sends to the window


def menu_items(ctl) -> list:
    """(id, text, checked) of the menu; id None = a line between parts."""
    items = [(ID_SHOW, "Show AutoKit", False), (None, "", False)]
    for i, t in enumerate(tools.TOOLS):
        if t.runnable and t.id in ctl.tools:
            key = ctl.key_texts()["tool_keys"].get(t.id) or ""
            running = ctl.tools[t.id].runner.running
            items.append((ID_TOOL + i, f"{'Stop' if running else 'Start'} {t.name}" + (f"\t{key}" if key else ""), running))
    items += [(None, "", False), (ID_STOP, "Stop everything\t" + ctl.key_texts()["emergency"], False),
              (ID_QUIT, "Quit AutoKit", False)]
    return items


def tooltip(ctl) -> str:
    running = [ctl.tools[t].tool.name for t in ctl.tools if ctl.tools[t].runner.running]
    return ("AutoKit" + (" - running: " + ", ".join(running) if running else ""))[:127]


def command(ctl, cmd: int) -> None:
    """What a menu choice does (the app's thread)."""
    if cmd == ID_SHOW:
        ctl.window_show()
    elif cmd == ID_STOP:
        ctl.emergency_stop()
    elif cmd == ID_QUIT:
        ctl.window_close()
    elif ID_TOOL <= cmd < ID_TOOL + len(tools.TOOLS):
        tool = ctl.tools.get(tools.TOOLS[cmd - ID_TOOL].id)
        if tool is not None:
            result = tool.toggle()
            if not result.get("ok"):
                ctl.toast(f"{tool.tool.name}: {result.get('message')}", "error", 6000)


class Tray:
    def __init__(self, ctl):
        self.ctl = ctl
        self.hwnd = None
        self.ok = False
        self._ready = threading.Event()
        self._thread = None
        self._nid = None

    # -- start / stop ------------------------------------------------------------------------------
    def start(self) -> bool:
        if not AVAILABLE:
            return False
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self._thread.start()
        self._ready.wait(3)
        return self.ok

    def stop(self) -> None:
        if self.hwnd:
            self._u.PostMessageW(self.hwnd, 0x0010, 0, 0)            # WM_CLOSE
        if self._thread is not None:
            self._thread.join(2)

    def update(self) -> None:
        """A new tooltip (which tools run)."""
        if self.ok and self._nid is not None:
            self._nid.szTip = tooltip(self.ctl)
            self._s.Shell_NotifyIconW(1, self._byref(self._nid))     # NIM_MODIFY

    def try_again(self) -> None:
        """While Windows starts, the taskbar may not be there yet."""
        if not self.ok and self.hwnd and self._nid is not None:
            self.ok = bool(self._s.Shell_NotifyIconW(0, self._byref(self._nid)))

    def say(self, text: str) -> None:
        """A message of Windows next to the icon (only while AutoKit has no window that could show it)."""
        if self.ok and self._nid is not None:
            self._nid.uFlags |= 0x10                                 # NIF_INFO
            self._nid.szInfoTitle, self._nid.szInfo, self._nid.dwInfoFlags = "AutoKit", text[:255], 0x10 | 0x80      # no sound, quiet time
            self._s.Shell_NotifyIconW(1, self._byref(self._nid))
            self._nid.uFlags &= ~0x10

    # -- the tray thread ------------------------------------------------------------------------------
    def _run(self) -> None:
        try:
            self._setup()
        except Exception:
            log.exception("The tray icon could not start")
            self._ready.set()
            return
        msg = self._wt.MSG()
        while self._u.GetMessageW(self._byref(msg), None, 0, 0) > 0:
            self._u.TranslateMessage(self._byref(msg))
            self._u.DispatchMessageW(self._byref(msg))
        # the class goes too, so a new tray (switched off and on) gets its own message handler
        try:
            self._u.UnregisterClassW("AutoKitTray", self._hinst)
        except Exception:
            log.debug("UnregisterClassW", exc_info=True)
        self.hwnd = None

    def _setup(self) -> None:
        import ctypes
        from ctypes import wintypes as wt
        self._ct, self._wt, self._byref = ctypes, wt, ctypes.byref
        u, k, s = windll.user32, windll.kernel32, windll.shell32
        self._u, self._s = u, s
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.restype = wt.HWND
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        u.LoadImageW.restype = wt.HANDLE
        u.LoadIconW.restype = wt.HICON
        u.CreatePopupMenu.restype = wt.HMENU
        u.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
        u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
        u.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
        u.DestroyMenu.argtypes = [wt.HMENU]
        u.SetForegroundWindow.argtypes = [wt.HWND]
        u.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
        u.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
        k.GetModuleHandleW.restype = wt.HMODULE
        k.GetModuleHandleW.argtypes = [wt.LPCWSTR]

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                        ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                        ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                        ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                        ("guidItem", ctypes.c_ubyte * 16), ("hBalloonIcon", wt.HICON)]

        self._taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
        self._proc = WNDPROC(self._wndproc)          # kept: Windows calls it
        hinst = self._hinst = k.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "AutoKitTray"
        u.RegisterClassW(self._byref(wc))           # (0 when it is already there: fine)
        self.hwnd = u.CreateWindowExW(0, "AutoKitTray", "AutoKit tray", 0, 0, 0, 0, 0,
                                      None, None, hinst, None)
        if not self.hwnd:
            raise OSError("CreateWindowExW failed")
        icon = None
        path = _icon_file()
        if path is not None:
            icon = u.LoadImageW(None, str(path), 1, 0, 0, 0x10 | 0x40)     # IMAGE_ICON, LR_LOADFROMFILE | LR_DEFAULTSIZE
        if not icon:
            icon = u.LoadIconW(None, ctypes.c_void_p(32512))               # IDI_APPLICATION
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = 0x1 | 0x2 | 0x4                                       # NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = icon
        nid.szTip = tooltip(self.ctl)
        self._nid = nid
        self.ok = bool(s.Shell_NotifyIconW(0, self._byref(nid)))           # NIM_ADD
        self._ready.set()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam == 0x0202:                                       # WM_LBUTTONUP: show the window
                    self._to_app(ID_SHOW)
                elif lparam in (0x0205, 0x007B):                           # WM_RBUTTONUP, WM_CONTEXTMENU
                    self._menu()
                return 0
            if msg == 0x0111:                                              # WM_COMMAND (also from the self-test)
                self._to_app(wparam & 0xFFFF)
                return 0
            if msg == self._taskbar_created and self._nid is not None:     # Explorer restarted (or Windows just starts): add it again
                self.ok = bool(self._s.Shell_NotifyIconW(0, self._byref(self._nid)))
                return 0
            if msg == 0x0002:                                              # WM_DESTROY
                if self._nid is not None:
                    self._s.Shell_NotifyIconW(2, self._byref(self._nid))   # NIM_DELETE
                self.ok = False
                self._u.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("Tray message failed")
        return self._u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _to_app(self, cmd: int) -> None:
        """Menu choices run on the app's thread (not this one: it must keep answering Windows)."""
        self.ctl.loop.after(0, command, self.ctl, cmd)

    def _menu(self) -> None:
        ct, u = self._ct, self._u
        items = self.ctl.loop.call(menu_items, self.ctl)
        menu = u.CreatePopupMenu()
        for cmd, text, checked in items:
            if cmd is None:
                u.AppendMenuW(menu, 0x800, 0, None)                         # MF_SEPARATOR
            else:
                u.AppendMenuW(menu, 0x8 if checked else 0, cmd, text)      # MF_CHECKED
        pt = self._wt.POINT()
        u.GetCursorPos(self._byref(pt))
        u.SetForegroundWindow(self.hwnd)                                   # so the menu closes when you click elsewhere
        cmd = u.TrackPopupMenu(menu, 0x0002 | 0x0100 | 0x0080, pt.x, pt.y, 0, self.hwnd, None)   # RIGHTBUTTON|RETURNCMD|NONOTIFY
        u.PostMessageW(self.hwnd, 0, 0, 0)                                 # WM_NULL (a Windows rule for tray menus)
        u.DestroyMenu(menu)
        if cmd:
            self._to_app(cmd)


def _icon_file():
    """The app's icon (webui/icon.ico), or one made with Pillow, or None."""
    from core import paths
    shipped = paths.RES_DIR / "webui" / "icon.ico"
    if shipped.is_file():
        return shipped
    path = paths.sub_dir() / "app.ico"
    if path.is_file():
        return path
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 61, 61), radius=14, fill=(20, 184, 166, 255))
        d.polygon([(36, 8), (16, 36), (30, 36), (26, 56), (48, 26), (34, 26), (38, 8)], fill=(11, 18, 32, 255))
        img.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
        return path
    except Exception:
        return None
