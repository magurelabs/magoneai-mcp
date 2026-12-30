"""Companies House API access for the companies_house connector.

Vendored per connector rather than shared from one place: this repository publishes each
connector as an independent package, and a connector must not import a sibling.

The caller's own Companies House API key arrives as a header on every call. Companies House
takes it as the user name of HTTP Basic authentication, with an empty password. The host is
fixed (`https://api.company-information.service.gov.uk`). Every id that reaches a URL path is
checked first, and paging is by index, so no URL from a response is ever followed.
"""

import base64
import re
from typing import Any
from urllib.parse import quote

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.company-information.service.gov.uk"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 200
MAX_FREE_TEXT = 300
MAX_LIST = 50

_COMPANY_NUMBER = re.compile(r"^[A-Za-z0-9]{8}$")
_ID = re.compile(r"^[A-Za-z0-9_=-]{1,100}$")
_CATEGORY = re.compile(r"^[a-z-]{1,40}$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("companies_house_api_key") or "").strip()
    if key and not key.isascii():
        raise ValueError("The Companies House API key must be plain ASCII text.")
    if not key or ":" in key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Companies House API key. Send it as the X-Companies-House-Api-Key header "
            "(register an API key application at developer.company-information.service.gov.uk)."
        )
    return key


def check_company_number(value: str | None) -> str:
    text = (value or "").strip()
    if not _COMPANY_NUMBER.match(text):
        raise ValueError(
            "company_number must be 8 letters and digits, such as 00000006 or SC123456."
        )
    return text.upper()


def identifier(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _ID.match(text):
        raise ValueError(f"{name} must be an id from an earlier result (letters, digits, - _ =).")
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


def query_text(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{name} is required.")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"{name} is {len(text):,} characters; the limit is {MAX_TEXT_CHARS}.")
    if any(ord(c) < 32 for c in text):
        raise ValueError(f"{name} cannot contain control characters.")
    return text


def categories(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    parts = [p.strip() for p in text.split(",")]
    if len(parts) > 15 or not all(_CATEGORY.match(p) for p in parts):
        raise ValueError("category must be comma-separated names such as accounts,officers.")
    return ",".join(parts)


def clip(value: Any) -> Any:
    """Free text typed into public filings, cut to a length a model can read."""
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
        if isinstance(error, str):
            return error
        errors = body.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            return str(errors[0].get("error") or errors[0].get("type") or response.text)
    return response.text


async def get(
    credentials: dict | None, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One authenticated GET; returns the decoded JSON object."""
    key = api_key(credentials)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    basic = base64.b64encode(f"{key}:".encode("ascii")).decode("ascii")
    try:
        async with httpx.AsyncClient(
            base_url=API_BASE, timeout=TIMEOUT, follow_redirects=False
        ) as client:
            response = await client.get(
                path,
                params=clean_params,
                headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Companies House timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Companies House. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            "Companies House redirected instead of answering (status "
            f"{response.status_code}); redirects are not followed."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly (and its Basic form too), so both are removed whatever surrounds them.
        text = _message(response).replace(key, "[redacted]").replace(basic, "[redacted]")
        text = upstream_error(text)
        hint = ""
        if response.status_code == 401:
            hint = " Check X-Companies-House-Api-Key."
        elif response.status_code == 403:
            hint = " The key may not be allowed to read this."
        elif response.status_code == 404:
            hint = " Nothing was found for that number or id."
        elif response.status_code == 429:
            hint = " Rate limited (600 requests per 5 minutes per application); wait and retry."
        raise ValueError(f"Companies House answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Companies House returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("Companies House returned an unexpected response.")
    return body


def path_id(value: str) -> str:
    """An already-checked id, quoted anyway so it can never change the path."""
    return quote(value, safe="")


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def as_items(value: Any) -> list[Any]:
    """A list, or a single object as a one-item list.

    The swagger says several fields are arrays, but Companies House's own services have been
    seen to send one object in their place; both are read rather than silently dropping data.
    """
    if isinstance(value, dict):
        return [value]
    return value if isinstance(value, list) else []


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: clip(row.get(k)) for k in fields}


def rows(body: dict[str, Any], key: str = "items") -> list[dict[str, Any]]:
    value = body.get(key)
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def listing(body: dict[str, Any], mapped: list[dict[str, Any]], start: int) -> dict[str, Any]:
    """The rows, the totals Companies House reports, and `next_start_index` when more remain."""
    result: dict[str, Any] = {"items": mapped, "count": len(mapped), "start_index": start}
    total = body.get("total_results", body.get("total_count"))
    if isinstance(total, int) and not isinstance(total, bool):
        result["total"] = total
        if mapped and start + len(mapped) < total:
            result["next_start_index"] = start + len(mapped)
    return result


def id_from_link(link: Any, marker: str) -> str | None:
    """The id that follows `marker` in a link such as /officers/<id>/appointments."""
    if not isinstance(link, str) or marker not in link:
        return None
    candidate = link.split(marker, 1)[1].split("/", 1)[0].split("?", 1)[0]
    return candidate if _ID.match(candidate) else None
