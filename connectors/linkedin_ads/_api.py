"""LinkedIn Marketing API access for the linkedin_ads connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own OAuth access token arrives as a header on every call and goes
to LinkedIn as a bearer token. The host is fixed. LinkedIn's query language
(Rest.li) wants `(`, `:` and `,` unescaped, so a query is built here as a string
rather than through httpx's params. That is safe only because every value in it
is an id of digits, a date made of integers, or a name from a fixed list; an
opaque page token is the one free value and is percent-encoded.
"""

import re
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx

from magone_mcp_core.redact import upstream_error

BASE_URL = "https://api.linkedin.com/rest"
# LinkedIn versions the API by month and retires a version after a year.
API_VERSION = "202611"
TIMEOUT = 30.0
MAX_PAGE_SIZE = 1000
MAX_FACET_IDS = 20
MAX_FIELDS = 20

_ID = re.compile(r"^[0-9]{1,20}$")
_DAY = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_TOKEN = re.compile(r"^[^\s\x00-\x1f]{1,2000}$")

ACCOUNT_STATUSES = ("ACTIVE", "DRAFT", "CANCELED", "PENDING_DELETION", "REMOVED")
ACCOUNT_TYPES = ("BUSINESS", "ENTERPRISE")
CAMPAIGN_STATUSES = (
    "ACTIVE",
    "PAUSED",
    "ARCHIVED",
    "COMPLETED",
    "CANCELED",
    "DRAFT",
    "PENDING_DELETION",
    "REMOVED",
)
# Campaign groups have their own list: no COMPLETED, which only campaigns have.
GROUP_STATUSES = (
    "ACTIVE",
    "ARCHIVED",
    "CANCELED",
    "DRAFT",
    "PAUSED",
    "PENDING_DELETION",
    "REMOVED",
)
CAMPAIGN_TYPES = ("TEXT_AD", "SPONSORED_UPDATES", "SPONSORED_INMAILS", "DYNAMIC")
PIVOTS = ("ACCOUNT", "CAMPAIGN_GROUP", "CAMPAIGN", "CREATIVE")
GRANULARITIES = ("ALL", "DAILY", "MONTHLY", "YEARLY")
FACETS = {
    "account": ("accounts", "sponsoredAccount"),
    "campaign_group": ("campaignGroups", "sponsoredCampaignGroup"),
    "campaign": ("campaigns", "sponsoredCampaign"),
}
METRICS = (
    "impressions",
    "clicks",
    "costInLocalCurrency",
    "costInUsd",
    "landingPageClicks",
    "externalWebsiteConversions",
    "totalEngagements",
    "reactions",
    "comments",
    "shares",
    "follows",
    "videoViews",
    "videoCompletions",
    "oneClickLeads",
    "approximateMemberReach",
)


def access_token(credentials: dict | None) -> str:
    token = ((credentials or {}).get("linkedin_ads_access_token") or "").strip()
    if not token:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No LinkedIn access token. Send it as the X-Linkedin-Ads-Access-Token header "
            "(an OAuth token with the r_ads scope, and r_ads_reporting for analytics)."
        )
    return token


def linkedin_id(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _ID.match(text):
        raise ValueError(f"{name} must be the number LinkedIn shows, digits only.")
    return text


def choice(value: str | None, allowed: tuple[str, ...], name: str) -> str:
    if value not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return value


def choices(values: list[str] | None, allowed: tuple[str, ...], name: str) -> list[str]:
    picked = list(dict.fromkeys(values or []))
    for value in picked:
        choice(value, allowed, name)
    return picked


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def page_token(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _TOKEN.match(text):
        raise ValueError("page_token is not a token LinkedIn returned.")
    return text


def quote_token(value: str) -> str:
    return quote(value, safe="")


def urn(kind: str, number: str) -> str:
    """A LinkedIn URN with its colons escaped, as the analytics examples show."""
    return f"urn%3Ali%3A{kind}%3A{number}"


def search_clause(criteria: dict[str, list[str]]) -> str | None:
    """`(status:(values:List(ACTIVE,PAUSED)),type:(values:List(BUSINESS)))` or None."""
    parts = [
        f"{field}:(values:List({','.join(values)}))" for field, values in criteria.items() if values
    ]
    return f"({','.join(parts)})" if parts else None


def date_range(start: str, end: str | None) -> str:
    def parse(text: str | None, name: str) -> date:
        cleaned = (text or "").strip()
        try:
            if not _DAY.match(cleaned):
                raise ValueError(cleaned)
            return date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError(f"{name} must be a date like 2026-01-31.") from exc

    def part(day: date) -> str:
        return f"(year:{day.year},month:{day.month},day:{day.day})"

    first = parse(start, "start_date")
    if end is None or not end.strip():
        return f"(start:{part(first)})"
    last = parse(end, "end_date")
    if last < first:
        raise ValueError("end_date must not be before start_date.")
    return f"(start:{part(first)},end:{part(last)})"


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        return str(body.get("message") or body.get("code") or response.text)
    return response.text


async def get(credentials: dict | None, path: str, query: str) -> dict[str, Any]:
    """One authenticated GET. `query` is already a safe, fully built query string."""
    token = access_token(credentials)
    url = f"{BASE_URL}{path}" + (f"?{query}" if query else "")
    headers = {
        "Authorization": f"Bearer {token}",
        "Linkedin-Version": API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise ValueError("LinkedIn timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach LinkedIn. Try again.") from exc
    if response.is_error:
        # upstream_error only recognises credential-shaped text; the caller's own token
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(_message(response).replace(token, "[redacted]"))
        hint = ""
        if response.status_code == 401:
            hint = " Check X-Linkedin-Ads-Access-Token; the token may have expired."
        elif response.status_code == 403:
            hint = (
                " The token needs r_ads (r_ads_reporting for analytics), the app needs the "
                "Advertising API product approved, and the user needs a role on the account."
            )
        elif response.status_code == 426:
            hint = (
                f" This connector asks for API version {API_VERSION}, which LinkedIn has retired."
            )
        elif response.status_code == 429:
            hint = " Too many requests: LinkedIn limits calls per day and per five minutes."
        raise ValueError(f"LinkedIn answered {response.status_code}: {text}.{hint}")
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("LinkedIn returned a response that was not JSON.") from exc
    return body if isinstance(body, dict) else {}
