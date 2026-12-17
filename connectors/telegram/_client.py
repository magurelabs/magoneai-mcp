"""Telegram Bot API client: one request helper and the result shapes the tools return.

The Bot API puts the bot token in the URL path (`/bot<token>/<method>`), which
the shared log redaction does not recognise as a secret. So the URL is built in
exactly one place, never logged, and never part of an error: a transport
failure is reported by its class name only, and any echo of the token in a
vendor message is replaced before the message leaves this module.
"""

import logging
import os
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

# httpx logs every request line at INFO ("HTTP Request: POST https://api.
# telegram.org/bot<token>/sendMessage"), and the shared redaction does not know
# the shape of a bot token, so every call would write the caller's token to the
# log. One connector runs per process, so raising httpx's threshold here only
# affects this connector. Its warnings and errors still log.
logging.getLogger("httpx").setLevel(logging.WARNING)

DEFAULT_API_BASE = "https://api.telegram.org"
REQUEST_TIMEOUT_SECONDS = 30.0
# Uploads carry the file in the request body, so they get longer.
UPLOAD_TIMEOUT_SECONDS = 120.0

TOKEN_HEADER = "X-Telegram-Bot-Token"  # noqa: S105 - a header name
CREDENTIAL_HEADERS = [TOKEN_HEADER]


def api_base() -> str:
    """The Bot API base URL; overridable for a self-hosted Bot API server or a test."""
    return os.getenv("TELEGRAM_API_BASE", DEFAULT_API_BASE).rstrip("/")


def bot_token(credentials: dict[str, str]) -> str:
    """The caller's bot token. A ValueError's message reaches the caller."""
    token = (credentials.get("telegram_bot_token") or "").strip()
    if not token:
        raise ValueError(f"No Telegram bot token. Send it as the {TOKEN_HEADER} header.")
    return token


def _hide(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text


async def call(
    credentials: dict[str, str],
    method: str,
    *,
    payload: dict[str, Any] | None = None,
    files: dict[str, tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    """Call one Bot API method.

    Returns `{"result": ...}` on success and `{"error": "..."}` when Telegram or
    the network refused, so the framework reports the call with `isError` and
    the model reads why. `None` values are dropped from the payload, because
    Telegram rejects an explicit null for most optional fields.
    """
    token = bot_token(credentials)
    body = {k: v for k, v in (payload or {}).items() if v is not None}
    url = f"{api_base()}/bot{token}/{method}"
    timeout = UPLOAD_TIMEOUT_SECONDS if files else REQUEST_TIMEOUT_SECONDS
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if files:
                # Multipart form fields must be strings.
                form = {
                    k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in body.items()
                }
                response = await client.post(url, data=form, files=files)
            else:
                response = await client.post(url, json=body)
    except httpx.HTTPError as exc:
        # The exception text can carry the request URL, and the URL carries the token.
        return {"error": f"Could not reach Telegram ({type(exc).__name__}). Try again."}

    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {
            "error": f"Telegram answered {response.status_code} with a body that is not JSON: "
            + upstream_error(_hide(response.text, token), limit=300)
        }
    if data.get("ok"):
        return {"result": data.get("result")}

    code = data.get("error_code", response.status_code)
    description = _hide(str(data.get("description") or "no description"), token)
    message = f"Telegram answered {code}: {upstream_error(description).rstrip('.')}."
    retry_after = (data.get("parameters") or {}).get("retry_after")
    if retry_after:
        message += f" Retry after {retry_after} seconds."
    if code == 401:
        message += " The bot token was rejected; check it with @BotFather."
    return {"error": message, "status": code}


# -- result shapes ------------------------------------------------------------
# The Bot API returns large objects (every message carries the whole chat and
# sender). The tools return the fields an agent acts on, so a result spends
# the model's context on content rather than on repeated metadata.


def slim_user(user: dict[str, Any] | None) -> dict[str, Any] | None:
    if not user:
        return None
    return {
        k: user[k]
        for k in ("id", "is_bot", "first_name", "last_name", "username")
        if user.get(k) is not None
    }


def slim_chat(chat: dict[str, Any] | None) -> dict[str, Any] | None:
    if not chat:
        return None
    return {
        k: chat[k]
        for k in ("id", "type", "title", "username", "first_name", "last_name")
        if chat.get(k) is not None
    }


_MEDIA_KINDS = ("photo", "document", "video", "audio", "voice", "sticker", "animation")


def slim_message(message: dict[str, Any] | None) -> dict[str, Any] | None:
    if not message:
        return None
    out: dict[str, Any] = {
        "message_id": message.get("message_id"),
        "date": message.get("date"),
        "chat": slim_chat(message.get("chat")),
    }
    sender = slim_user(message.get("from"))
    if sender:
        out["from"] = sender
    for key in ("text", "caption", "edit_date"):
        if message.get(key) is not None:
            out[key] = message[key]
    media = [kind for kind in _MEDIA_KINDS if message.get(kind)]
    if media:
        out["media"] = media
    document = message.get("document")
    if document:
        out["file_name"] = document.get("file_name")
    poll = message.get("poll")
    if poll:
        out["poll"] = {
            "id": poll.get("id"),
            "question": poll.get("question"),
            "options": [o.get("text") for o in poll.get("options", [])],
        }
    if message.get("forward_origin"):
        out["forwarded"] = True
    reply = message.get("reply_to_message")
    if reply:
        out["reply_to_message_id"] = reply.get("message_id")
    return out
