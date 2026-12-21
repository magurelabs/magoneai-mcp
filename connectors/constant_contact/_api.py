"""Constant Contact v3 API access for the Constant Contact connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own OAuth access token arrives as a header on every call and goes
to `https://api.cc.email/v3` as a bearer token. The host is fixed; no part of it
comes from the caller. Paging uses the `cursor` Constant Contact puts in a
response's `next` link: only that value is carried, never the link itself, so a
link cannot steer a request elsewhere.
"""

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.cc.email/v3"
TIMEOUT = 30.0
MAX_TOKEN_CHARS = 400

_UUID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?)?$")
_CURSOR_NAMES = ("cursor", "next")
_CURSOR_VALUE = re.compile(r"^[A-Za-z0-9_=+/.%-]{1,400}$")  # up to MAX_TOKEN_CHARS


def access_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("constant_contact_access_token") or "").strip()
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Constant Contact token. Send an OAuth access token as the "
            "X-Constant-Contact-Access-Token header."
        )
    return token


def uuid(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _UUID.match(text):
        raise ValueError(f"{name} must be an id like 3fa85f64-5717-4562-b3fc-2c963f66afa6.")
    return text.lower()


def uuids(values: list[str] | None, name: str, limit: int) -> str | None:
    if not values:
        return None
    if len(values) > limit:
        raise ValueError(f"At most {limit} {name} at a time.")
    return ",".join(uuid(v, name) for v in values)


def when(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _DATE.match(text):
        raise ValueError(f"{name} must be a date or time like 2026-01-31 or 2026-01-31T00:00:00Z.")
    try:
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} is not a real date.") from exc
    return text


def choices(values: list[str] | None, allowed: tuple[str, ...], name: str) -> str | None:
    if not values:
        return None
    bad = [v for v in values if v not in allowed]
    if bad:
        raise ValueError(f"{name} must be from: {', '.join(allowed)}.")
    return ",".join(dict.fromkeys(values))


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def read_cursor(cursor: str | None) -> dict[str, str]:
    """Query parameters for a cursor from an earlier call, or ValueError."""
    if not cursor:
        return {}
    name, _, value = cursor.partition(":")
    if name not in _CURSOR_NAMES or not _CURSOR_VALUE.match(value):
        raise ValueError("cursor is not valid. Use the next_cursor from the last call.")
    return {name: value}


def next_cursor(body: dict[str, Any]) -> str | None:
    """The cursor in a response's `next` link, as `name:value`, or None on the last page."""
    href = (((body.get("_links") or {}).get("next") or {}).get("href")) or ""
    query = parse_qs(urlsplit(href).query)
    for name in _CURSOR_NAMES:
        if query.get(name):
            return f"{name}:{query[name][0]}"
    return None


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    items = body if isinstance(body, list) else [body]
    for item in items:
        if isinstance(item, dict):
            text = item.get("error_message") or item.get("message") or item.get("error_description")
            if text:
                return str(text)
    return response.text


async def get(credentials: dict | None, path: str, params: dict[str, Any]) -> dict[str, Any]:
    """One authenticated GET on a fixed Constant Contact path."""
    token = access_token(credentials)
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path, params=clean, headers={"Authorization": f"Bearer {token}"}
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Constant Contact timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Constant Contact. Try again.") from exc
    if response.is_error:
        # The caller's own token is known exactly, so it is removed whatever surrounds it.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = (
                " The access token is expired or invalid; they last about 24 hours. Get a new one."
            )
        elif response.status_code == 429:
            hint = " Too many requests. Wait a moment."
        raise ValueError(f"Constant Contact answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Constant Contact returned a response that was not JSON.") from exc
    return body if isinstance(body, dict) else {}
