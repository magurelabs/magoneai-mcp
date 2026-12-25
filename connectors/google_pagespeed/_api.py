"""PageSpeed Insights API access for the google-pagespeed connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own API key arrives as a header on every call and goes to Google
in the `X-Goog-Api-Key` header. Google also accepts it as a `?key=` URL
parameter, which is deliberately not used: an HTTP client logs the URL it
requests, and a key in it would reach the logs.
"""

import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from magone_mcp_core.redact import upstream_error

API_URL = "https://pagespeedonline.googleapis.com/pagespeedonline/v5/runPagespeed"
# A Lighthouse run takes a while, and Google sometimes needs 30 s or more.
TIMEOUT = 120.0
MAX_URL_CHARS = 2048

STRATEGIES = ("mobile", "desktop")
CATEGORIES = ("performance", "accessibility", "best-practices", "seo")

_LOCALE = re.compile(r"^[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("pagespeed_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No PageSpeed API key. Send it as the X-Pagespeed-Api-Key header (create one under "
            "APIs & Services > Credentials, with the PageSpeed Insights API enabled)."
        )
    return key


def page_url(value: str | None) -> str:
    """The page to test: a public http(s) URL. Google fetches it, not this server."""
    text = (value or "").strip()
    if not text:
        raise ValueError("url is required.")
    if len(text) > MAX_URL_CHARS:
        raise ValueError(f"url is {len(text):,} characters; the limit is {MAX_URL_CHARS}.")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("url must be a full http:// or https:// address.")
    if parts.username or parts.password:
        raise ValueError("url must not carry a username or password.")
    return text


def strategy_name(value: str) -> str:
    if value not in STRATEGIES:
        raise ValueError(f"strategy must be one of: {', '.join(STRATEGIES)}.")
    return value


def category_names(values: list[str] | None, default: tuple[str, ...]) -> list[str]:
    chosen = list(dict.fromkeys(values)) if values else list(default)
    for name in chosen:
        if name not in CATEGORIES:
            raise ValueError(f"category must be one of: {', '.join(CATEGORIES)}.")
    return chosen


def locale_code(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _LOCALE.match(text):
        raise ValueError("locale must be a language code such as 'en' or 'pt-BR'.")
    return text.replace("_", "-")


def percent(score: Any) -> int | None:
    """A Lighthouse score (0 to 1, or null when it could not be computed) as 0 to 100."""
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    return round(score * 100)


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("status") or response.text)
        if isinstance(error, str):
            return error
    return response.text


async def run(credentials: dict | None, params: dict[str, Any]) -> dict[str, Any]:
    """One authenticated PageSpeed Insights run; returns Google's JSON body."""
    key = api_key(credentials)
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(API_URL, params=clean, headers={"X-Goog-Api-Key": key})
    except httpx.TimeoutException as exc:
        raise ValueError(
            "PageSpeed Insights timed out. The page may be slow to load; try again."
        ) from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach PageSpeed Insights. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own key
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(key, "[redacted]"))
        hint = ""
        if response.status_code == 429:
            hint = " The key's quota is used up; wait and try again."
        elif response.status_code in (400, 403) and "API key" in text:
            hint = " Check X-Pagespeed-Api-Key and that the PageSpeed Insights API is enabled."
        raise ValueError(f"PageSpeed Insights answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("PageSpeed Insights returned a response that was not JSON.") from exc
    if not isinstance(body, dict):
        return {}
    # Lighthouse can fail to load a page (a 404, a refused connection) and Google still
    # answers 200 with empty scores. Say so, rather than return what looks like a result.
    runtime = (body.get("lighthouseResult") or {}).get("runtimeError")
    if isinstance(runtime, dict):
        detail = upstream_error(
            str(runtime.get("message") or runtime.get("code") or "unknown error").replace(
                key, "[redacted]"
            )
        )
        raise ValueError(f"Lighthouse could not test that page: {detail}")
    return body
