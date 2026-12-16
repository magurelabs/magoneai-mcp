"""SendGrid access for the SendGrid connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.
"""

from typing import Any
from urllib.parse import parse_qsl, quote, urlparse

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.sendgrid.com/v3"
TIMEOUT = 30.0
MAX_CURSOR_CHARS = 500


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("sendgrid_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No SendGrid API key. Send it as the X-Sendgrid-Api-Key header "
            "(create one under Settings > API Keys in SendGrid)."
        )
    return key


def path_segment(value: str | None, what: str) -> str:
    """An id as exactly one URL path segment.

    Percent-encoding leaves `.` and `..` alone and an HTTP client then
    collapses them, so those and an empty id are refused.
    """
    text = (value or "").strip()
    if not text or text in (".", ".."):
        raise ValueError(f"{what} is missing or not a valid id. Get one from the list tools.")
    return quote(text, safe="")


def page_token(data: dict[str, Any]) -> str | None:
    """The page token for the page after this one, from the `_metadata.next` link."""
    meta = data.get("_metadata")
    link = meta.get("next") if isinstance(meta, dict) else None
    if not isinstance(link, str):
        return None
    return dict(parse_qsl(urlparse(link).query)).get("page_token")


def clean_cursor(cursor: str | None) -> str | None:
    """A page token from a previous call, or ValueError if it cannot be one."""
    if not cursor:
        return None
    if len(cursor) > MAX_CURSOR_CHARS or not cursor.isprintable() or cursor != cursor.strip():
        raise ValueError("cursor is not valid. Use the next_cursor from the previous call.")
    return cursor


def _message(response: httpx.Response) -> str:
    """The reason SendGrid gave, whatever shape the error body has."""
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, list):
            parts = [
                str(e.get("message")) for e in errors if isinstance(e, dict) and e.get("message")
            ]
            if parts:
                return "; ".join(parts)
        if isinstance(body.get("error"), str):
            return body["error"]
    return response.text


async def request(
    credentials: dict | None,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], httpx.Headers]:
    """One authenticated call. Returns the JSON body (empty when there is none) and headers."""
    key = api_key(credentials)
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.request(
                method,
                path,
                headers={"Authorization": f"Bearer {key}"},
                json=json,
                params=params,
            )
    except httpx.TimeoutException as exc:
        raise ValueError("SendGrid timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach SendGrid. Try again.") from exc
    if response.status_code == 429:
        raise ValueError("SendGrid is rate limiting this key. Wait a moment and try again.")
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly, so it is removed whatever the text around it looks like.
        reason = _message(response).replace(key, "[redacted]")
        raise ValueError(f"SendGrid answered {response.status_code}: {upstream_error(reason)}")
    if not response.content:
        return {}, response.headers
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("SendGrid returned a response that was not JSON.") from exc
    # Some endpoints (stats, suppressions) answer with a bare list.
    return (body if isinstance(body, dict) else {"items": body}), response.headers
