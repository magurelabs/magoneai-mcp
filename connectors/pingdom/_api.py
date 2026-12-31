"""Pingdom API access for the pingdom connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own Pingdom API token arrives as a header on every call and goes to Pingdom
as a bearer token. The host is fixed (`https://api.pingdom.com/api/3.1`): no caller text
ever becomes a host or part of one. Every id that reaches a URL path is checked to be a
number first, and redirects are never followed.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.pingdom.com/api/3.1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_LIST = 50
MAX_UNIX = 4_102_444_800

_NUMBER = re.compile(r"^[0-9]{1,18}$")
_TAGS = re.compile(r"^[A-Za-z0-9_.:+ -]{1,60}(?:,[A-Za-z0-9_.:+ -]{1,60}){0,19}$")


def api_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("pingdom_api_token") or "").strip()
    if token and not token.isascii():
        raise ValueError("The Pingdom API token must be plain ASCII text.")
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Pingdom API token. Send it as the X-Pingdom-Api-Token header (create one with "
            "Read access under My Pingdom > Integrations > The Pingdom API)."
        )
    return token


def check_id(value: str | int | None) -> str:
    text = str(value if value is not None else "").strip()
    if isinstance(value, bool) or not _NUMBER.match(text):
        raise ValueError("check_id must be a number, from list_checks.")
    if int(text) < 1:
        raise ValueError("check_id must be a number, from list_checks.")
    return text


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def unix(value: int | None, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_UNIX:
        raise ValueError(f"{name} must be a Unix time in seconds.")
    return value


def window(begin: int | None, end: int | None) -> tuple[int | None, int | None]:
    start, finish = unix(begin, "begin"), unix(end, "end")
    if start is not None and finish is not None and start > finish:
        raise ValueError("begin must not be after end.")
    return start, finish


def one_of(value: str | None, allowed: tuple[str, ...], name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if text not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return text


def id_list(value: str | None, name: str) -> str | None:
    """Comma-separated numbers, such as probe ids."""
    text = (value or "").replace(" ", "")
    if not text:
        return None
    parts = text.split(",")
    if len(parts) > MAX_LIST or not all(_NUMBER.match(p) for p in parts):
        raise ValueError(f"{name} must be up to {MAX_LIST} comma-separated numbers.")
    return ",".join(parts)


def choices(value: str | None, allowed: tuple[str, ...], name: str) -> str | None:
    """Comma-separated words, each one of `allowed`."""
    text = (value or "").replace(" ", "")
    if not text:
        return None
    parts = text.split(",")
    if not all(p in allowed for p in parts):
        raise ValueError(f"{name} must be a comma-separated list of: {', '.join(allowed)}.")
    return ",".join(parts)


def tags(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _TAGS.match(text):
        raise ValueError("tags must be up to 20 comma-separated tag names, such as web,eu.")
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
            return str(error.get("errormessage") or error.get("statusdesc") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    token = api_token(credentials)
    clean = {}
    for key, value in (params or {}).items():
        if value is None or value == "":
            continue
        clean[key] = ("true" if value else "false") if isinstance(value, bool) else value
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                path,
                params=clean,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Pingdom timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Pingdom. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            f"Pingdom redirected instead of answering (status {response.status_code}); "
            "redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Pingdom-Api-Token: it must be a current API token with Read access."
        elif response.status_code == 404:
            hint = " Check the id: checks belong to the account the token was made in."
        elif response.status_code == 429:
            hint = " Rate limited; wait a moment."
        raise ValueError(f"Pingdom answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Pingdom returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Pingdom returned an unexpected response.")
    return body


def rows(body: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = body.get(key)
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: row.get(k) for k in fields}
