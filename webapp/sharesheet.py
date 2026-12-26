"""Windows' own Share window for one file: the apps on this PC that can take files (WhatsApp, mail,
a PC or phone nearby ...). Which apps are in it is up to Windows and to those apps.

Runs as its own small process:  python -m webapp.sharesheet FILE TITLE [WINDOW]
It prints one JSON line for everything that happens: {"ev": "shown"}, {"ev": "app", "name": "WhatsApp"},
{"ev": "done"}, {"ev": "cancelled"} or {"ev": "error", "text": ...}.

Windows opens it only for a window of the program that asks, and AutoKit's window belongs to
Microsoft Edge. So this process has a window of its own: it lies exactly over AutoKit's (that is
where the Share window opens), nobody can see it, clicks go through it, and it is gone at the end.
When the Share window closes, the keyboard goes back to AutoKit's window and not to this one.
"""
from __future__ import annotations

import json
import sys
import threading

LONGEST = 10 * 60 * 1000       # ms: the app you chose may still be reading the file
NEED = "winrt-Windows.ApplicationModel.DataTransfer.Interop winrt-Windows.Storage"


def say(ev: str, **more) -> None:
    print(json.dumps(dict(more, ev=ev)), flush=True)


def _file(path: str):
    """The file in the form that Windows shares. (Windows answers later, and the thread with the
    window must not wait for that: another thread does.)"""
    from winrt.runtime import ApartmentType, init_apartment
    from winrt.windows.storage import StorageFile
    box: dict = {}

    def get():
        try:
            init_apartment(ApartmentType.MULTI_THREADED)
            box["file"] = StorageFile.get_file_from_path_async(path).get()
        except Exception as exc:      # noqa: BLE001  (it is said on the other thread)
            box["problem"] = exc
    t = threading.Thread(target=get, daemon=True)
    t.start()
    t.join(15)
    if "file" not in box:
        raise box.get("problem") or TimeoutError("Windows did not open the file")
    return box["file"]


class Window:
    """A window that nobody sees, over the window `over`."""

    def __init__(self, over: int):
        import ctypes
        from ctypes import wintypes as w
        self.ct, self.w = ctypes, w
        u = self.u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class CLASS(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("proc", PROC), ("extra", ctypes.c_int), ("extra2", ctypes.c_int), ("instance", w.HINSTANCE),
                        ("icon", w.HICON), ("cursor", w.HANDLE), ("brush", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.CreateWindowExW.restype = w.HWND
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        u.SetLayeredWindowAttributes.argtypes = [w.HWND, w.COLORREF, ctypes.c_ubyte, w.DWORD]
        for name in ("DestroyWindow", "IsWindow", "IsIconic"):
            getattr(u, name).argtypes = [w.HWND]
        u.GetForegroundWindow.restype = w.HWND
        u.KillTimer.argtypes = [w.HWND, ctypes.c_size_t]
        u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p]
        u.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
        k.GetModuleHandleW.restype = w.HINSTANCE
        k.GetModuleHandleW.argtypes = [w.LPCWSTR]

        self.away = False                                       # did another window (the Share window) get the keyboard?

        def proc(hwnd, msg, wp, lp):
            if msg == 0x0006:                                   # WM_ACTIVATE: this window loses or gets the keyboard
                if not wp & 0xFFFF:
                    self.away = True
                elif self.away:
                    u.SetTimer(hwnd, 2, 400, None)              # (a moment later: the Share window may come back at once)
            elif msg == 0x0113 and wp == 2:
                u.KillTimer(hwnd, 2)
                if over and u.GetForegroundWindow() == hwnd:
                    from core import winutil
                    winutil.to_front(over)
            elif msg == 0x0113:                                 # WM_TIMER: long enough
                u.DestroyWindow(hwnd)
            elif msg == 0x0002:                                 # WM_DESTROY
                u.PostQuitMessage(0)
            else:
                return u.DefWindowProcW(hwnd, msg, wp, lp)
            return 0
        self._proc = PROC(proc)                                 # (kept: Windows calls it)
        here = k.GetModuleHandleW(None)
        self._class = CLASS(proc=self._proc, instance=here, name="AutoKitShare")
        u.RegisterClassW(ctypes.byref(self._class))
        r = w.RECT(200, 200, 1000, 800)
        if over and u.IsWindow(over) and not u.IsIconic(over):
            u.GetWindowRect(over, ctypes.byref(r))
        # no button on the taskbar, see-through, clicks go through it (and its title is not exactly "AutoKit": winutil.autokit_windows)
        self.hwnd = u.CreateWindowExW(0x00080000 | 0x80 | 0x20, "AutoKitShare", "AutoKit - Share", 0x80000000, r.left, r.top, r.right - r.left, r.bottom - r.top,
                                      None, None, here, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        u.SetLayeredWindowAttributes(self.hwnd, 0, 1, 2)
        u.ShowWindow(self.hwnd, 5)

    def end(self) -> None:
        self.u.PostMessageW(self.hwnd, 0x0010, 0, 0)            # WM_CLOSE (from any thread)

    def run(self, longest: int) -> None:
        self.u.SetTimer(self.hwnd, 1, longest, None)
        msg = self.w.MSG()
        while self.u.GetMessageW(self.ct.byref(msg), None, 0, 0) > 0:
            self.u.TranslateMessage(self.ct.byref(msg))
            self.u.DispatchMessageW(self.ct.byref(msg))


def main(path: str, title: str, over: int = 0) -> None:
    try:
        share(path, title, over)
    except ImportError as exc:
        say("error", text=f"A library for it is missing ({exc.name or exc}).", need=NEED)
    except Exception as exc:      # noqa: BLE001  (an older Windows, a policy of the PC ...)
        say("error", text=f"{type(exc).__name__}: {exc}"[:300])


def share(path: str, title: str, over: int) -> None:
    from core import display, winutil
    display.enable_dpi_awareness()
    from winrt.runtime import ApartmentType, init_apartment
    from winrt.windows.applicationmodel.datatransfer import DataPackageOperation
    from winrt.windows.applicationmodel.datatransfer.interop import get_for_window, show_share_ui_for_window
    item = _file(path)
    init_apartment(ApartmentType.SINGLE_THREADED)
    window = Window(over)
    state = {"app": False}

    def ended(ev):
        say(ev)
        window.end()

    def wanted(_sender, args):
        """Windows asks what it is about."""
        data = args.request.data
        data.properties.title = title
        data.properties.description = "From AutoKit"
        data.requested_operation = DataPackageOperation.COPY
        data.set_storage_items([item])
        try:                          # (Windows 10 from 2018)
            data.add_share_completed(lambda _s, _a: ended("done"))
            data.add_share_canceled(lambda _s, _a: ended("cancelled"))
        except (AttributeError, OSError):
            pass

    def chosen(_sender, args):
        state["app"] = True
        say("app", name=str(args.application_name or "")[:60])

    manager = get_for_window(window.hwnd)
    manager.add_data_requested(wanted)
    manager.add_target_application_chosen(chosen)
    winutil.to_front(window.hwnd)
    show_share_ui_for_window(window.hwnd)
    say("shown")
    window.run(LONGEST)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if sys.argv[3:] else 0)
