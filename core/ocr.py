"""V2.5.0: the text finder. It reads the words of a picture (the screen, an area of it, a website)
with Windows' own text reader (Windows.Media.Ocr, part of Windows 10 and 11: it works without the
internet, and nothing is sent anywhere), and finds a text among them.

    words = read(bgr)                  # [Word(text, x, y, w, h, line)], in reading order
    hit = find(words, "Play now")      # Hit(x, y, w, h, score, line_text) or None
    text_of(words)                     # all of it, one line of text per line

ENGINE turns a BGR picture into words; the tests put another one there (Tesseract on Linux).
"""
from __future__ import annotations

import difflib
import queue
import re
import sys
import threading
from dataclasses import dataclass

SMALL = 1_300_000         # pictures up to this many pixels are read at twice their size (small text)
SIMILAR = 0.8             # a text that is this much like the one asked for counts too (the reader makes small mistakes)


@dataclass(frozen=True)
class Word:
    text: str
    x: int
    y: int
    w: int
    h: int
    line: int             # the words of one line have the same number


@dataclass(frozen=True)
class Hit:
    x: int                # the box of the words that were found
    y: int
    w: int
    h: int
    score: float          # 1.0: exactly that text
    line: str             # the whole line it is in

    @property
    def center(self) -> tuple:
        return self.x + self.w // 2, self.y + self.h // 2


class OcrError(Exception):
    user_error = True     # (shown as a message, not logged as a bug)


# ---------------------------------------------------------------------------------- reading
def read(bgr, ignore=()) -> list:
    """The words of a BGR picture (NumPy), in reading order. `ignore`: boxes (left, top, right,
    bottom) in the picture whose words are left out (AutoKit's own window)."""
    h, w = bgr.shape[:2]
    if w < 4 or h < 4:
        return []
    scale = 2 if w * h <= SMALL else 1
    img = bgr
    if scale > 1:
        import cv2
        img = cv2.resize(bgr, (w * scale, h * scale), interpolation=cv2.INTER_CUBIC)
    words = ENGINE(img)
    if scale > 1:
        words = [Word(x.text, round(x.x / scale), round(x.y / scale), max(1, round(x.w / scale)),
                      max(1, round(x.h / scale)), x.line) for x in words]
    if ignore:
        words = [x for x in words if not any(l <= x.x + x.w / 2 <= r and t <= x.y + x.h / 2 <= b for l, t, r, b in ignore)]
    return words


def lines(words) -> list:
    """[(line text, [words])], top to bottom."""
    by: dict = {}
    for x in words:
        by.setdefault(x.line, []).append(x)
    out = []
    for ws in by.values():
        ws.sort(key=lambda x: x.x)
        out.append((" ".join(x.text for x in ws), ws))
    out.sort(key=lambda item: (min(x.y for x in item[1]), min(x.x for x in item[1])))
    return out


def text_of(words) -> str:
    return "\n".join(t for t, _ws in lines(words))


def _norm(text: str) -> str:
    return " ".join(str(text).lower().split())


def _box(ws, score, line) -> Hit:
    left, top = min(x.x for x in ws), min(x.y for x in ws)
    right, bottom = max(x.x + x.w for x in ws), max(x.y + x.h for x in ws)
    return Hit(left, top, right - left, bottom - top, round(score, 3), line)


def find(words, want: str, similar: bool = True):
    """The first place (top to bottom) where the text is: a Hit, or None. Upper and lower case
    and spaces do not matter. similar: a text that is almost the same counts too."""
    target = _norm(want)
    if not target:
        return None
    flat = target.replace(" ", "")
    all_lines = lines(words)
    for line, ws in all_lines:                    # 1. the text itself (also inside a longer word)
        owners = []                               # (a letter without spaces -> its word)
        for i, x in enumerate(ws):
            owners += [i] * len(x.text.lower().replace(" ", ""))
        joined = "".join(x.text.lower().replace(" ", "") for x in ws)
        at = joined.find(flat)
        if at >= 0:
            used = sorted(set(owners[at:at + len(flat)]))
            return _box([ws[i] for i in used], 1.0, line)
    if not similar or len(flat) < 3:
        return None
    best = None                                   # 2. almost the same: a few words in a row
    n = max(1, len(target.split()))
    for line, ws in all_lines:
        for k in {max(1, n - 1), n, n + 1}:
            for i in range(0, max(1, len(ws) - k + 1)):
                part = ws[i:i + k]
                if not part:
                    continue
                score = difflib.SequenceMatcher(None, _norm(" ".join(x.text for x in part)).replace(" ", ""), flat).ratio()
                if best is None or score > best[0]:
                    best = (score, part, line)
    if best is not None and best[0] >= SIMILAR:
        return _box(best[1], best[0], best[2])
    return None


# ---------------------------------------------------------------------------------- Windows' reader
class _Windows:
    """Windows.Media.Ocr, on a thread of its own (Windows wants its objects used from one place)."""

    def __init__(self):
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._thread = None
        self._lock = threading.Lock()

    def __call__(self, bgr) -> list:
        if sys.platform != "win32":
            raise OcrError("The text finder needs Windows 10 or 11.")
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="text-reader", daemon=True)
                self._thread.start()
        done = threading.Event()
        box: dict = {}
        self._jobs.put((bgr, box, done))
        if not done.wait(30):
            raise OcrError("Windows' text reader did not answer in 30 seconds.")
        if "error" in box:
            raise box["error"]
        return box["words"]

    def _work(self) -> None:
        engine, problem = None, None
        try:
            from winrt.runtime import ApartmentType, init_apartment
            try:
                init_apartment(ApartmentType.MULTI_THREADED)
            except Exception:
                pass                              # (already set up on this thread)
            engine = self._engine()
        except ImportError:
            problem = OcrError("The text finder needs Windows' text reader library: pip install -r requirements.txt")
        except OcrError as exc:
            problem = exc
        except Exception as exc:
            problem = OcrError(f"Windows' text reader could not start ({type(exc).__name__}: {exc}).")
        while True:
            bgr, box, done = self._jobs.get()
            try:
                if problem is not None:
                    raise problem
                box["words"] = self._read(engine, bgr)
            except OcrError as exc:
                box["error"] = exc
            except Exception as exc:
                box["error"] = OcrError(f"Windows' text reader could not read it ({type(exc).__name__}: {exc}).")
            finally:
                done.set()

    @staticmethod
    def _engine():
        from winrt.windows.media.ocr import OcrEngine
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:                        # none of your languages: any language Windows can read
            langs = list(OcrEngine.available_recognizer_languages)
            if langs:
                engine = OcrEngine.try_create_from_language(langs[0])
        if engine is None:
            raise OcrError("Windows can read no language yet. Add one with text reading: Windows Settings > Time & "
                           "language > Language & region > Add a language (like English).")
        return engine

    @staticmethod
    def _read(engine, bgr) -> list:
        import cv2
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        h, w = bgr.shape[:2]
        biggest = int(OcrEngine.max_image_dimension or 10000)
        scale = 1.0
        if max(w, h) > biggest:                   # (very wide screens: read it a little smaller)
            scale = biggest / max(w, h)
            bgr = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            h, w = bgr.shape[:2]
        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        bitmap = SoftwareBitmap.create_copy_from_buffer(bgra.tobytes(), BitmapPixelFormat.BGRA8, w, h,
                                                        BitmapAlphaMode.PREMULTIPLIED)
        result = engine.recognize_async(bitmap).get()
        words = []
        for n, line in enumerate(result.lines):
            for word in line.words:
                r = word.bounding_rect
                words.append(Word(str(word.text), int(r.x / scale), int(r.y / scale), max(1, int(r.width / scale)),
                                  max(1, int(r.height / scale)), n))
        return words


ENGINE = _Windows()


def check() -> str:
    """For the check of the .exe: reads a small picture with a word on it."""
    import cv2
    import numpy as np
    img = np.full((60, 260, 3), 255, np.uint8)
    cv2.putText(img, "AutoKit 2468", (8, 42), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 2, cv2.LINE_AA)
    words = read(img)
    got = text_of(words)
    if not re.search(r"2468", got):
        raise OcrError(f'it read "{got[:40]}" instead of "AutoKit 2468"')
    return f'it read "{got}"'
