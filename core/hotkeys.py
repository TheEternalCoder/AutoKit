"""Global hotkeys with ONE keyboard listener for the whole app.

Combos are plain text like "esc", "f6" or "ctrl+shift+f9".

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
_REPEAT_WINDOW = 1.2  # seconds: a repeat of a held key arrives faster than this (non-Windows)
_MOD_VKS = {"ctrl": (0x11,), "alt": (0x12,), "shift": (0x10,), "win": (0x5B, 0x5C)}

if sys.platform == "win32":
    import ctypes

    _GetAsyncKeyState = ctypes.windll.user32.GetAsyncKeyState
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


class HotkeyManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._bindings: dict = {}   # name -> (combo, press callback, release callback or None)
        self._mods: set = set()
        self._down: dict = {}       # key name -> time of last press
        self._on_up: dict = {}      # key name -> release callbacks waiting for that key
        self._listener = None
        self._capture = None        # one-shot callback(combo) for "press a key"
        self._observer = None       # callback(combo) for every key press
        self._observers: list = []  # more of them (a macro's WaitForKey ...): add_observer / remove_observer
        self._release_observer = None  # callback(name) for every key release
        self._recorder = None       # callback(kind, name) for every key down / up (macro recording)
        self._watcher = None        # callback(kind, name) for every key down / up (Configure keys test)
        self._raw = None            # (vk, scan, extended) of the event being handled (Windows)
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

    def _win_filter(self, msg, data):
        """Runs inside the Windows hook just before on_press / on_release, on the same
        thread: keep the event's scan code and extended flag for them. Never blocks keys."""
        try:
            self._raw = (int(data.vkCode), int(data.scanCode), bool(data.flags & 0x01))
        except Exception:
            self._raw = None
        return True

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    # -- bindings -----------------------------------------------------------
    def register(self, name: str, combo: str, callback, on_release=None) -> None:
        """`callback` runs when the combo is pressed, `on_release` (optional) when its
        key is let go again (used for hold-to-run)."""
        with self._lock:
            self._bindings[name] = (normalize_combo(combo), callback, on_release)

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
        for mod in list(self._mods):
            if not any(_os_down(vk) for vk in _MOD_VKS[mod]):
                self._mods.discard(mod)

    def _on_press(self, key) -> None:
        try:
            raw, self._raw = self._raw, None
            name = _key_name(key, raw)
            if name is None:
                return
            recorder = self._recorder
            if recorder is not None:
                recorder("kdown", name)
            watcher = self._watcher
            if watcher is not None:
                self._call(watcher, "kdown", name)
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
            releases = [b[2] for b in matches if b[2] is not None]
            if releases:
                self._on_up[name] = releases
            for binding in matches:
                self._call(binding[1])
        except Exception:
            log.exception("Error while handling a key press")

    def _on_release(self, key) -> None:
        try:
            raw, self._raw = self._raw, None
            name = _key_name(key, raw)
            if name is None:
                return
            recorder = self._recorder
            if recorder is not None:
                recorder("kup", name)
            watcher = self._watcher
            if watcher is not None:
                self._call(watcher, "kup", name)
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
