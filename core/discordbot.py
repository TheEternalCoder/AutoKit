"""Reads Discord messages through a bot of your own, and answers through it.

The Detector's "A Discord message arrives" and the macro commands WaitForDiscordMessage,
DiscordMessage and DiscordReply use it.

A bot is the way Discord lets an app read messages: you make one in the Discord Developer
Portal (free), give AutoKit its token and add it to your server. AutoKit then gets every new
message that the bot can see, through Discord's Gateway (one WebSocket connection, opened only
while something listens), and it can answer through the bot (Discord's API, HTTPS).

The token is like a password: whoever has it IS your bot. It lives only in private.json on this
computer, and it is never written into the log, a profile, an error message or anything shared.
Nothing here puts it into an exception's text.
"""
from __future__ import annotations

import base64
import collections
import json
import logging
import random
import re
import threading
import time
import uuid

from .wsclient import WebSocket as _WebSocket

log = logging.getLogger(__name__)

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg"
PORTAL = "https://discord.com/developers/applications"
VERSION = 10
# GUILDS (names of servers and channels) | GUILD_MESSAGES | DIRECT_MESSAGES | MESSAGE_CONTENT (privileged:
# switched on in the Developer Portal, Bot > Privileged Gateway Intents > Message Content Intent)
INTENTS = (1 << 0) | (1 << 9) | (1 << 12) | (1 << 15)
# what the invite link asks for: View Channels, Send Messages, Embed Links, Attach Files, Read Message History
PERMISSIONS = 1024 | 2048 | 16384 | 32768 | 65536
MAX_TEXT = 1990            # Discord's limit is 2000 letters
MAX_PICTURE = 9_500_000    # ... and 10 MB for a file
QUEUE = 50                 # messages kept for a listener that is busy
LINGER = 60.0              # seconds the connection stays open after the last listener (a Test, then Start)
PICTURE_ENDS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
TEXT_KINDS = {0: "text", 2: "voice", 5: "announcement", 13: "stage", 15: "forum", 16: "media"}
THREAD_KINDS = {10, 11, 12}
HOW = ("1. Open the Discord Developer Portal (the button below) and click New Application. Give it a name, like AutoKit.\n"
       "2. Click Bot on the left. Under Privileged Gateway Intents, turn on Message Content Intent and click Save Changes.\n"
       "3. On the same page, click Reset Token, then Copy. Paste the token here.\n"
       "4. Click Save here. Then click \"Add it to a server\" (it shows up in AutoKit, next to the bot's name) and choose your "
       "server. You can add a bot only to a server where you may manage the server (your own, for example).")


class BotError(Exception):
    user_error = True      # a message for the user (no bug)


class FatalError(BotError):
    """Trying again does not help: the token is wrong, an intent is off ..."""


def _ua() -> str:
    try:
        from . import paths
        return f"DiscordBot ({paths.PROJECT_URL}, {paths.VERSION.lstrip('Vv')}) AutoKit"
    except Exception:
        return "DiscordBot (https://github.com/TheEternalCoder/AutoKit, 2) AutoKit"


# ------------------------------------------------------------------------------------------ the token
_TOKEN = re.compile(r"[\w-]{20,100}\.[\w-]{4,20}\.[\w-]{20,200}")


def clean_token(text) -> str:
    """The token in its standard form. Raises BotError when it is not one. (A webhook link or the
    "Client Secret" from the OAuth2 page is not a bot token: they get their own message.)"""
    t = str(text or "").strip().strip('"\'').strip()
    if t.lower().startswith("bot "):
        t = t[4:].strip()
    if "discord.com/api/webhooks" in t:
        raise BotError("This is a webhook link (for sending only). For reading messages, AutoKit needs the bot's "
                       "token: Developer Portal > your app > Bot > Reset Token.")
    if not _TOKEN.fullmatch(t):
        raise BotError("This is not a bot token. It is a long text with two dots in it: Developer Portal > your app > "
                       "Bot > Reset Token > Copy. (Not the Client Secret, and not the Application ID.)")
    return t


def bot_id(token: str) -> str:
    """The bot's user ID (the same as its Application ID), read from the first part of the token."""
    try:
        first = token.split(".")[0]
        digits = base64.b64decode(first + "=" * (-len(first) % 4), altchars=b"-_").decode("ascii")
        return digits if digits.isdigit() else ""
    except Exception:
        return ""


def invite_link(app_id: str) -> str:
    """The page where you add the bot to one of your servers."""
    if not str(app_id).isdigit():
        return ""
    return (f"https://discord.com/oauth2/authorize?client_id={app_id}&scope=bot&permissions={PERMISSIONS}")


# ------------------------------------------------------------------------------------------ the API (HTTPS)
def _http_message(status: int, answer: str) -> str:
    said = ""
    try:
        data = json.loads(answer)
        said = str(data.get("message") or "")[:120] if isinstance(data, dict) else ""
    except ValueError:
        pass
    tail = f" (Discord: {said})" if said else ""
    if status == 401:
        return "Discord does not accept the bot's token. Was it reset? Put in the new token."
    if status == 403:
        return ("The bot may not do that there. Give it the permissions to see the channel and to send messages "
                "(server settings > Roles, or the channel's settings > Permissions)." + tail)
    if status == 404:
        return "Discord does not know that channel or server, or the bot is not in it." + tail
    if status == 429:
        return "Discord wants fewer messages. Try again in a moment."
    if status == 413:
        return "The picture is too big for Discord."
    if status >= 500:
        return f"Discord has a problem right now (code {status}). Try again later."
    return f"Discord said no (code {status}).{tail}"


def _multipart(payload: dict, picture) -> tuple:
    file_name, kind, raw = picture
    mark = "----AutoKit" + uuid.uuid4().hex
    head = (f'--{mark}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n'
            f'{json.dumps(payload)}\r\n--{mark}\r\nContent-Disposition: form-data; name="files[0]"; filename="{file_name}"\r\n'
            f"Content-Type: {kind}\r\n\r\n").encode("utf-8")
    return f"multipart/form-data; boundary={mark}", head + raw + f"\r\n--{mark}--\r\n".encode()


def rest(token: str, method: str, path: str, body=None, picture=None, timeout: float = 15.0, opener=None, sleep=time.sleep):
    """Calls Discord's API as the bot: the answer (JSON), or None. Raises BotError."""
    import urllib.error
    import urllib.request
    headers = {"Authorization": f"Bot {token}", "User-Agent": _ua()}
    data = None
    if picture is not None:
        kind, data = _multipart(body or {}, picture)
        headers["Content-Type"] = kind
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    for turn in range(2):
        request = urllib.request.Request(API + path, data=data, method=method, headers=headers)
        try:
            with (opener or urllib.request.urlopen)(request, timeout=timeout) as r:
                raw = r.read()
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            try:
                answer = exc.read(4000).decode("utf-8", "replace")
            except Exception:
                answer = ""
            if exc.code == 429 and turn == 0:             # too fast: Discord says how long to wait
                try:
                    wait = float(json.loads(answer).get("retry_after", 2))
                except (ValueError, TypeError, AttributeError):
                    wait = 2.0
                if wait <= 10:
                    sleep(max(wait, 0.3))
                    continue
            raise BotError(_http_message(exc.code, answer)) from None
        except ValueError:
            raise BotError("Discord's answer could not be read.") from None
        except Exception as exc:                          # (never str(exc): no text of Discord's goes out unread)
            raise BotError(f"Discord could not be reached ({type(exc).__name__}). Is the internet on?") from None
    raise BotError("Discord wants fewer messages. Try again in a moment.")


def whoami(token: str, **kw) -> dict:
    """{"id", "name"} of the bot."""
    me = rest(token, "GET", "/users/@me", **kw) or {}
    return {"id": str(me.get("id") or ""), "name": str(me.get("global_name") or me.get("username") or "your bot")}


def servers(token: str, **kw) -> list:
    """The servers the bot is in: [{"id", "name"}]."""
    out = rest(token, "GET", "/users/@me/guilds", **kw) or []
    return sorted(({"id": str(g.get("id")), "name": str(g.get("name") or "?")} for g in out if isinstance(g, dict)),
                  key=lambda g: g["name"].lower())


def channels(token: str, server_id: str, **kw) -> list:
    """The channels of a server where messages can be written: [{"id", "name", "kind", "group"}], in Discord's order."""
    if not str(server_id).isdigit():
        raise BotError("Choose a server first.")
    out = [c for c in rest(token, "GET", f"/guilds/{server_id}/channels", **kw) or [] if isinstance(c, dict)]
    groups = {str(c.get("id")): c for c in out if c.get("type") == 4}           # the categories
    rows = []
    for c in out:
        if c.get("type") in TEXT_KINDS:
            group = groups.get(str(c.get("parent_id") or ""))
            place = (1, group.get("position", 0), str(group.get("id"))) if group else (0, 0, "")
            rows.append((place, c.get("position", 0), {"id": str(c.get("id")), "name": str(c.get("name") or "?"),
                                                       "kind": TEXT_KINDS[c["type"]], "group": str(group.get("name") or "") if group else ""}))
    return [r[2] for r in sorted(rows, key=lambda r: (r[0], r[1]))]


def send(token: str, channel_id: str, text: str, picture=None, reply_to: str = "", **kw) -> None:
    """Writes a message as the bot (as an answer to `reply_to`, if given). Raises BotError."""
    text = str(text or "")
    if not text.strip() and picture is None:
        raise BotError("The message is empty.")
    if picture is not None and len(picture[2]) > MAX_PICTURE:
        picture, text = None, f"{text}\n(The picture was too big for Discord.)"
    body = {"content": text[:MAX_TEXT], "allowed_mentions": {"parse": [], "replied_user": False}}   # no @everyone from here
    if reply_to:
        body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
    rest(token, "POST", f"/channels/{channel_id}/messages", body, picture=picture, **kw)


# ------------------------------------------------------------------------------------------ messages
def _name_of(user: dict, member=None) -> str:
    nick = (member or {}).get("nick") if isinstance(member, dict) else None
    return str(nick or user.get("global_name") or user.get("username") or "?")


def _first_text(d: dict) -> tuple:
    """(text, attachments, embeds) of a message; a forwarded message has them in its snapshot."""
    text, files, embeds = str(d.get("content") or ""), list(d.get("attachments") or []), list(d.get("embeds") or [])
    for snap in d.get("message_snapshots") or []:
        inner = (snap or {}).get("message") or {}
        text = text or str(inner.get("content") or "")
        files += list(inner.get("attachments") or [])
        embeds += list(inner.get("embeds") or [])
    return text, files, embeds


def normalize(d: dict, names, me: str = "") -> dict:
    """A MESSAGE_CREATE of the Gateway -> what AutoKit uses. `names`: the Names of servers and channels."""
    author = d.get("author") or {}
    text, files, embeds = _first_text(d)
    embed_text = "\n".join(str(x) for e in embeds if isinstance(e, dict)
                           for x in [e.get("title"), e.get("description")] + [f"{f.get('name', '')}: {f.get('value', '')}"
                                                                               for f in e.get("fields") or [] if isinstance(f, dict)]
                           if x)
    pictures = [str(f.get("url")) for f in files if isinstance(f, dict) and f.get("url") and (
        str(f.get("content_type") or "").startswith("image/") or str(f.get("filename") or "").lower().endswith(PICTURE_ENDS))]
    for e in embeds:
        if isinstance(e, dict):
            for part in ("image", "thumbnail"):
                url = (e.get(part) or {}).get("url") if isinstance(e.get(part), dict) else None
                if url:
                    pictures.append(str(url))
    guild = str(d.get("guild_id") or "")
    channel = str(d.get("channel_id") or "")
    ch_name, parent_id = names.channel(channel)
    parent_name = names.channel(parent_id)[0] if parent_id else ""
    mentions = {str(m.get("id")) for m in d.get("mentions") or [] if isinstance(m, dict)}
    user_names = [n for n in {str(author.get("username") or ""), str(author.get("global_name") or ""),
                              str((d.get("member") or {}).get("nick") or "")} if n]
    return {
        "id": str(d.get("id") or ""), "text": text, "full": "\n".join(x for x in (text, embed_text) if x),
        "author": _name_of(author, d.get("member")), "author_id": str(author.get("id") or ""), "author_names": user_names,
        "bot": bool(author.get("bot") or d.get("webhook_id")), "webhook_id": str(d.get("webhook_id") or ""),
        "server": names.server(guild) if guild else "", "server_id": guild,
        "channel": ch_name if guild else "direct message", "channel_id": channel,
        "parent": parent_name, "parent_id": parent_id,
        "pictures": pictures, "files": [str(f.get("filename") or "file") for f in files if isinstance(f, dict)],
        "has_link": bool(re.search(r"https?://", text)), "mentions_me": bool(me) and (me in mentions or f"<@{me}>" in text),
        "everyone": bool(d.get("mention_everyone")),
        "link": f"https://discord.com/channels/{guild or '@me'}/{channel}/{d.get('id', '')}",
    }


def words(text) -> list:
    """'general, #alerts,  news' -> ['general', 'alerts', 'news'] (small letters)."""
    return [w.strip().lstrip("#@").strip().lower() for w in re.split(r"[,;\n]", str(text or "")) if w.strip().lstrip("#@").strip()]


WHO = ["anyone (also bots)", "people only (not bots)", "bots only"]
HOW_TEXT = ["has", "is", "starts with"]
NEEDS = ["anything", "a picture", "a file", "a link", "a mention of the bot"]


class Filter:
    """Which messages count: the server, the channels, who wrote it, its text and what it must have.
    Everything empty: every message the bot sees."""

    def __init__(self, server="", channels="", names="", who=WHO[0], text="", how="has", needs="anything"):
        server = str(server or "").strip()
        self.dm_only = server.lower() in ("direct messages", "direct message", "dm", "dms")
        self.server = "" if self.dm_only else server.lower()
        self.channels = words(channels)
        self.names = words(names)
        self.who = who if who in WHO else WHO[0]
        self.text = " ".join(str(text or "").split()).lower()
        self.how = how if how in HOW_TEXT else "has"
        self.needs = needs if needs in NEEDS else "anything"

    def why_not(self, m: dict):
        """None if the message counts, else a few words why not (for the Test button)."""
        if self.dm_only and m["server_id"]:
            return "it is not a direct message to the bot"
        if self.server and self.server not in (m["server"].lower(), m["server_id"]):
            return f'it is in the server "{m["server"] or "(direct message)"}"'
        if self.channels:
            have = {m["channel"].lower(), m["channel_id"], m["parent"].lower(), m["parent_id"]} - {""}
            if not have & set(self.channels):
                return f'it is in #{m["channel"]}' + (f' (in #{m["parent"]})' if m["parent"] else "")
        if self.who == WHO[1] and m["bot"]:
            return "a bot wrote it"
        if self.who == WHO[2] and not m["bot"]:
            return "a person wrote it, not a bot"
        if self.names:
            have = {n.lower() for n in m["author_names"]} | {m["author"].lower(), m["author_id"]}
            if not have & set(self.names):
                return f'{m["author"]} wrote it'
        if self.text:
            body = " ".join(m["full"].split()).lower()
            fits = (self.text in body if self.how == "has" else body == self.text if self.how == "is" else body.startswith(self.text))
            if not fits:
                return f'its text does not {self.how if self.how != "is" else "equal"} "{self.text}"'.replace("does not has", "does not have")
        need = {"a picture": bool(m["pictures"]), "a file": bool(m["files"]), "a link": m["has_link"],
                "a mention of the bot": m["mentions_me"]}.get(self.needs, True)
        if not need:
            return f"it has no {self.needs[2:]}"
        return None

    def fits(self, m: dict) -> bool:
        return self.why_not(m) is None


def short(m: dict, size: int = 40) -> str:
    """'"hello" from <who wrote it> in #general' (for the log)."""
    text = " ".join((m.get("text") or m.get("full") or "").split())
    if not text:
        text = "a picture" if m.get("pictures") else "a file" if m.get("files") else "(no text)"
    else:
        text = '"' + (text if len(text) <= size else text[:size - 1] + "…") + '"'
    where = f"#{m['channel']}" if m.get("server_id") else "a direct message"
    return f"{text} from {m.get('author', '?')} in {where}"


class Names:
    """The names of the servers and channels the bot sees (from the Gateway), by ID."""

    def __init__(self):
        self._servers: dict = {}
        self._channels: dict = {}        # id -> (name, parent id, server id)
        self._lock = threading.Lock()

    def server(self, gid: str) -> str:
        return self._servers.get(gid, "")

    def channel(self, cid: str) -> tuple:
        name, parent, _gid = self._channels.get(cid, ("", "", ""))
        return name or "?", parent

    def server_count(self) -> int:
        return len(self._servers)

    def take(self, kind: str, d) -> None:
        if not isinstance(d, dict):
            return
        with self._lock:
            if kind in ("GUILD_CREATE", "GUILD_UPDATE"):
                gid = str(d.get("id"))
                if d.get("name"):
                    self._servers[gid] = str(d["name"])
                for c in (d.get("channels") or []) + (d.get("threads") or []):
                    self._put(c, gid)
            elif kind == "GUILD_DELETE" and not d.get("unavailable"):
                gid = str(d.get("id"))
                self._servers.pop(gid, None)
                for cid in [k for k, v in self._channels.items() if v[2] == gid]:
                    del self._channels[cid]
            elif kind in ("CHANNEL_CREATE", "CHANNEL_UPDATE", "THREAD_CREATE", "THREAD_UPDATE"):
                self._put(d, str(d.get("guild_id") or ""))
            elif kind in ("CHANNEL_DELETE", "THREAD_DELETE"):
                self._channels.pop(str(d.get("id")), None)
            elif kind == "THREAD_LIST_SYNC":
                for c in d.get("threads") or []:
                    self._put(c, str(d.get("guild_id") or ""))

    def _put(self, c, gid: str) -> None:
        if isinstance(c, dict) and c.get("id"):
            self._channels[str(c["id"])] = (str(c.get("name") or ""), str(c.get("parent_id") or "") if c.get("type") in THREAD_KINDS else "",
                                            gid or str(c.get("guild_id") or ""))


# ------------------------------------------------------------------------------------------ WebSocket (core/wsclient.py)


class WebSocket(_WebSocket):
    def __init__(self, url: str, timeout: float = 20.0, connect=None):
        super().__init__(url, timeout, connect, user_agent=_ua())


# ------------------------------------------------------------------------------------------ the Gateway
class _Again(Exception):
    """The connection ended: open a new one (resume=True: go on with the same session)."""

    def __init__(self, resume: bool, why: str = ""):
        super().__init__(why)
        self.resume = resume


CLOSE_FATAL = {
    4004: "Discord does not accept the bot's token any more. Was it reset? Put in the new token.",
    4014: ("Turn on \"Message Content Intent\" for your bot: Discord Developer Portal > your app > Bot > Privileged "
           "Gateway Intents. Click Save Changes, then try again."),
    4013: "Discord did not accept the connection (code 4013).",
    4012: "Discord did not accept the connection (code 4012).",
    4011: "Your bot is in too many servers for AutoKit (Discord needs sharding).",
    4010: "Discord did not accept the connection (code 4010).",
}
CLOSE_NEW_SESSION = {1000, 1001, 4007, 4009}
BACKOFF = [1, 2, 5, 10, 30, 60, 120, 300]


class Gateway:
    """One connection to the Gateway, kept open (and opened again) until `stop` is set or a
    fatal error comes. Calls bot._message(dict), bot._state(status, text) and bot._ready(me)."""

    def __init__(self, bot, token: str, connect=None, opener=None, sleep=None):
        self.bot, self.token = bot, token
        self.connect, self.opener = connect, opener
        self.sleep = sleep
        self.url = ""
        self.session_id = None
        self.resume_url = ""
        self.seq = None
        self.me = ""
        self.ready = False

    def run(self, stop: threading.Event) -> None:
        fails = 0
        while not stop.is_set():
            self.ready = False
            try:
                if not self.url:
                    try:
                        self.url = str((rest(self.token, "GET", "/gateway/bot", opener=self.opener) or {}).get("url") or GATEWAY)
                    except BotError as exc:
                        if "token" in str(exc):
                            raise FatalError(str(exc)) from None
                        raise
                self._session(stop)
                fails = 0
            except FatalError as exc:
                self.bot._state("error", str(exc))
                return
            except _Again as again:
                if not again.resume:
                    self.session_id, self.seq = None, None
                if stop.is_set():
                    break
                if self.ready:                             # it was online: just connect again
                    fails = 0
                    self.bot._state("connecting", "Connecting to Discord again...")
                    if not again.resume and self._wait(stop, random.uniform(1, 5)):
                        break
                    continue
                fails += 1                                 # it never got online: wait longer each time
                text = "Discord ended the connection."
            except BotError as exc:
                fails += 1
                text = str(exc)
            except Exception as exc:                       # no internet, a dropped connection ...
                fails += 1
                text = f"No connection to Discord ({type(exc).__name__})."
            else:
                continue
            wait = BACKOFF[min(fails - 1, len(BACKOFF) - 1)]
            self.bot._state("waiting", f"{text} Trying again in {wait} s.")
            if self._wait(stop, wait):
                break
        self.bot._state("off", "")

    def _wait(self, stop, seconds: float) -> bool:
        if self.sleep is not None:
            self.sleep(seconds)
            return stop.is_set()
        return stop.wait(seconds)

    def _session(self, stop) -> None:
        resuming = bool(self.session_id and self.resume_url)
        base = (self.resume_url if resuming else self.url).rstrip("/")
        ws = WebSocket(f"{base}/?v={VERSION}&encoding=json", connect=self.connect)
        code = 4000
        try:
            hello = self._read(ws, 30)
            if not hello or hello.get("op") != 10:
                raise _Again(resuming, "no Hello")
            beat = max(1.0, float((hello.get("d") or {}).get("heartbeat_interval", 41250)) / 1000)
            if resuming:
                ws.send_text(json.dumps({"op": 6, "d": {"token": self.token, "session_id": self.session_id, "seq": self.seq}}))
            else:
                ws.send_text(json.dumps({"op": 2, "d": {"token": self.token, "intents": INTENTS,
                                                        "properties": {"os": "windows", "browser": "AutoKit", "device": "AutoKit"}}}))
            next_beat, acked = time.monotonic() + beat * random.random(), True
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_beat:
                    if not acked:                          # no answer to the last heartbeat: the line is dead
                        raise _Again(True, "no heartbeat answer")
                    ws.send_text(json.dumps({"op": 1, "d": self.seq}))
                    acked, next_beat = False, now + beat
                got = ws.recv(min(max(0.05, next_beat - now), 0.5))
                if got is None:
                    continue
                if got[0] == "close":
                    code = 1000
                    self._closed(got[1])
                if got[0] != "text":
                    continue
                try:
                    p = json.loads(got[1])
                except ValueError:
                    continue
                if not isinstance(p, dict):
                    continue
                if p.get("s") is not None:
                    self.seq = p["s"]
                op = p.get("op")
                if op == 11:
                    acked = True
                elif op == 1:
                    ws.send_text(json.dumps({"op": 1, "d": self.seq}))
                elif op == 7:
                    raise _Again(True, "Discord asked to reconnect")
                elif op == 9:
                    raise _Again(bool(p.get("d")), "the session ended")
                elif op == 0:
                    self._event(str(p.get("t") or ""), p.get("d"))
            code = 1000                                    # stopped: Discord may end the session
        finally:
            ws.close(code)

    def _read(self, ws, seconds: float):
        got = ws.recv(seconds)
        if not got or got[0] != "text":
            if got and got[0] == "close":
                self._closed(got[1])
            return None
        try:
            return json.loads(got[1])
        except ValueError:
            return None

    def _closed(self, code: int) -> None:
        if code in CLOSE_FATAL:
            raise FatalError(CLOSE_FATAL[code])
        raise _Again(code not in CLOSE_NEW_SESSION, f"closed ({code})")

    def _event(self, kind: str, d) -> None:
        if kind == "READY" and isinstance(d, dict):
            self.session_id = d.get("session_id")
            self.resume_url = str(d.get("resume_gateway_url") or "")
            user = d.get("user") or {}
            self.me = str(user.get("id") or "")
            self.ready = True
            self.bot._ready(self.me, str(user.get("global_name") or user.get("username") or ""), len(d.get("guilds") or []))
        elif kind == "RESUMED":
            self.ready = True
            self.bot._state("online", "")
        elif kind == "MESSAGE_CREATE" and isinstance(d, dict):
            self.bot._message(d)
        else:
            self.bot.names.take(kind, d)


# ------------------------------------------------------------------------------------------ the bot
class Listener:
    """The messages for one detector (or one macro), from the moment it started listening."""

    def __init__(self, bot):
        self.bot = bot
        self.box: collections.deque = collections.deque(maxlen=QUEUE)
        self.event = threading.Event()

    def put(self, m: dict) -> None:
        self.box.append(m)
        self.event.set()

    def next(self):
        try:
            return self.box.popleft()
        except IndexError:
            return None

    def wait(self, seconds: float) -> None:
        """Until a message comes (or the time is over)."""
        if not self.box:
            self.event.wait(max(0.0, seconds))
        self.event.clear()

    def state(self) -> dict:
        return self.bot.state()

    def me(self) -> str:
        return self.bot.me


class Bot:
    """The one connection of the app. It opens when the first listener comes, and closes LINGER
    seconds after the last one went. get_token(): the token (from private.json); own_webhook():
    the ID of AutoKit's own webhook (its messages never count, so nothing answers itself)."""

    def __init__(self, get_token, own_webhook=lambda: "", connect=None, opener=None, linger: float = LINGER):
        self._get_token = get_token
        self._own_webhook = own_webhook
        self.connect, self.opener = connect, opener
        self.linger = linger
        self.names = Names()
        self.me = ""
        self.me_name = ""
        self._servers = 0
        self._status, self._text = "off", ""
        self._listeners: list = []
        self._lock = threading.Lock()
        self._thread = None
        self._stop = None
        self._token_used = ""
        self._idle_since = None
        self.on_change = None            # called (on any thread) when the status changes

    # -- the token
    def token(self) -> str:
        return self._get_token() or ""

    def configured(self) -> bool:
        return bool(self.token())

    def token_changed(self) -> None:
        """A new token (or none): the connection starts again with it, if something listens."""
        self._end()
        self.names = Names()
        self.me = self.me_name = ""
        self._status, self._text = "off", ""
        with self._lock:
            wanted = bool(self._listeners)
        if wanted:
            self._ensure()

    # -- listening
    def listen(self) -> Listener:
        lis = Listener(self)
        with self._lock:
            self._listeners.append(lis)
            self._idle_since = None
        self._ensure()
        return lis

    def forget(self, lis) -> None:
        with self._lock:
            if lis in self._listeners:
                self._listeners.remove(lis)
            if not self._listeners:
                self._idle_since = time.monotonic()

    def state(self) -> dict:
        return {"status": self._status, "text": self._text, "name": self.me_name, "servers": self._servers,
                "set": self.configured()}

    def wait_online(self, stop, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (stop is not None and stop.is_set()):
            if self._status in ("online", "error"):
                break
            time.sleep(0.1)
        return self._status == "online"

    def _ensure(self) -> None:
        token = self.token()
        if not token:
            self._status, self._text = "error", "Set up the Discord bot first (put in its token)."
            return
        with self._lock:
            alive = self._thread is not None and self._thread.is_alive() and self._stop is not None and not self._stop.is_set()
            if alive and self._token_used == token:
                return
        self._end()
        stop = threading.Event()
        gw = Gateway(self, token, connect=self.connect, opener=self.opener)
        self._token_used, self._stop = token, stop
        self._status, self._text = "connecting", "Connecting to Discord..."

        def run():
            watcher = threading.Thread(target=self._watch, args=(stop,), name="discord-bot-idle", daemon=True)
            watcher.start()
            try:
                gw.run(stop)
            except Exception:
                log.exception("The Discord bot connection failed")
                self._state("error", "The connection to Discord failed (see the log).")
            finally:
                stop.set()
        self._thread = threading.Thread(target=run, name="discord-bot", daemon=True)
        self._thread.start()

    def _watch(self, stop) -> None:
        """Ends the connection when nothing has listened for a while."""
        while not stop.wait(1.0):
            with self._lock:
                idle = self._idle_since is not None and time.monotonic() - self._idle_since >= self.linger and not self._listeners
            if idle:
                stop.set()

    def _end(self) -> None:
        if self._stop is not None:
            self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(3.0)
        self._thread = None

    def close(self) -> None:
        self._end()

    # -- from the Gateway
    def _state(self, status: str, text: str) -> None:
        if status == "off" and self._status == "error":
            return                       # (the error stays readable)
        changed = (status, text) != (self._status, self._text)
        self._status, self._text = status, text
        if changed and self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                log.exception("The page could not be told about the Discord bot")

    def _ready(self, me: str, name: str, servers: int) -> None:
        self.me, self.me_name, self._servers = me, name or self.me_name, servers
        self._status = "ready"           # (so that "online" counts as a change)
        self._state("online", "")

    def _message(self, d: dict) -> None:
        author = str((d.get("author") or {}).get("id") or "")
        hook = str(d.get("webhook_id") or "")
        if (self.me and author == self.me) or (hook and hook == str(self._own_webhook() or "")):
            return                       # AutoKit's own messages never count: nothing answers itself
        try:
            m = normalize(d, self.names, self.me)
        except Exception:
            log.exception("A Discord message could not be read")
            return
        with self._lock:
            listeners = list(self._listeners)
        for lis in listeners:
            lis.put(m)

    # -- answering
    def reply(self, m: dict, text: str, picture=None) -> None:
        """Answers a message (in its channel). Raises BotError."""
        token = self.token()
        if not token:
            raise BotError("Set up the Discord bot first (put in its token).")
        send(token, m["channel_id"], text, picture, reply_to=m.get("id", ""), opener=self.opener)
