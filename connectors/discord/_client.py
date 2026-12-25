"""Discord REST API client: one request helper, id checks and the result shapes.

The bot token travels in the `Authorization: Bot <token>` header, never in a
URL, so httpx's request log carries no secret. Errors come back as
`{"error": "..."}` with Discord's own reason and a hint for the codes an
agent can act on, so the framework reports the call with `isError` and the
model reads why.
"""

import os
import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

DEFAULT_API_BASE = "https://discord.com/api/v10"
REQUEST_TIMEOUT_SECONDS = 30.0
UPLOAD_TIMEOUT_SECONDS = 120.0

TOKEN_HEADER = "X-Discord-Bot-Token"  # noqa: S105 - a header name
CREDENTIAL_HEADERS = [TOKEN_HEADER]

# Discord requires this exact form for bots ("DiscordBot ($url, $version)") and
# may block requests that send another.
USER_AGENT = "DiscordBot (https://github.com/magurelabs/magoneai-mcp, 0.1.0)"

# Discord's JSON error codes an agent can do something about.
_HINTS = {
    50001: "The bot cannot see that server or channel: check it was added there and can view it.",
    50013: "The bot's role lacks the permission this needs; grant it in the server settings.",
    50007: (
        "Discord will not deliver this DM: the person must share a server with the bot "
        "and allow direct messages from server members."
    ),
    50005: "A bot can only edit messages it sent itself.",
    10003: "Unknown channel: check the channel id.",
    10004: "Unknown server: check the server id and that the bot is in it.",
    10007: "Unknown member: that user is not in this server.",
    10008: "Unknown message: check the message id and channel.",
    10013: "Unknown user: check the user id.",
    10014: "Unknown emoji: use a Unicode emoji or a custom one as 'name:id'.",
}

_SNOWFLAKE = re.compile(r"^\d{15,22}$")


def api_base() -> str:
    """The API base URL; overridable for a test."""
    return os.getenv("DISCORD_API_BASE", DEFAULT_API_BASE).rstrip("/")


def bot_token(credentials: dict[str, str]) -> str:
    """The caller's bot token. A ValueError's message reaches the caller."""
    token = (credentials.get("discord_bot_token") or "").strip()
    if not token:
        raise ValueError(f"No Discord bot token. Send it as the {TOKEN_HEADER} header.")
    return token


def snowflake(value: str, what: str) -> str:
    """A Discord id (a 15 to 22 digit number), checked before it goes in a URL."""
    text = (value or "").strip()
    if not _SNOWFLAKE.match(text):
        raise ValueError(
            f"{value!r} is not a Discord {what} id (a long number). With Developer Mode on, "
            "right-click the item in Discord and choose Copy ID."
        )
    return text


def _field_errors(errors: Any, path: str = "") -> list[str]:
    """Flatten Discord's nested `errors` object into 'field: message' lines."""
    if not isinstance(errors, dict):
        return []
    found = [
        f"{path or 'request'}: {e.get('message')}"
        for e in errors.get("_errors", [])
        if isinstance(e, dict) and e.get("message")
    ]
    for key, value in errors.items():
        if key != "_errors":
            found.extend(_field_errors(value, f"{path}.{key}" if path else key))
    return found


def _error(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        text = upstream_error(response.text or "no body", limit=300).rstrip(".")
        return {
            "error": f"Discord answered {response.status_code}: {text}.",
            "status": response.status_code,
        }

    status = response.status_code
    code = body.get("code")
    message = upstream_error(str(body.get("message") or "no message")).rstrip(".")
    # Discord sometimes repeats the status in the message ("401: Unauthorized").
    message = message.removeprefix(f"{status}: ")
    text = f"Discord answered {status}: {message}."
    details = _field_errors(body.get("errors"))[:5]
    if details:
        text += " " + "; ".join(upstream_error(d).rstrip(".") for d in details) + "."
    if status == 429 and body.get("retry_after") is not None:
        text += f" Retry after {body['retry_after']} seconds."
    if status == 401:
        text += " The bot token was rejected; reset it in the Discord Developer Portal."
    if code in _HINTS:
        text += " " + _HINTS[code]
    return {"error": text, "status": status}


async def call(
    credentials: dict[str, str],
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    files: dict[str, tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    """One request. Returns `{"result": ...}` (None for an empty answer) or `{"error": ...}`."""
    headers = {"Authorization": f"Bot {bot_token(credentials)}", "User-Agent": USER_AGENT}
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    timeout = UPLOAD_TIMEOUT_SECONDS if files else REQUEST_TIMEOUT_SECONDS
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(
                method,
                f"{api_base()}/{path.lstrip('/')}",
                headers=headers,
                params=clean or None,
                json=json_body if files is None else None,
                data=form if files else None,
                files=files,
            )
    except httpx.HTTPError as exc:
        return {"error": f"Could not reach Discord ({type(exc).__name__}). Try again."}

    if response.status_code >= 400:
        return _error(response)
    if not response.content:
        return {"result": None}
    try:
        return {"result": response.json()}
    except ValueError:
        return {"error": f"Discord answered {response.status_code} with a body that is not JSON."}


# -- result shapes ------------------------------------------------------------
# Discord objects carry many fields an agent never acts on (avatars, flags,
# decorations). The tools return the ones that matter.


def slim_user(user: Any) -> dict[str, Any] | None:
    if not isinstance(user, dict):
        return None
    out = {k: user.get(k) for k in ("id", "username", "global_name") if user.get(k) is not None}
    if user.get("bot"):
        out["bot"] = True
    return out


def slim_member(member: Any) -> dict[str, Any] | None:
    if not isinstance(member, dict):
        return None
    out: dict[str, Any] = {"user": slim_user(member.get("user"))}
    for key in ("nick", "joined_at", "roles"):
        if member.get(key) is not None:
            out[key] = member[key]
    return out


CHANNEL_TYPES = {
    0: "text",
    1: "dm",
    2: "voice",
    4: "category",
    5: "announcement",
    10: "announcement_thread",
    11: "public_thread",
    12: "private_thread",
    13: "stage",
    15: "forum",
    16: "media",
}


def slim_channel(channel: Any) -> dict[str, Any] | None:
    if not isinstance(channel, dict):
        return None
    out: dict[str, Any] = {
        "id": channel.get("id"),
        "name": channel.get("name"),
        "type": CHANNEL_TYPES.get(channel.get("type"), str(channel.get("type"))),
    }
    for key in ("parent_id", "topic", "guild_id"):
        if channel.get(key):
            out[key] = channel[key]
    return out


def slim_message(message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return None
    out: dict[str, Any] = {
        "id": message.get("id"),
        "channel_id": message.get("channel_id"),
        "author": slim_user(message.get("author")),
        "content": message.get("content", ""),
        "timestamp": message.get("timestamp"),
    }
    if message.get("edited_timestamp"):
        out["edited_at"] = message["edited_timestamp"]
    attachments = [
        {"filename": a.get("filename"), "url": a.get("url"), "size": a.get("size")}
        for a in message.get("attachments") or []
        if isinstance(a, dict)
    ]
    if attachments:
        out["attachments"] = attachments
    if message.get("embeds"):
        out["embeds"] = len(message["embeds"])
    reference = message.get("message_reference") or {}
    if reference.get("message_id"):
        out["reply_to_message_id"] = reference["message_id"]
    reactions = [
        {"emoji": (r.get("emoji") or {}).get("name"), "count": r.get("count")}
        for r in message.get("reactions") or []
        if isinstance(r, dict)
    ]
    if reactions:
        out["reactions"] = reactions
    if message.get("pinned"):
        out["pinned"] = True
    return out
