"""Serper API access for the serper_dev connector: the key, one POST helper, argument checks.

Vendored per connector rather than shared from web_search: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The key goes to Serper only in the `X-API-KEY` header, never in a URL, so the
HTTP client's request log carries no secret.
"""

import os
import re
from typing import Any
import httpx

from magone_mcp_core.redact import upstream_error

SERPER_API_KEY = os.getenv("SERPER_API_KEY", "")

SERPER_BASE_URL = "https://google.serper.dev"
SCRAPE_URL = "https://scrape.serper.dev"

SEARCH_TIMEOUT = 15.0
# Serper fetches and renders the page itself, so a scrape takes longer.
SCRAPE_TIMEOUT = 60.0

MAX_RESULTS = 100
# A scraped page's text can run past 80,000 characters; this keeps one call's
# answer to a size an agent can hold.
MAX_PAGE_CHARS = 100_000

NO_KEY = (
    "SERPER_API_KEY not configured. "
    "Set it as an env var or provide via credentials. "
    "Get a free key at https://serper.dev (2,500 free credits)."
)

# Serper's recency filter is a `tbs` code.
TIME_RANGES = {"hour": "qdr:h", "day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}

_COUNTRY = re.compile(r"^[a-z]{2}$")
_LANGUAGE = re.compile(r"^[a-z]{2,3}(-[a-z]{2,4})?$")


def _serper_key(credentials: dict | None = None) -> str:
    if credentials:
        from_caller = credentials.get("serper_api_key")
        if from_caller:
            return str(from_caller)
    return os.getenv("SERPER_API_KEY", "") or SERPER_API_KEY


def country_code(value: str | None) -> str:
    """Serper's `gl`. It accepts an unknown code silently, so it is checked here."""
    text = (value or "us").strip().lower()
    if not _COUNTRY.match(text):
        raise ValueError("country must be a two-letter country code, such as 'us', 'gb' or 'ae'.")
    return text


def language_code(value: str | None) -> str:
    """Serper's `hl`, such as 'en', 'ar' or 'zh-cn'."""
    text = (value or "en").strip().lower()
    if not _LANGUAGE.match(text):
        raise ValueError("language must be a language code, such as 'en', 'ar' or 'zh-cn'.")
    return text


def result_count(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"num_results must be a whole number from 1 to {MAX_RESULTS}.")
    return min(value, MAX_RESULTS)


def query_text(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError("query is required.")
    return text


def _error(response: httpx.Response, api_key: str) -> str:
    status = response.status_code
    # Serper answers a wrong or missing key with 403 (checked live), not 401.
    if status in (401, 403):
        return "Invalid SERPER_API_KEY. Check your key at https://serper.dev"
    if status == 402:
        return "Serper credit balance exhausted. Top up at https://serper.dev"
    if status == 429:
        return "Serper rate limit exceeded. Try again later."
    try:
        body = response.json()
        message = str(body.get("message") or "") if isinstance(body, dict) else ""
    except ValueError:
        message = ""
    # The caller's own key is known exactly, so it is removed whatever surrounds it.
    detail = upstream_error(message.replace(api_key, "[redacted]"), limit=200) if message else ""
    if status == 400:
        return f"Serper rejected the request{': ' + detail.rstrip('.') if detail else ''}."
    return f"Serper answered {status}{': ' + detail.rstrip('.') if detail else ''}."


async def post(
    credentials: dict | None, url: str, payload: dict[str, Any], *, timeout: float = SEARCH_TIMEOUT
) -> dict[str, Any]:
    """One Serper call: the JSON body, or `{"error": ...}` the agent can act on."""
    api_key = _serper_key(credentials)
    if not api_key:
        return {"error": NO_KEY}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                url,
                json=payload,
                headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            )
    except httpx.ConnectError:
        return {"error": "Cannot reach Serper API. Check your internet connection."}
    except httpx.TimeoutException:
        return {"error": "Serper API timed out. Try again."}
    except httpx.HTTPError as exc:
        return {"error": f"Serper request failed: {type(exc).__name__}"}
    if resp.status_code >= 400:
        return {"error": _error(resp, api_key)}
    try:
        data = resp.json()
    except ValueError:
        return {"error": "Serper returned a response that was not JSON."}
    if not isinstance(data, dict):
        return {"error": "Serper returned an unexpected response."}
    return data


def clip(text: Any, limit: int = MAX_PAGE_CHARS) -> str | None:
    if not isinstance(text, str):
        return None
    return text if len(text) <= limit else text[:limit] + "\n\n[cut at 100,000 characters]"
