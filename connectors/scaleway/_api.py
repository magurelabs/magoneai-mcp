"""Scaleway API access for the scaleway connector.

Vendored per connector rather than shared from one place: this repository publishes each
connector as an independent package, and a connector must not import a sibling.

The caller's own Scaleway secret key arrives as a header on every call and goes to Scaleway
as `X-Auth-Token`. The host is fixed (`https://api.scaleway.com`). The zone or region that
goes into a path is looked up in a fixed table, never taken from the caller as text, and every
id is checked before it reaches a path or a query. Paging is by page number, so no URL from a
response is ever followed.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.scaleway.com"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_LIST = 50

ZONES = (
    "fr-par-1",
    "fr-par-2",
    "fr-par-3",
    "nl-ams-1",
    "nl-ams-2",
    "nl-ams-3",
    "pl-waw-1",
    "pl-waw-2",
    "pl-waw-3",
    "it-mil-1",
)
REGIONS = ("fr-par", "nl-ams", "pl-waw", "it-mil")

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def secret_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("scaleway_secret_key") or "").strip()
    if key and not key.isascii():
        raise ValueError("The Scaleway secret key must be plain ASCII text.")
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Scaleway secret key. Send it as the X-Scaleway-Secret-Key header (an API key's "
            "secret, created under IAM with a read-only policy)."
        )
    return key


def zone(value: str | None) -> str:
    text = (value or "").strip()
    if text not in ZONES:
        raise ValueError(f"zone must be one of: {', '.join(ZONES)}.")
    return text


def region(value: str | None) -> str:
    text = (value or "").strip()
    if text not in REGIONS:
        raise ValueError(f"region must be one of: {', '.join(REGIONS)}.")
    return text


def uuid(value: str | None, name: str) -> str:
    text = (value or "").strip().lower()
    if not _UUID.match(text):
        raise ValueError(f"{name} must be an id like 6ba7b810-9dad-11d1-80b4-00c04fd430c8.")
    return text


def optional_uuid(value: str | None, name: str) -> str | None:
    return uuid(value, name) if (value or "").strip() else None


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
    if isinstance(body, dict) and body.get("message"):
        return str(body["message"])
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> tuple[dict[str, Any], httpx.Headers]:
    """One authenticated GET; returns the decoded JSON object and the response headers."""
    key = secret_key(credentials)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(
            base_url=API_BASE, timeout=TIMEOUT, follow_redirects=False
        ) as client:
            response = await client.get(
                path,
                params=clean_params,
                headers={"X-Auth-Token": key, "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Scaleway timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Scaleway. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            f"Scaleway redirected instead of answering (status {response.status_code}); "
            "redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Scaleway-Secret-Key: the key's IAM policy decides what it may read."
        elif response.status_code == 404:
            hint = " Check the id and the zone or region: resources live in one."
        elif response.status_code == 429:
            hint = " Rate limited; wait and retry."
        raise ValueError(f"Scaleway answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Scaleway returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Scaleway returned an unexpected response.")
    return body, response.headers


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: clip(row.get(k)) for k in fields}


def tags(value: Any) -> list[str]:
    return [clip(t) for t in as_list(value)[:MAX_LIST] if isinstance(t, str)]


def rows(body: dict[str, Any], key: str) -> list[dict[str, Any]]:
    return [r for r in as_list(body.get(key)) if isinstance(r, dict)]


def listing(
    key: str,
    mapped: list[dict[str, Any]],
    page: int,
    per_page: int,
    total: Any,
) -> dict[str, Any]:
    """The rows, Scaleway's total when it gave one, and `next_page` when more remain.

    Without a total, a full page is the only hint that more may follow, so it is reported
    as `next_page` and the caller finds out on the next call.
    """
    result: dict[str, Any] = {key: mapped, "count": len(mapped), "page": page}
    if isinstance(total, str) and total.isdigit():
        total = int(total)
    if isinstance(total, int) and not isinstance(total, bool):
        result["total"] = total
        if page * per_page < total and mapped:
            result["next_page"] = page + 1
    elif len(mapped) >= per_page:
        result["next_page"] = page + 1
    return result
