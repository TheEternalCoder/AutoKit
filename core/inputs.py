"""Mouse and keyboard output, shared by every tool.

One place for the details: lazy pynput, clicks that ALWAYS let go of the button,
key combos, real relative mouse movement for games, and two safety rules:

* Every run gets its own `session()`, which remembers only what IT holds down. When a
  tool ends it lets go of its own keys, never another tool's (AutoClicker ending must
  not release a key AutoPress is holding).
* The app never clicks on its own main window. Otherwise an AutoClicker started with
  the mouse would click its own Stop button and stop at once.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import weakref

from . import clock, keys
from .hotkeys import OWN_MARK
from .keys import keys_from_combo
from .winapi import windll

_BUTTONS = {"left": "left", "right": "right", "middle": "middle"}
IS_WINDOWS = sys.platform == "win32"


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_void_p)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_void_p)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUT_UNION)]


_own_tick = [0]          # GetTickCount of the last click, key or move that AutoKit itself made
_own_moves = [0]         # how many times AutoKit itself moved the mouse


def mark_own() -> None:
    """AutoKit made an input just now. Windows counts it as input of yours; the Detector's
    "you are away / you come back" must not (see core/activity.py)."""
    if IS_WINDOWS:
        _own_tick[0] = windll.kernel32.GetTickCount() & 0xFFFFFFFF


def last_own_tick() -> int:
    return _own_tick[0]


def own_moves() -> int:
    return _own_moves[0]


_CLICK_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
_INPUT_PAIR = _INPUT * 2


def send_click(button: str) -> bool:
    """Press and release a mouse button in ONE Windows call (down and up together).
    Cheaper than two calls through pynput, which matters at 500-1000 clicks per second.
    Returns False if it could not be sent (the caller then uses pynput)."""
    if not IS_WINDOWS:
        return False
    down, up = _CLICK_FLAGS[button]
    pair = _INPUT_PAIR(_INPUT(type=0, u=_INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, down, 0, None))),
                       _INPUT(type=0, u=_INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, up, 0, None))))
    ok = windll.user32.SendInput(2, pair, ctypes.sizeof(_INPUT)) == 2
    mark_own()
    return ok


def send_relative_move(dx: int, dy: int) -> None:
    """Move the mouse by (dx, dy) like a real mouse. Unlike a jump (SetCursorPos),
    games that read raw mouse input see this movement. (From Screen Finder v1.3.0.)"""
    if not IS_WINDOWS:
        raise OSError("Relative mouse moves are only supported on Windows")
    inp = _INPUT(type=0, u=_INPUT_UNION(mi=_MOUSEINPUT(int(dx), int(dy), 0, 0x0001, 0, None)))
    windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
    _own_moves[0] += 1
    mark_own()


_KEY_EXTENDED, _KEY_UP, _KEY_UNICODE, _KEY_SCANCODE = 0x0001, 0x0002, 0x0004, 0x0008
_scan_cache: dict = {}


def key_input(info, up: bool, game: bool = False):
    """The Windows INPUT for one key going down or up (built here so tests can check it).

    Normal: the virtual key + its scan code (what a real keyboard sends, most apps read the
    virtual key). Game mode: ONLY the hardware scan code - games that read the keyboard
    directly (DirectInput / raw input) ignore virtual keys.

    OWN_MARK goes along with it, so our keyboard hook knows that AutoKit pressed it."""
    flags = _KEY_UP if up else 0
    if info.char and not info.vk:
        return _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(0, ord(info.char[0]), flags | _KEY_UNICODE, 0, OWN_MARK)))
    scan, ext = info.scan, info.ext
    if not scan and info.vk:
        if info.vk not in _scan_cache:
            _scan_cache[info.vk] = keys.vk_scan(info.vk)
        scan, ext2 = _scan_cache[info.vk]
        ext = ext or ext2
    if ext:
        flags |= _KEY_EXTENDED
    if (game or not info.vk) and scan:
        return _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(0, scan, flags | _KEY_SCANCODE, 0, OWN_MARK)))
    return _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(info.vk, scan, flags, 0, OWN_MARK)))


def _char_parts(info, up: bool) -> list:
    """A character that is not a key of its own ("!", "?") is pressed like a person would:
    Shift + the key it is on, on this keyboard layout. Without such a key: Unicode."""
    if not info.char or info.vk:
        return [(info, up)]
    found = keys.char_keys(info.char)
    if not found or found[0] in (0, 0xFF):
        return [(info, up)]
    vk, state = found
    mods = [keys.BUILTIN[m] for m, bit in (("shift", 1), ("ctrl", 2), ("alt", 4)) if state & bit]
    key = keys.KeyInfo(info.name, info.label, "Characters", vk)
    return [(key, True)] + [(m, True) for m in reversed(mods)] if up else [(m, False) for m in mods] + [(key, False)]


_TYPE_SPECIAL = {"\n": "enter", "\r": "enter", "\t": "tab", "\b": "backspace"}


def type_parts(ch: str, caps: bool, layout, find=None) -> list:
    """The key events that type one character: [(KeyInfo, up), ...]."""
    if ch in _TYPE_SPECIAL:
        k = keys.BUILTIN[_TYPE_SPECIAL[ch]]
        return [(k, False), (k, True)]
    if ord(ch[0]) > 0xFFFF:              # an emoji: Windows wants it as two halves (UTF-16)
        pair = ch.encode("utf-16-le")
        halves = [chr(int.from_bytes(pair[i:i + 2], "little")) for i in (0, 2)]
        infos = [keys.KeyInfo(ch, ch, "Characters", char=h) for h in halves]
        return [(i, up) for i in infos for up in (False, True)]
    found = (find or keys.char_keys_in)(ch, layout)
    uni = keys.KeyInfo(ch, ch, "Characters", char=ch)
    if not found or found[0] in (0, 0xFF) or found[1] & ~0x07:
        return [(uni, False), (uni, True)]
    vk, state = found
    if 0x41 <= vk <= 0x5A and caps:
        if not (ch.isascii() and ch.isalpha()):
            return [(uni, False), (uni, True)]    # Caps Lock changes what a letter key gives here
        state ^= 1                                # Caps Lock on: Shift makes a small letter
    mods = [keys.BUILTIN[m] for m, bit in (("shift", 1), ("ctrl", 2), ("alt", 4)) if state & bit]
    key = keys.KeyInfo(ch, ch, "Characters", vk)
    return ([(m, False) for m in mods] + [(key, False), (key, True)] + [(m, True) for m in reversed(mods)])


def send_key(info, up: bool, game: bool = False) -> bool:
    """One key down or up through Windows' SendInput."""
    inp = key_input(info, up, game)
    ok = windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp)) == 1
    mark_own()
    return ok


if IS_WINDOWS:
    from ctypes import wintypes

    _user32 = windll.user32
    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
    _user32.GetAncestor.restype = wintypes.HWND

    def root_window_at(x: int, y: int):
        """The top-level window under a screen point (a handle number), or None."""
        hwnd = _user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        return _user32.GetAncestor(hwnd, 2) if hwnd else None  # 2 = GA_ROOT

    def root_of(hwnd):
        return _user32.GetAncestor(wintypes.HWND(hwnd), 2) if hwnd else None
else:
    def root_window_at(x: int, y: int):
        return None

    def root_of(hwnd):
        return None


class _Controllers:
    """The pynput controllers, created once on first use and shared by every session."""

    def __init__(self):
        self._mouse = None
        self._kb = None
        self._lock = threading.Lock()

    @property
    def mouse(self):
        if self._mouse is None:
            with self._lock:
                if self._mouse is None:
                    from pynput import mouse
                    self._mouse = mouse.Controller()
        return self._mouse

    @property
    def keyboard(self):
        if self._kb is None:
            with self._lock:
                if self._kb is None:
                    from pynput import keyboard
                    self._kb = keyboard.Controller()
        return self._kb


class _Base:
    TYPE_DELAY = 0.012  # seconds between typed characters

    def __init__(self, controllers, owner):
        self._c = controllers
        self._owner = owner        # the Inputs object (it knows the app's own window)
        self._held_buttons: set = set()
        self._held_keys: list = []
        self.skipped = 0           # clicks skipped because the mouse was over the app itself

    @property
    def mouse(self):
        return self._c.mouse

    @property
    def keyboard(self):
        return self._c.keyboard

    @staticmethod
    def _button(name: str):
        from pynput.mouse import Button
        return getattr(Button, _BUTTONS[name])

    # -- mouse --------------------------------------------------------------------------
    def position(self) -> tuple:
        x, y = self.mouse.position
        return int(x), int(y)

    def move_to(self, x, y) -> None:
        self.mouse.position = (int(x), int(y))
        _own_moves[0] += 1
        mark_own()

    def move_by(self, dx, dy, raw: bool = False) -> None:
        if raw:
            send_relative_move(dx, dy)
        else:
            x, y = self.position()
            self.move_to(x + dx, y + dy)

    def click(self, button: str, hold_s: float = 0.0, stop=None) -> bool:
        """One click. With hold_s > 0 the button is held that long, and is ALWAYS
        released, whatever happens. Returns False (and clicks nothing) when the mouse is
        over the app's own main window."""
        if self._owner.over_own_window(self.position()):
            self.skipped += 1
            return False
        if hold_s <= 0:
            if not send_click(button):
                self.mouse.click(self._button(button))
                mark_own()
            return True
        btn = self._button(button)
        self.mouse.press(btn)
        mark_own()
        self._held_buttons.add(btn)
        try:
            if stop is not None:
                clock.wait_or_stop(stop, hold_s)
            else:
                time.sleep(hold_s)
        finally:
            self.mouse.release(btn)
            mark_own()
            self._held_buttons.discard(btn)
        return True

    def button_down(self, button: str) -> bool:
        """Press a mouse button and keep it down (until button_up or the end of the run)."""
        if self._owner.over_own_window(self.position()):
            self.skipped += 1
            return False
        btn = self._button(button)
        self.mouse.press(btn)
        mark_own()
        self._held_buttons.add(btn)
        return True

    def button_up(self, button: str) -> None:
        btn = self._button(button)
        self.mouse.release(btn)
        mark_own()
        self._held_buttons.discard(btn)

    def scroll(self, amount: int) -> None:
        """Scroll the wheel: positive = up, negative = down (one step = one notch)."""
        self.mouse.scroll(0, int(amount))
        mark_own()

    # -- keyboard -----------------------------------------------------------------------
    # Keys are KeyInfo (core.keys). On Windows they go out through SendInput (exact keys,
    # scan codes for game mode); elsewhere through pynput.
    _send = staticmethod(send_key)

    def _key_down(self, info) -> None:
        if IS_WINDOWS:
            for part, up in _char_parts(info, False):
                self._send(part, up, keys.REGISTRY.game(part))
        else:
            self.keyboard.press(keys.pynput_key(info))

    def _key_up(self, info) -> None:
        if IS_WINDOWS:
            for part, up in _char_parts(info, True):
                self._send(part, up, keys.REGISTRY.game(part))
        else:
            self.keyboard.release(keys.pynput_key(info))

    def key_down(self, combo: str) -> None:
        """Press the keys of a combo and keep them down (until key_up or the end of the run)."""
        for key in keys_from_combo(combo):
            self._key_down(key)
            if key not in self._held_keys:
                self._held_keys.append(key)

    def key_up(self, combo: str) -> None:
        for key in reversed(keys_from_combo(combo)):
            try:
                self._key_up(key)
            except Exception:
                pass
            if key in self._held_keys:
                self._held_keys.remove(key)

    def press_combo(self, combo: str, hold_s: float = 0.03, stop=None) -> None:
        """Press the keys of a combo together, hold them, release them in reverse order.
        hold_s < 0: the key's own hold time from Settings > Configure keys (30 ms if none)."""
        self.press_combos([combo], hold_s, stop)

    def press_combos(self, combos, hold_s: float = 0.03, stop=None) -> None:
        pressed_keys = []
        for combo in combos:
            for key in keys_from_combo(combo):
                if key not in pressed_keys:
                    pressed_keys.append(key)
        if hold_s is None or hold_s < 0:
            hold_s = max(keys.REGISTRY.hold_ms(c) for c in combos) / 1000.0
        pressed = []
        try:
            for key in pressed_keys:
                self._key_down(key)
                pressed.append(key)
                self._held_keys.append(key)
            if stop is not None:
                clock.wait_or_stop(stop, hold_s)
            else:
                time.sleep(hold_s)
        finally:
            for key in reversed(pressed):
                try:
                    self._key_up(key)
                except Exception:
                    pass
                if key in self._held_keys:
                    self._held_keys.remove(key)

    def type_text(self, text: str, delay_s: float = None, stop=None) -> None:
        """Type text one character at a time, with a small gap.

        Typing a whole string in one go let the Shift of a capital letter reach the next
        character ("Hi" came out as "HI" on a real computer). One character at a time
        fixes that. Characters that are not on the keyboard (letters of another language on
        an English layout, emoji) are sent as Unicode by pynput.
        """
        delay = self.TYPE_DELAY if delay_s is None else delay_s
        text = text.replace("\r\n", "\n")
        last = len(text) - 1
        if IS_WINDOWS:
            caps = keys.caps_lock_on()
            layout = keys.typing_layout()
        for i, ch in enumerate(text):
            if stop is not None and stop.is_set():
                return
            if IS_WINDOWS:
                self._type_char(ch, caps, layout)
            else:
                self.keyboard.type(ch)
            if delay > 0 and i < last:
                if stop is not None:
                    if clock.wait_or_stop(stop, delay):
                        return
                else:
                    clock.precise_sleep(delay)

    def _type_char(self, ch: str, caps: bool, layout) -> None:
        """One character, typed the way a person would: the key it is on (with Shift, or
        AltGr, when that layout needs it), so games see real keys too. Caps Lock is taken
        into account (with Caps Lock on, Shift + A gives "a"). A character that is on no
        key of that layout (another language's letter on an English keyboard, emoji) goes as Unicode."""
        for part, up in type_parts(ch, caps, layout):
            self._send(part, up, False)

    def release_all(self) -> None:
        """Let go of anything THIS session is still holding down."""
        for btn in list(self._held_buttons):
            try:
                self.mouse.release(btn)
            except Exception:
                pass
        self._held_buttons.clear()
        for key in list(self._held_keys):
            try:
                self._key_up(key)
            except Exception:
                pass
        self._held_keys.clear()


class InputSession(_Base):
    """The inputs of one tool run. Made by `Inputs.session()`."""


class Inputs(_Base):
    """The app's input object. Use `session()` for each tool run."""

    def __init__(self):
        super().__init__(_Controllers(), self)
        self._sessions = weakref.WeakSet()
        self._own_root = None  # handle of the app's main window

    def session(self) -> InputSession:
        s = InputSession(self._c, self)
        self._sessions.add(s)
        return s

    def set_own_window(self, hwnd) -> None:
        """Remember the app's main window, so tools never click on it."""
        self._own_root = root_of(hwnd)

    def over_own_window(self, pos) -> bool:
        if not self._own_root:
            return False
        try:
            return root_window_at(pos[0], pos[1]) == self._own_root
        except Exception:
            return False

    def release_everything(self) -> None:
        """Emergency / closing: let go of whatever ANY session still holds."""
        for s in list(self._sessions):
            s.release_all()
        self.release_all()
