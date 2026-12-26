"""What a running macro can reach in the app (Stage 11): the Timing page (stopwatch, timer,
flash message, overlays) and the Detector (start / stop, switch detectors, how often they
fired) plus the Detector's checks (the sound, idle time, programs, CPU, keys held ...).

One MacroLink per macro run (closed at its end). The macro runs on its own thread: what
changes the app goes through the app's thread (ctl.loop.call); questions are read directly.
"""
from __future__ import annotations

import sys
import threading

from core.winapi import windll

IS_WINDOWS = sys.platform == "win32"


class MacroLink:
    def __init__(self, ctl):
        self.ctl = ctl
        self._env = None              # a DetectorEnv for the computer checks (made when first needed)
        self._meter = None            # the computer's sound level
        self._listeners: dict = {}    # recorded sound name -> Listener
        self._lock = threading.Lock()
        self._presses: list = []      # key combos pressed since WaitForKey first listened
        self._forgotten = 0           # ... and how many old ones were dropped from the list
        self._listening = False
        self._mic = None              # the microphone's level (MicLevel)
        self._discord = None          # the Discord messages since the first WaitForDiscordMessage (a Listener)
        self.discord_last = None      # the last Discord message: DiscordMessage(), DiscordReply()

    def _call(self, fn, *args):
        return self.ctl.loop.call(fn, *args)

    # =============================================================== the Timing page
    def stopwatch(self, do: str) -> None:
        self._call(self._stopwatch, do)

    def _stopwatch(self, do: str) -> None:
        t = self.ctl.timing
        if (do == "start" and not t.sw_running) or (do == "pause" and t.sw_running):
            t.sw_toggle()
        elif do == "lap" and t.sw_started is not None:
            t.sw_lap()
        elif do == "reset":
            t.sw_reset()

    def stopwatch_ms(self) -> float:
        return self.ctl.timing.sw_elapsed()

    def timer(self, do: str, ms=None):
        return self._call(self._timer, do, ms)

    def _timer(self, do: str, ms):
        t = self.ctl.timing
        if do == "start":
            if ms:
                t.timer_set(ms)
            elif not t.tm_running:
                if t.tm_left <= 0 and t._timer_total() <= 0:
                    return False, "the timer has no time yet. Give one, like TimerStart(5m), or set it on the Timing page."
                t.timer_toggle()
        elif do == "pause" and t.tm_running:
            t.timer_toggle()
        elif do == "reset":
            t.timer_reset()
        return True, ""

    def timer_left(self) -> float:
        return self.ctl.timing.tm_remaining()

    def timer_running(self) -> bool:
        return bool(self.ctl.timing.tm_running)

    def timer_ends(self) -> int:
        return self.ctl.timing.tm_ends

    def flash(self, text: str, ms: int) -> None:
        self._call(self.ctl.timing.hud_flash, text, ms)

    def overlay_exists(self, name: str) -> bool:
        return self.ctl.timing.overlay_find(name) is not None

    def overlay(self, name: str, on: bool):
        return self._call(self.ctl.timing.overlay_switch, name, on)

    # =============================================================== the Detector page
    def _detector_tool(self):
        return self.ctl.tools["detector"]

    def detector(self, do: str):
        return self._call(self._detector, do)

    def _detector(self, do: str):
        tool = self._detector_tool()
        if do == "start":
            if tool.runner.running:
                return True, ""
            result = tool.start()
            return bool(result.get("ok")), result.get("message", "")
        if tool.runner.running:
            tool.stop()
        return True, ""

    def detector_exists(self, name: str) -> bool:
        return self._detector_tool().has_rule(name)

    def detector_rule(self, name: str, on: bool) -> bool:
        return self._call(self._detector_tool().switch_rule, name, on)

    def detector_fired(self, name: str) -> int:
        return self._detector_tool().fired_count(name)

    # =============================================================== the Detector's checks
    def _computer(self):
        if self._env is None:
            from .detectorenv import DetectorEnv
            self._env = DetectorEnv(self.ctl, threading.Event())
        return self._env

    def sound_level(self) -> float:
        from core import sound
        with self._lock:
            if self._meter is None:
                self._meter = sound.OutputMeter()        # SoundError: the command says why
            meter = self._meter
        return meter.peak() * 100

    def sound_listener(self, name: str):
        import numpy as np
        from core import paths, sound
        key = name.strip().lower()
        with self._lock:
            if key in self._listeners:
                return self._listeners[key]
            path = paths.sub_dir("sounds") / f"{name.strip()}.npy"
            if not path.is_file():
                raise sound.SoundError(f'there is no recorded sound "{name}". Record it on the Detector page '
                                       '(a detector "A sound you recorded plays again" > Record).')
            listener = sound.Listener(np.load(path))
            self._listeners[key] = listener
            return listener

    def idle_seconds(self, own: bool = True) -> float:
        """own=False: since YOUR last input (AutoKit's own clicks and keys do not count)."""
        return self._computer().idle_seconds(own)

    def mic_level(self) -> float:
        from core import sound
        with self._lock:
            if self._mic is None:
                self._mic = sound.MicMeter()           # SoundError: the command says why
            meter = self._mic
        return meter.peak() * 100

    def clipboard_seq(self) -> int:
        return self._computer().clipboard_seq()

    def clipboard_text(self) -> str:
        return self._computer().clipboard_text()

    # =============================================================== the tools (V2.3.1)
    def tool_running(self, tool_id: str) -> bool:
        tool = self.ctl.tools.get(tool_id)
        return bool(tool is not None and tool.runner.running)

    def tool_start(self, tool_id: str, profile: str = ""):
        return self._call(self._tool_start, tool_id, profile)

    def _tool_start(self, tool_id, profile):
        tool = self.ctl.tools.get(tool_id)
        if tool is None:
            return False, "this tool cannot be started from a macro."
        data = None
        if profile:
            data = self._profile(tool_id, profile)
            if data is None:
                return False, f'there is no profile "{profile}" (the Profiles card of the tool).'
        if tool.runner.running:
            if data is None:
                return True, ""
            tool.stop()
        result = tool.start(data)
        return bool(result.get("ok")), result.get("message", "")

    def _profile(self, tool_id, name):
        from core import profiles
        names = {n.lower(): n for n in profiles.list_profiles(tool_id)}
        real = names.get(str(name).strip().lower())
        if real is None:
            return None
        data = self.ctl.profile_load(tool_id, real)
        if not isinstance(data, dict):
            return None
        self.ctl.push({"t": "tool_data", "tool": tool_id, "data": data})      # the page shows it
        return data

    def load_profile(self, tool_id: str, name: str):
        return self._call(self._load_profile, tool_id, name)

    def _load_profile(self, tool_id, name):
        tool = self.ctl.tools.get(tool_id)
        if tool is None:
            return False, "this tool has no profiles."
        data = self._profile(tool_id, name)
        if data is None:
            return False, f'there is no profile "{name}" (the Profiles card of the tool).'
        tool.save(data)
        return True, ""

    def tool_stop(self, tool_id: str) -> None:
        self._call(self._tool_stop, tool_id)

    def _tool_stop(self, tool_id):
        tool = self.ctl.tools.get(tool_id)
        if tool is not None and tool.runner.running:
            tool.stop()

    def stop_everything(self) -> None:
        self.ctl.appstate.signal_stop_all()
        self._call(self.ctl.emergency_stop)

    # =============================================================== detectors made by a macro (V2.3.1)
    def detector_check(self, rule: dict):
        """Is the detector set up right (a folder that exists, a recorded sound, the bot ...)? (ok, message)."""
        import threading
        from core.engines.detector import RuleError, check_rules
        from .detectorenv import DetectorEnv
        try:
            check_rules([rule], DetectorEnv(self.ctl, threading.Event(), checking=True))
        except RuleError as exc:
            return False, str(exc)
        return True, ""

    def detector_add(self, rule: dict):
        """Adds the detector (or replaces the one with the same name). (ok, message)."""
        ok, message = self.detector_check(rule)
        if not ok:
            return ok, message
        return self._call(self._detector_tool().add_rule, rule)

    def detector_remove(self, name: str) -> bool:
        return self._call(self._detector_tool().remove_rule, name)

    # =============================================================== more of the Timing page (V2.3.1)
    def stopwatch_running(self) -> bool:
        return bool(self.ctl.timing.sw_running)

    def stopwatch_laps(self) -> int:
        return int(self.ctl.timing.lap_count())

    def timer_set(self, ms: float) -> None:
        self._call(self._timer_set, ms)

    def _timer_set(self, ms):
        t = self.ctl.timing
        data = t.load()
        total = int(max(1000, min(float(ms), 100 * 3600 * 1000)) // 1000)
        data["timer"].update(h=str(total // 3600), m=str(total % 3600 // 60), s=str(total % 60))
        self.ctl.settings.set("tools.timing", data)
        t.timer_reset()
        self.ctl.push({"t": "timing_settings", "data": t.load()})

    # =============================================================== the Image Library and screenshots (V2.3.1)
    def take_picture(self, name: str, bgr) -> dict:
        item = self.ctl.library.add_array(name or None, bgr)
        self._call(self.ctl.library_changed)
        return {"name": item["name"], "id": item["id"], "path": self.ctl.library.path(item)}

    def screenshot(self, bgr) -> str:
        import time
        import cv2
        from core import paths
        folder = paths.sub_dir("screenshots")
        path = folder / time.strftime("macro %Y-%m-%d %H-%M-%S.png")
        n = 2
        while path.exists():
            path = folder / time.strftime(f"macro %Y-%m-%d %H-%M-%S ({n}).png")
            n += 1
        good, data = cv2.imencode(".png", bgr)          # (not cv2.imwrite: it cannot write to every folder name)
        if not good:
            raise OSError("the picture could not be made")
        path.write_bytes(data.tobytes())
        return str(path)

    # =============================================================== Discord (V2.3.1)
    def discord_send(self, text: str, shot: str) -> None:
        """Through the webhook link (Detector > Send a Discord message). Raises DiscordError."""
        from core import discord
        link = self.ctl.discord_link()
        if not link:
            raise discord.DiscordError("put in your Discord webhook link first (Detector page > an action "
                                       '"Send a Discord message" > Put in the link).')
        picture = self._picture(shot)
        (getattr(self.ctl, "discord_send", None) or discord.send)(link, text, picture)

    def discord_next(self):
        """The next new Discord message (or None): from the first call on, none is missed."""
        from core.discordbot import BotError
        bot = self.ctl.discord_bot
        if not bot.configured():
            raise BotError("set up the Discord bot first (Detector page > a detector "
                           '"A Discord message arrives" > Set up the bot...).')
        with self._lock:
            if self._discord is None:
                self._discord = bot.listen()
            lis = self._discord
        st = bot.state()
        if st["status"] == "error":
            raise BotError(st["text"])
        return lis.next()

    def discord_reply(self, text: str, shot: str) -> None:
        from core.discordbot import BotError
        m = self.discord_last
        if m is None:
            raise BotError("there is no Discord message to answer yet (WaitForDiscordMessage first).")
        picture = self._picture(shot)
        (getattr(self.ctl, "discord_reply", None) or self.ctl.discord_bot.reply)(m, text, picture)

    def _picture(self, shot: str):
        """For Discord: a picture of the screen, the window in front or the hidden browser's website."""
        if shot == "web":
            return ("website.jpg", "image/jpeg", self.web_tab().picture("jpeg", 80))
        if shot.startswith("file:"):                       # a picture file (V2.5.0)
            import os
            from core.discord import DiscordError
            path = shot[5:]
            kinds = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                     ".webp": "image/webp", ".bmp": "image/bmp"}
            ext = os.path.splitext(path)[1].lower()
            if ext not in kinds:
                raise DiscordError("only pictures can be sent (PNG, JPG, GIF, WEBP or BMP).")
            try:
                if os.path.getsize(path) > 9_500_000:
                    raise DiscordError("the picture is too big for Discord (at most 9.5 MB).")
                with open(path, "rb") as f:
                    return (os.path.basename(path), kinds[ext], f.read())
            except OSError as exc:
                raise DiscordError(f"the picture could not be read ({exc.strerror or exc}).") from None
        if shot in ("screen", "window"):
            from .detectorenv import screen_picture
            return screen_picture(shot == "window")
        return None

    # =============================================================== the hidden web browser (V2.4.0)
    def web_tab(self):
        """The hidden browser's page "main" (the Web page shows it too). Raises WebError."""
        return self.ctl.web.tab("main")

    def web_close(self) -> None:
        self.ctl.web.close_page("main")

    def web_screenshot(self, png: bytes) -> str:
        import time
        from core import paths
        folder = paths.sub_dir("screenshots")
        path = folder / time.strftime("website %Y-%m-%d %H-%M-%S.png")
        n = 2
        while path.exists():
            path = folder / time.strftime(f"website %Y-%m-%d %H-%M-%S ({n}).png")
            n += 1
        path.write_bytes(png)
        return str(path)

    def process_names(self) -> set:
        return self._computer().process_names()

    def cpu_percent(self) -> float:
        return self._computer().cpu_percent()

    def battery(self):
        return self._computer().battery()

    def online(self):
        """True / False, or None while it is being checked."""
        return self._computer().online_known()

    def key_down(self, combo: str) -> bool:
        """Every key of the combo is held down right now (any window, games too)."""
        if not IS_WINDOWS:
            return False
        from core.keys import keys_from_combo
        user32 = windll.user32
        for info in keys_from_combo(combo):
            vk = info.vk
            if not vk and info.scan:
                vk = user32.MapVirtualKeyW(info.scan | (0xE000 if info.ext else 0), 3)   # MAPVK_VSC_TO_VK_EX
            if not vk or not user32.GetAsyncKeyState(int(vk)) & 0x8000:
                return False
        return True

    # -- WaitForKey: every key press from the keyboard hook (even a very short tap) --------------
    def key_mark(self) -> int:
        """Starts listening (once per run); gives back how many presses were seen so far."""
        with self._lock:
            if not self._listening:
                hk = self.ctl.hotkeys
                if hasattr(hk, "add_observer"):
                    hk.add_observer(self._on_press)
                    self._listening = True
            return self._forgotten + len(self._presses)

    def _on_press(self, combo: str) -> None:        # the keyboard hook's thread: be quick
        with self._lock:
            self._presses.append(combo)
            if len(self._presses) > 500:
                del self._presses[:250]
                self._forgotten += 250

    def key_pressed_since(self, mark: int, combo: str) -> bool:
        """A press of this combo since `mark` (other keys held with it, like Shift, do not matter)."""
        from core.keys import canonical
        want = canonical(combo).split("+")
        with self._lock:
            seen = self._presses[max(0, mark - self._forgotten):]
        for c in seen:
            parts = c.split("+")
            if parts[-1] == want[-1] and set(want) <= set(parts):
                return True
        return False

    # ===============================================================
    def close(self) -> None:
        if self._listening:
            try:
                self.ctl.hotkeys.remove_observer(self._on_press)
            except Exception:
                pass
            self._listening = False
        with self._lock:
            meter, self._meter = self._meter, None
            mic, self._mic = self._mic, None
            listeners, self._listeners = list(self._listeners.values()), {}
            discord, self._discord = self._discord, None
        if discord is not None:
            self.ctl.discord_bot.forget(discord)
        for obj in [meter, mic] + listeners:
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        if self._env is not None:
            self._env.finished()
            self._env = None
