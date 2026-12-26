"""Sends a message (and a picture) to a Discord channel, through a webhook link.

The link is like a password: whoever has it can write in that channel. So it lives only in
the settings on this computer. It is never written into the log, a profile, an error
message or a text that you copy or share.
"""
from __future__ import annotations

import json
import re
import time
import uuid

_LINK = re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api(?:/v\d{1,2})?/webhooks/(\d{10,25})/([\w-]{20,120})/?")
HOW = ("In Discord: the channel's settings (the gear) > Integrations > Webhooks > New Webhook > Copy Webhook URL.")
MAX_TEXT = 1900          # Discord's limit is 2000 letters
MAX_PICTURE = 9_500_000  # ... and 10 MB for a file


class DiscordError(Exception):
    user_error = True


def clean_link(text) -> str:
    """The webhook link in its standard form. Raises DiscordError if it is not one."""
    m = _LINK.fullmatch(str(text or "").strip().split("?")[0])
    if not m:
        raise DiscordError("This is not a Discord webhook link. It looks like https://discord.com/api/webhooks/...")
    return f"https://discord.com/api/webhooks/{m.group(1)}/{m.group(2)}"


def hidden(link: str) -> str:
    """What the page shows instead of the link (enough to tell two of them apart)."""
    m = _LINK.fullmatch(link or "")
    return f"webhook ...{m.group(1)[-4:]}" if m else ""


def build(text: str, picture=None, name: str = "AutoKit") -> tuple:
    """(content type, body) of the message."""
    data = {"content": str(text)[:MAX_TEXT], "username": name[:80],
            "allowed_mentions": {"parse": []}}          # a text with @everyone must not call everyone
    if picture is None:
        return "application/json", json.dumps(data).encode("utf-8")
    file_name, kind, raw = picture
    mark = "----AutoKit" + uuid.uuid4().hex
    head = (f'--{mark}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n'
            f'{json.dumps(data)}\r\n--{mark}\r\nContent-Disposition: form-data; name="files[0]"; filename="{file_name}"\r\n'
            f"Content-Type: {kind}\r\n\r\n").encode("utf-8")
    return f"multipart/form-data; boundary={mark}", head + raw + f"\r\n--{mark}--\r\n".encode()


def _post(link: str, kind: str, body: bytes, timeout: float) -> tuple:
    """(status, body text). Raises DiscordError when Discord cannot be reached."""
    import urllib.error
    import urllib.request
    from . import paths
    request = urllib.request.Request(link, data=body, method="POST", headers={
        "Content-Type": kind, "User-Agent": f"AutoKit/{paths.VERSION} (+{paths.PROJECT_URL})"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return r.status, ""
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read(2000).decode("utf-8", "replace")
        except Exception:
            return exc.code, ""
    except Exception as exc:          # (never str(exc) alone: it could hold the link)
        raise DiscordError(f"Discord could not be reached ({type(exc).__name__}). Is the internet on?") from None


def send(link: str, text: str, picture=None, post=_post, sleep=time.sleep, timeout: float = 20.0) -> None:
    """Sends it now. Raises DiscordError with a message for the user."""
    link = clean_link(link)
    if not str(text).strip() and picture is None:
        raise DiscordError("The message is empty.")
    if picture is not None and len(picture[2]) > MAX_PICTURE:
        picture = None
        text = f"{text}\n(The picture was too big for Discord.)"
    kind, body = build(text, picture)
    for turn in range(2):
        status, answer = post(link, kind, body, timeout)
        if 200 <= status < 300:
            return
        if status == 429 and turn == 0:                  # too many messages: Discord says how long to wait
            try:
                wait = float(json.loads(answer).get("retry_after", 2))
            except (ValueError, TypeError, AttributeError):
                wait = 2.0
            sleep(min(max(wait, 0.5), 10.0))
            continue
        break
    if status in (401, 403, 404):
        raise DiscordError("Discord does not know this webhook link any more. Make a new one and put it in.")
    if status == 429:
        raise DiscordError("Discord wants fewer messages. Give the detector a longer pause (Fire ... at least).")
    if status == 413:
        raise DiscordError("The picture is too big for Discord.")
    raise DiscordError(f"Discord did not take the message (code {status}).")
