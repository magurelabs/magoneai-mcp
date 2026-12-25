"""Rollbar API access for the rollbar connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Rollbar access token arrives as a header on every call and goes to
Rollbar in `X-Rollbar-Access-Token`. The host is fixed. Ids and counters reach the URL
only after they have been checked to be digits.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.rollbar.com/api/1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 500

_NUMBER = re.compile(r"^[0-9]{1,18}$")
_LIST = re.compile(r"^[A-Za-z0-9_.,-]{1,200}$")


def access_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("rollbar_access_token") or "").strip()
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Rollbar access token. Send it as the X-Rollbar-Access-Token header (a project "
            "access token with the read scope; an account token also needs project_id)."
        )
    return token


def number(value: str | int | None, name: str) -> str:
    text = str(value if value is not None else "").strip()
    if not _NUMBER.match(text):
        raise ValueError(f"{name} must be a number.")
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


def names(value: str | None, name: str) -> str | None:
    """A comma-separated list of environment names."""
    text = (value or "").strip()
    if not text:
        return None
    if not _LIST.match(text):
        raise ValueError(f"{name} must be names separated by commas, such as production,staging.")
    return text


def clip(value: Any) -> Any:
    """Free text from the monitored application, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("message") or response.text)
    return response.text


async def get(credentials: dict | None, path: str, params: dict[str, Any] | None = None) -> Any:
    """One authenticated GET; returns Rollbar's `result`."""
    token = access_token(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path, params=clean, headers={"X-Rollbar-Access-Token": token}
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Rollbar timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Rollbar. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = (
                " Check X-Rollbar-Access-Token: it needs the read scope, and an account token "
                "needs project_id for project data."
            )
        elif response.status_code == 404:
            hint = " Check the id."
        elif response.status_code == 429:
            wait = response.headers.get("X-Rate-Limit-Remaining-Seconds")
            hint = f" Rate limited; try again in {wait} seconds." if wait else " Rate limited."
        raise ValueError(f"Rollbar answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Rollbar returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Rollbar returned an unexpected response.")
    if body.get("err") not in (0, None):
        text = upstream_error(str(body.get("message") or "error").replace(token, "[redacted]"))
        raise ValueError(f"Rollbar reported an error: {text}.")
    return body.get("result")
