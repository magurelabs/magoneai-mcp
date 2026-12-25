"""Mailjet API access for the mailjet connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Mailjet API key and secret key arrive as headers on every call and go to
Mailjet as HTTP Basic credentials. The host is fixed (`https://api.mailjet.com`). Every id
and time that reaches a query is checked against a strict shape first.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.mailjet.com"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 500

_NUMBER = re.compile(r"^[0-9]{1,18}$")
_NUMBERS = re.compile(r"^[0-9]{1,18}(?:,[0-9]{1,18}){0,9}$")
_TIME = re.compile(r"^(?:[0-9]{9,11}|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})?)$")
_WORD = re.compile(r"^[A-Za-z]{1,30}$")


def credentials_pair(credentials: dict | None) -> tuple[str, str]:
    creds = credentials or {}
    key = (creds.get("mailjet_api_key") or "").strip()
    secret = (creds.get("mailjet_api_secret") or "").strip()
    if not key or not secret:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Mailjet credentials. Send the API key as the X-Mailjet-Api-Key header and the "
            "secret key as the X-Mailjet-Api-Secret header (Account settings > API key "
            "management)."
        )
    if not (key.isascii() and secret.isascii()):
        raise ValueError("The Mailjet API key and secret key must be plain ASCII text.")
    if ":" in key:
        raise ValueError("The Mailjet API key cannot contain a colon.")
    return key, secret


def number(value: str | int | None, name: str) -> str:
    text = str(value if value is not None else "").strip()
    if not _NUMBER.match(text):
        raise ValueError(f"{name} must be a number.")
    return text


def numbers(value: str | None, name: str) -> str | None:
    text = (value or "").strip().replace(" ", "")
    if not text:
        return None
    if not _NUMBERS.match(text):
        raise ValueError(f"{name} must be up to 10 numbers separated by commas.")
    return text


def timestamp(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _TIME.match(text):
        raise ValueError(
            f"{name} must be a Unix timestamp like 1767225600 or a time like 2026-01-31T00:00:00."
        )
    return text


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def one_of(value: str | None, allowed: tuple[str, ...], name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if text not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return text


def word(value: str | None, name: str) -> str | None:
    """A short plain word such as a status, where the vendor's list is not published."""
    text = (value or "").strip()
    if not text:
        return None
    if not _WORD.match(text):
        raise ValueError(f"{name} must be a single word of letters.")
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


def clip(value: Any) -> Any:
    """Free text typed by someone else, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("ErrorMessage") or body.get("ErrorInfo") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    key, secret = credentials_pair(credentials)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean_params,
                auth=(key, secret),
                headers={"Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Mailjet timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Mailjet. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key and
        # secret are known exactly, so both are removed whatever surrounds them.
        text = _message(response).replace(secret, "[redacted]").replace(key, "[redacted]")
        text = upstream_error(text)
        hint = ""
        if response.status_code in (401, 403):
            hint = (
                " Check X-Mailjet-Api-Key and X-Mailjet-Api-Secret: they must be a matching pair."
            )
        elif response.status_code == 404:
            hint = " Check the id."
        elif response.status_code == 429:
            hint = " Rate limited; try again shortly."
        raise ValueError(f"Mailjet answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Mailjet returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Mailjet returned an unexpected response.")
    return body


def rows(body: dict[str, Any]) -> list[dict[str, Any]]:
    data = body.get("Data")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def listing(
    body: dict[str, Any], mapped: list[dict[str, Any]], key: str, limit: int, offset: int
) -> dict[str, Any]:
    """The rows, and `next_offset` when the page came back full.

    Mailjet's `Total` is only the size of this page unless a count is asked for, so a full
    page is the sign that there may be more.
    """
    result: dict[str, Any] = {key: mapped, "count": len(mapped), "offset": offset}
    if len(rows(body)) >= limit:
        result["next_offset"] = offset + limit
    return result
