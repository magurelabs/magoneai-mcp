"""Hetzner Cloud API access for the hetzner_cloud connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Hetzner Cloud project API token arrives as a header on every call and
goes to Hetzner as a bearer token. The host is fixed (`https://api.hetzner.cloud/v1`).
Every id that reaches a URL path is checked to be a number first, and Hetzner's own
paging is by page number, so no URL from a response is ever followed.
"""

import re
from datetime import UTC, datetime
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.hetzner.cloud/v1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_LIST = 50

_NUMBER = re.compile(r"^[0-9]{1,18}$")
# Hetzner's label selector language: keys, values, ==, !=, !, in (a,b), notin (a,b), commas.
_SELECTOR = re.compile(r"^[A-Za-z0-9_.,=!()/ -]{1,200}$")
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$")


def api_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("hetzner_cloud_token") or "").strip()
    if token and not token.isascii():
        raise ValueError("The Hetzner Cloud API token must be plain ASCII text.")
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Hetzner Cloud API token. Send it as the X-Hetzner-Cloud-Token header (create a "
            "read-only token under the project's Security > API tokens)."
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


def selector(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _SELECTOR.match(text):
        raise ValueError(
            "label_selector must be a Hetzner label selector such as env=prod or "
            "env in (prod,staging)."
        )
    return text


def rfc3339(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _RFC3339.match(text):
        raise ValueError(f"{name} must be a UTC or offset time like 2026-01-31T00:00:00Z.")
    return text


def clip(value: Any) -> Any:
    """Free text typed by the project's users, cut to a length a model can read."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    return value


def labels(value: Any) -> dict[str, Any]:
    """A resource's labels, bounded in count as well as in length."""
    if not isinstance(value, dict):
        return {}
    return {clip(str(k)): clip(v) for k, v in list(value.items())[:MAX_LIST]}


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or response.text)
    return response.text


def _reset(response: httpx.Response) -> str:
    """When the limit recovers, as a UTC time (Hetzner sends a Unix timestamp)."""
    raw = response.headers.get("RateLimit-Reset", "")
    if not raw.isdigit() or len(raw) > 11:
        return ""
    when = datetime.fromtimestamp(int(raw), tz=UTC)
    return f" It resets at {when:%Y-%m-%d %H:%M:%S} UTC."


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    token = api_token(credentials)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean_params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Hetzner Cloud timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Hetzner Cloud. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            f"Hetzner Cloud redirected instead of answering (status {response.status_code}); "
            "redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Hetzner-Cloud-Token: it is per project, and may lack access."
        elif response.status_code == 404:
            hint = " Check the id: resources belong to the project the token was made in."
        elif response.status_code == 410:
            hint = " Hetzner has retired this endpoint."
        elif response.status_code == 429:
            hint = f" Rate limited (3600 requests an hour per project).{_reset(response)}"
        raise ValueError(f"Hetzner Cloud answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Hetzner Cloud returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Hetzner Cloud returned an unexpected response.")
    return body


def listing(body: dict[str, Any], key: str, mapped: list[dict[str, Any]]) -> dict[str, Any]:
    """The rows, the page numbers Hetzner reports, and `next_page` when there is one."""
    meta = body.get("meta")
    pagination = meta.get("pagination") if isinstance(meta, dict) else None
    result: dict[str, Any] = {key: mapped, "count": len(mapped)}
    if isinstance(pagination, dict):
        for name in ("page", "per_page", "last_page", "total_entries"):
            value = pagination.get(name)
            if isinstance(value, int) and not isinstance(value, bool):
                result[name] = value
        nxt = pagination.get("next_page")
        if isinstance(nxt, int) and not isinstance(nxt, bool):
            result["next_page"] = nxt
    return result


def rows(body: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = body.get(key)
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: row.get(k) for k in fields}
