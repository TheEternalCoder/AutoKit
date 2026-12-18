"""Settings > Configure keys: the user's own keys, names, combos, game mode, blocked keys
and hold times (core.keys.REGISTRY), plus the key test (a light for every key pressed)
and "Send it" (presses a key once after a countdown)."""
from __future__ import annotations

import threading

from core import keys

SEND_COUNTDOWN = 3       # seconds before "Send it" presses the key


class KeyService:
    def __init__(self, ctl):
        self.ctl = ctl
        self.watching = False
        self._send_timer = None

    # -- loading and saving ----------------------------------------------------------------------
    def load(self) -> None:
        keys.REGISTRY.configure(self.ctl.settings.get("keys") or {})

    def _save(self, cfg: dict) -> dict:
        keys.REGISTRY.configure(cfg)
        self.ctl.settings.set("keys", keys.REGISTRY.config())
        self.ctl.push({"t": "keys", "labels": self.labels(), "data": self.data()})
        return {"ok": True, "message": "", "data": self.data(), "labels": self.labels()}

    # -- what the page shows -------------------------------------------------------------------------
    @staticmethod
    def labels() -> dict:
        """key name -> the label people see (for the key chips on every page)."""
        reg = keys.REGISTRY
        out = {info.name: label for info, label in reg.all_keys()}
        for c in reg.config()["combos"]:
            out[keys.norm(c["label"])] = c["label"]
        return out

    @staticmethod
    def data() -> dict:
        reg = keys.REGISTRY
        cfg = reg.config()
        game, blocked, hold = set(cfg["game"]), set(cfg["blocked"]), cfg["hold"]
        groups: dict = {}
        for info, label in reg.all_keys():
            groups.setdefault(info.group, []).append({
                "name": info.name, "label": label, "original": info.label, "code": reg.code_name(info.name),
                "custom": info.custom,
                "renamed": info.name in cfg["labels"], "vk": info.vk, "scan": info.scan, "ext": info.ext,
                "game": info.name in game, "blocked": info.name in blocked, "hold": hold.get(info.name)})
        singles = {k["name"] for g in groups.values() for k in g}
        return {"groups": [{"name": g, "keys": groups[g]} for g in keys.GROUPS if g in groups],
                "combos": [{"label": c["label"], "combo": c["combo"], "text": _safe_label(c["combo"])}
                           for c in cfg["combos"]],
                "blocked_combos": [{"combo": b, "text": _safe_label(b)} for b in cfg["blocked"] if b not in singles],
                "game_all": cfg["game_all"], "count": sum(len(g) for g in groups.values())}

    # -- changes ---------------------------------------------------------------------------------------
    def update(self, change: dict) -> dict:
        """One change from the Configure keys card. Returns {ok, message, data}."""
        try:
            return self._save(self._apply(dict(change or {}), keys.REGISTRY.config()))
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}

    def _apply(self, ch: dict, cfg: dict) -> dict:
        reg = keys.REGISTRY
        op = ch.get("op")
        name = str(ch.get("name", ""))
        if op == "rename":
            info = reg.info(name)
            if info is None:
                raise ValueError("That key is not in the list any more.")
            label = _check_label(ch.get("label"), required=info.custom)
            if info.custom:
                _check_free(label, reg, mine=name)
                for c in cfg["custom"]:
                    if c["name"] == name:
                        c["label"] = label
            elif not label or label == info.label:
                cfg["labels"].pop(name, None)            # back to its own name
            else:
                _check_free(label, reg, mine=name)
                cfg["labels"][name] = label
        elif op == "add_custom":
            label = _check_label(ch.get("label"), required=True)
            _check_free(label, reg)
            vk, scan, ext = int(ch.get("vk") or 0), int(ch.get("scan") or 0), bool(ch.get("ext"))
            known = reg.name_for_event(vk, scan, ext)
            if known and not known.startswith(("vk", "sc")):
                raise ValueError(f"The app already knows this key: {reg.label(known)}. You can rename it in the list.")
            if not vk and not scan:
                raise ValueError("That key did not send anything the app can use.")
            if len(cfg["custom"]) >= keys.MAX_CUSTOM:
                raise ValueError(f"At most {keys.MAX_CUSTOM} keys of your own.")
            cfg["custom"].append({"name": keys.norm(label), "label": label, "vk": vk & 0xFF, "scan": scan, "ext": ext})
        elif op == "remove_custom":
            cfg["custom"] = [c for c in cfg["custom"] if c["name"] != name]
            cfg["game"] = [g for g in cfg["game"] if g != name]
            cfg["hold"].pop(name, None)
            cfg["blocked"] = [b for b in cfg["blocked"] if name not in b.split("+")]
        elif op == "add_combo":
            label = _check_label(ch.get("label"), required=True)
            _check_free(label, reg)
            combo = str(ch.get("combo") or "").strip()
            try:
                parts = keys.parse(combo)
            except ValueError as exc:
                raise ValueError(f"The keys: {exc}.") from None
            if len(parts) < 2:
                raise ValueError("A combo needs at least 2 keys, like Win+Shift+S. (For one key, rename it instead.)")
            if len(cfg["combos"]) >= keys.MAX_COMBOS:
                raise ValueError(f"At most {keys.MAX_COMBOS} combos.")
            cfg["combos"].append({"label": label, "combo": keys.canonical(combo)})
        elif op == "remove_combo":
            cfg["combos"] = [c for c in cfg["combos"] if keys.norm(c["label"]) != keys.norm(ch.get("label"))]
        elif op == "game":
            if reg.info(name) is None:
                raise ValueError("That key is not in the list any more.")
            game = set(cfg["game"])
            (game.add if ch.get("on") else game.discard)(name)
            cfg["game"] = sorted(game)
        elif op == "game_all":
            cfg["game_all"] = bool(ch.get("on"))
        elif op == "block":
            combo = str(ch.get("combo") or name)
            try:
                canon = keys.canonical(combo)
            except ValueError as exc:
                raise ValueError(f"{exc}.") from None
            blocked = set(cfg["blocked"])
            (blocked.add if ch.get("on") else blocked.discard)(canon)
            cfg["blocked"] = sorted(blocked)
        elif op == "hold":
            if reg.info(name) is None:
                raise ValueError("That key is not in the list any more.")
            ms = ch.get("ms")
            if ms in (None, "", 0, "0"):
                cfg["hold"].pop(name, None)
            else:
                try:
                    ms = int(float(ms))
                except (TypeError, ValueError):
                    raise ValueError("The hold time must be a number of ms.") from None
                if not 1 <= ms <= 60000:
                    raise ValueError("The hold time must be from 1 to 60000 ms.")
                cfg["hold"][name] = ms
        elif op == "reset":
            cfg = {}
        else:
            raise ValueError("Unknown change.")
        return cfg

    # -- profiles: a profile keeps the user's keys it uses -----------------------------------------------
    @staticmethod
    def export_for(data) -> dict:
        """The custom keys, names and combos a tool's saved data mentions (for its profile)."""
        import json
        text = keys.norm(json.dumps(data, ensure_ascii=False))
        cfg = keys.REGISTRY.config()
        out = {"custom": [c for c in cfg["custom"] if keys.norm(c["name"]) in text or keys.norm(c["label"]) in text],
               "labels": {n: lab for n, lab in cfg["labels"].items() if keys.norm(lab) in text or keys.norm(n) in text},
               "combos": [c for c in cfg["combos"] if keys.norm(c["label"]) in text]}
        return out if any(out.values()) else {}

    def import_missing(self, part) -> list:
        """Adds the keys of a profile the user does not have yet (never changes theirs)."""
        if not isinstance(part, dict):
            return []
        reg = keys.REGISTRY
        cfg = reg.config()
        added = []
        have = {keys.norm(c["label"]) for c in cfg["custom"]} | {keys.norm(c["label"]) for c in cfg["combos"]}
        for c in part.get("custom") or []:
            if isinstance(c, dict) and keys.norm(c.get("label")) not in have and _free(c.get("label"), reg):
                cfg["custom"].append(c)
                added.append(str(c.get("label")))
        for c in part.get("combos") or []:
            if isinstance(c, dict) and keys.norm(c.get("label")) not in have and _free(c.get("label"), reg):
                cfg["combos"].append(c)
                added.append(str(c.get("label")))
        labels = part.get("labels")
        for n, lab in (labels if isinstance(labels, dict) else {}).items():
            if n not in cfg["labels"] and reg.info(n) is not None and _free(lab, reg):
                cfg["labels"][n] = lab
                added.append(str(lab))
        if added:
            self._save(cfg)
        return added

    # -- the key test ------------------------------------------------------------------------------------
    def watch(self, on) -> bool:
        """While the Configure keys card is on screen: every key pressed lights up there."""
        self.watching = bool(on)
        if self.watching:
            self.ctl.hotkeys.set_watcher(lambda kind, name: self.ctl.bus.post("key_watch", kind, name))
        else:
            self.ctl.hotkeys.set_watcher(None)
        return True

    def on_watch(self, kind: str, name: str) -> None:
        if not self.watching:
            return
        self.ctl.push({"t": "keylight", "tool": "settings", "name": name, "down": kind == "kdown",
                       "label": keys.REGISTRY.label(name), "code": keys.REGISTRY.code_name(name), "known": not name.startswith(("vk", "sc")) or
                       keys.REGISTRY.info(name) is not None})

    def send_test(self, name) -> dict:
        """Presses the key once, SEND_COUNTDOWN seconds from now (time to click into another window)."""
        name = str(name or "")
        try:
            keys.parse_allowed(name)
        except ValueError as exc:
            return {"ok": False, "message": str(exc)[:1].upper() + str(exc)[1:] + "."}
        if self._send_timer is not None:
            self._send_timer.cancel()
        label = keys.label_of(name)

        def fire():
            self._send_timer = None
            try:
                session = self.ctl.inputs.session()
                session.press_combo(name, keys.REGISTRY.hold_ms(name) / 1000.0)
                session.release_all()
                self.ctl.loop.call(self.ctl.toast, f"Sent {label}.", "ok", 2500)
            except Exception as exc:
                self.ctl.loop.call(self.ctl.toast, f"Could not send {label}: {exc}", "error", 5000)

        self._send_timer = threading.Timer(SEND_COUNTDOWN, fire)
        self._send_timer.daemon = True
        self._send_timer.start()
        return {"ok": True, "message": f"{label} will be pressed in {SEND_COUNTDOWN} seconds: click where it should go."}

    def cancel_send(self) -> None:
        if self._send_timer is not None:
            self._send_timer.cancel()
            self._send_timer = None


def _safe_label(combo: str) -> str:
    try:
        return keys.label_of(combo)
    except Exception:
        return combo


def _check_label(label, required=False) -> str:
    label = " ".join(str(label or "").split())
    if not label:
        if required:
            raise ValueError("Give it a name.")
        return ""
    if len(label) > keys.NAME_MAX:
        raise ValueError(f"The name is too long (at most {keys.NAME_MAX} letters).")
    if not keys._NAME_OK.match(label):
        raise ValueError("A name starts with a letter and has only letters, numbers, spaces, - and _ "
                         "(no + or quotes).")
    return label


def _free(label, reg) -> bool:
    try:
        _check_free(_check_label(label, True), reg)
        return True
    except ValueError:
        return False


def _check_free(label: str, reg, mine: str = "") -> None:
    n = keys.norm(label)
    owner = reg._alias.get(n)
    if owner is not None and owner != mine:
        raise ValueError(f'"{label}" is already the name of a key ({reg.label(owner)}).')
    if n in reg._combos:
        raise ValueError(f'"{label}" is already the name of a combo.')
    if keys._RAW.match(n):
        raise ValueError(f'"{label}" looks like a key code. Choose another name.')
