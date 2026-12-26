"""A small window the new-window self-test clicks and types into (it runs as its own
process, started by selftest_web.py). Every mouse button and key that reaches it is
printed as one JSON line, so the test can see what really arrived.

    python selftest_target.py X Y WIDTH HEIGHT COLOR
"""
from __future__ import annotations

import json
import sys
import time


def main() -> None:
    x, y, w, h = (int(v) for v in sys.argv[1:5])
    color = sys.argv[5] if len(sys.argv) > 5 else "#3366CC"
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    import tkinter as tk

    def out(**event):
        event["t"] = time.perf_counter()
        sys.stdout.write(json.dumps(event) + "\n")
        sys.stdout.flush()

    root = tk.Tk()
    root.title("AutoKit self-test target")
    root.geometry(f"{w}x{h}+{x}+{y}")
    root.attributes("-topmost", True)
    root.configure(bg=color)
    label = tk.Label(root, text="Self-test target - please do not touch", bg=color, fg="white", font=("Segoe UI", 10))
    label.pack(side="bottom", pady=4)
    # a small text box that keeps the keyboard focus: what the keys really typed lands here
    box = tk.Entry(root, width=10, font=("Segoe UI", 9), relief="flat")
    box.place(x=6, rely=1.0, y=-48, anchor="sw")
    box.focus_set()
    root.bind("<FocusIn>", lambda e: box.focus_set())
    # a small colorful pattern near the top-right corner: something a picture search can find
    pat = tk.Canvas(root, width=60, height=40, highlightthickness=0, bg="#111111")
    pat.place(x=w - 90, y=20)
    colors = ("#FF3B30", "#FFCC00", "#34C759", "#0A84FF", "#BF5AF2", "#FFFFFF")
    for i in range(6):
        for j in range(4):
            pat.create_rectangle(i * 10, j * 10, i * 10 + 10, j * 10 + 10, outline="",
                                 fill=colors[(i + 2 * j) % len(colors)] if (i + j) % 3 else "#111111")
    root.bind("<ButtonPress>", lambda e: out(k="down", b=e.num, x=e.x_root, y=e.y_root))
    root.bind("<ButtonRelease>", lambda e: out(k="up", b=e.num, x=e.x_root, y=e.y_root))
    root.bind("<Motion>", lambda e: out(k="move", x=e.x_root, y=e.y_root))
    root.bind("<MouseWheel>", lambda e: out(k="wheel", d=e.delta, x=e.x_root, y=e.y_root))
    # sym: Tk's name (it depends on the keyboard layout: in another language the B key has another name),
    # vk: the Windows key code (the same in every layout), ch: the character it typed
    root.bind("<KeyPress>", lambda e: out(k="key", sym=e.keysym, vk=e.keycode, ch=e.char))

    def ready():
        out(k="ready", x=root.winfo_rootx(), y=root.winfo_rooty(), w=root.winfo_width(), h=root.winfo_height(),
            pattern=[pat.winfo_rootx(), pat.winfo_rooty(), 60, 40], hwnd=int(root.wm_frame(), 16))
    root.after(300, ready)

    # the test can change the window, one line on stdin:
    #   "move X Y"  /  "color #RRGGBB" (the background)  /  "title SOME TEXT"  /  "raise" (it was minimized)
    import threading

    def recolor(c):
        root.configure(bg=c)
        label.configure(bg=c)
        root.after(150, lambda: out(k="changed"))

    def retitle(text):
        root.title(text)
        root.after(150, lambda: out(k="changed"))

    def come_back():
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)

    def listen():
        for line in sys.stdin:
            parts = line.split()
            if len(parts) == 3 and parts[0] == "move":
                gx, gy = int(parts[1]), int(parts[2])
                root.after(0, lambda: (root.geometry(f"+{gx}+{gy}"), root.after(300, ready)))
            elif len(parts) == 2 and parts[0] == "color":
                root.after(0, recolor, parts[1])
            elif len(parts) >= 2 and parts[0] == "title":
                root.after(0, retitle, line.strip()[6:])
            elif parts == ["raise"]:
                root.after(0, come_back)
            elif parts == ["text?"]:
                root.after(0, lambda: out(k="text", v=box.get()))
            elif parts == ["clear"]:
                root.after(0, lambda: (box.delete(0, "end"), out(k="cleared")))
    threading.Thread(target=listen, daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    main()
