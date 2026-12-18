"""The screen overlays: small always-on-top boxes that show the stopwatch, the timer, the
clock, which tool is running, a macro variable or your own text - over any game or app.

Runs as its own process (python -m webapp.hud), started by the app. It reads commands as
JSON lines on stdin and writes events (an overlay was dragged) as JSON lines on stdout:
  {"op": "config", "overlays": [...]}   which overlays, what they show, how they look
  {"op": "state", "sw": {...}, "timer": {...}}   the stopwatch and the timer changed
  {"op": "tools", "tools": {...}}   {"op": "vars", "vars": {...}}
  {"op": "move", "on": true}   drag mode (even click-through overlays can be dragged)
  {"op": "flash", "text": "...", "ms": 3000}   a big message for a moment
  {"op": "box", "rect": [x, y, w, h], "text": "...", "good": true, "ms": 2200}   a frame around a spot
  {"op": "quit"}
The stopwatch and the timer count on their own here (from the last "state"), so the app
sends nothing while they run. HudModel (what each overlay says) needs no window: it is
tested on its own.
"""
from __future__ import annotations

import json
import queue
import re
import sys
import threading
import time

from core import display, timefmt
from core.winapi import windll

KEY = "#010203"                 # the "see-through" color (rounded corners, no background)
STATUS_COLORS = {"Running": "#8BFF8B", "Paused": "#FFD27F", "Idle": "#BFBFBF"}
SIZES = {"big": 1.35, "normal": 1.0, "small": 0.65}
IS_WINDOWS = sys.platform == "win32"


def _number(value, default: int, lo: int, hi: int) -> int:
    try:
        return int(max(lo, min(hi, float(value))))
    except (TypeError, ValueError, OverflowError):
        return default


def clean_overlay(ov: dict) -> dict:
    """The settings of one overlay with every value usable: one odd value (from a damaged
    settings file, or a text typed into a number box) must not stop all the overlays."""
    out = dict(ov)
    for key, default, lo, hi in (("margin", 12, 0, 2000), ("opacity", 80, 5, 100), ("size", 18, 6, 200), ("pad", 14, 0, 200),
                                 ("radius", 14, 0, 200), ("x", 0, -20_000, 20_000), ("y", 0, -20_000, 20_000)):
        out[key] = _number(ov.get(key, default), default, lo, hi)
    for key, default in (("color", "#FFFFFF"), ("bg", "#3A3A3A")):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(ov.get(key) or "")):
            out[key] = default
        elif str(ov[key]).upper() == KEY:            # the see-through color itself would be a hole
            out[key] = "#000000"
    out["font"] = str(ov.get("font") or "Consolas")[:60]
    out["align"] = ov.get("align") if ov.get("align") in ("left", "right", "center") else "center"
    items = ov.get("items") if isinstance(ov.get("items"), list) else []
    out["items"] = [dict(i, size=i.get("size") if isinstance(i.get("size"), str) else None) for i in items if isinstance(i, dict)]
    return out


# ============================================================================ what is shown
class HudModel:
    def __init__(self, perf=time.perf_counter, wall=time.time):
        self.perf, self.wall = perf, wall
        self.overlays: list = []
        self.sw = {"ms": 0, "running": False, "status": "Idle", "lap": None}
        self.sw_at = perf()
        self.timer = {"left": 0, "running": False, "total": 0}
        self.tm_at = perf()
        self.tools: dict = {}
        self.vars: dict = {}

    def apply(self, cmd: dict) -> None:
        op = cmd.get("op")
        if op == "config":
            self.overlays = [clean_overlay(o) for o in cmd.get("overlays") or [] if isinstance(o, dict) and o.get("id")]
        elif op == "state":
            if isinstance(cmd.get("sw"), dict):
                self.sw, self.sw_at = dict(self.sw, **cmd["sw"]), self.perf()
            if isinstance(cmd.get("timer"), dict):
                self.timer, self.tm_at = dict(self.timer, **cmd["timer"]), self.perf()
        elif op == "tools":
            self.tools = cmd.get("tools") or {}
        elif op == "vars":
            self.vars = cmd.get("vars") or {}

    def sw_ms(self) -> float:
        return self.sw["ms"] + ((self.perf() - self.sw_at) * 1000 if self.sw.get("running") else 0)

    def tm_left(self) -> float:
        left = self.timer.get("left", 0)
        return max(0.0, left - (self.perf() - self.tm_at) * 1000) if self.timer.get("running") else left

    def lines(self, ov: dict) -> list:
        """[(text, color or None, size factor)] for one overlay."""
        out = []
        for it in ov.get("items") or []:
            if not isinstance(it, dict):
                continue
            kind, label = it.get("kind"), bool(it.get("label"))
            size = SIZES.get(it.get("size") or ("small" if kind == "status" else "normal"), 1.0)
            color = None
            if kind == "stopwatch":
                text = timefmt.stopwatch(self.sw_ms(), it.get("style", "full"))
                text = ("Stopwatch  " if label else "") + text
            elif kind == "status":
                text = self.sw.get("status", "Idle")
                color = STATUS_COLORS.get(text)
            elif kind == "lap":
                lap = self.sw.get("lap")
                text = ("Last lap  " if label else "") + (timefmt.stopwatch(lap, "short") if lap is not None else "-")
            elif kind == "timer":
                left = self.tm_left()
                text = ("Timer  " if label else "") + timefmt.timer(left)
                if self.timer.get("running") and left < 10_000:
                    color = "#FF6B6B"
            elif kind == "clock":
                text = ("Clock  " if label else "") + timefmt.clock(self.wall())
            elif kind == "date":
                text = timefmt.date(self.wall())
            elif kind == "tools":
                if not self.tools:
                    text, color = "No tool running", "#9AA0A6"
                else:
                    for t in self.tools.values():
                        out.append((f"● {t.get('name', '')}" + (f"  {t.get('text')}" if t.get("text") else ""), "#8BFF8B", size))
                    continue
            elif kind == "var":
                name = str(it.get("name") or "")
                value = self.vars.get(name.lower(), "-")
                text = f"{name} = {value}" if label or not name else str(value)
            elif kind == "text":
                text = str(it.get("text") or "")
            else:
                continue
            out.append((text, color, size))
        return out

    def live(self) -> bool:
        """Something counts on screen: refresh fast."""
        kinds = {it.get("kind") for o in self.overlays for it in (o.get("items") or []) if isinstance(it, dict)}
        return bool(("stopwatch" in kinds and self.sw.get("running")) or ("timer" in kinds and self.timer.get("running")))

    @staticmethod
    def place(ov: dict, w: int, h: int, screen_w: int, screen_h: int, screens=()) -> tuple:
        """Where an overlay goes (its top-left corner). The corners are those of the main
        screen; one that you dragged to another screen (`screens`: all of them) stays there."""
        m = int(ov.get("margin", 12))
        anchor = ov.get("anchor", "free")
        if anchor == "top-left":
            return m, m
        if anchor == "top-right":
            return screen_w - w - m, m
        if anchor == "bottom-left":
            return m, screen_h - h - m - 40           # above the taskbar
        if anchor == "bottom-right":
            return screen_w - w - m, screen_h - h - m - 40
        if anchor == "top-center":
            return (screen_w - w) // 2, m
        x, y = int(ov.get("x", 0)), int(ov.get("y", 0))
        for s in screens:
            if min(x + w, s["right"]) - max(x, s["left"]) >= 20 and s["top"] <= y <= s["bottom"] - 20:
                return x, y
        return max(-w + 20, min(x, screen_w - 20)), max(0, min(y, screen_h - 20))


# ============================================================================ the windows (Tk)
def _foreground_title() -> str:
    if not IS_WINDOWS:
        return ""
    import ctypes
    u = windll.user32
    hwnd = u.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _set_click_through(win, on: bool) -> None:
    if not IS_WINDOWS:
        return
    u = windll.user32
    try:
        hwnd = u.GetParent(win.winfo_id()) or win.winfo_id()
        style = u.GetWindowLongW(hwnd, -20)
        style |= 0x00080000 | 0x00000080 | 0x08000000            # LAYERED, TOOLWINDOW, NOACTIVATE
        style = style | 0x00000020 if on else style & ~0x00000020  # TRANSPARENT: clicks go through
        u.SetWindowLongW(hwnd, -20, style)
        # Windows keeps some of a window's style cached: this makes the change count now
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    except Exception:
        pass


class OverlayWindow:
    def __init__(self, hud, cfg: dict):
        import tkinter as tk
        self.hud, self.cfg = hud, cfg
        self.win = tk.Toplevel(hud.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        if IS_WINDOWS:
            self.win.attributes("-transparentcolor", KEY)
        self.canvas = tk.Canvas(self.win, highlightthickness=0, bd=0, bg=KEY)
        self.canvas.pack(fill="both", expand=True)
        self.last = None
        self.size = (0, 0)
        self.hidden = False
        self.moving = hud.moving          # made in move mode: never click-through
        self._drag = None
        for ev, fn in (("<ButtonPress-1>", self._press), ("<B1-Motion>", self._motion), ("<ButtonRelease-1>", self._release)):
            self.canvas.bind(ev, fn)
        self.configure(cfg)

    def configure(self, cfg: dict) -> None:
        self.cfg = cfg
        try:
            self.win.attributes("-alpha", max(0.15, min(1.0, int(cfg.get("opacity", 80)) / 100)))
        except Exception:
            pass
        self.last = None
        self.win.update_idletasks()
        _set_click_through(self.win, bool(cfg.get("click_through", True)) and not self.moving)

    def font(self, factor: float):
        from tkinter import font as tkfont
        key = (self.cfg.get("font", "Consolas"), int(self.cfg.get("size", 18)), bool(self.cfg.get("bold", True)), factor)
        cache = self.hud.fonts
        if key not in cache:
            cache[key] = tkfont.Font(family=key[0], size=max(6, round(key[1] * factor)),
                                     weight="bold" if key[2] else "normal")
        return cache[key]

    def render(self, lines: list) -> None:
        sig = (tuple(lines), self.moving)
        if sig == self.last:
            return
        self.last = sig
        c, cfg = self.canvas, self.cfg
        pad = int(cfg.get("pad", 14))
        fonts = [self.font(f) for _t, _c, f in lines] or [self.font(1.0)]
        widths = [fo.measure(t) for (t, _c, _f), fo in zip(lines, fonts)] or [40]
        heights = [fo.metrics("linespace") for fo in fonts]
        w = max(widths) + 2 * pad
        h = sum(heights) + 2 * pad
        w, h = max(w, 24), max(h, 20)
        c.delete("all")
        bg = cfg.get("bg", "#3A3A3A")
        radius = int(cfg.get("radius", 14))
        if cfg.get("bg_on", True):
            if radius > 0:
                self._round_rect(1, 1, w - 1, h - 1, min(radius, h // 2, w // 2), bg)
            else:
                c.create_rectangle(0, 0, w, h, fill=bg, outline="")
        if self.moving:
            c.create_rectangle(1, 1, w - 2, h - 2, outline="#2DD4BF", dash=(4, 3), width=2)
        align = cfg.get("align", "center")
        x = {"left": pad, "right": w - pad}.get(align, w // 2)
        anchor = {"left": "nw", "right": "ne"}.get(align, "n")
        y = pad
        color = cfg.get("color", "#FFFFFF")
        for (text, col, _f), fo, lh in zip(lines, fonts, heights):
            if not cfg.get("bg_on", True):                      # text only: a shadow keeps it readable
                c.create_text(x + 1, y + 1, text=text, font=fo, fill="#000000", anchor=anchor)
            c.create_text(x, y, text=text, font=fo, fill=col or color, anchor=anchor)
            y += lh
        if self._drag is None:                       # not while it is being dragged
            self.size = (w, h)
            px, py = HudModel.place(cfg, w, h, self.hud.screen_w, self.hud.screen_h, self.hud.screens)
            self.win.geometry(f"{w}x{h}+{px}+{py}")

    def _round_rect(self, x1, y1, x2, y2, r, fill) -> None:
        c = self.canvas
        c.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline="")
        c.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline="")
        for cx, cy, start in ((x1, y1, 90), (x2 - 2 * r, y1, 0), (x1, y2 - 2 * r, 180), (x2 - 2 * r, y2 - 2 * r, 270)):
            c.create_arc(cx, cy, cx + 2 * r, cy + 2 * r, start=start, extent=90, fill=fill, outline="")

    def set_moving(self, on: bool) -> None:
        self.moving = on
        self.canvas.configure(cursor="fleur" if on else "")
        _set_click_through(self.win, bool(self.cfg.get("click_through", True)) and not on)
        self.last = None

    def show(self, on: bool) -> None:
        if on and self.hidden:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.hidden = False
        elif not on and not self.hidden:
            self.win.withdraw()
            self.hidden = True

    # -- dragging (move mode)
    def _press(self, e) -> None:
        if self.moving:
            self._drag = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())

    def _motion(self, e) -> None:
        if self.moving and self._drag:
            self.win.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _release(self, _e) -> None:
        if self.moving and self._drag:
            self._drag = None
            x, y = self.win.winfo_x(), self.win.winfo_y()
            self.cfg = dict(self.cfg, anchor="free", x=x, y=y)
            self.hud.emit({"ev": "moved", "id": self.cfg["id"], "x": x, "y": y})

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass


class Hud:
    def __init__(self):
        import tkinter as tk
        if IS_WINDOWS:
            try:
                windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
        self.root = tk.Tk()
        self.root.withdraw()
        self.screen_w, self.screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.screens = display.monitors()
        self.model = HudModel()
        self.windows: dict = {}
        self.fonts: dict = {}
        self.moving = False
        self.inbox: queue.Queue = queue.Queue()
        self._title_at = 0.0
        self._screens_at = 0.0
        self._title = ""
        threading.Thread(target=self._read, daemon=True).start()
        self.root.after(30, self._poll)
        self.root.after(50, self._tick)

    def emit(self, ev: dict) -> None:
        try:
            sys.stdout.write(json.dumps(ev) + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass

    def _read(self) -> None:
        for raw in sys.stdin.buffer:                 # UTF-8 bytes (not the Windows code page)
            try:
                self.inbox.put(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                continue
        self.inbox.put({"op": "quit"})               # the app is gone

    def _poll(self) -> None:
        try:
            alive = self._commands()
        except Exception as exc:                     # (it goes into the app's log)
            print(f"overlay command failed: {exc!r}", file=sys.stderr, flush=True)
            alive = True
        if alive:
            self.root.after(30, self._poll)

    def _commands(self) -> bool:
        """Every command that has come in. False = the app has ended (or wants us to)."""
        changed = False
        while True:
            try:
                cmd = self.inbox.get_nowait()
            except queue.Empty:
                break
            op = cmd.get("op")
            if op == "quit":
                self.root.destroy()
                return False
            if op == "ping":                         # "are you there?" (the .exe check and the self-test)
                self.emit({"ev": "pong"})
                continue
            if op == "move":
                # the windows are made again: a new window gets its click-through style
                # for sure (changing it on a window that is already on the screen may not)
                self.moving = bool(cmd.get("on"))
                for w in self.windows.values():
                    w.destroy()
                self.windows.clear()
                self._sync_windows()
            elif op == "flash":
                self.flash(str(cmd.get("text", "")), _number(cmd.get("ms"), 3000, 300, 60_000))
            elif op == "box":
                self.box(cmd.get("rect"), str(cmd.get("text", "")), bool(cmd.get("good", True)),
                         _number(cmd.get("ms"), 2200, 300, 60_000))
            else:
                self.model.apply(cmd)
                if op == "config":
                    self._sync_windows()
            changed = True
        if changed:
            self._draw()
        return True

    def _sync_windows(self) -> None:
        wanted = {o["id"]: o for o in self.model.overlays}
        for oid in list(self.windows):
            if oid not in wanted:
                self.windows.pop(oid).destroy()
        for oid, cfg in wanted.items():
            if oid in self.windows:
                self.windows[oid].configure(cfg)
            else:
                win = OverlayWindow(self, cfg)
                if self.moving:
                    win.set_moving(True)
                self.windows[oid] = win

    def _draw(self) -> None:
        now = time.perf_counter()
        if now - self._title_at > 0.3:                  # "only when this window is in front"
            self._title_at = now
            self._title = _foreground_title().lower()
            if now - self._screens_at > 5:              # a screen was plugged in or out
                self._screens_at = now
                self.screens = display.monitors()
                self.screen_w, self.screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        for oid, win in self.windows.items():
            want = str(win.cfg.get("window") or "").strip().lower()
            win.show(self.moving or not want or not IS_WINDOWS or want in self._title)
            if not win.hidden:
                win.render(self.model.lines(win.cfg))

    def _tick(self) -> None:
        try:
            self._draw()
        except Exception as exc:
            print(f"overlay drawing failed: {exc!r}", file=sys.stderr, flush=True)
        self.root.after(33 if self.model.live() else 250, self._tick)

    def flash(self, text: str, ms: int) -> None:
        import tkinter as tk
        from tkinter import font as tkfont
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.94)
        except Exception:
            pass
        fo = tkfont.Font(family="Segoe UI", size=28 if len(text) < 60 else 20, weight="bold")
        win.configure(bg="#0F766E")
        label = tk.Label(win, text=text, font=fo, fg="white", bg="#0F766E", justify="center",
                         wraplength=int(self.screen_w * 0.7))         # (a long text: several lines)
        label.pack(expand=True, fill="both")
        win.update_idletasks()
        w, h = label.winfo_reqwidth() + 80, label.winfo_reqheight() + 48
        win.geometry(f"{w}x{h}+{(self.screen_w - w) // 2}+{self.screen_h // 4}")
        win.update_idletasks()
        _set_click_through(win, True)
        win.after(max(500, ms), win.destroy)

    def box(self, rect, text: str, good: bool, ms: int) -> None:
        """A frame around a spot of the screen (the Detector's Test button: "this is what I see")."""
        import tkinter as tk
        from tkinter import font as tkfont
        if not (isinstance(rect, (list, tuple)) and len(rect) == 4):
            return
        x, y, w, h = (_number(v, 0, -20_000, 20_000) for v in rect)
        color, line, gap = ("#2DD4BF" if good else "#F59E0B"), 4, 3
        fo = tkfont.Font(family="Segoe UI", size=12, weight="bold")
        tw, th = (fo.measure(text) + 20, fo.metrics("linespace") + 10) if text else (0, 0)
        fw, fh = max(w, 6) + 2 * (line + gap), max(h, 6) + 2 * (line + gap)
        W, H = max(fw, tw), fh + (th + 4 if text else 0)
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        if IS_WINDOWS:
            win.attributes("-transparentcolor", KEY)
        c = tk.Canvas(win, width=W, height=H, highlightthickness=0, bd=0, bg=KEY)
        c.pack()
        left = x - line - gap
        shift = min(0, self._right_edge(left, y) - (left + W)) if W > fw else 0   # the text stays on the screen
        shift = max(shift, -(W - fw))
        c.create_rectangle(-shift + line // 2, line // 2, -shift + fw - line // 2, fh - line // 2, outline=color, width=line)
        if text:
            c.create_rectangle(0, fh + 4, tw, fh + 4 + th, fill="#111827", outline="")
            c.create_text(10, fh + 4 + th // 2, text=text, font=fo, fill="#FFFFFF", anchor="w")
        win.geometry(f"{W}x{H}+{left + shift}+{y - line - gap}")
        win.update_idletasks()
        _set_click_through(win, True)
        win.after(max(300, ms), win.destroy)

    def _right_edge(self, x: int, y: int) -> int:
        for s in self.screens:
            if s["left"] <= x < s["right"] and s["top"] <= y < s["bottom"]:
                return s["right"]
        return self.screen_w

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    Hud().run()


if __name__ == "__main__":
    main()
