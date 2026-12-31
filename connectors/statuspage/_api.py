"""Statuspage API access for the statuspage connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Statuspage API key arrives as a header on every call and goes to
Statuspage in the `Authorization: OAuth <key>` header, which is the scheme name Statuspage
documents for its API keys (it is not an OAuth 2.0 token). The host is fixed
(`https://api.statuspage.io/v1`): no caller text ever becomes a host or part of one. Every
id that reaches a URL path is checked first, the key is never put in a URL, and redirects
are never followed.
"""

import re
from datetime import date
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.statuspage.io/v1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_BODY_TEXT = 1000
MAX_LIST = 50

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DAY = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("statuspage_api_key") or "").strip()
    if key and not key.isascii():
        raise ValueError("The Statuspage API key must be plain ASCII text.")
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Statuspage API key. Send it as the X-Statuspage-Api-Key header (find it "
            "under your avatar > API info in the Statuspage management interface)."
        )
    return key


def ident(value: str | None, name: str) -> str:
    text = (value or "").strip() if isinstance(value, str) else ""
    if not _ID.match(text):
        raise ValueError(f"{name} must be the id Statuspage shows, such as gytm4qzbx9t6.")
    return text


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def one_of(value: str | None, allowed: tuple[str, ...], name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if text not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return text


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
    """A calendar day, YYYY-MM-DD, that really exists."""
    text = (value or "").strip()
    if not text:
        return None
    if not _DAY.match(text):
        raise ValueError(f"{name} must be a date such as 2026-12-31.")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} must be a date such as 2026-12-31.") from exc
    return text


def clip(value: Any, limit: int = MAX_FREE_TEXT) -> Any:
    """Free text typed by the account's users, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "..."
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("error") or body.get("message") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | list[Any]:
    """One authenticated GET; returns the decoded JSON (a list or an object)."""
    key = api_key(credentials)
    clean = {
        k: ("true" if v is True else "false" if v is False else v)
        for k, v in (params or {}).items()
        if v is not None and v != ""
    }
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean,
                headers={"Authorization": f"OAuth {key}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Statuspage timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Statuspage. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            f"Statuspage redirected instead of answering (status {response.status_code}); "
            "redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Statuspage-Api-Key: it must be a current API key."
        elif response.status_code == 404:
            hint = " Check the ids: page ids come from list_pages."
        elif response.status_code in (420, 429):
            hint = " Rate limited (1 request a second); wait a moment."
        raise ValueError(f"Statuspage answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Statuspage returned a response that was not JSON.") from exc
    if not isinstance(body, dict | list):
        raise ValueError("Statuspage returned an unexpected response.")
    return body


def rows(body: Any) -> list[dict[str, Any]]:
    """A list answer's rows. A lone object (Statuspage's spec types some lists so) is one row."""
    if isinstance(body, dict) and body.get("id"):
        return [body]
    return [r for r in body if isinstance(r, dict)] if isinstance(body, list) else []


def one(body: Any, what: str) -> dict[str, Any]:
    """A single record, refused when Statuspage sent something else.

    A list means the id named a collection (`unresolved`, `scheduled`, ...) and an object
    with no id is an error body, so neither is passed on as an empty record.
    """
    if isinstance(body, dict) and body.get("id") and not body.get("error"):
        return body
    raise ValueError(f"Statuspage returned no {what} for that id. Check it with the list tools.")


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: row.get(k) for k in fields}
