"""Buttondown API access for the buttondown connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Buttondown API key arrives as a header on every call and goes to
Buttondown as `Authorization: Token <key>`. The host is fixed. Every id, address and
filter that reaches a URL is checked against a strict shape first, and the `next` URL
in a paged answer is never followed: only the next page number is handed back.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.buttondown.com/v1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 500
MAX_LIST = 50

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# One @, a dot in the domain, and none of the characters that would change a URL path.
_EMAIL = re.compile(r"^[^@\s/\\?#%]{1,64}@[^@\s/\\?#%]{1,190}\.[^@\s/\\?#%.]{2,63}$")
_DATE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?)?$"
)
_EVENT = re.compile(r"^[a-z_]{1,40}(?:\.[a-z_]{1,40}){1,3}$")
_COUNTRY = re.compile(r"^[A-Za-z]{2}$")
_DOMAIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("buttondown_api_key") or "").strip()
    if key and not key.isascii():
        raise ValueError("The Buttondown API key must be plain ASCII text.")
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Buttondown API key. Send it as the X-Buttondown-Api-Key header (see "
            "Settings > Programming > API keys in Buttondown)."
        )
    return key


def uuid(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _UUID.match(text):
        raise ValueError(f"{name} must be a Buttondown id (a UUID).")
    return text


def subscriber_ref(value: str | None) -> str:
    """A subscriber id, or an email address; either is safe in a path once checked."""
    text = (value or "").strip()
    if _UUID.match(text) or _EMAIL.match(text):
        return text
    raise ValueError("subscriber must be a subscriber id (a UUID) or an email address.")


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
        raise ValueError(
            f"{name} must be a date like 2026-01-31 or a time like 2026-01-31T00:00:00Z."
        )
    return text


def event_type(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _EVENT.match(text):
        raise ValueError("event_type must look like subscriber.opened or email.sent.")
    return text


def country(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _COUNTRY.match(text):
        raise ValueError("country must be a two-letter country code such as US.")
    return text.upper()


def domain(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _DOMAIN.match(text):
        raise ValueError("domain must be a domain name such as example.com.")
    return text.lower()


def clip(value: Any) -> Any:
    """Free text typed by someone else, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    return value


def bounded(value: Any) -> Any:
    """A list of short strings, bounded in count as well as in length."""
    if isinstance(value, list):
        return [clip(v) for v in value[:MAX_LIST]]
    return clip(value)


def without_query(value: Any) -> Any:
    """A web address without its query string, which can carry tokens."""
    if isinstance(value, str):
        return clip(value.split("?", 1)[0].split("#", 1)[0])
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("detail") or body.get("message") or body.get("code") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    key = api_key(credentials)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean_params,
                headers={"Authorization": f"Token {key}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Buttondown timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Buttondown. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Buttondown-Api-Key: the key may be wrong, or lack access to this."
        elif response.status_code == 404:
            hint = " Check the id."
        elif response.status_code == 429:
            hint = " Rate limited: Buttondown allows 600 requests a minute."
        raise ValueError(f"Buttondown answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Buttondown returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Buttondown returned an unexpected response.")
    return body


def paged(body: dict[str, Any], rows: list[dict[str, Any]], key: str, page: int) -> dict[str, Any]:
    """The rows, the total, and `next_page` when Buttondown says there is one.

    Buttondown's own `next` is a full URL; it is only tested for being present, never used.
    """
    result: dict[str, Any] = {"page": page, key: rows, "count": len(rows)}
    total = body.get("count")
    if isinstance(total, int) and not isinstance(total, bool):
        result["total_count"] = total
    if body.get("next"):
        result["next_page"] = page + 1
    return result
