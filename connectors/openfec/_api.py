"""OpenFEC API access for the openfec connector.

Vendored per connector rather than shared from one place: this repository publishes each
connector as an independent package, and a connector must not import a sibling.

The caller's own api.data.gov key arrives as a header on every call and goes to OpenFEC in
the `X-Api-Key` header, never in the URL (OpenFEC also accepts `?api_key=`, which would put
the key into logs and proxies). The host is fixed: `https://api.open.fec.gov/v1`. Redirects
are never followed. Paging uses OpenFEC's own page numbers; no URL from a response is ever
followed.
"""

import re
from datetime import date
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.open.fec.gov/v1"
TIMEOUT = 30.0
MAX_TEXT_CHARS = 100
MAX_FREE_TEXT = 400
MAX_LIST = 30

_CANDIDATE_ID = re.compile(r"^[HSP][0-9A-Z]{8}$")
_COMMITTEE_ID = re.compile(r"^C[0-9]{8}$")
_STATE = re.compile(r"^[A-Z]{2}$")
_PARTY = re.compile(r"^[A-Z]{3}$")
_DISTRICT = re.compile(r"^[0-9]{2}$")
_LETTER = re.compile(r"^[A-Z]$")
_FORM = re.compile(r"^[A-Z0-9]{1,6}$")
_REPORT = re.compile(r"^[A-Z0-9]{1,6}$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("openfec_api_key") or "").strip()
    if key and (not key.isascii() or not key.isprintable() or " " in key):
        raise ValueError("The OpenFEC API key must be plain ASCII text without spaces.")
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No OpenFEC API key. Send it as the X-Openfec-Api-Key header (a free key from "
            "api.data.gov/signup; the shared key DEMO_KEY works but allows very few requests)."
        )
    return key


def check_candidate_id(value: str | None) -> str:
    text = (value or "").strip().upper()
    if not _CANDIDATE_ID.match(text):
        raise ValueError("candidate_id must be an FEC candidate id such as S2MA00170.")
    return text


def check_committee_id(value: str | None, name: str = "committee_id") -> str:
    text = (value or "").strip().upper()
    if not _COMMITTEE_ID.match(text):
        raise ValueError(f"{name} must be an FEC committee id such as C00401224.")
    return text


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def optional_int(value: int | None, low: int, high: int, name: str) -> int | None:
    return None if value is None else within(value, low, high, name)


def check_cycle(value: int | None, name: str = "cycle") -> int | None:
    """A two-year election cycle is named for its even ending year."""
    if value is None:
        return None
    within(value, 1980, 2100, name)
    if value % 2:
        raise ValueError(f"{name} must be an even year such as 2024.")
    return value


def pattern(value: str | None, rx: re.Pattern[str], name: str, example: str) -> str | None:
    text = (value or "").strip().upper()
    if not text:
        return None
    if not rx.match(text):
        raise ValueError(f"{name} must look like {example}.")
    return text


def check_state(value: str | None) -> str | None:
    return pattern(value, _STATE, "state", "MA (two letters)")


def check_party(value: str | None) -> str | None:
    return pattern(value, _PARTY, "party", "DEM (three letters)")


def check_district(value: str | None) -> str | None:
    return pattern(value, _DISTRICT, "district", "07 (two digits; 00 for at-large)")


def check_letter(value: str | None, name: str, allowed: str | None = None) -> str | None:
    text = pattern(value, _LETTER, name, "one capital letter")
    if text and allowed and text not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return text


def check_form_type(value: str | None) -> str | None:
    return pattern(value, _FORM, "form_type", "F3X")


def check_report_type(value: str | None) -> str | None:
    return pattern(value, _REPORT, "report_type", "Q1 or 30G")


def check_day(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        if not _DATE.match(text):
            raise ValueError
        date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{name} must be a real date like 2026-01-31.") from None
    return text


def one_of(value: str | None, allowed: tuple[str, ...], name: str) -> str | None:
    text = (value or "").strip().lower()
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
    """Free text from filings, cut to a readable length; long lists are cut too."""
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT:
        return value[:MAX_FREE_TEXT] + "..."
    if isinstance(value, list):
        return [clip(v) for v in value[:MAX_LIST]]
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
    return response.text


def _flag(value: Any) -> Any:
    return ("true" if value else "false") if isinstance(value, bool) else value


async def get(credentials: dict | None, path: str, params: dict[str, Any] | None = None) -> Any:
    """One authenticated GET; returns the decoded JSON object."""
    key = api_key(credentials)
    clean = {k: _flag(v) for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(
            base_url=API_BASE, timeout=TIMEOUT, follow_redirects=False
        ) as client:
            response = await client.get(
                path,
                params=clean,
                headers={"X-Api-Key": key, "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("OpenFEC timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach OpenFEC. Try again.") from exc
    if response.is_redirect:
        raise ValueError(
            "OpenFEC redirected instead of answering. Check X-Openfec-Api-Key and the request."
        )
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Openfec-Api-Key."
        elif response.status_code == 404:
            hint = " Check the id."
        elif response.status_code == 429:
            hint = " Rate limited: a personal api.data.gov key allows far more than DEMO_KEY."
        raise ValueError(f"OpenFEC answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("OpenFEC returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("OpenFEC returned an unexpected response.")
    return body


def pick(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: clip(row.get(k)) for k in fields}


def rows(body: dict[str, Any]) -> list[dict[str, Any]]:
    value = body.get("results")
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def listing(body: dict[str, Any], mapped: list[dict[str, Any]]) -> dict[str, Any]:
    """The rows plus OpenFEC's own paging numbers; pass `page` + 1 for the next page."""
    paging = body.get("pagination") if isinstance(body.get("pagination"), dict) else {}
    page = paging.get("page")
    pages = paging.get("pages")
    per_page = paging.get("per_page")
    exact = paging.get("is_count_exact")
    if exact is False:
        # OpenFEC says large result sets have approximate counts: page until a page is short.
        more = isinstance(per_page, int) and len(mapped) >= per_page
    else:
        more = isinstance(page, int) and isinstance(pages, int) and page < pages
    return {
        "results": mapped,
        "count": len(mapped),
        "total": paging.get("count"),
        "total_is_exact": exact,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "has_more": more,
    }
