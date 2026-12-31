"""Mailgun API access for the mailgun connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Mailgun private API key arrives as a header on every call and goes
to Mailgun as HTTP basic auth (user `api`). Mailgun runs two regions, so the host is
chosen from a fixed table by a two-value region argument; no caller text ever becomes
a host. A domain name reaches the URL path only after it has been checked and
percent-encoded.
"""

import re
from email.utils import formatdate
from typing import Any
from urllib.parse import quote

import httpx

from magone_mcp_core.redact import upstream_error

HOSTS = {"us": "https://api.mailgun.net", "eu": "https://api.eu.mailgun.net"}
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 500
MAX_TOKEN = 2000

_DOMAIN = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("mailgun_api_key") or "").strip()
    if key and not key.isascii():
        raise ValueError("The Mailgun API key must be plain ASCII text.")
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Mailgun API key. Send it as the X-Mailgun-Api-Key header (the private API key "
            "from Settings > API Security in Mailgun)."
        )
    return key


def host(region: str) -> str:
    try:
        return HOSTS[region]
    except (KeyError, TypeError):
        raise ValueError("region must be us or eu.") from None


def domain_name(value: str | None) -> str:
    """A sending domain such as mg.example.com, safe to put in a URL path."""
    text = (value or "").strip()
    if len(text) > 253 or not _DOMAIN.match(text):
        raise ValueError("domain must be a sending domain name such as mg.example.com.")
    return quote(text, safe="")


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def short_text(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"{name} is {len(text):,} characters; the limit is {MAX_TEXT_CHARS}.")
    if any(ord(c) < 32 for c in text):
        raise ValueError(f"{name} cannot contain control characters.")
    return text


def epoch(value: int | None, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 4_102_444_800:
        raise ValueError(f"{name} must be a Unix time in seconds.")
    return value


def rfc2822(seconds: int) -> str:
    """Unix seconds as the RFC 2822 text the Logs API takes, always in UTC."""
    return formatdate(seconds, usegmt=False)


def duration_text(seconds: int) -> str:
    """A span as the Logs API's duration text: whole days when exact, else whole hours.

    Mailgun's duration units are h, d and m, and m means month, not minutes, so nothing
    finer than an hour is ever sent. Hours round up, so the window never starts later
    than asked.
    """
    seconds = max(int(seconds), 3600)
    if seconds % 86400 == 0:
        return f"{seconds // 86400}d"
    return f"{-(-seconds // 3600)}h"


def check_token(value: str | None) -> str | None:
    """An opaque paging token from an earlier answer: passed back, never interpreted."""
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_TOKEN or not text.isascii() or not text.isprintable() or " " in text:
        raise ValueError("page_token must be the next_page_token from the previous answer.")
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
        return str(body.get("message") or body.get("Message") or response.text)
    return response.text


async def _call(
    credentials: dict | None,
    region: str,
    method: str,
    path: str,
    params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key = api_key(credentials)
    base = host(region)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=base, timeout=TIMEOUT) as client:
            response = await client.request(
                method, path, params=clean, json=payload, auth=("api", key)
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Mailgun timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Mailgun. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = (
                " Check X-Mailgun-Api-Key (the private key), and that region matches where the "
                "account lives."
            )
        elif response.status_code == 404:
            hint = " Check the domain, and the region."
        elif response.status_code == 429:
            hint = " Too many requests; wait a moment."
        raise ValueError(f"Mailgun answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Mailgun returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Mailgun returned an unexpected response.")
    return body


async def get(
    credentials: dict | None,
    region: str,
    path: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    return await _call(credentials, region, "GET", path, params=params)


async def query(
    credentials: dict | None,
    region: str,
    path: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """One authenticated POST that only reads: the Logs API takes its query as a body."""
    return await _call(credentials, region, "POST", path, payload=payload)
