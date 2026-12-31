"""Healthchecks.io API access for the healthchecks connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own project API key arrives as a header on every call and goes to
Healthchecks.io in the `X-Api-Key` header. The host is fixed
(`https://healthchecks.io/api/v3`): no caller text ever becomes a host or part of one.
Every identifier that reaches a URL path is checked first, the key is never put in a URL
or a body, and redirects are never followed.

Only a read-only key is accepted. A read-write key makes Healthchecks.io return each
check's UUID and ping URL, and anyone holding a ping URL can report a check as healthy, so
a response that carries one is refused instead of passed on.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://healthchecks.io/api/v3"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_LIST = 50
MAX_UNIX = 4_102_444_800

_KEY = re.compile(r"^[A-Za-z0-9]{8,64}$")
_UUID_NO_DASHES = re.compile(r"^[0-9a-fA-F]{32}$")
_TAG = re.compile(r"^[^\s,&#?/\\\x00-\x1f]{1,100}$")
# Fields that only a read-write key returns, and that give write access to a check.
_WRITE_ONLY = ("uuid", "ping_url", "update_url", "pause_url", "resume_url")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("healthchecks_api_key") or "").strip()
    if key and not key.isascii():
        raise ValueError("The Healthchecks.io API key must be plain ASCII text.")
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Healthchecks.io API key. Send it as the X-Healthchecks-Api-Key header (create "
            "a read-only API key in the project's Settings)."
        )
    return key


def check_key(value: str | None) -> str:
    text = (value or "").strip() if isinstance(value, str) else ""
    if not _KEY.match(text) or _UUID_NO_DASHES.match(text):
        raise ValueError("check must be the unique_key that list_checks shows for a check.")
    return text


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def unix(value: int | None, name: str) -> int | None:
    if value is None:
        return None
    return within(value, 0, MAX_UNIX, name)


def tag(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _TAG.match(text):
        raise ValueError("tag must be one tag name with no spaces or commas.")
    return text


def slug(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not re.match(r"^[A-Za-z0-9_-]{1,100}$", text):
        raise ValueError("slug must be letters, digits, - or _ only.")
    return text


def clip(value: Any) -> Any:
    """Free text typed by the project's users, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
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
    credentials: dict | None, path: str, params: list[tuple[str, Any]] | None = None
) -> dict[str, Any] | list[Any]:
    """One authenticated GET; returns the decoded JSON."""
    key = api_key(credentials)
    clean = [(k, v) for k, v in (params or []) if v is not None and v != ""]
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path, params=clean, headers={"X-Api-Key": key, "Accept": "application/json"}
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Healthchecks.io timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Healthchecks.io. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            f"Healthchecks.io redirected instead of answering (status {response.status_code}); "
            "redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = (
                " Check X-Healthchecks-Api-Key: it must be a current read-only API key "
                "for the project."
            )
        elif response.status_code == 404:
            hint = " Check the check: use the unique_key that list_checks shows."
        elif response.status_code == 429:
            hint = " Rate limited; wait a moment."
        raise ValueError(f"Healthchecks.io answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Healthchecks.io returned a response that was not JSON.") from exc
    if not isinstance(body, dict | list):
        raise ValueError("Healthchecks.io returned an unexpected response.")
    return body


def refuse_write_key(row: Any) -> None:
    """Refuse a check that carries a field only a read-write key is given."""
    if isinstance(row, dict) and any(f in row for f in _WRITE_ONLY):
        raise ValueError(
            "This is a read-write API key, and Healthchecks.io returns each check's ping URL "
            "to it. Create a read-only key in the project's Settings and send that instead."
        )


def rows(body: Any, key: str) -> list[dict[str, Any]]:
    value = body.get(key) if isinstance(body, dict) else None
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: row.get(k) for k in fields}
