"""Finding things on the screen: an image or a pixel color.

The matching code comes from Screen Finder v1.3.0 (rotation by cropping, size x
rotation variants, transparent images, the biggest group of matching pixels).
Needs:  pip install opencv-python numpy mss
Import this module only when it is needed: OpenCV and NumPy are heavy, so the
rest of the app starts without them.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

MAX_VARIANTS = 400                       # size x rotation combinations
MAX_VARIANT_MEMORY = 400 * 1024 * 1024   # bytes



# ---------------------------------------------------------------- loading and settings
def load_template(path):
    """Read an image file. Returns (bgr image, alpha mask or None).
    Works with any file name. Raises ValueError if it cannot be read."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    except OSError:
        img = None
    if img is None:
        raise ValueError("Could not read that image file.")
    if img.dtype != np.uint8:        # 16 bits per color (some screenshot tools)
        img = (img // 257).astype(np.uint8) if img.dtype == np.uint16 else np.clip(img * 255.0, 0, 255).astype(np.uint8)
    alpha = None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:  # transparent PNG: ignore the see-through parts
        alpha = np.where(img[:, :, 3] > 127, 255, 0).astype(np.uint8)
        img = np.ascontiguousarray(img[:, :, :3])
        if alpha.min() == 255:
            alpha = None
    return img, alpha


def parse_color(text: str) -> tuple:
    """'#ff8800' (or rgb(255, 136, 0), 255, 136, 0 ...) -> (b, g, r). Raises ValueError."""
    from .validation import color_hex
    h = color_hex(text)
    if h is None:
        raise ValueError("Color must look like #ff8800")
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return b, g, r


def scale_list(mode: str, custom=100.0, lo=50.0, hi=200.0, step=10.0) -> list:
    if mode == "original":
        return [100.0]
    if mode == "custom":
        return [float(custom)]
    if hi < lo:
        raise ValueError("Sizes: 'to' must not be smaller than 'from'")
    return [float(s) for s in np.arange(lo, hi + 1e-6, step)]


def angle_list(mode: str, custom=0.0, step=15.0) -> list:
    if mode == "original":
        return [0.0]
    if mode == "custom":
        return [float(custom)]
    return [float(a) for a in np.arange(0, 360, step)]


def check_variant_count(scales, angles) -> None:
    count = len(scales) * len(angles)
    if count > MAX_VARIANTS:
        raise ValueError(f"{count} size/rotation combinations is too many (max {MAX_VARIANTS}). "
                         "Use bigger steps.")


# ---------------------------------------------------------------- matching (from v1.3.0)
def _rotate_canvas(img, angle, interp):
    """Rotate on a bigger canvas so nothing is cut off. Positive angle = counter-clockwise."""
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    new_w, new_h = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += new_w / 2 - w / 2
    m[1, 2] += new_h / 2 - h / 2
    return cv2.warpAffine(img, m, (new_w, new_h), flags=interp, borderValue=0)


def rotate_template(img, mask, angle):
    """Rotate a template AND its mask (used for transparent images). Returns (img, mask)."""
    if angle % 360 == 0:
        return img, mask
    rot = _rotate_canvas(img, angle, cv2.INTER_LINEAR)
    base = np.full(img.shape[:2], 255, np.uint8) if mask is None else mask
    rmask = _rotate_canvas(base, angle, cv2.INTER_LINEAR)
    rmask = np.where(rmask > 250, 255, 0).astype(np.uint8)  # keep only fully-covered pixels
    return rot, rmask


def _largest_inner_rect(w, h, angle):
    """Biggest axis-aligned rectangle that fits inside a w x h rectangle rotated by `angle` (radians)."""
    long_side, short_side = (w, h) if w >= h else (h, w)
    sin_a, cos_a = abs(math.sin(angle)), abs(math.cos(angle))
    if short_side <= 2.0 * sin_a * cos_a * long_side or abs(sin_a - cos_a) < 1e-10:
        x = 0.5 * short_side
        return (x / sin_a, x / cos_a) if w >= h else (x / cos_a, x / sin_a)
    cos_2a = cos_a * cos_a - sin_a * sin_a
    return (w * cos_a - h * sin_a) / cos_2a, (h * cos_a - w * sin_a) / cos_2a


def rotate_crop(img, angle):
    """Rotate, then keep only the biggest centred rectangle with no empty corners.
    No mask is needed, which makes the search about 10x faster than a masked one."""
    if angle % 360 == 0:
        return img
    h, w = img.shape[:2]
    rot = _rotate_canvas(img, angle, cv2.INTER_LINEAR)
    rh, rw = rot.shape[:2]
    cw, ch = _largest_inner_rect(w, h, math.radians(angle))
    cw, ch = max(1, min(rw, int(cw) - 2)), max(1, min(rh, int(ch) - 2))  # -2 = safety margin
    x0, y0 = (rw - cw) // 2, (rh - ch) // 2
    return np.ascontiguousarray(rot[y0:y0 + ch, x0:x0 + cw])


def make_variants(bgr, alpha, scales, angles, max_w, max_h):
    """Build every size x rotation version of the image, once, before watching."""
    if float(bgr.std()) < 2.0:
        raise ValueError("This image is almost one flat color - use 'A pixel color' instead.")
    variants, total = [], 0
    h, w = bgr.shape[:2]
    for pct in scales:
        f = pct / 100.0
        nw, nh = max(1, round(w * f)), max(1, round(h * f))
        interp = cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR
        img = cv2.resize(bgr, (nw, nh), interpolation=interp)
        msk = None if alpha is None else cv2.resize(alpha, (nw, nh), interpolation=cv2.INTER_NEAREST)
        for ang in angles:
            if msk is None:
                t, m = rotate_crop(img, ang), None            # fast path (normal images)
            else:
                t, m = rotate_template(img, msk, ang)         # transparent PNG: needs a mask (slower)
            th, tw = t.shape[:2]
            if tw > max_w or th > max_h:
                continue  # bigger than the search area, can never match
            small, small_mask = _coarse_copy(t, m)
            if m is not None:
                m = cv2.merge([m, m, m])
            total += t.nbytes + (small.nbytes if small is not None else 0)
            if total > MAX_VARIANT_MEMORY:
                raise ValueError("Too many / too big size-rotation combinations. "
                                 "Use bigger steps or a smaller range.")
            variants.append((t, m, small, small_mask))
    if not variants:
        raise ValueError("The image (at these sizes) is bigger than the search area.")
    return variants


# -- coarse-to-fine search --------------------------------------------------------------
# A full-colour search of a 1920x1080 screen takes about 150-200 ms per size/rotation.
# So the search first looks at a half-size grey copy (about 12x less work), keeps the
# best few spots, and checks only those in full colour and full size. The final answer
# is always decided by the same full-colour test as before.
COARSE_MIN_SIDE = 12          # a template smaller than this (after halving) is searched directly
COARSE_MIN_AREA = 250_000     # smaller search areas (moving-target re-checks) are searched directly
COARSE_PEAKS = 3              # best spots per size/rotation that get the full check
COARSE_SLACK = 0.22           # the coarse score may be this much lower than the final one
GOOD_ENOUGH = 0.985           # stop searching other sizes/rotations after a match this good


def _coarse_copy(tmpl, mask):
    """Half-size copy of a template (and its mask) for the fast first pass, or (None, None)
    when the template is too small for it.

    Grey is 3x cheaper than colour, but some pictures lose their contrast in grey (two
    colours of the same brightness). Those keep a half-size COLOUR copy instead."""
    h, w = tmpl.shape[:2]
    if w // 2 < COARSE_MIN_SIDE or h // 2 < COARSE_MIN_SIDE:
        return None, None
    half = cv2.pyrDown(tmpl)
    grey = cv2.cvtColor(half, cv2.COLOR_BGR2GRAY)
    colour_std = float(np.mean([half[:, :, c].std() for c in range(3)]))
    use_grey = float(grey.std()) >= max(6.0, 0.6 * colour_std)
    small = np.ascontiguousarray(grey if use_grey else half)
    small_mask = None
    if mask is not None:
        small_mask = cv2.resize(mask, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
        if not use_grey:
            small_mask = cv2.merge([small_mask] * 3)
    return small, small_mask


def _match(image, tmpl, mask):
    if mask is None:
        res = cv2.matchTemplate(image, tmpl, cv2.TM_CCOEFF_NORMED)
    else:
        res = cv2.matchTemplate(image, tmpl, cv2.TM_CCOEFF_NORMED, mask=mask)
    return np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)


def _peaks(res, count, min_score, block_w, block_h):
    """Up to `count` best spots in a result map, not too close to each other. The very
    best spot is always kept, even below `min_score`: checking it costs almost nothing,
    and the half-size score can be much lower than the real one."""
    found = []
    for _ in range(count):
        _, score, _, loc = cv2.minMaxLoc(res)
        if found and score < min_score:
            break
        found.append(loc)
        x0, y0 = max(0, loc[0] - block_w), max(0, loc[1] - block_h)
        res[y0:loc[1] + block_h + 1, x0:loc[0] + block_w + 1] = -1.0
    return found


def find_image(shot, variants, accuracy, stop_evt):
    """Best match inside `shot`: (x, y, score, width, height) of its centre and size, or None."""
    sh, sw = shot.shape[:2]
    use_coarse = sh * sw >= COARSE_MIN_AREA
    half = grey = None  # the half-size screen, made once and only if needed
    best_score, best = 0.0, None
    for variant in variants:
        if stop_evt.is_set():
            return None
        tmpl, msk = variant[0], variant[1]
        small, small_mask = (variant[2], variant[3]) if len(variant) > 2 else (None, None)
        th, tw = tmpl.shape[:2]
        if tw > sw or th > sh:
            continue
        if not use_coarse or small is None:
            res = _match(shot, tmpl, msk)  # small area or small template: one direct search
            _, score, _, loc = cv2.minMaxLoc(res)
            candidates = [(min(1.0, score), loc)]
        else:
            if half is None:
                half = cv2.pyrDown(shot)
            if small.ndim == 2:
                if grey is None:
                    grey = cv2.cvtColor(half, cv2.COLOR_BGR2GRAY)
                res = _match(grey, small, small_mask)
            else:
                res = _match(half, small, small_mask)
            spots = _peaks(res, COARSE_PEAKS, max(0.3, accuracy - COARSE_SLACK),
                           max(2, small.shape[1] // 2), max(2, small.shape[0] // 2))
            candidates = []
            for cx, cy in spots:  # check each spot in full size and colour
                pad = 6
                x0, y0 = max(0, cx * 2 - pad), max(0, cy * 2 - pad)
                x1, y1 = min(sw, cx * 2 + tw + pad), min(sh, cy * 2 + th + pad)
                if x1 - x0 < tw or y1 - y0 < th:
                    continue
                part = _match(shot[y0:y1, x0:x1], tmpl, msk)
                _, score, _, loc = cv2.minMaxLoc(part)
                candidates.append((min(1.0, score), (x0 + loc[0], y0 + loc[1])))
        for score, loc in candidates:
            if score > best_score:
                best_score, best = score, (loc[0] + tw // 2, loc[1] + th // 2, tw, th)
        if best_score >= max(accuracy, GOOD_ENOUGH):
            break  # an (almost) perfect match: no need to try the other sizes/rotations
    if best is not None and best_score >= accuracy:
        return best[0], best[1], best_score, best[2], best[3]
    return None


def find_pixel(shot, bgr, tol):
    """The centre of the biggest group of pixels within `tol` of the color (so a dot
    is hit in its middle, not on its edge): (x, y, None, 1, 1), or None."""
    lo = np.array([max(c - tol, 0) for c in bgr], np.uint8)
    hi = np.array([min(c + tol, 255) for c in bgr], np.uint8)
    mask = cv2.inRange(shot, lo, hi)
    points = cv2.findNonZero(mask)
    if points is None:
        return None
    # Group the pixels only inside the box around all matches (usually tiny), not the
    # whole screen: much faster when the target is small.
    bx, by, bw, bh = cv2.boundingRect(points)
    part = mask[by:by + bh, bx:bx + bw]
    count, labels, stats, _ = cv2.connectedComponentsWithStats(part, connectivity=8)
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))     # label 0 = background
    ys, xs = np.nonzero(labels == biggest)
    cx, cy = xs.mean(), ys.mean()
    # for odd shapes (a ring...) the middle may be empty: use the closest matching pixel
    i = int(np.argmin((xs - cx) ** 2 + (ys - cy) ** 2))
    return int(xs[i]) + bx, int(ys[i]) + by, None, 1, 1


# ---------------------------------------------------------------- the screen
def new_mss():
    """A screen reader from mss. (mss 10 renamed mss.mss() to mss.MSS(); both work.)"""
    import mss
    maker = getattr(mss, "MSS", None)
    return maker() if callable(maker) else mss.mss()


def save_png(shot, path) -> None:
    """Saves an mss screenshot as a PNG file."""
    try:
        import mss.tools
        mss.tools.to_png(shot.rgb, shot.size, output=str(path))
    except (ImportError, AttributeError):
        from PIL import Image
        Image.frombytes("RGB", shot.size, shot.rgb).save(str(path))


class ScreenGrabber:
    """Fast screen capture (mss). Use as a context manager."""

    def __enter__(self):
        self._sct = new_mss()
        return self

    def __exit__(self, *exc):
        self._sct.close()

    def main_box(self) -> dict:
        """The MAIN monitor (the one that holds the point 0,0). mss lists monitors in
        Windows' order, which does not always put the main one first."""
        for mon in self._sct.monitors[1:]:
            if mon["left"] <= 0 < mon["left"] + mon["width"] and mon["top"] <= 0 < mon["top"] + mon["height"]:
                return dict(mon)
        return dict(self._sct.monitors[1])

    def virtual_box(self) -> dict:
        """Every monitor together (the smallest box around all of them)."""
        return dict(self._sct.monitors[0])

    def screen_box(self) -> dict:
        """Where to look when no area is given: the main monitor, or every monitor
        (Settings > Screens)."""
        from . import display
        return self.virtual_box() if display.WHOLE_SCREEN == "all" else self.main_box()

    def grab(self, box: dict):
        return np.ascontiguousarray(np.asarray(self._sct.grab(box))[:, :, :3])
