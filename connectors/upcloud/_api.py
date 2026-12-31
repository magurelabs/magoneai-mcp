"""UpCloud API access for the upcloud connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own UpCloud API token arrives as a header on every call and goes to UpCloud
as a bearer token. The host is fixed (`https://api.upcloud.com/1.3`): no caller text ever
becomes a host or part of one. Every id that reaches a URL path is checked to be a UUID
first, and redirects are never followed.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.upcloud.com/1.3"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_LIST = 50

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_LABEL = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,128}(?:=[A-Za-z0-9_.:/@+ -]{1,128})?$")
_TAGS = re.compile(r"^[A-Za-z0-9_.:+ -]{1,60}(?:[,:][A-Za-z0-9_.:+ -]{1,60}){0,9}$")


def api_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("upcloud_api_token") or "").strip()
    if token and not token.isascii():
        raise ValueError("The UpCloud API token must be plain ASCII text.")
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No UpCloud API token. Send it as the X-Upcloud-Api-Token header (create one in "
            "the UpCloud control panel under Account > API tokens, with read-only access)."
        )
    return token


def uuid(value: str | None, name: str) -> str:
    text = (value or "").strip() if isinstance(value, str) else ""
    if not _UUID.match(text):
        raise ValueError(f"{name} must be a UUID such as 00a47181-df7b-42c2-a6cc-107c9603e1e8.")
    return text.lower()


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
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


def label(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _LABEL.match(text):
        raise ValueError("label must be a label key such as env or a pair such as env=prod.")
    return text


def tag_filter(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _TAGS.match(text):
        raise ValueError("tag must be tag names joined by , (any) or : (all), such as web,db.")
    return text


def clip(value: Any) -> Any:
    """Free text typed by the account's users, cut to a length a model can read."""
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
            return str(error.get("error_message") or error.get("error_code") or response.text)
        return str(body.get("detail") or body.get("title") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | list[Any]:
    """One authenticated GET; returns the decoded JSON (UpCloud lists some resources bare)."""
    token = api_token(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("UpCloud timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach UpCloud. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            f"UpCloud redirected instead of answering (status {response.status_code}); "
            "redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Upcloud-Api-Token: it must be a current API token with access."
        elif response.status_code == 404:
            hint = " Check the id: resources belong to the account the token was made in."
        elif response.status_code == 429:
            hint = " Rate limited; wait a moment."
        raise ValueError(f"UpCloud answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("UpCloud returned a response that was not JSON.") from exc
    if not isinstance(body, dict | list):
        raise ValueError("UpCloud returned an unexpected response.")
    return body


def unwrap(body: Any, outer: str, inner: str) -> list[dict[str, Any]]:
    """UpCloud nests most lists, as {"servers": {"server": [...]}}; some come bare."""
    if isinstance(body, list):
        return [r for r in body if isinstance(r, dict)]
    value = body.get(outer) if isinstance(body, dict) else None
    if isinstance(value, dict):
        value = value.get(inner)
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def obj(body: Any, key: str) -> dict[str, Any]:
    value = body.get(key) if isinstance(body, dict) else None
    return value if isinstance(value, dict) else {}


def nested(value: Any, inner: str) -> list[Any]:
    """A nested list such as {"label": [...]}, or a bare list, or nothing."""
    if isinstance(value, dict):
        value = value.get(inner)
    return value if isinstance(value, list) else []


def labels(value: Any) -> list[dict[str, Any]]:
    out = []
    for item in nested(value, "label")[:MAX_LIST]:
        if isinstance(item, dict):
            out.append({"key": clip(item.get("key")), "value": clip(item.get("value"))})
    return out


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: row.get(k) for k in fields}
