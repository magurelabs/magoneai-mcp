"""Clockify API access for the clockify connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own API key arrives as a header on every call and goes to Clockify
in its `X-Api-Key` header. Which Clockify host a call goes to is chosen from the
fixed list below by a `region` argument; it is never read from a header or built
from caller text, so a caller cannot point this connector at another server.
"""

import re
from datetime import datetime
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

# Clockify keeps a workspace's data in one region. The global host works for any
# workspace that has not turned on regional data; the others serve the ones that have.
HOSTS = {
    "global": "https://api.clockify.me/api/v1",
    "eu": "https://euc1.clockify.me/api/v1",
    "us": "https://use2.clockify.me/api/v1",
    "uk": "https://euw2.clockify.me/api/v1",
    "au": "https://apse2.clockify.me/api/v1",
}
TIMEOUT = 30.0
MAX_PAGE_SIZE = 200
MAX_TEXT_CHARS = 200

_ID = re.compile(r"^[0-9a-f]{24}$")
# Clockify documents one form, in UTC: 2026-01-31T00:00:00Z.
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
MAX_NOTE_CHARS = 500


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("clockify_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Clockify API key. Send it as the X-Clockify-Api-Key header (generate one under "
            "Profile settings > Preferences > Advanced in Clockify)."
        )
    return key


def region_host(region: str) -> str:
    if region not in HOSTS:
        raise ValueError(f"region must be one of: {', '.join(HOSTS)}.")
    return HOSTS[region]


def clockify_id(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _ID.match(text):
        raise ValueError(f"{name} is not a Clockify id (24 lowercase letters a-f and digits).")
    return text


def timestamp(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _RFC3339.match(text):
        raise ValueError(f"{name} must be a time like 2026-01-31T00:00:00Z.")
    try:
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"{name} is not a real time. Use a form like 2026-01-31T00:00:00Z."
        ) from exc
    return text


def is_later(first: str, second: str) -> bool:
    """True when the time `first` is after `second`."""
    return datetime.fromisoformat(first) > datetime.fromisoformat(second)


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def clip(value: Any) -> Any:
    """Free text a person typed, cut to a sane length for a model to read."""
    if isinstance(value, str) and len(value) > MAX_NOTE_CHARS:
        return value[:MAX_NOTE_CHARS] + "..."
    return value


def short_text(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"{name} is {len(text):,} characters; the limit is {MAX_TEXT_CHARS}.")
    return text


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("message") or body.get("error") or response.text)
    return response.text


async def get(
    credentials: dict | None, region: str, path: str, params: dict[str, Any]
) -> tuple[Any, bool | None]:
    """One authenticated GET. Returns (body, is_last_page); the second is None when unknown."""
    key = api_key(credentials)
    base = region_host(region)
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=base, timeout=TIMEOUT) as client:
            response = await client.get(path, params=clean, headers={"X-Api-Key": key})
    except httpx.TimeoutException as exc:
        raise ValueError("Clockify timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Clockify. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = " Check X-Clockify-Api-Key."
        elif response.status_code == 403:
            hint = (
                " The key's user may lack access to that workspace, or the workspace may be "
                "in another region: try the region argument."
            )
        elif response.status_code == 429:
            hint = " Too many requests: the free plan allows 30 an hour, paid plans 20 a second."
        raise ValueError(f"Clockify answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Clockify returned a response that was not JSON.") from exc
    last = response.headers.get("Last-Page")
    return body, (last.lower() == "true" if last is not None else None)
