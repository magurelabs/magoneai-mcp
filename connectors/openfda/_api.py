"""openFDA API access for the openfda connector.

Vendored per connector rather than shared from one place: this repository publishes each
connector as an independent package, and a connector must not import a sibling.

openFDA answers without a key (a small per-IP quota); a free api.data.gov key raises it. The
caller's own key, when they send one, arrives as a header and goes to openFDA in the
`X-Api-Key` header, never in the URL (openFDA also accepts `?api_key=`, which would put the
key into logs and proxies). The host is fixed: `https://api.fda.gov`. Redirects are never
followed, and no URL from a response is ever followed.
"""

import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://api.fda.gov"
TIMEOUT = 30.0
MAX_SEARCH_CHARS = 300
MAX_TEXT = 400
MAX_SECTION = 1200
MAX_LIST = 10
MAX_SKIP = 25000
DISCLAIMER = "openFDA data is not validated. Do not rely on it for medical care or other decisions."

_FIELD = re.compile(r"^[A-Za-z0-9_.]{1,80}$")
_QUOTED = re.compile(r'"[^"]*"')
_NAMED = re.compile(r"([A-Za-z0-9_.]+)\s*:")

# Record fields that name a contact person or give a street address, a postal code or a
# phone number. They are never returned, so they cannot be searched, sorted or counted
# either: a count by `contact.exact` would otherwise list the people.
HIDDEN_FIELDS = frozenset(
    {
        "contact",
        "contact_info",
        "additional_info_contact",
        "address_1",
        "address_2",
        "street_1",
        "street_2",
        "zip",
        "zip_ext",
        "zip_code",
        "postal_code",
    }
)
_SORT = re.compile(r"^[A-Za-z0-9_.]{1,80}:(asc|desc)$")


def api_key(credentials: dict | None) -> str | None:
    """The caller's optional openFDA key; None sends the request without one."""
    key = ((credentials or {}).get("openfda_api_key") or "").strip()
    if not key:
        return None
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("The openFDA API key must be plain ASCII text without spaces.")
    return key


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be {low:,} to {high:,}.")
    return value


def _base(name: str) -> str:
    """`contact.exact` and `openfda.contact` both end in the field they refer to."""
    parts = [p for p in name.lower().split(".") if p and p != "exact"]
    return parts[-1] if parts else ""


def check_visible(name: str, what: str) -> str:
    if _base(name) in HIDDEN_FIELDS:
        raise ValueError(
            f"{what} cannot use the field {name!r}: it is not returned by this connector."
        )
    return name


def check_search(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_SEARCH_CHARS:
        raise ValueError(f"search is {len(text):,} characters; the limit is {MAX_SEARCH_CHARS}.")
    if any(ord(c) < 32 for c in text):
        raise ValueError("search cannot contain control characters.")
    if "\\" in text:
        raise ValueError("search cannot contain backslashes.")
    for name in _NAMED.findall(_QUOTED.sub('""', text)):
        check_visible(name, "search")
    return text


def check_sort(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _SORT.match(text):
        raise ValueError("sort must look like report_date:desc (a field, a colon, asc or desc).")
    check_visible(text.split(":")[0], "sort")
    return text


def check_field(value: str | None) -> str:
    text = (value or "").strip()
    if not _FIELD.match(text):
        raise ValueError(
            "field must be a dotted field name such as classification.exact or "
            "openfda.brand_name.exact."
        )
    check_visible(text, "count")
    return text


def clip(value: Any, limit: int = MAX_TEXT) -> Any:
    """Free text from filings, cut to a readable length; long lists are cut too."""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "..."
    if isinstance(value, list):
        return [clip(v, limit) for v in value[:MAX_LIST]]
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
    return response.text


def _is_not_found(response: httpx.Response) -> bool:
    """openFDA answers 404 NOT_FOUND for a search with no matches: that is an empty page."""
    if response.status_code != 404:
        return False
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return False
    return isinstance(error, dict) and error.get("code") == "NOT_FOUND"


async def get(credentials: dict | None, path: str, params: dict[str, Any] | None = None) -> Any:
    """One GET (with the caller's key when they sent one); returns the decoded JSON object."""
    key = api_key(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    headers = {"Accept": "application/json"}
    if key:
        headers["X-Api-Key"] = key
    try:
        async with httpx.AsyncClient(
            base_url=API_BASE, timeout=TIMEOUT, follow_redirects=False
        ) as client:
            response = await client.get(path, params=clean, headers=headers)
    except httpx.TimeoutException as exc:
        raise ValueError("openFDA timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach openFDA. Try again.") from exc
    if response.is_redirect:
        raise ValueError("openFDA redirected instead of answering. Check the request.")
    if _is_not_found(response):
        return {"results": [], "meta": {"results": {"total": 0}}, "note": _message(response)}
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key is
        # known exactly, so it is removed whatever the text around it looks like.
        text = _message(response)
        if key:
            text = text.replace(key, "[redacted]")
        text = upstream_error(text)
        hint = ""
        if response.status_code in (401, 403):
            hint = " Check X-Openfda-Api-Key, or leave it out."
        elif response.status_code in (400, 500):
            # openFDA answers 500 for a search it cannot parse.
            hint = " Check the search syntax, sort and skip."
        elif response.status_code == 429:
            hint = " Rate limited: send a free api.data.gov key as X-Openfda-Api-Key."
        raise ValueError(f"openFDA answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("openFDA returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        raise ValueError("openFDA returned an unexpected response.")
    return body


def pick(row: Any, fields: tuple[str, ...], limit: int = MAX_TEXT) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    return {k: clip(row.get(k), limit) for k in fields}


def rows(body: dict[str, Any]) -> list[dict[str, Any]]:
    value = body.get("results")
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def listing(body: dict[str, Any], mapped: list[dict[str, Any]], skip: int) -> dict[str, Any]:
    """The rows plus openFDA's total; pass `next_skip` as `skip` for the next page."""
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    counts = meta.get("results") if isinstance(meta.get("results"), dict) else {}
    total = counts.get("total")
    after = skip + len(mapped)
    more = isinstance(total, int) and after < total and after <= MAX_SKIP
    result: dict[str, Any] = {
        "results": mapped,
        "count": len(mapped),
        "total": total,
        "skip": skip,
        "has_more": more,
        "next_skip": after if more else None,
        "last_updated": meta.get("last_updated"),
        "disclaimer": DISCLAIMER,
    }
    if isinstance(total, int) and after < total and after > MAX_SKIP:
        result["note"] = f"openFDA cannot page past skip {MAX_SKIP:,}: narrow the search."
    if body.get("note"):
        result["note"] = clip(str(body["note"]))
        if skip > 0:
            # openFDA answers NOT_FOUND for a skip past the last record as well.
            result["note"] += " (skip may be past the last record)"
    return result
