"""The tools of the new window: AutoClicker, AutoPress and Screen Finder.

Each one reads the SAME settings as the classic window (settings "tools.<id>" and the
profiles), so nothing is lost when you switch windows. The page only shows the form;
all checking happens here, with the same messages as before.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re

from core.validation import parse_number
from .afk import AfkRun, read_afk, span
from .controller import ToolController

BUTTONS = {"Left": "left", "Right": "right", "Middle": "middle"}
CLICK_BUTTONS = dict(BUTTONS, **{"Left + Right": "both"})
CLICK_TYPES = {"Single": 1, "Double": 2, "Triple": 3}
POSITIONS = {"Current position": "current", "Fixed spot": "fixed", "Point list": "points"}
AFK_ACTIONS = {"Mouse jiggle": "jiggle", "Key tap (Shift)": "keypress"}
HOTKEY_MODES = ("Toggle", "Hold")
REPEAT_MODES = ("Until stopped", "Number of times")
DURATION_UNITS = (("hours", 0, 99), ("minutes", 0, 59), ("seconds", 0, 59), ("ms", 0, 999))
MAX_POINTS = 20
MAX_KEYS = 20


# ---------------------------------------------------------------------------- shared readers
def pick(value, allowed, default):
    return value if isinstance(value, str) and value in allowed else default


def read_duration(values, name: str, lo: int = 1, hi: int = 86_400_000) -> int:
    """[h, m, s, ms] (texts) -> milliseconds, like the classic DurationField."""
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        values = ["0", "0", "0", "100"]
    parts = []
    for text, (unit, ulo, uhi) in zip(values, DURATION_UNITS):
        text = str(text).strip()
        parts.append(parse_number(text, ulo, uhi, f"{name} ({unit})", integer=True) if text else 0)
    h, m, s, ms = parts
    total = ((h * 60 + m) * 60 + s) * 1000 + ms
    if total < lo:
        raise ValueError(f"{name}: must be at least {lo} ms")
    if total > hi:
        raise ValueError(f"{name}: is too long (24 hours is the most)")
    return total


def read_rules(data, repeat: bool = True, countdown: bool = True) -> dict:
    """Repeat count, stop-after time and start countdown (the classic StopRules)."""
    data = data if isinstance(data, dict) else {}
    count = None
    if repeat and data.get("mode") == "Number of times":
        count = parse_number(data.get("count", "10"), 1, 1_000_000, "Repeat count", integer=True)
    minutes = parse_number(data.get("minutes", "0"), 0, 1440, "Stop after")
    delay = parse_number(data.get("delay", "0"), 0, 60, "Start countdown", integer=True) if countdown else 0
    return {"repeat": count, "max_runtime": minutes * 60.0, "start_delay": delay}


def plural(count: int, noun: str) -> str:
    """plural(1, "click") -> '1 click', plural(3, "press") -> '3 presses'"""
    if count == 1:
        return f"1 {noun}"
    return f"{count:,} {noun}{'es' if noun.endswith('ss') else 's'}"


def rate_text(count: int, noun: str, elapsed: float) -> str:
    rate = f", {count / elapsed:.1f} per second" if elapsed > 0.5 and count else ""
    return f"Running, {plural(count, noun)}{rate}"


class FormTool(ToolController):
    """A tool with a form. Hold mode: it runs only while the hotkey is held down."""
    HOLD_MODE = False

    def load(self) -> dict:
        data = self.ctl.settings.get("tools." + self.id)
        if not isinstance(data, dict):
            return self.defaults()
        return dict(self.defaults(), **data)   # keys added later get their default

    def hotkey_mode(self) -> str:
        if not self.HOLD_MODE:
            return "toggle"
        return "hold" if self.load().get("mode") == "Hold" else "toggle"

    def progress_text(self, data: dict) -> str:
        countdown = self.incoming.get("countdown")   # only the newest update counts here
        if countdown:
            return f"Starting in {countdown}..."
        return self.running_text(data, self.elapsed())

    def running_text(self, data: dict, elapsed: float) -> str:
        return "Running"

    # -- the AFK mode (AutoClicker and AutoPress, see webapp/afk.py) --------------------------------
    def with_afk(self, cfg: dict, run, what):
        """run(cfg, stop, report), in AFK mode when its card is switched on."""
        afk = self._afk = cfg.get("afk")
        if afk is None:
            return lambda stop, report: run(cfg, stop, report)

        def work(stop, report):
            with AfkRun(self.ctl, afk, self.tool.name, what, report) as a:
                return run(dict(cfg, gate=a.gate if afk["window"] else None), stop, a)
        return work

    def waiting_text(self) -> str:
        return f'Waiting: "{(self._afk or {}).get("window", "")}" is not in front.'

    def waited_text(self, data: dict) -> str:
        if data.get("waited", 0) < 1:
            return ""
        return f' Waited {span(data["waited"])} for "{(self._afk or {}).get("window", "")}".'


# ---------------------------------------------------------------------------- AutoClicker
class AutoClickerTool(FormTool):
    HOLD_MODE = True

    def defaults(self) -> dict:
        return {"interval": ["0", "0", "0", "100"], "variation": "0", "button": "Left", "type": "Single",
                "hold": "0", "gap": "15", "both": {"together": True, "first": "Left first", "gap": "50"}, "mode": "Toggle", "position": "Current position", "spot": None,
                "points": [], "offset": "0",
                "rules": {"mode": "Until stopped", "count": "10", "minutes": "0", "delay": "0"},
                "burst": {"on": False, "clicks": "10", "pause": "500"}, "afk": {"on": False}}

    def read_config(self, d: dict) -> dict:
        position = POSITIONS[pick(d.get("position"), POSITIONS, "Current position")]
        cfg = {
            "interval_ms": read_duration(d.get("interval"), "Interval"),
            "variation_pct": parse_number(d.get("variation", "0"), 0, 100, "Random variation"),
            "button": CLICK_BUTTONS[pick(d.get("button"), CLICK_BUTTONS, "Left")],
            "click_type": CLICK_TYPES[pick(d.get("type"), CLICK_TYPES, "Single")],
            "hold_ms": parse_number(d.get("hold", "0"), 0, 5000, "Hold time", integer=True),
            "multi_gap_ms": parse_number(d.get("gap", "15"), 0, 5000, "Delay between the clicks", integer=True),
            "position": position,
            "offset_px": parse_number(d.get("offset", "0"), 0, 100, "Random offset", integer=True),
            "spot": None, "points": [], "burst": None, "afk": read_afk(d.get("afk")),
        }
        cfg.update(read_rules(d.get("rules")))
        if cfg["button"] == "both":
            b = d.get("both") if isinstance(d.get("both"), dict) else {}
            cfg["both"] = {"together": bool(b.get("together", True)),
                           "first": "right" if b.get("first") == "Right first" else "left",
                           "gap_ms": parse_number(b.get("gap", "50"), 0, 60_000, "Wait between the buttons", integer=True)}
        if position == "fixed":
            spot = d.get("spot")
            if not (isinstance(spot, (list, tuple)) and len(spot) == 2):
                raise ValueError("Fixed spot: click Pick spot, then press F9 over the spot")
            cfg["spot"] = (int(spot[0]), int(spot[1]))
        elif position == "points":
            cfg["points"] = self._points(d.get("points"))
        burst = d.get("burst") if isinstance(d.get("burst"), dict) else {}
        if burst.get("on"):
            cfg["burst"] = {"clicks": parse_number(burst.get("clicks", "10"), 1, 100_000, "Burst size", integer=True),
                            "pause_ms": parse_number(burst.get("pause", "500"), 1, 600_000, "Burst pause",
                                                     integer=True)}
        return cfg

    @staticmethod
    def _points(points) -> list:
        points = [p for p in (points or []) if isinstance(p, dict)][:MAX_POINTS]
        if not points:
            raise ValueError("Point list: add at least one point")
        out = []
        for i, p in enumerate(points, start=1):
            try:
                x, y = int(p["x"]), int(p["y"])
            except (KeyError, TypeError, ValueError):
                raise ValueError(f"Point {i}: pick it again") from None
            out.append({"x": x, "y": y, "button": BUTTONS[pick(p.get("button"), BUTTONS, "Left")],
                        "interval_ms": parse_number(p.get("interval", "100"), 1, 3_600_000,
                                                    f"Point {i} interval", integer=True),
                        "count": parse_number(p.get("count", "1"), 1, 100_000, f"Point {i} count", integer=True)})
        return out

    def make_work(self, cfg: dict):
        from core.engines.clicker import run_clicker
        io = self.ctl.inputs.session()  # this run's own keys and buttons
        self._skips_seen = 0
        return self.with_afk(cfg, lambda c, stop, report: run_clicker(c, stop, io, report),
                             lambda data: plural(data.get("clicks", 0), "click"))

    def running_text(self, data: dict, elapsed: float) -> str:
        n = data.get("clicks", 0)
        if data.get("waiting"):
            return f"{self.waiting_text()} {plural(n, 'click')} so far"
        text = rate_text(n, "click", elapsed - data.get("waited", 0))
        skipped = data.get("skipped", 0)
        if skipped > getattr(self, "_skips_seen", 0):   # skipped since the last update
            text = f"Paused: the mouse is over AutoKit. {plural(n, 'click')} so far"
        self._skips_seen = skipped
        return text

    def summary(self, data: dict) -> str:
        text = plural(data.get("clicks", 0), "click") + "."
        if data.get("skipped"):
            text += f" {plural(data['skipped'], 'click')} skipped: the mouse was over AutoKit."
        return text + self.waited_text(data)


# ---------------------------------------------------------------------------- AutoPress
class AutoPressTool(FormTool):
    HOLD_MODE = True

    def defaults(self) -> dict:
        return {"keys": [], "together": False, "interval": ["0", "0", "0", "100"], "variation": "0",
                "type": "Single", "multigap": "15", "mode": "Toggle",
                "rules": {"mode": "Until stopped", "count": "10", "minutes": "0", "delay": "0"},
                "burst": {"on": False, "rounds": "10", "pause": "500"}, "afk": {"on": False}}

    @staticmethod
    def key_rows(d: dict) -> list:
        """The keys as rows {key, hold, wait}. Old settings: a list of names + one hold and
        one wait for all of them."""
        rows = []
        for k in (d.get("keys") or [])[:MAX_KEYS]:
            if isinstance(k, str) and k:
                rows.append({"key": k, "hold": d.get("hold", "30"), "wait": d.get("gap", "20")})
            elif isinstance(k, dict) and isinstance(k.get("key"), str) and k["key"]:
                rows.append({"key": k["key"], "hold": k.get("hold", "30"), "wait": k.get("wait", "20")})
        return rows

    def read_config(self, d: dict) -> dict:
        rows = self.key_rows(d)
        if not rows:
            raise ValueError("Keys: add at least one key")
        from core import keys
        steps = []
        for i, row in enumerate(rows, start=1):
            try:
                keys.keys_from_combo(row["key"])
            except ValueError as exc:
                raise ValueError(f"Keys: {exc}") from None
            steps.append({"combo": row["key"],
                          "hold_ms": parse_number(row["hold"], 0, 10_000, f"Key {i} hold time", integer=True),
                          "wait_ms": parse_number(row["wait"], 0, 60_000, f"Key {i} wait", integer=True)})
        cfg = {"steps": steps, "combos": [st["combo"] for st in steps], "together": bool(d.get("together")),
               "interval_ms": read_duration(d.get("interval"), "Interval"),
               "variation_pct": parse_number(d.get("variation", "0"), 0, 100, "Random variation"),
               "press_type": CLICK_TYPES[pick(d.get("type"), CLICK_TYPES, "Single")],
               "multi_gap_ms": parse_number(d.get("multigap", "15"), 0, 5000, "Delay between the presses", integer=True),
               "burst": None, "afk": read_afk(d.get("afk"))}
        cfg.update(read_rules(d.get("rules")))
        burst = d.get("burst") if isinstance(d.get("burst"), dict) else {}
        if burst.get("on"):
            cfg["burst"] = {"rounds": parse_number(burst.get("rounds", "10"), 1, 100_000, "Burst size", integer=True),
                            "pause_ms": parse_number(burst.get("pause", "500"), 1, 600_000, "Burst pause", integer=True)}
        return cfg

    def make_work(self, cfg: dict):
        from core.engines.presser import run_presser
        io = self.ctl.inputs.session()
        return self.with_afk(cfg, lambda c, stop, report: run_presser(c, stop, io, report),
                             lambda data: plural(data.get("presses", 0), "press"))

    def running_text(self, data: dict, elapsed: float) -> str:
        n = data.get("presses", 0)
        if data.get("waiting"):
            return f"{self.waiting_text()} {plural(n, 'press')} so far"
        return rate_text(n, "press", elapsed - data.get("waited", 0))

    def summary(self, data: dict) -> str:
        return plural(data.get("presses", 0), "press") + "." + self.waited_text(data)


# ---------------------------------------------------------------------------- Screen Finder
NEEDS_LIBS = ("Screen Finder needs three more libraries. Install them with:  "
              "pip install opencv-python numpy mss")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
SIZE_MODES = {"Original": "original", "Custom": "custom", "All sizes": "all"}
ROT_MODES = {"Original": "original", "Custom": "custom", "All rotations": "all"}
MOVE_MODES = {"Teleport (instant)": "teleport", "Smooth": "smooth", "By pixels (FPS)": "pixels"}
REFS = {"Screen center": "center", "Mouse position": "mouse", "Custom X,Y": "custom"}
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
MAX_IMAGE_BYTES = 15 * 1024 * 1024
PREVIEW_BYTES = 4 * 1024 * 1024


def have_vision_libs() -> bool:
    """OpenCV, NumPy and MSS are installed (checked without loading them: they are big)."""
    import importlib.util
    import sys
    return all(m in sys.modules or importlib.util.find_spec(m) is not None for m in ("cv2", "numpy", "mss"))


def finder_constants() -> dict:
    """The action names the page offers (from the engine, so they never differ)."""
    from core.engines.finder_actions import ACTION_TYPES, A_KEY, A_LCLICK_FOUND, A_MOVE_XY, A_TYPE, A_WAIT, MAX_ACTIONS, \
        NEEDS_VALUE
    return {"actions": ACTION_TYPES, "needs_value": sorted(NEEDS_VALUE), "max_actions": MAX_ACTIONS,
            "default_action": A_LCLICK_FOUND,
            "hints": {A_KEY: "enter, f5, ctrl+shift+s", A_TYPE: "text to type", A_MOVE_XY: "500,300",
                      A_WAIT: "milliseconds"}}


class ScreenFinderTool(FormTool):
    def __init__(self, ctl, tool):
        super().__init__(ctl, tool)
        self._template = None      # (path, mtime, (bgr, alpha))
        self._minimized = False

    def defaults(self) -> dict:
        from core.engines.finder_actions import A_LCLICK_FOUND
        return {"mode": "An image", "image": "", "text": "", "size_mode": "Original", "size_custom": "100",
                "size_min": "50", "size_max": "200", "size_step": "10", "rot_mode": "Original",
                "rot_custom": "0", "rot_step": "15", "accuracy": "85", "color": "#ff0000",
                "tolerance": "10", "area_mode": "Whole screen", "area": ["0", "0", "0", "0"], "gap": "500",
                "minimize": True, "actions": [{"kind": A_LCLICK_FOUND, "value": ""}], "stop_after": True,
                "move_mode": "Teleport (instant)", "speed": "3000", "step": "40", "gain": "1", "touch": "3",
                "timeout": "3000", "ref": "Screen center", "ref_x": "960", "ref_y": "540", "hold": "0"}

    # -- the image ---------------------------------------------------------------------------
    def template(self, path: str):
        """(bgr, alpha) of the image file, read once and kept while the file is unchanged."""
        from core import vision
        mtime = os.path.getmtime(path)
        if self._template and self._template[0] == path and self._template[1] == mtime:
            return self._template[2]
        data = vision.load_template(path)
        self._template = (path, mtime, data)
        return data

    def image_info(self, path) -> dict:
        """For the page: name, size and a small preview of the chosen image."""
        if not isinstance(path, str) or not path:
            return {"ok": False, "message": ""}
        if not os.path.isfile(path):
            return {"ok": False, "message": "The image file is missing: " + os.path.basename(path)}
        try:
            bgr, _alpha = self.template(path)
        except ImportError:
            return {"ok": False, "message": NEEDS_LIBS}
        except (ValueError, OSError) as exc:
            return {"ok": False, "message": str(exc)}
        h, w = bgr.shape[:2]
        info = {"ok": True, "path": path, "name": os.path.basename(path), "w": int(w), "h": int(h)}
        try:
            if os.path.getsize(path) <= PREVIEW_BYTES:
                ext = os.path.splitext(path)[1].lower().lstrip(".")
                mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "bmp": "bmp", "webp": "webp"}.get(ext, "png")
                with open(path, "rb") as f:
                    info["preview"] = f"data:image/{mime};base64," + base64.b64encode(f.read()).decode("ascii")
        except OSError:
            pass
        return info

    def save_image(self, name: str, data_b64: str) -> dict:
        """An image chosen in the page: keep a copy in the app's images folder."""
        from core import paths
        name = os.path.basename(str(name or "image.png"))
        stem, ext = os.path.splitext(name)
        if ext.lower() not in IMAGE_TYPES:
            return {"ok": False, "message": "Choose a PNG, JPG, BMP or WEBP image."}
        try:
            raw = base64.b64decode(str(data_b64).split(",", 1)[-1], validate=False)
        except (ValueError, TypeError):
            return {"ok": False, "message": "Could not read that image file."}
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            return {"ok": False, "message": "The image must be smaller than 15 MB."}
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")[:60] or "image"
        folder = paths.sub_dir("images")
        digest = hashlib.sha1(raw).hexdigest()[:8]
        path = folder / f"{stem}{ext.lower()}"
        if path.exists() and path.read_bytes() != raw:
            path = folder / f"{stem}-{digest}{ext.lower()}"
        if not path.exists():
            path.write_bytes(raw)
        info = self.image_info(str(path))
        if not info["ok"]:
            try:
                os.remove(path)
            except OSError:
                pass
        return info

    # -- checking the form ------------------------------------------------------------------------
    def _actions(self, actions) -> list:
        from core import keys
        from core.engines.finder_actions import A_KEY, A_MOVE_XY, A_TYPE, A_WAIT, ACTION_TYPES, MAX_ACTIONS
        from core.hotkeys import normalize_combo, pretty_combo
        out = []
        rows = [a for a in (actions or []) if isinstance(a, dict)][:MAX_ACTIONS]
        for i, a in enumerate(rows, start=1):
            kind, raw = a.get("kind"), str(a.get("value", ""))
            tag = f"Action {i}"
            if kind not in ACTION_TYPES:
                raise ValueError(f"{tag}: choose what to do")
            if kind == A_KEY:
                combo = normalize_combo(raw)
                if not combo:
                    raise ValueError(f"{tag}: write the key, like enter or ctrl+shift+s")
                owner = self.ctl.reserved_owner(combo)
                if owner:
                    raise ValueError(f"{tag}: '{pretty_combo(combo)}' is used by {owner}. Pick another key")
                try:
                    keys.keys_from_combo(combo)
                except ValueError as exc:
                    raise ValueError(f"{tag}: {exc}") from None
                out.append((kind, combo))
            elif kind == A_TYPE:
                if not raw:
                    raise ValueError(f"{tag}: write the text to type")
                out.append((kind, raw))
            elif kind == A_MOVE_XY:
                try:
                    x, y = (int(v) for v in raw.replace(" ", "").replace("x", ",").split(","))
                except ValueError:
                    raise ValueError(f"{tag}: write it like 500,300") from None
                out.append((kind, (x, y)))
            elif kind == A_WAIT:
                out.append((kind, int(parse_number(raw, 0, 600_000, f"{tag} wait"))))
            else:
                out.append((kind, None))
        if not out:
            raise ValueError("Add at least one action (What to do when found)")
        return out

    def read_config(self, d: dict) -> dict:
        try:
            if not have_vision_libs():
                raise ImportError
            from core import vision
        except ImportError:
            raise ValueError(NEEDS_LIBS) from None
        num = lambda key, lo, hi, name, integer=False: parse_number(  # noqa: E731
            d.get(key, self.defaults()[key]), lo, hi, name, integer)
        mode = {"A pixel color": "pixel", "A text": "text"}.get(d.get("mode"), "image")
        cfg = {"mode": mode, "gap": num("gap", 50, 60_000, "Check gap", True) / 1000.0}
        if d.get("area_mode") == "Custom area":
            area = d.get("area") if isinstance(d.get("area"), list) else []
            area = (list(area) + ["0"] * 4)[:4]
            x1, y1, x2, y2 = (parse_number(v, -20_000, 20_000, n, True)      # (a screen on the left has negative ones)
                              for v, n in zip(area, ("Left", "Top", "Right", "Bottom")))
            if x2 - x1 < 1 or y2 - y1 < 1:
                raise ValueError("Search area: Right and Bottom must be bigger than Left and Top")
            cfg["box"] = {"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1}
            area_w, area_h = x2 - x1, y2 - y1
        else:
            cfg["box"] = None
            from core import display
            both = display.virtual_screen() if display.WHOLE_SCREEN == "all" else None
            area_w, area_h = both[2:] if both else self.ctl.screen
        if mode == "image":
            path = d.get("image")
            if not isinstance(path, str) or not path:
                raise ValueError("Choose an image first")
            if not os.path.isfile(path):
                raise ValueError("The image file is missing. Choose the image again")
            bgr, alpha = self.template(path)
            cfg["accuracy"] = num("accuracy", 50, 100, "Accuracy") / 100.0
            size_mode = SIZE_MODES[pick(d.get("size_mode"), SIZE_MODES, "Original")]
            rot_mode = ROT_MODES[pick(d.get("rot_mode"), ROT_MODES, "Original")]
            size_range = ((num("size_min", 10, 400, "Size from"), num("size_max", 10, 400, "Size to"),
                           num("size_step", 1, 100, "Size step")) if size_mode == "all" else (50, 200, 10))
            scales = vision.scale_list(size_mode, num("size_custom", 10, 400, "Size") if size_mode == "custom" else 100,
                                       *size_range)
            angles = vision.angle_list(rot_mode, num("rot_custom", -360, 360, "Rotation") if rot_mode == "custom" else 0,
                                       num("rot_step", 1, 90, "Rotation step") if rot_mode == "all" else 15)
            vision.check_variant_count(scales, angles)
            th, tw = bgr.shape[:2]
            if min(scales) / 100.0 * min(tw, th) > max(area_w, area_h):
                raise ValueError("The image (at these sizes) is bigger than the search area.")
            if float(bgr.std()) < 2.0:
                raise ValueError("This image is almost one flat color - use 'A pixel color' instead.")
            cfg["variants"] = None   # made on the worker thread (see run_finder)
            cfg["image_spec"] = {"bgr": bgr, "alpha": alpha, "scales": scales, "angles": angles,
                                 "max_w": area_w, "max_h": area_h}
        elif mode == "text":
            text = " ".join(str(d.get("text", "")).split())
            if not text:
                raise ValueError("Write the text to look for")
            cfg["text"] = text[:200]
        else:
            color = str(d.get("color", "")).strip()
            cfg["bgr"] = vision.parse_color(color)
            cfg["tol"] = num("tolerance", 0, 100, "Tolerance", True)
        cfg["actions"] = self._actions(d.get("actions"))
        cfg["stop_after"] = bool(d.get("stop_after", True))
        cfg["click_hold"] = num("hold", 0, 500, "Click hold", True) / 1000.0
        move_mode = MOVE_MODES[pick(d.get("move_mode"), MOVE_MODES, "Teleport (instant)")]
        move = {"mode": move_mode, "speed": 0.0, "step": 40, "gain": 1.0, "touch": 3, "timeout": 3.0,
                "ref": "center", "ref_xy": (0, 0)}
        if move_mode == "smooth":
            move["speed"] = num("speed", 100, 30_000, "Mouse speed", True)
        elif move_mode == "pixels":
            move.update(step=num("step", 1, 500, "Step", True), gain=num("gain", 0.05, 20, "Gain"),
                        touch=num("touch", 0, 50, "Touch distance", True),
                        timeout=num("timeout", 200, 30_000, "Timeout", True) / 1000.0,
                        ref=REFS[pick(d.get("ref"), REFS, "Screen center")])
            if move["ref"] == "custom":
                move["ref_xy"] = (num("ref_x", -20_000, 20_000, "Reference X", True),
                                  num("ref_y", -20_000, 20_000, "Reference Y", True))
        cfg["move"] = move
        cfg["minimize"] = bool(d.get("minimize", True))
        return cfg

    def start(self, data=None) -> dict:
        result = super().start(data)
        if result["ok"] and self.runner.running and self.load().get("minimize", True):
            self._minimized = self.ctl.window_minimize()   # so it cannot see its own window
        return result

    def make_work(self, cfg: dict):
        from core.engines.finder import run_finder
        io = self.ctl.inputs.session()
        return lambda stop, report: run_finder(cfg, stop, io, report)

    def _done(self, error, result, manual) -> None:
        if self._minimized:
            self._minimized = False
            self.ctl.window_restore()
        super()._done(error, result, manual)

    def progress_text(self, data: dict) -> str:
        if data.get("preparing"):
            return "Preparing the image sizes and rotations..."
        if data.get("found"):
            return "Found at ({}, {})".format(*data["found"])
        ms = data.get("check_ms")
        return "Searching..." + (f" ({ms:.0f} ms per check)" if ms is not None else "")

    def summary(self, data: dict) -> str:
        found = data.get("found")
        return "Found at ({}, {}).".format(*found) if found else "Nothing was found."


# ---------------------------------------------------------------------------- Detector
class DetectorTool(FormTool):
    """Watches for things (screen, sound, windows, time, the computer ...) and does things."""

    def __init__(self, ctl, tool):
        super().__init__(ctl, tool)
        self.env = None          # while it runs: it also gets the app's own events
        self.live = None         # ... and the way to change the detectors meanwhile
        self.last_fired: dict = {}    # how often each detector fired in the last run
        self._testing = None     # the Test button: the flag that ends the test

    def defaults(self) -> dict:
        return {"rules": [], "mode": "Toggle"}

    # -- for macros (Stage 11) ---------------------------------------------------------------------
    @staticmethod
    def _same(rule, name: str) -> bool:
        return isinstance(rule, dict) and str(rule.get("name", "")).strip().lower() == str(name).strip().lower()

    def has_rule(self, name: str) -> bool:
        return any(self._same(r, name) for r in self.load().get("rules") or [])

    def save(self, data: dict) -> None:
        super().save(data)
        self._changed()

    def _changed(self) -> None:
        """While it watches, a change counts at once: the engine takes the new list."""
        if self.live is not None and self.runner.running:
            self.live.put(self._rules_on(self.load()))

    @staticmethod
    def _rules_on(d: dict) -> list:
        from core.engines.detector import MAX_RULES
        rules = [r for r in (d.get("rules") or []) if isinstance(r, dict)][:MAX_RULES]
        return [r for r in rules if r.get("on")]

    def rewrite(self, change, names: dict) -> None:
        """A picture got a new name or number: the detectors follow, and their macro code.
        `names`: {old name in small letters: new name}."""
        import copy
        data = self.load()
        new = copy.deepcopy(data)
        for r in new.get("rules") or []:
            if not isinstance(r, dict):
                continue
            trigger = r.get("trigger")
            if isinstance(trigger, dict) and trigger.get("type") == "image":
                trigger["image"] = names.get(str(trigger.get("image") or "").lower(), trigger.get("image"))
            for a in r.get("actions") or []:
                if isinstance(a, dict) and a.get("type") == "macro" and isinstance(a.get("code"), str):
                    a["code"] = change(a["code"])
        if new != data:
            self.ctl.settings.set("tools.detector", new)
            self.ctl.push({"t": "detector_rules", "tool": "detector", "data": new})
            self._changed()

    def switch_rule(self, name: str, on: bool) -> bool:
        """DetectorOn / DetectorOff (the app's thread). While watching, it goes on with the change."""
        data = self.load()
        hits = [r for r in data.get("rules") or [] if self._same(r, name)]
        if not hits:
            return False
        if all(bool(r.get("on")) == bool(on) for r in hits):
            return True
        for r in hits:
            r["on"] = bool(on)
        self.ctl.settings.set("tools.detector", data)
        self.ctl.push({"t": "detector_rules", "tool": "detector", "data": data})
        self._changed()
        return True

    def add_rule(self, rule: dict):
        """DetectorAdd... (the app's thread): a new detector, or it replaces the one with the same name.
        (ok, message)."""
        from core.engines.detector import MAX_RULES
        data = self.load()
        rules = [r for r in data.get("rules") or [] if isinstance(r, dict)]
        same = next((i for i, r in enumerate(rules) if self._same(r, rule.get("name", ""))), None)
        if same is not None:
            rule = dict(rule, id=rules[same].get("id") or rule.get("id"))
            rules[same] = rule
        elif len(rules) >= MAX_RULES:
            return False, f"there are {MAX_RULES} detectors already (the most). Remove one first (DetectorRemove)."
        else:
            rules.append(rule)
        data = dict(data, rules=rules)
        self.ctl.settings.set("tools.detector", data)
        self.ctl.push({"t": "detector_rules", "tool": "detector", "data": data})
        self._changed()
        return True, ""

    def remove_rule(self, name: str) -> bool:
        """DetectorRemove (the app's thread)."""
        data = self.load()
        rules = [r for r in data.get("rules") or [] if isinstance(r, dict)]
        left = [r for r in rules if not self._same(r, name)]
        if len(left) == len(rules):
            return False
        data = dict(data, rules=left)
        self.ctl.settings.set("tools.detector", data)
        self.ctl.push({"t": "detector_rules", "tool": "detector", "data": data})
        self._changed()
        return True

    def fired_count(self, name: str = "") -> int:
        """How many times a detector (or all of them: no name) fired since the Detector started."""
        fired = self.env.fired if self.env is not None else self.last_fired
        return sum(n for k, n in list(fired.items()) if not name or k == name.strip().lower())

    def read_config(self, d: dict) -> dict:
        on = self._rules_on(d)
        if not d.get("rules"):
            raise ValueError("Add a detector first: + Add a detector")
        if not on:
            raise ValueError("Turn on at least one detector (the switch on its line)")
        import threading
        from core.engines.detector import check_rules
        from .detectorenv import DetectorEnv
        check_rules(on, DetectorEnv(self.ctl, threading.Event(), checking=True))   # RuleError is a ValueError
        return {"rules": on}

    def make_work(self, cfg: dict):
        from core.engines.detector import LiveRules, run_detector
        from .detectorenv import DetectorEnv
        io = self.ctl.inputs.session()
        live = self.live = LiveRules()

        def work(stop, report):
            env = self.env = DetectorEnv(self.ctl, stop)
            try:
                return run_detector(dict(cfg, live=live), stop, io, report, env)
            finally:
                self.last_fired = env.fired
                if self.env is env:          # (a restart may already have a new one)
                    self.env = None
        return work

    # -- the Test button --------------------------------------------------------------------------
    ON_SCREEN = ("image", "pixel", "color", "change", "text")

    def test_rule(self, rule) -> dict:
        """What does this detector see right now? (Nothing is done.) The answer comes as a
        "detector_test" message. For the screen ones AutoKit steps aside first."""
        import threading
        from core.engines.detector import RuleError, look_once
        from .detectorenv import DetectorEnv
        if not isinstance(rule, dict):
            return {"ok": False, "message": "No detector."}
        self.stop_test()
        stop = self._testing = threading.Event()
        kind = (rule.get("trigger") or {}).get("type")
        rule_id = rule.get("id")
        minimized = kind in self.ON_SCREEN and self.ctl.window_minimize()
        hint = {"key": "Press the key now (6 seconds)...", "sound_match": "Play the sound now (5 seconds)...",
                "loud": "Listening for 2 seconds...", "mic": "Listening for 2 seconds...",
                "change": "Looking for 2 seconds...", "discord": "Connecting to Discord. Write a message there now (20 seconds)...",
                "web": "Opening the website in the hidden browser...", "web_number": "Opening the website in the hidden browser...",
                "web_image": "Opening the website in the hidden browser...", "text": "Reading the screen..."}.get(kind, "Looking...")

        def work():
            import time
            msg = {"t": "detector_test", "tool": self.id, "id": rule_id, "yes": None, "text": "", "box": None}
            env = DetectorEnv(self.ctl, stop)
            try:
                if minimized:
                    time.sleep(0.4)
                msg.update(look_once(rule, env))
            except RuleError as exc:
                msg.update(yes=False, text=str(exc), error=True)
            except Exception as exc:
                msg.update(yes=False, text=f"It could not look: {exc}", error=True)
            if stop.is_set():
                msg.update(yes=None, text="", stopped=True)
            elif msg.get("box"):
                self.ctl.loop.call(self.ctl.timing.hud_box, msg["box"], msg["text"], bool(msg["yes"]))
                if minimized:
                    time.sleep(2.2)          # time to see the frame around it
            if minimized:
                self.ctl.loop.call(self.ctl.window_restore)
            self.ctl.push(msg)
        threading.Thread(target=work, name="detector-test", daemon=True).start()
        return {"ok": True, "message": hint}

    def stop_test(self) -> None:
        if self._testing is not None:
            self._testing.set()
            self._testing = None

    def running_text(self, data: dict, elapsed: float) -> str:
        n, fired = data.get("watching", 0), data.get("fired", 0)
        text = f"Watching {plural(n, 'detector')}"
        if fired:
            text += f" · fired {plural(fired, 'time')}" + (f" (last: {data['last']})" if data.get("last") else "")
        if data.get("problem"):
            text += f" · one is not used yet: {data['problem']}"
        return text

    def summary(self, data: dict) -> str:
        return f"Fired {plural(data.get('fired', 0), 'time')}."


def sound_names() -> list:
    """The recorded sounds (Detector): [{name, seconds}]."""
    from core import paths
    out = []
    for p in sorted(paths.sub_dir("sounds").glob("*.npy")):
        try:
            seconds = round(max(0, p.stat().st_size - 128) / 4 / 32000, 1)
        except OSError:
            continue
        out.append({"name": p.stem, "seconds": seconds})
    return out


def record_sound(ctl, name: str, seconds: float) -> dict:
    """Records what the speakers play (on its own thread); the page gets "sound_recorded"."""
    import re
    import threading
    name = re.sub(r'[\\/:*?"<>|]+', "", str(name or "")).strip()[:30]
    if not name:
        return {"ok": False, "message": "Give the sound a name."}
    seconds = max(0.5, min(float(seconds or 3), 10.0))

    def go():
        from core import paths, sound
        msg = {"t": "sound_recorded", "tool": "detector", "name": name, "ok": False, "message": "", "sounds": []}
        try:
            import numpy as np
            clip = sound.record_clip(seconds)
            if len(clip) < sound.FRAME * 4:
                msg["message"] = "Nothing (or almost nothing) was heard. Play the sound while it records."
            else:
                np.save(paths.sub_dir("sounds") / f"{name}.npy", clip.astype(np.float32))
                msg.update(ok=True, message=f'Recorded "{name}" ({len(clip) / sound.RATE:.1f} s).')
        except Exception as exc:     # SoundError (no soundcard library ...) or a device problem
            msg["message"] = str(exc)
        msg["sounds"] = sound_names()
        ctl.loop.call(ctl.push, msg)
    threading.Thread(target=go, name="record-sound", daemon=True).start()
    return {"ok": True, "message": f"Recording {seconds:g} seconds: play the sound now."}
