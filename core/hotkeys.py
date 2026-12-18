"""Global hotkeys with ONE keyboard listener for the whole app.

Combos are plain text like "esc", "f6" or "ctrl+shift+f9".

AutoKit's own key presses (from AutoPress, a macro ...) carry a mark (OWN_MARK), so they are
never taken for yours: a macro that holds Shift does not turn Esc into "shift+esc", a macro
can press Esc in a game without stopping itself, and AutoPress cannot start a tool by accident.

Callbacks run INSIDE a Windows low-level keyboard hook, on the listener thread. While
a callback runs, the keyboard of the whole computer waits, and Windows silently removes
a hook that is too slow. So callbacks must only set a flag or queue an event
(`bus.post`, which never blocks). They must never touch a window.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

log = logging.getLogger(__name__)

MOD_ORDER = ("ctrl", "alt", "shift", "win")
_MOD_KEYS = {
    "ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "alt": "alt", "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "shift": "shift", "shift_l": "shift", "shift_r": "shift",
    "cmd": "win", "cmd_l": "win", "cmd_r": "win", "win": "win", "win_r": "win",
}
_ALIASES = {"control": "ctrl", "escape": "esc", "windows": "win", "cmd": "win",
            "return": "enter", "del": "delete", "ins": "insert", "pgup": "page_up",
            "pgdn": "page_down", "spacebar": "space"}
OWN_MARK = 0x414B4954  # "AKIT": sent along with every key AutoKit presses itself (inputs.key_input)
_REPEAT_WINDOW = 1.2  # seconds: a repeat of a held key arrives faster than this (non-Windows)
_MOD_VKS = {"ctrl": (0x11,), "alt": (0x12,), "shift": (0x10,), "win": (0x5B, 0x5C)}

if sys.platform == "win32":
    import ctypes

    from .winapi import windll

    _GetAsyncKeyState = windll.user32.GetAsyncKeyState
    _GetAsyncKeyState.argtypes = [ctypes.c_int]
    _GetAsyncKeyState.restype = ctypes.c_short

    def _os_down(vk: int) -> bool:
        """Is the key down right now, as far as Windows knows?

        Inside a low-level hook, Windows calls the hook BEFORE it updates this state.
        So for a key press: "down" means the key was already down (auto-repeat while
        held) and "up" means a fresh press. That is exact, and it cannot get stuck
        when a key release was missed (lock screen, admin prompt, alt-tab, ...).
        """
        return bool(_GetAsyncKeyState(vk) & 0x8000)
else:  # pragma: no cover - only Windows is supported for real use
    _os_down = None


def _vk_of(key):
    vk = getattr(key, "vk", None)
    if vk is None:
        vk = getattr(getattr(key, "value", None), "vk", None)  # special keys: Key.f6.value.vk
    return vk if isinstance(vk, int) else None


def normalize_combo(text: str) -> str:
    """'Shift + Ctrl + Page Up' -> 'ctrl+shift+page_up' (modifiers first, one key)."""
    from . import keys
    parts = []
    for p in keys.split_combo(str(text or "")):
        p = keys.canonical_part(_ALIASES.get(keys.norm(p), p))
        parts.append(_MOD_KEYS.get(p, p) if p in ("ctrl", "alt", "shift", "win") else p)
    mods = [m for m in MOD_ORDER if m in parts]
    rest = [p for p in parts if p not in MOD_ORDER]
    return "+".join(mods + rest[:1])


def pretty_combo(combo: str) -> str:
    """'ctrl+page_up' -> 'Ctrl + Page Up' (with the user's own key names)."""
    from . import keys
    try:
        return keys.label_of(combo)
    except Exception:
        return " + ".join(p.upper() if len(p) <= 3 else p.replace("_", " ").title() for p in combo.split("+"))


def _key_name(key, raw=None):
    """Turn a pynput key into the app's key name (core.keys), or None.
    raw: (vk, scan code, extended) straight from the Windows keyboard hook, when known:
    it tells Enter from Num Enter, and names keys pynput does not know."""
    from . import keys
    reg = keys.REGISTRY
    vk = _vk_of(key)
    if raw is not None and (vk is None or raw[0] == vk or vk in (0, 0xFF)):
        name = reg.name_for_event(raw[0], raw[1], raw[2])
        if name:
            return name
    if vk is not None:
        name = reg.name_for_event(vk)
        if name:
            return name
    name = getattr(key, "name", None)  # special keys: esc, f6, space, ...
    if name:
        return keys.canonical_part(name)
    char = getattr(key, "char", None)
    if char and char.isprintable():
        return keys.canonical_part(char.lower())
    return None


class _HookKey:
    """The key of an event, as _key_name wants it (what pynput would make of it)."""
    __slots__ = ("vk", "char")
    name = None

    def __init__(self, vk: int, scan: int):
        text = vk == 0xE7                    # VK_PACKET: text from another program, not a key
        self.vk = None if text else vk
        self.char = chr(scan) if text else None


class HotkeyManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._bindings: dict = {}   # name -> (combo, press callback, release callback or None, loose or None)
        self._mods: set = set()     # Ctrl, Alt, Shift, Win held by YOU
        self._own_mods: set = set()  # ... and the ones AutoKit itself holds down (a macro's KeyDown)
        self.last_real = 0.0        # time.monotonic() of your last key press (not AutoKit's)
        self._down: dict = {}       # key name -> time of last press
        self._on_up: dict = {}      # key name -> release callbacks waiting for that key
        self._listener = None
        self._capture = None        # one-shot callback(combo) for "press a key"
        self._observer = None       # callback(combo) for every key press
        self._observers: list = []  # more of them (a macro's WaitForKey ...): add_observer / remove_observer
        self._release_observer = None  # callback(name) for every key release
        self._recorder = None       # callback(kind, name) for every key down / up (macro recording)
        self._watcher = None        # callback(kind, name) for every key down / up (Configure keys test)
        self._cap_mod = None        # capture: a modifier pressed alone so far
        self.last_raw = None        # (vk, scan, extended) of the last captured key
        self.available = True
        self.error: str | None = None

    # -- listener -----------------------------------------------------------
    def start(self) -> bool:
        if self._listener is not None:
            return True
        try:
            from pynput import keyboard
            extra = {"win32_event_filter": self._win_filter} if sys.platform == "win32" else {}
            self._listener = keyboard.Listener(on_press=self._on_press,
                                               on_release=self._on_release, **extra)
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("Hotkey listener could not start")
            return False

    @property
    def listening(self) -> bool:
        """The hook runs (it can end by itself: an error in the keyboard library)."""
        listener = self._listener
        return listener is not None and listener.is_alive()

    def _win_filter(self, msg, data):
        """Runs inside the Windows hook, for every key event, and does all of the work there.

        pynput would call on_press / on_release a moment later, from its message loop. When keys
        came quickly one after another (you press a hotkey while AutoKit types), the data of two
        events got mixed up: your key counted as one of AutoKit's own, and the next press of that
        hotkey was lost. Here every event is handled with its own data, and before Windows
        changes the state of the key (see _os_down). It never blocks a key."""
        try:
            vk, scan = int(data.vkCode), int(data.scanCode)
            handle = self._release if msg in (0x0101, 0x0105) else self._press      # WM_KEYUP, WM_SYSKEYUP
            handle(_HookKey(vk, scan), (vk, scan, bool(data.flags & 0x01)), (data.dwExtraInfo or 0) == OWN_MARK)
        except Exception:
            log.exception("Error in the keyboard hook")
        return False                # (nothing is left for pynput to do with it)

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    # -- bindings -----------------------------------------------------------
    def register(self, name: str, combo: str, callback, on_release=None, loose=None) -> None:
        """`callback` runs when the combo is pressed, `on_release` (optional) when its
        key is let go again (used for hold-to-run).

        `loose(extra)` (optional) says if the hotkey also works while OTHER modifiers are
        held, when nothing else uses that exact combo. `extra` is the set of them, like
        {"shift"} for Shift+Esc when the hotkey is Esc. In games Shift and Ctrl are often
        held, and the emergency stop must work then too. It runs inside the hook: be fast."""
        with self._lock:
            self._bindings[name] = (normalize_combo(combo), callback, on_release, loose)

    def unregister(self, name: str) -> None:
        with self._lock:
            self._bindings.pop(name, None)

    def combo_of(self, name: str):
        binding = self._bindings.get(name)
        return binding[0] if binding else None

    def find_conflict(self, combo: str, ignore: str | None = None) -> list:
        """Names of other bindings that already use this combo."""
        combo = normalize_combo(combo)
        with self._lock:
            return [n for n, b in self._bindings.items() if b[0] == combo and n != ignore]

    def conflicts(self) -> dict:
        found: dict = {}
        with self._lock:
            for name, binding in self._bindings.items():
                found.setdefault(binding[0], []).append(name)
        return {c: names for c, names in found.items() if len(names) > 1}

    def capture(self, callback) -> None:
        """The next key or combo goes to `callback(combo)` instead of triggering hotkeys.
        Any key works, a modifier alone too (Shift pressed and let go = "shift")."""
        self._cap_mod = None
        self._capture = callback

    def cancel_capture(self) -> None:
        self._capture = None
        self._cap_mod = None

    def set_watcher(self, callback) -> None:
        """callback("kdown" | "kup", key name) for every key (it runs inside the hook: be fast)."""
        self._watcher = callback

    def set_observer(self, callback) -> None:
        self._observer = callback

    def add_observer(self, callback) -> None:
        """One more callback(combo) for every key press (they all get every press)."""
        with self._lock:
            self._observers = self._observers + [callback]

    def remove_observer(self, callback) -> None:
        with self._lock:
            self._observers = [c for c in self._observers if c != callback]

    def set_release_observer(self, callback) -> None:
        self._release_observer = callback

    def set_recorder(self, callback) -> None:
        """callback("kdown" | "kup", key name) for EVERY key, modifiers too (it must be fast:
        it runs inside the keyboard hook). None turns it off."""
        self._recorder = callback

    # -- key events (listener thread) -----------------------------------------
    def _is_repeat(self, key, name: str) -> bool:
        """Is this press an auto-repeat of a key that is being held?

        On Windows it is a repeat only when BOTH agree: Windows says the key is already
        down, AND we saw it pressed without a release since. Each source alone failed on
        a real computer: lost releases made our own tracking think keys were held (the
        old F6 bug), and Windows itself once reported a key as down that had been
        released. Requiring both keeps a fresh press from ever being swallowed.
        """
        now = time.monotonic()
        last = self._down.get(name)
        self._down[name] = now
        vk = _vk_of(key)
        if _os_down is not None and vk is not None:
            return last is not None and _os_down(vk)
        return last is not None and now - last < _REPEAT_WINDOW

    def _prune_modifiers(self) -> None:
        """Forget modifiers whose release was missed (Win+L, Ctrl+Alt+Del, admin prompts).
        Without this, a stuck "win" would turn F6 into "win+f6" forever."""
        if _os_down is None:
            return
        for held in (self._mods, self._own_mods):
            for mod in list(held):
                if not any(_os_down(vk) for vk in _MOD_VKS[mod]):
                    held.discard(mod)

    def _loose_matches(self, name: str, held: set) -> list:
        """No hotkey uses this exact combo: the ones with the same key and fewer modifiers
        that allow it (see `register`). The closest ones win. (Called with the lock held.)"""
        best, most = [], -1
        for b in self._bindings.values():
            parts = b[0].split("+")
            if b[3] is None or parts[-1] != name:
                continue
            mods = set(parts[:-1])
            if not mods < held:
                continue
            try:
                if not b[3](held - mods):
                    continue
            except Exception:
                continue
            if len(mods) > most:
                best, most = [b], len(mods)
            elif len(mods) == most:
                best.append(b)
        return best

    def _on_press(self, key) -> None:
        self._press(key)            # (only where there is no Windows hook)

    def _on_release(self, key) -> None:
        self._release(key)

    def _press(self, key, raw=None, own: bool = False) -> None:
        """raw: (vk, scan code, extended) from the Windows hook. own: AutoKit pressed it itself."""
        try:
            name = _key_name(key, raw)
            if name is None:
                return
            recorder = self._recorder
            if recorder is not None:
                recorder("kdown", name)
            watcher = self._watcher
            if watcher is not None:
                self._call(watcher, "kdown", name)
            if own:                              # AutoKit pressed it: never a hotkey of yours
                if name in _MOD_KEYS:
                    self._own_mods.add(_MOD_KEYS[name])
                return
            self.last_real = time.monotonic()
            if name in _MOD_KEYS:
                self._mods.add(_MOD_KEYS[name])
                if self._capture is not None and self._cap_mod is None:
                    self._cap_mod = (name, raw)
                return
            self._cap_mod = None
            if self._is_repeat(key, name):
                return  # the key is being held: ignore auto-repeat
            self._prune_modifiers()
            combo = "+".join([m for m in MOD_ORDER if m in self._mods] + [name])
            observer = self._observer
            if observer is not None:
                self._call(observer, combo)
            for more in self._observers:
                self._call(more, combo)
            capture = self._capture
            if capture is not None:
                self._capture = None
                self.last_raw = raw
                self._call(capture, combo)
                return
            with self._lock:
                matches = [b for b in self._bindings.values() if b[0] == combo]
                if not matches and self._mods:
                    matches = self._loose_matches(name, set(self._mods))
            releases = [b[2] for b in matches if b[2] is not None]
            if releases:
                self._on_up[name] = releases
            for binding in matches:
                self._call(binding[1])
        except Exception:
            log.exception("Error while handling a key press")

    def _release(self, key, raw=None, own: bool = False) -> None:
        try:
            name = _key_name(key, raw)
            if name is None:
                return
            recorder = self._recorder
            if recorder is not None:
                recorder("kup", name)
            watcher = self._watcher
            if watcher is not None:
                self._call(watcher, "kup", name)
            if own:
                self._own_mods.discard(_MOD_KEYS.get(name))
                return
            pending = self._cap_mod
            if pending is not None and pending[0] == name and self._capture is not None:
                capture, self._capture, self._cap_mod = self._capture, None, None
                self.last_raw = pending[1]
                self._call(capture, name)          # a modifier pressed and let go alone
            observer = self._release_observer
            if observer is not None:
                self._call(observer, name)
            if name in _MOD_KEYS:
                self._mods.discard(_MOD_KEYS[name])
            else:
                self._down.pop(name, None)
                for callback in self._on_up.pop(name, ()):
                    self._call(callback)
        except Exception:
            log.exception("Error while handling a key release")

    @staticmethod
    def _call(callback, *args) -> None:
        try:
            callback(*args)
        except Exception:
            log.exception("Hotkey callback failed")
