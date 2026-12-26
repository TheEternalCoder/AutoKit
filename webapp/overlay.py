"""The full-screen see-through layer for picking an area or a pixel with the mouse.
Runs as its own small process:  python -m webapp.overlay area|pixel
Prints one JSON line: [left, top, right, bottom], [x, y], or null (cancelled).
Right-click or Esc cancels. Covers all monitors.

Positions come from the mouse event itself: where the window is on the screen plus where
the event happened in it (both in real pixels: the process is DPI aware). Reading the
cursor when the event is handled was wrong when the mouse kept moving: the event is
handled a few milliseconds later, so the corner moved with the mouse (self-test 4.5:
the start of a drag was 16 px off). The cursor is still the fallback if the window
position cannot be read.
"""
from __future__ import annotations

import json
import sys


def real_cursor(event):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        from core.winapi import windll
        pt = wintypes.POINT()
        if windll.user32.GetCursorPos(ctypes.byref(pt)):
            return pt.x, pt.y
    return event.x_root, event.y_root


def cursor(event):
    """Where the event happened, in screen pixels. If the event's position looks wrong
    (far from the real cursor: a scaling problem), the real cursor is used instead."""
    now = real_cursor(event)
    try:
        at = event.widget.winfo_rootx() + event.x, event.widget.winfo_rooty() + event.y
    except Exception:
        return now
    return at if abs(at[0] - now[0]) <= 60 and abs(at[1] - now[1]) <= 60 else now


def main(kind: str) -> None:
    from core import display
    display.enable_dpi_awareness()
    import tkinter as tk

    result = {"value": None}
    root = tk.Tk()
    left, top, width, height = display.virtual_screen() or (
        0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    root.overrideredirect(True)
    root.geometry(f"{width}x{height}+{left}+{top}")
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.3)
    canvas = tk.Canvas(root, bg="black", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    hint = ("Drag to select the area   (right-click or Esc to cancel)" if kind == "area"
            else "Click the pixel you want   (right-click or Esc to cancel)")
    canvas.create_text(width // 2, 40, text=hint, fill="white", font=("Segoe UI", 16))
    state = {}

    def finish(value=None):
        result["value"] = value
        root.destroy()

    def press(e):
        if kind == "pixel":
            finish(list(cursor(e)))
            return
        state["start"] = cursor(e) + (e.x, e.y)
        state["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=2)

    def drag(e):
        if "rect" in state:
            canvas.coords(state["rect"], state["start"][2], state["start"][3], e.x, e.y)

    def release(e):
        if kind != "area" or "start" not in state:
            return
        x0, y0 = state["start"][:2]
        x1, y1 = cursor(e)
        l, r = sorted((x0, x1))
        t, b = sorted((y0, y1))
        finish([l, t, r, b] if r - l >= 3 and b - t >= 3 else None)

    root.bind("<Escape>", lambda _e: finish())
    canvas.bind("<Button-3>", lambda _e: finish())
    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", drag)
    canvas.bind("<ButtonRelease-1>", release)
    root.after(50, root.focus_force)
    root.mainloop()
    print(json.dumps(result["value"]), flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("area", "pixel") else "pixel")
