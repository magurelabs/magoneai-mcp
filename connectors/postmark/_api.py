"""Postmark API access for the postmark connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Postmark server token arrives as a header on every call and goes
to Postmark in `X-Postmark-Server-Token`. The host is fixed, and every value that
reaches a URL path is checked first, so nothing the caller types can steer a
request to another server.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.postmarkapp.com"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 500

_MESSAGE_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_STREAM_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
# Postmark takes a date, or a date and time with no zone (it reads them as Eastern Time).
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")


def server_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("postmark_server_token") or "").strip()
    if token and not token.isascii():
        raise ValueError("The Postmark server token must be plain ASCII text.")
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Postmark server token. Send it as the X-Postmark-Server-Token header (find it "
            "under your server's API Tokens tab in Postmark)."
        )
    return token


def check_message_id(value: str | None) -> str:
    text = (value or "").strip()
    if not _MESSAGE_ID.match(text):
        raise ValueError("message_id must be a Postmark message id (letters, digits and dashes).")
    return text


def stream_id(value: str | None) -> str:
    text = (value or "").strip()
    if not _STREAM_ID.match(text):
        raise ValueError("message_stream must be a stream id such as outbound or broadcast.")
    return text


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def paging(count: int, offset: int, max_count: int) -> tuple[int, int]:
    """Postmark refuses count + offset above 10,000, so refuse it here with a clear message."""
    within(count, 1, max_count, "count")
    within(offset, 0, 9_999, "offset")
    if count + offset > 10_000:
        raise ValueError("count plus offset can be at most 10,000; narrow the dates instead.")
    return count, offset


def short_text(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"{name} is {len(text):,} characters; the limit is {MAX_TEXT_CHARS}.")
    if any(ord(c) < 32 for c in text):
        raise ValueError(f"{name} cannot contain control characters.")
    return text


def day(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _DATE.match(text):
        raise ValueError(f"{name} must be a date like 2026-01-31.")
    return text


def moment(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not (_DATE.match(text) or _DATE_TIME.match(text)):
        raise ValueError(f"{name} must be 2026-01-31 or 2026-01-31T12:00:00 (Eastern Time).")
    return text


def clip(value: Any) -> Any:
    """Free text from a remote mail server or a sender, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("Message") or body.get("message") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    token = server_token(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean,
                headers={"X-Postmark-Server-Token": token, "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Postmark timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Postmark. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = (
                " Check X-Postmark-Server-Token: it must be a server token, not an account token."
            )
        elif response.status_code == 404:
            hint = " Check the id."
        elif response.status_code == 429:
            hint = " Too many requests; wait a moment."
        raise ValueError(f"Postmark answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Postmark returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Postmark returned an unexpected response.")
    return body
