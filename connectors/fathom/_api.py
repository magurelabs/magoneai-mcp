"""Fathom Analytics API access for the fathom connector.

Vendored per connector rather than shared from one place: this repository publishes each
connector as an independent package, and a connector must not import a sibling.

The caller's own Fathom API token arrives as a header on every call and goes to Fathom as
a bearer token. The host is fixed (`https://api.fathom.ai` is a different company; this is
`https://api.usefathom.com/v1`). Redirects are never followed: Fathom answers a request
it does not like with a redirect to its login page, which is reported as a plain error.
Paging uses Fathom's own cursors; no URL from a response is ever followed.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.usefathom.com/v1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300

_SITE_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}:\d{2})?$")


def api_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("fathom_api_token") or "").strip()
    if token and not token.isascii():
        raise ValueError("The Fathom API token must be plain ASCII text.")
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Fathom API token. Send it as the X-Fathom-Api-Token header (create one at "
            "app.usefathom.com/api with read access to the sites you need)."
        )
    return token


def check_site_id(value: str | None, name: str = "site_id") -> str:
    text = (value or "").strip()
    if not _SITE_ID.match(text):
        raise ValueError(f"{name} must be a Fathom site id such as CDBUGS (letters and digits).")
    return text


def uuid(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _UUID.match(text):
        raise ValueError(f"{name} must be an id like ddc9cdff-ab83-41fa-96c6-dfb276a862e7.")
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


def when(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _DATE.match(text):
        raise ValueError(f"{name} must look like 2026-01-31 or 2026-01-31 15:30:00.")
    return text


def clip(value: Any) -> Any:
    """Free text from visitors' browsers (paths, referrers, tags), cut to a readable length."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    return value


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or response.text)
        if isinstance(error, str):
            return error
        if body.get("message"):
            return str(body["message"])
        if isinstance(body.get("errors"), dict):
            return "; ".join(f"{k}: {v}" for k, v in list(body["errors"].items())[:5])
    return response.text


async def get(credentials: dict | None, path: str, params: dict[str, Any] | None = None) -> Any:
    """One authenticated GET; returns the decoded JSON (an object, or a list for reports)."""
    token = api_token(credentials)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(
            base_url=API_BASE, timeout=TIMEOUT, follow_redirects=False
        ) as client:
            response = await client.get(
                path,
                params=clean_params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Fathom timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Fathom. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            "Fathom redirected instead of answering. Check X-Fathom-Api-Token: it must be an API "
            "token from app.usefathom.com/api."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = " Check X-Fathom-Api-Token."
        elif response.status_code == 403:
            hint = " The token may lack read access to this site."
        elif response.status_code == 404:
            hint = " Check the id: it must belong to this account."
        elif response.status_code == 429:
            wait = response.headers.get("Retry-After")
            hint = f" Rate limited; retry after {wait} seconds." if wait else " Rate limited."
        raise ValueError(f"Fathom answered {response.status_code}: {text}.{hint}")
    try:
        return response.json()
    except ValueError as exc:
        raise ValueError("Fathom returned a response that was not JSON.") from exc


def obj(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("Fathom returned an unexpected response.")
    return body


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: clip(row.get(k)) for k in fields}


def listing(body: Any, mapped: list[dict[str, Any]]) -> dict[str, Any]:
    """The rows plus `has_more`; the caller passes the last row's id as the next cursor."""
    result: dict[str, Any] = {"data": mapped, "count": len(mapped)}
    has_more = isinstance(body, dict) and body.get("has_more") is True
    result["has_more"] = has_more
    return result


def data_rows(body: Any) -> list[dict[str, Any]]:
    value = body.get("data") if isinstance(body, dict) else None
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []
