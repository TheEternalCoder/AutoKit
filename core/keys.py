"""Every key the app knows: names, labels, and how a key is sent.

A key is written as text: "a", "F5", "Space", "Page Up", or a combo like "Ctrl+Shift+S".
Upper/lower case, spaces, "_" and "-" do not matter ("page_up" = "Page Up" = "pageup").

The user's own keys (Settings > Configure keys) live in REGISTRY:
  * new keys the app did not know (pressed once and named),
  * new names for known keys ("Jump" for Space),
  * named combos ("Screenshot" = Win+Shift+S),
  * game mode (send the key as a hardware scan code - some games ignore anything else),
  * blocked keys (never pressed by the app),
  * a default hold time per key.

Windows identifies a key by its virtual-key code (vk) and its scan code (+ an "extended"
flag: the right Ctrl, the arrows and Numpad Enter are "extended"). Every key here has a vk;
keys that only send a scan code (some special keyboards) are written "sc101" or "sc29e".
pynput is imported only when needed, so this module loads anywhere.
"""
from __future__ import annotations

import difflib
import re
import sys
import threading
import unicodedata
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"
MAX_CUSTOM = 100
MAX_COMBOS = 50
NAME_MAX = 24


def name_ok(name: str) -> bool:
    """A name for a key or a combo: a letter of any language first, then letters, numbers, spaces,
    - and _ (also the vowel signs and other marks that some languages write on their letters)."""
    if not name or len(name) > NAME_MAX or not name[0].isalpha():
        return False
    return all(c.isalnum() or c in " -_" or unicodedata.category(c).startswith("M") for c in name[1:])


@dataclass(frozen=True)
class KeyInfo:
    name: str             # the key's id, used in settings and code: "a", "num_enter", "vk233"
    label: str            # shown to people: "A", "Num Enter"
    group: str
    vk: int = 0
    scan: int = 0         # 0 = ask Windows (it depends on the keyboard layout)
    ext: bool = False     # an "extended" key (sent with that flag)
    char: str = ""        # a character that is not a key of its own ("!" = Shift+1 on a US keyboard)
    custom: bool = False  # one of the user's own keys


GROUPS = ("Letters", "Numbers", "Function keys", "Modifiers", "Navigation", "Editing", "Symbols",
          "Numpad", "Locks", "Media", "Browser", "Launch", "System", "Language", "Other", "Your keys")


def _table() -> list:
    out = []

    def add(group, name, vk, label=None, ext=False, aliases=()):
        out.append((KeyInfo(name, label or name.replace("_", " ").title(), group, vk, 0, ext), aliases))

    for c in "abcdefghijklmnopqrstuvwxyz":
        add("Letters", c, ord(c.upper()), c.upper())
    for d in "0123456789":
        add("Numbers", d, ord(d), d)
    for n in range(1, 25):
        add("Function keys", f"f{n}", 0x6F + n, f"F{n}")
    # modifiers (the plain names are what hotkeys and combos use)
    add("Modifiers", "shift", 0x10, "Shift")
    add("Modifiers", "ctrl", 0x11, "Ctrl", aliases=("control", "ctl", "strg"))
    add("Modifiers", "alt", 0x12, "Alt")
    add("Modifiers", "win", 0x5B, "Windows", ext=True, aliases=("windows", "cmd", "cmd_l", "super", "meta", "lwin",
                                                                 "left_win", "start", "win_l"))
    add("Modifiers", "shift_l", 0xA0, "Left Shift", aliases=("left_shift", "lshift"))
    add("Modifiers", "shift_r", 0xA1, "Right Shift", aliases=("right_shift", "rshift"))
    add("Modifiers", "ctrl_l", 0xA2, "Left Ctrl", aliases=("left_ctrl", "lctrl", "left_control"))
    add("Modifiers", "ctrl_r", 0xA3, "Right Ctrl", ext=True, aliases=("right_ctrl", "rctrl", "right_control"))
    add("Modifiers", "alt_l", 0xA4, "Left Alt", aliases=("left_alt", "lalt"))
    add("Modifiers", "alt_r", 0xA5, "Right Alt (AltGr)", ext=True, aliases=("right_alt", "ralt", "alt_gr", "altgraph"))
    add("Modifiers", "win_r", 0x5C, "Right Windows", ext=True, aliases=("right_win", "rwin", "cmd_r", "right_windows"))
    # navigation
    for name, vk, aliases in (("up", 0x26, ("arrow_up", "up_arrow")), ("down", 0x28, ("arrow_down", "down_arrow")),
                              ("left", 0x25, ("arrow_left", "left_arrow")), ("right", 0x27, ("arrow_right", "right_arrow")),
                              ("home", 0x24, ()), ("end", 0x23, ()), ("page_up", 0x21, ("pgup", "prior")),
                              ("page_down", 0x22, ("pgdn", "next"))):
        add("Navigation", name, vk, ext=True, aliases=aliases)
    # editing
    add("Editing", "enter", 0x0D, aliases=("return",))
    add("Editing", "space", 0x20, aliases=("spacebar", " "))
    add("Editing", "tab", 0x09)
    add("Editing", "backspace", 0x08, aliases=("back", "bksp", "bs"))
    add("Editing", "delete", 0x2E, ext=True, aliases=("del",))
    add("Editing", "insert", 0x2D, ext=True, aliases=("ins",))
    add("Editing", "esc", 0x1B, "Esc", aliases=("escape",))
    # symbols (the label is the character on a US keyboard)
    for name, vk, ch, aliases in (("minus", 0xBD, "-", ("dash", "hyphen")), ("equals", 0xBB, "=", ("equal",)),
                                  ("left_bracket", 0xDB, "[", ("lbracket", "open_bracket")),
                                  ("right_bracket", 0xDD, "]", ("rbracket", "close_bracket")),
                                  ("backslash", 0xDC, "\\", ()), ("semicolon", 0xBA, ";", ()),
                                  ("quote", 0xDE, "'", ("apostrophe",)), ("comma", 0xBC, ",", ()),
                                  ("period", 0xBE, ".", ("dot",)), ("slash", 0xBF, "/", ()),
                                  ("backtick", 0xC0, "`", ("grave", "tilde"))):
        add("Symbols", name, vk, f"{name.replace('_', ' ').title()} ({ch})", aliases=(ch,) + aliases)
    add("Symbols", "oem_102", 0xE2, "Extra Key (< > next to Left Shift)", aliases=("less_greater", "iso_key"))
    add("Symbols", "oem_8", 0xDF, "OEM 8")
    # numpad
    for d in range(10):
        add("Numpad", f"num{d}", 0x60 + d, f"Num {d}", aliases=(f"numpad{d}", f"kp{d}", f"numpad_{d}"))
    for name, vk, label, aliases, ext in (
            ("num_multiply", 0x6A, "Num *", ("num*", "numpad_multiply", "num_star", "multiply"), False),
            ("num_add", 0x6B, "Num Plus", ("num_plus", "numpad_plus", "numpad_add", "add"), False),
            ("num_subtract", 0x6D, "Num Minus", ("num_minus", "numpad_minus", "subtract"), False),
            ("num_decimal", 0x6E, "Num .", ("num.", "num_dot", "num_period", "numpad_decimal", "decimal"), False),
            ("num_divide", 0x6F, "Num /", ("num/", "num_slash", "numpad_divide", "divide"), True),
            ("num_enter", 0x0D, "Num Enter", ("numpad_enter", "kp_enter"), True),
            ("num_separator", 0x6C, "Num Separator", ("separator",), False),
            ("clear", 0x0C, "Clear (Num 5 without Num Lock)", ("num_clear",), False)):
        add("Numpad", name, vk, label, ext, aliases)
    # locks
    add("Locks", "caps_lock", 0x14, aliases=("caps", "capital"))
    add("Locks", "num_lock", 0x90, ext=True)
    add("Locks", "scroll_lock", 0x91, aliases=("scroll",))
    # media
    for name, vk, label, aliases in (("play_pause", 0xB3, "Play / Pause", ("media_play_pause", "media_play")),
                                     ("next_track", 0xB0, "Next Track", ("media_next",)),
                                     ("previous_track", 0xB1, "Previous Track", ("media_previous", "prev_track")),
                                     ("stop_media", 0xB2, "Stop (media)", ("media_stop",)),
                                     ("mute", 0xAD, "Mute", ("volume_mute", "media_volume_mute")),
                                     ("volume_down", 0xAE, "Volume Down", ("media_volume_down", "vol_down")),
                                     ("volume_up", 0xAF, "Volume Up", ("media_volume_up", "vol_up"))):
        add("Media", name, vk, label, True, aliases)
    for name, vk in (("browser_back", 0xA6), ("browser_forward", 0xA7), ("browser_refresh", 0xA8),
                     ("browser_stop", 0xA9), ("browser_search", 0xAA), ("browser_favorites", 0xAB),
                     ("browser_home", 0xAC)):
        add("Browser", name, vk, ext=True)
    for name, vk, label in (("launch_mail", 0xB4, "Mail"), ("launch_media", 0xB5, "Media Player"),
                            ("launch_app1", 0xB6, "App 1 (This PC)"), ("launch_app2", 0xB7, "App 2 (Calculator)")):
        add("Launch", name, vk, label, True)
    # system
    add("System", "print_screen", 0x2C, "Print Screen", ext=True, aliases=("prtsc", "prtscn", "prt_scr", "snapshot",
                                                                         "printscreen", "print_scr"))
    add("System", "pause", 0x13, "Pause / Break", aliases=("break", "pause_break"))
    add("System", "menu", 0x5D, "Menu (right-click key)", ext=True, aliases=("apps", "application", "context_menu"))
    add("System", "sleep", 0x5F)
    add("System", "help", 0x2F)
    add("System", "select", 0x29)
    add("System", "print", 0x2A)
    add("System", "execute", 0x2B)
    add("System", "cancel", 0x03, "Cancel (Ctrl Break)")
    for name, vk, label in (("kana", 0x15, "Kana / Hangul"), ("ime_on", 0x16, "IME On"), ("junja", 0x17, "Junja"),
                            ("final", 0x18, "Final"), ("kanji", 0x19, "Kanji / Hanja"), ("ime_off", 0x1A, "IME Off"),
                            ("convert", 0x1C, "Convert"), ("nonconvert", 0x1D, "No Convert"), ("accept", 0x1E, "Accept"),
                            ("mode_change", 0x1F, "Mode Change"), ("process", 0xE5, "IME Process")):
        add("Language", name, vk, label)
    for name, vk, label in (("attn", 0xF6, "Attn"), ("crsel", 0xF7, "CrSel"), ("exsel", 0xF8, "ExSel"),
                            ("erase_eof", 0xF9, "Erase EOF"), ("play", 0xFA, "Play"), ("zoom", 0xFB, "Zoom"),
                            ("pa1", 0xFD, "PA1"), ("oem_clear", 0xFE, "OEM Clear")):
        add("Other", name, vk, label)
    return out


def norm(text) -> str:
    """'Page Up' / 'page_up' / 'PAGE-UP' -> 'pageup' (how names are compared)."""
    t = str(text or "").strip().lower()
    if len(t) == 1:
        return t                     # " ", "-", "_" stay themselves
    return re.sub(r"[\s_\-]+", "", t)


def code_label(label: str) -> str:
    """The label without its note in brackets: 'Right Alt (AltGr)' -> 'Right Alt' (for code)."""
    short = re.sub(r"\s*\(.*\)\s*$", "", label).strip()
    return short or label


BUILTIN: dict = {}                   # name -> KeyInfo
_BUILTIN_ALIAS: dict = {}            # norm(alias or name) -> name
_TABLE = _table()
for _info, _aliases in _TABLE:
    BUILTIN[_info.name] = _info
    for _a in (_info.name,) + tuple(_aliases):
        _BUILTIN_ALIAS.setdefault(norm(_a), _info.name)
for _info, _aliases in _TABLE:      # the labels people see work as names too ("Play / Pause", "Right Alt")
    for _a in (_info.label, code_label(_info.label)):
        _BUILTIN_ALIAS.setdefault(norm(_a), _info.name)
# a vk seen by the keyboard hook -> its name (the plain modifier names win over left/right)
_BY_VK: dict = {}
for _info in BUILTIN.values():
    _BY_VK.setdefault((_info.vk, _info.ext), _info.name)
for _vk, _name in ((0xA0, "shift"), (0xA2, "ctrl"), (0xA4, "alt"), (0x5B, "win")):
    _BY_VK[(_vk, False)] = _BY_VK[(_vk, True)] = _name
for _vk, _name in ((0xA1, "shift_r"), (0xA3, "ctrl_r"), (0xA5, "alt_r"), (0x5C, "win_r")):
    _BY_VK[(_vk, False)] = _BY_VK[(_vk, True)] = _name

MODIFIERS = {"shift": "shift", "shift_l": "shift", "shift_r": "shift", "ctrl": "ctrl", "ctrl_l": "ctrl",
             "ctrl_r": "ctrl", "alt": "alt", "alt_l": "alt", "alt_r": "alt", "win": "win", "win_r": "win"}
SPECIAL_KEYS = ("shift", "ctrl", "alt", "space", "enter", "tab", "backspace", "delete",
                "left", "right", "up", "down", "home", "end", "page_up", "page_down", "insert")
_RAW = re.compile(r"^(?:vk(0x[0-9a-f]+|\d+)|sc(0x[0-9a-f]+|\d+)(e?))$")


class UnknownKey(ValueError):
    """A key text that is not a key (the message says why, and may suggest a name)."""


class BlockedKey(ValueError):
    """The user blocked this key: the app never presses it."""


# ============================================================================ the user's keys
class KeyRegistry:
    """The user's key settings. Read by many threads; a change builds new tables and
    swaps them in one step, so readers never see half a change."""

    def __init__(self):
        self._lock = threading.Lock()
        self.version = 0
        self._apply({})

    # -- the settings ----------------------------------------------------------------------------
    def configure(self, cfg) -> None:
        with self._lock:
            self._apply(cfg if isinstance(cfg, dict) else {})
            self.version += 1

    def config(self) -> dict:
        return {"custom": [dict(c) for c in self._cfg["custom"]], "labels": dict(self._cfg["labels"]),
                "combos": [dict(c) for c in self._cfg["combos"]], "game": sorted(self._cfg["game"]),
                "game_all": self._cfg["game_all"], "blocked": sorted(self._cfg["blocked"]),
                "hold": dict(self._cfg["hold"])}

    def _apply(self, cfg: dict) -> None:
        custom, combos, labels = [], [], {}
        combo_names = {norm(c.get("label")) for c in (cfg.get("combos") or []) if isinstance(c, dict)}
        alias = dict(_BUILTIN_ALIAS)
        by_vk, by_scan, infos = dict(_BY_VK), {}, dict(BUILTIN)
        for c in (cfg.get("custom") or [])[:MAX_CUSTOM]:
            try:
                label = str(c["label"]).strip()
                name = str(c.get("name") or norm(label))
                vk, scan, ext = int(c.get("vk", 0)) & 0xFF, int(c.get("scan", 0)) & 0xFFFF, bool(c.get("ext"))
            except (KeyError, TypeError, ValueError):
                continue
            if not label or norm(name) in alias or norm(label) in combo_names or (not vk and not scan):
                continue
            info = KeyInfo(name, label, "Your keys", vk, scan, ext, custom=True)
            infos[name] = info
            alias[norm(name)] = name
            alias[norm(label)] = name
            if vk and vk != 0xFF:
                by_vk[(vk, ext)] = name
                by_vk.setdefault((vk, not ext), name)
            if scan:
                by_scan[(scan, ext)] = name
            custom.append({"name": name, "label": label, "vk": vk, "scan": scan, "ext": ext})
        for name, label in (cfg.get("labels") or {}).items():
            label = str(label).strip()
            if name in infos and label and alias.get(norm(label), name) == name and norm(label) not in combo_names:
                labels[name] = label
                alias[norm(label)] = name
        combo_map = {}
        for c in (cfg.get("combos") or [])[:MAX_COMBOS]:
            try:
                label, combo = str(c["label"]).strip(), str(c["combo"]).strip()
            except (KeyError, TypeError):
                continue
            key = norm(label)
            if not label or not combo or key in alias or key in combo_map:
                continue
            combo_map[key] = (label, combo)
            combos.append({"label": label, "combo": combo})
        self._alias, self._by_vk, self._by_scan, self._infos = alias, by_vk, by_scan, infos
        self._combos = combo_map
        self._cfg = {"custom": custom, "labels": labels, "combos": combos,
                     "game": {n for n in (cfg.get("game") or []) if n in infos},
                     "game_all": bool(cfg.get("game_all")),
                     "blocked": {canonical(str(b), self) for b in (cfg.get("blocked") or []) if _safe_canon(b, self)},
                     "hold": {n: max(1, min(60000, int(ms))) for n, ms in (cfg.get("hold") or {}).items()
                              if n in infos and isinstance(ms, (int, float))}}

    # -- reading ---------------------------------------------------------------------------------------
    def info(self, name: str):
        return self._infos.get(name)

    def label(self, name: str) -> str:
        info = self._infos.get(name)
        if info is None:
            if name in self._combos:
                return self._combos[name][0]
            raw = _raw_key(name)
            return raw.label if raw is not None else name
        return self._cfg["labels"].get(name) or info.label

    def code_name(self, name: str) -> str:
        """How to write the key in a macro: Press("<this>")."""
        info = self._infos.get(name)
        if info is None or info.custom or name in self._cfg["labels"]:
            return self.label(name)
        return code_label(info.label)

    def game(self, info: KeyInfo) -> bool:
        return self._cfg["game_all"] or info.name in self._cfg["game"]

    def hold_ms(self, combo: str, default: float = 30) -> float:
        """The key's own hold time (Settings > Configure keys), or the default."""
        try:
            keys = parse(combo, self)
        except ValueError:
            return default
        times = [self._cfg["hold"][k.name] for k in keys if k.name in self._cfg["hold"]]
        return max(times) if times else default

    def combo_of(self, key: str):
        """norm name of a named combo -> its keys text, or None."""
        c = self._combos.get(key)
        return c[1] if c else None

    def combo_names(self) -> list:
        return [label for label, _c in self._combos.values()]

    def blocked_reason(self, keys) -> str:
        """'' or which part is blocked."""
        blocked = self._cfg["blocked"]
        if not blocked:
            return ""
        names = [k.name for k in keys]
        whole = "+".join(_sorted_names(names))
        if whole in blocked:
            return self.combo_label(whole)
        for n in names:
            if n in blocked:
                return self.label(n)
        return ""

    def combo_label(self, combo: str) -> str:
        """'shift+win+s' -> 'Windows + Shift + S' (modifiers first, in the usual Windows order)."""
        parts = [p for p in combo.split("+") if p]
        mods = [m for m in ("win", "ctrl", "alt", "shift") if m in parts]
        if len(mods) < len(parts):
            parts = mods + [p for p in parts if p not in mods]
        return " + ".join(self.label(p) if p in self._infos or p in self._combos or _RAW.match(p) else _pretty(p)
                          for p in parts)

    def all_keys(self) -> list:
        """Every key, for the Configure keys list: [(KeyInfo, shown label)] in group order
        (inside a group: the order of the table, the user's keys last)."""
        order = {g: i for i, g in enumerate(GROUPS)}
        place = {name: i for i, name in enumerate(self._infos)}
        items = sorted(self._infos.values(), key=lambda k: (order.get(k.group, 99), place[k.name]))
        return [(k, self.label(k.name)) for k in items]

    # -- the keyboard hook ------------------------------------------------------------------------------
    def name_for_event(self, vk, scan: int = 0, ext: bool = False):
        """The name of a key the keyboard hook saw. Unknown keys get a raw name (vk233, sc101e)."""
        if vk and vk not in (0xFF, 0xE7):
            name = self._by_vk.get((vk, bool(ext))) or self._by_vk.get((vk, not ext))
            if name:
                return name
        if scan:
            name = self._by_scan.get((scan, bool(ext)))
            if name:
                return name
            if not vk or vk == 0xFF:
                return f"sc{scan}" + ("e" if ext else "")
        if vk and vk != 0xE7:
            return f"vk{vk}"
        return None


def _safe_canon(text, reg) -> bool:
    try:
        canonical(str(text), reg)
        return True
    except ValueError:
        return False


def _sorted_names(names: list) -> list:
    mods = [m for m in ("ctrl", "alt", "shift", "win") if m in names]
    return mods + [n for n in names if n not in mods]


def _pretty(part: str) -> str:
    return part.upper() if len(part) <= 3 else part.replace("_", " ").title()


REGISTRY = KeyRegistry()


# ============================================================================ text -> keys
def split_combo(combo: str) -> list:
    """'Ctrl + Shift + S' -> ['Ctrl', 'Shift', 'S'], '+' -> ['+'], 'Ctrl++' -> ['Ctrl', '+']."""
    text = str(combo or "")
    if text == " ":
        return [" "]
    text = re.sub(r"(?i)\bnum(pad)?\s*\+\s*$", "num_add", text)       # "Num +" is one key
    parts = [p.strip() for p in text.split("+") if p.strip()]
    tight = text.replace(" ", "")
    if tight == "+" or tight.endswith("++"):          # the "+" key itself (Shift and = on many keyboards)
        parts.append("+")
    return parts


def _raw_key(n: str):
    m = _RAW.match(n)
    if not m:
        return None
    if m.group(1):
        vk = int(m.group(1), 0)
        return KeyInfo(f"vk{vk}", f"Key {vk}", "Other", vk) if 0 < vk < 0xFF else None
    scan = int(m.group(2), 0)
    ext = bool(m.group(3))
    return KeyInfo(f"sc{scan}" + ("e" if ext else ""), f"Scan code {scan}" + (" (extended)" if ext else ""),
                   "Other", 0, scan, ext) if 0 < scan < 0x200 else None


def resolve(part: str, reg: KeyRegistry | None = None) -> list:
    """One part of a combo -> its keys (a named combo gives several)."""
    reg = reg or REGISTRY
    n = norm(part)
    if not n:
        raise UnknownKey("empty key")
    name = reg._alias.get(n)
    if name is not None:
        return [reg._infos[name]]
    combo = reg._combos.get(n)
    if combo is not None:
        out = []
        for p in split_combo(combo[1]):
            if norm(p) in reg._combos:
                raise UnknownKey(f"the combo '{combo[0]}' uses another combo")
            out.extend(k for k in resolve(p, reg) if k not in out)
        return out
    raw = _raw_key(n)
    if raw is not None:
        return [raw]
    if len(n) == 1 and n.isprintable():
        return [KeyInfo(n, n, "Characters", char=n)]          # "!", "?", a letter of any language ...
    close = difflib.get_close_matches(n, list(reg._alias) + list(reg._combos), n=1, cutoff=0.75)
    hint = ""
    if close:
        target = reg._alias.get(close[0])
        hint = f" (did you mean '{reg.label(target) if target else reg._combos[close[0]][0]}'?)"
    raise UnknownKey(f"unknown key '{str(part).strip()}'{hint}")


def parse(combo: str, reg: KeyRegistry | None = None) -> list:
    """'Ctrl+Shift+S' -> [KeyInfo, ...]. Raises ValueError for unknown keys."""
    parts = split_combo(combo)
    if not parts:
        raise UnknownKey("empty key")
    out = []
    for p in parts:
        for k in resolve(p, reg):
            if k not in out:
                out.append(k)
    return out


def parse_allowed(combo: str, reg: KeyRegistry | None = None) -> list:
    """parse(), and a BlockedKey error if the user blocked one of the keys."""
    reg = reg or REGISTRY
    keys = parse(combo, reg)
    reason = reg.blocked_reason(keys)
    if reason:
        raise BlockedKey(f"{reason} is blocked (Settings > Configure keys): the app never presses it")
    return keys


def canonical_part(part: str, reg: KeyRegistry | None = None) -> str:
    """One key name in its standard form ('Page Up' -> 'page_up'); unknown text stays as it is
    (lower case, no spaces)."""
    reg = reg or REGISTRY
    n = norm(part)
    name = reg._alias.get(n)
    if name is not None:
        return name
    if n in reg._combos:
        return n
    raw = _raw_key(n)
    return raw.name if raw is not None else n


def canonical(combo: str, reg: KeyRegistry | None = None) -> str:
    """'Shift + Ctrl + s' -> 'ctrl+shift+s'. Raises ValueError for unknown keys."""
    reg = reg or REGISTRY
    parse(combo, reg)
    return "+".join(_sorted_names([canonical_part(p, reg) for p in split_combo(combo)]))


def label_of(combo: str, reg: KeyRegistry | None = None) -> str:
    """'ctrl+page_up' -> 'Ctrl + Page Up' (with the user's own names)."""
    reg = reg or REGISTRY
    return reg.combo_label("+".join(canonical_part(p, reg) for p in split_combo(combo)))


# ============================================================================ the old helpers
def key_from_name(name: str):
    """pynput key for a key name (kept for the classic window and the self-test)."""
    from pynput.keyboard import Key, KeyCode
    info = resolve(name)[0]
    return pynput_key(info, Key, KeyCode)


def pynput_key(info: KeyInfo, Key=None, KeyCode=None):
    """The pynput form of a key (used where Windows' own SendInput is not available)."""
    if Key is None:
        from pynput.keyboard import Key, KeyCode
    if info.char:
        return info.char
    members = getattr(Key, "__members__", {})
    for n in (info.name, {"win": "cmd", "win_r": "cmd_r", "alt_r": "alt_gr"}.get(info.name, ""),
              "media_" + info.name if info.group == "Media" else ""):
        if n and n in members:
            return Key[n]
    if not IS_WINDOWS:
        if len(info.name) == 1:
            return info.name                              # a letter or a digit
        if info.group == "Symbols" and info.label[-1:] and info.label[-2:-1] == " ":
            return info.label[-1]                         # "Minus  -" -> "-"
    return KeyCode.from_vk(info.vk) if info.vk else info.name


def keys_from_combo(combo: str) -> list:
    """The keys of a combo (KeyInfo). Raises ValueError for an unknown or a blocked key."""
    return parse_allowed(combo)


# ============================================================================ sending (Windows)
if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    from .winapi import windll

    _u32 = windll.user32                    # (never ctypes.windll: see winapi.py)
    _u32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
    _u32.MapVirtualKeyW.restype = ctypes.c_uint
    _u32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    _u32.VkKeyScanW.restype = ctypes.c_short
    _u32.GetKeyState.argtypes = [ctypes.c_int]
    _u32.GetKeyState.restype = ctypes.c_short

    def vk_scan(vk: int) -> tuple:
        """(scan code, extended) of a virtual key on this keyboard layout."""
        sc = _u32.MapVirtualKeyW(vk, 4)          # MAPVK_VK_TO_VSC_EX: 0xE0xx = extended
        return sc & 0xFF, (sc >> 8) in (0xE0, 0xE1)

    def char_keys(ch: str):
        """'!' -> (vk of '1', needs Shift ...) on this layout, or None."""
        r = _u32.VkKeyScanW(ch)
        if r == -1:
            return None
        return r & 0xFF, (r >> 8) & 0xFF

    def caps_lock_on() -> bool:
        return bool(_u32.GetKeyState(0x14) & 1)

    _u32.GetForegroundWindow.restype = wintypes.HWND
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    _u32.GetKeyboardLayout.restype = ctypes.c_void_p
    _u32.VkKeyScanExW.argtypes = [wintypes.WCHAR, ctypes.c_void_p]
    _u32.VkKeyScanExW.restype = ctypes.c_short

    def typing_layout():
        """The keyboard layout of the window in front (where the text goes)."""
        try:
            tid = _u32.GetWindowThreadProcessId(_u32.GetForegroundWindow(), None)
            return _u32.GetKeyboardLayout(tid)
        except Exception:
            return None

    def char_keys_in(ch: str, layout):
        """Like char_keys, for a given keyboard layout."""
        r = _u32.VkKeyScanExW(ch, layout) if layout else _u32.VkKeyScanW(ch)
        if r == -1:
            return None
        return r & 0xFF, (r >> 8) & 0xFF

    _u32.ToUnicodeEx.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int,
                                 ctypes.c_uint, ctypes.c_void_p]
    _u32.ToUnicodeEx.restype = ctypes.c_int

    def typed_text(name: str, shift: bool = False, altgr: bool = False):
        """The letter that this key writes right now in the window in front (its keyboard
        language and Caps Lock count), or None when it writes none (F5, a dead key ...)."""
        info = REGISTRY.info(name)
        if info is None or not info.vk or name.startswith("num_"):
            return None
        state = (ctypes.c_ubyte * 256)()
        state[0x10] = 0x80 if shift else 0
        state[0x11] = state[0x12] = 0x80 if altgr else 0
        state[0x14] = 1 if caps_lock_on() else 0
        buf = ctypes.create_unicode_buffer(8)
        # (4 = do not touch the state of the real keyboard: half-typed accents stay as they are)
        n = _u32.ToUnicodeEx(info.vk, vk_scan(info.vk)[0], state, buf, 8, 4, typing_layout())
        return buf.value if n == 1 and buf.value.isprintable() else None
else:
    def vk_scan(vk: int) -> tuple:
        return 0, False

    def char_keys(ch: str):
        return None

    def caps_lock_on() -> bool:
        return False

    def typing_layout():
        return None

    def char_keys_in(ch: str, layout):
        return None

    typed_text = None          # (the recorder then goes by the names of the keys)
