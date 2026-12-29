"""Recruitee API access for the recruitee connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own personal API token arrives as a header on every call and goes
to Recruitee as a bearer token. The host is fixed. The company id goes in the URL
path only, after it has been checked to be digits, so it cannot steer a request
to another server.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.recruitee.com"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_NOTE_CHARS = 500

_COMPANY_ID = re.compile(r"^[0-9]{1,12}$")
_RECORD_ID = re.compile(r"^[0-9]{1,18}$")


def api_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("recruitee_api_token") or "").strip()
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Recruitee API token. Send it as the X-Recruitee-Api-Token header (create a "
            "personal token under Settings > Apps and plugins > Personal API tokens)."
        )
    return token


def company_id(value: str | int | None) -> str:
    """The numeric company id, the one shown on the API tokens page."""
    text = str(value if value is not None else "").strip()
    if not _COMPANY_ID.match(text):
        raise ValueError("company_id must be the number shown on Recruitee's API tokens page.")
    return text


def record_id(value: str | int | None, name: str) -> str:
    text = str(value if value is not None else "").strip()
    if not _RECORD_ID.match(text):
        raise ValueError(f"{name} must be a number.")
    return text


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
    return text


def clip(value: Any) -> Any:
    """Free text a person typed, cut to a sane length for a model to read."""
    if isinstance(value, str) and len(value) > MAX_NOTE_CHARS:
        return value[:MAX_NOTE_CHARS] + "..."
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
    credentials: dict | None, company: str, path: str, params: dict[str, Any] | None = None
) -> Any:
    """One authenticated GET on `/c/{company}{path}`; returns the decoded JSON."""
    token = api_token(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                f"/c/{company}{path}",
                params=clean,
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Recruitee timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Recruitee. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = " Check X-Recruitee-Api-Token, and that it belongs to this company_id."
        elif response.status_code == 403:
            hint = " The token's user may not have permission for this."
        elif response.status_code == 404:
            hint = " Check company_id and the id."
        elif response.status_code == 429:
            hint = " Too many requests: Recruitee allows 1,000 a minute per token."
        raise ValueError(f"Recruitee answered {response.status_code}: {text}.{hint}")
    try:
        return response.json()
    except ValueError as exc:
        raise ValueError("Recruitee returned a response that was not JSON.") from exc
