"""Reddit Ads API access for the reddit-ads connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own OAuth access token arrives as a header on every call and goes to
Reddit as a bearer token. The host is fixed. Reddit pages with a `next_url`; only
the page token inside it is ever used, never the URL, so a response cannot steer a
later request elsewhere.
"""

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://ads-api.reddit.com/api/v3"
# Reddit rejects clients that send no identifiable User-Agent. This one names no one.
USER_AGENT = "magone-mcp-reddit-ads/0.1"
TIMEOUT = 60.0
MAX_TOKEN_CHARS = 500

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_HOUR = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:00:00Z$")
_ZONE = re.compile(r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}$")


def access_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("reddit_ads_access_token") or "").strip()
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Reddit Ads access token. Send it as the X-Reddit-Ads-Access-Token header "
            "(an OAuth access token with the adsread scope)."
        )
    return token


def reddit_id(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _ID.match(text):
        raise ValueError(f"{name} is not a Reddit Ads id (letters, digits, - and _ only).")
    return text


def id_list(values: list[str] | None, name: str, limit: int = 100) -> str | None:
    """Ids as one comma-joined value: the spec declares these as `style: form, explode: false`."""
    if not values:
        return None
    if len(values) > limit:
        raise ValueError(f"{name} takes at most {limit} ids.")
    return ",".join(reddit_id(v, name) for v in values)


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def hour(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _HOUR.match(text):
        raise ValueError(f"{name} must be a whole hour in UTC, like 2026-01-31T00:00:00Z.")
    try:
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} is not a real time.") from exc
    return text


def hours_between(start: str, end: str) -> float:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 3600


def time_zone(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > 64 or not _ZONE.match(text):
        raise ValueError("time_zone_id must be an IANA zone such as 'America/New_York'.")
    return text


def clean_token(token: str | None) -> str | None:
    """A page token from a previous call, or ValueError if it cannot be one."""
    if not token:
        return None
    if len(token) > MAX_TOKEN_CHARS or not token.isprintable() or token != token.strip():
        raise ValueError("page_token is not valid. Use the next_page_token from the last call.")
    return token


def next_page_token(body: Any) -> str | None:
    """The `page.token` inside a response's `pagination.next_url`, or None on the last page."""
    pagination = body.get("pagination") if isinstance(body, dict) else None
    url = pagination.get("next_url") if isinstance(pagination, dict) else None
    if not isinstance(url, str) or not url:
        return None
    values = parse_qs(urlsplit(url).query).get("page.token")
    token = values[0] if values else None
    return token if token and len(token) <= MAX_TOKEN_CHARS and token.isprintable() else None


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or response.text)
        return str(body.get("message") or error or response.text)
    return response.text


async def call(
    credentials: dict | None,
    method: str,
    path: str,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One authenticated request to the Reddit Ads API; returns the decoded JSON object."""
    token = access_token(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != "" and v != []}
    headers = {"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.request(method, path, params=clean, json=body, headers=headers)
    except httpx.TimeoutException as exc:
        raise ValueError("Reddit Ads timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Reddit Ads. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = " The access token may have expired: get a new one."
        elif response.status_code == 403:
            hint = " The token needs the adsread scope and access to this account."
        elif response.status_code == 429:
            hint = " Too many requests: wait and try again."
        raise ValueError(f"Reddit Ads answered {response.status_code}: {text}.{hint}")
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError("Reddit Ads returned a response that was not JSON.") from exc
    return data if isinstance(data, dict) else {}
