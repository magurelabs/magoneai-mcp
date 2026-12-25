"""Paddle Billing API access for the paddle connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Paddle API key arrives as a header on every call and goes to Paddle
as a bearer token. Paddle keeps live and sandbox on two hosts and a key only works on
its own, so the host comes from a fixed two-entry table chosen by a two-value
`environment` argument; no caller text ever becomes a host. Every id that reaches a
URL path or a query is checked against Paddle's id shape first.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

HOSTS = {"live": "https://api.paddle.com", "sandbox": "https://sandbox-api.paddle.com"}
TIMEOUT = 30.0
MAX_TEXT_CHARS = 100
DROPPED_KEYS = frozenset({"custom_data", "import_meta", "management_urls"})

# Paddle ids are a short prefix, an underscore and 26 lowercase letters and digits.
_ID = re.compile(r"^[a-z]{2,10}_[a-z0-9]{26}$")
_MOMENT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("paddle_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Paddle API key. Send it as the X-Paddle-Api-Key header (create one under "
            "Paddle > Developer tools > Authentication, with read permissions only)."
        )
    return key


def host(environment: str) -> str:
    try:
        return HOSTS[environment]
    except (KeyError, TypeError):
        raise ValueError("environment must be live or sandbox.") from None


def paddle_id(value: str | None, prefix: str, name: str) -> str:
    """A Paddle id of one kind, such as `ctm_` for a customer."""
    text = (value or "").strip()
    if not text.startswith(prefix + "_") or not _ID.match(text):
        raise ValueError(f"{name} must be a Paddle id starting with {prefix}_.")
    return text


def cursor(value: str | None) -> str | None:
    """`after` is the id of the last row of the previous page, whatever kind of row it is."""
    text = (value or "").strip()
    if not text:
        return None
    if not _ID.match(text):
        raise ValueError("after must be the next_after value from the previous page.")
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


def short_text(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"{name} is {len(text):,} characters; the limit is {MAX_TEXT_CHARS}.")
    if any(ord(c) < 32 for c in text):
        raise ValueError(f"{name} cannot contain control characters.")
    return text


def moment(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _MOMENT.match(text):
        raise ValueError(f"{name} must be a UTC time like 2026-01-31T00:00:00Z.")
    return text


def clean(value: Any) -> Any:
    """Drop what a caller must not get: free-form custom data and signed management links."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k not in DROPPED_KEYS}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("detail") or error.get("code") or response.text)
    return response.text


async def get(
    credentials: dict | None,
    environment: str,
    path: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    key = api_key(credentials)
    base = host(environment)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=base, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean_params,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Accept": "application/json",
                    "Paddle-Version": "1",
                },
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Paddle timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Paddle. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = (
                " Check X-Paddle-Api-Key: it needs read permission for this, and a sandbox key "
                "only works with environment sandbox."
            )
        elif response.status_code == 404:
            hint = " Check the id."
        elif response.status_code == 429:
            hint = " Too many requests: Paddle allows 240 a minute per IP address."
        raise ValueError(f"Paddle answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Paddle returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Paddle returned an unexpected response.")
    return body


def page(body: dict[str, Any], rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    """The rows, and `next_after` when Paddle says there are more.

    Paddle's `meta.pagination.next` is a full URL; it is never followed. The id of the last
    row is the cursor, and it is checked again when it comes back as `after`.
    """
    meta = body.get("meta")
    pagination = meta.get("pagination") if isinstance(meta, dict) else None
    result: dict[str, Any] = {key: rows, "count": len(rows)}
    if isinstance(pagination, dict) and pagination.get("has_more") is True and rows:
        last = rows[-1].get("id")
        if isinstance(last, str) and _ID.match(last):
            result["next_after"] = last
    return result
