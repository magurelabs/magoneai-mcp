"""The google-search-console connector: read a site's Search Console data.

6 tools, 6 of them proposed read-only. Each one sends the caller's own Google
OAuth credentials to the Search Console API and returns the answer. Nothing
here changes a site, a property or a sitemap.

## Credentials

Three headers, per call, read as `credentials["google_refresh_token"]`,
`["google_client_id"]` and `["google_client_secret"]`: an OAuth refresh token
that was granted the `webmasters.readonly` scope, and the OAuth client it was
issued to. The caller's Google account must have access to the property.

## Site URLs

A property is either a URL prefix (`https://example.com/`, the trailing slash
matters) or a domain property (`sc-domain:example.com`). `list_sites` returns
the exact strings to use.
"""

import re
from datetime import date
from typing import Annotated, Any

import structlog
from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._google import (
    INSPECTION_URL,
    WEBMASTERS_URL,
    google_request,
    path_segment,
)

SERVER_NAME = "google-search-console"
SERVER_VERSION = "0.1.0"

logger = structlog.get_logger(f"mcp.{SERVER_NAME}")

DIMENSIONS = ("query", "page", "country", "device", "date", "searchAppearance")
SEARCH_TYPES = ("web", "image", "video", "news", "discover", "googleNews")
# Callers use the friendly names; Google's current schema spells the enums in upper case.
API_SEARCH_TYPE = {
    "web": "WEB",
    "image": "IMAGE",
    "video": "VIDEO",
    "news": "NEWS",
    "discover": "DISCOVER",
    "googleNews": "GOOGLE_NEWS",
}
FILTER_OPERATORS = (
    "contains",
    "equals",
    "notContains",
    "notEquals",
    "includingRegex",
    "excludingRegex",
)
# Search Console returns at most 25,000 rows per request.
MAX_ROWS = 25_000
MAX_FILTERS = 20
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Read Google Search Console: sites, search analytics, sitemaps, URL inspection.",
)

SiteUrl = Annotated[
    str,
    Field(
        description=(
            "The property exactly as list_sites returns it: a URL prefix such as "
            "'https://example.com/' (with the trailing slash) or 'sc-domain:example.com'."
        )
    ),
]


def _day(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _DATE.match(text):
        raise ValueError(f"{name} must be a date like 2026-01-31.")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} must be a real date like 2026-01-31.") from exc
    return text


def _filters(filters: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    if filters and len(filters) > MAX_FILTERS:
        raise ValueError(f"At most {MAX_FILTERS} filters.")
    for item in filters or []:
        if not isinstance(item, dict):
            raise ValueError("Each filter must be an object with dimension, operator, expression.")
        dimension = item.get("dimension")
        operator = item.get("operator", "equals")
        expression = item.get("expression")
        if dimension not in DIMENSIONS:
            raise ValueError(f"Filter dimension must be one of: {', '.join(DIMENSIONS)}.")
        if operator not in FILTER_OPERATORS:
            raise ValueError(f"Filter operator must be one of: {', '.join(FILTER_OPERATORS)}.")
        if not isinstance(expression, str) or not expression:
            raise ValueError("Each filter needs a non-empty expression.")
        cleaned.append({"dimension": dimension, "operator": operator, "expression": expression})
    return cleaned


@server.tool(
    name="list_sites",
    description=(
        "List the Search Console properties the connected Google account can see, with the "
        "permission level on each. Use the returned `site_url` in the other tools."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Google-Refresh-Token", "X-Google-Client-Id", "X-Google-Client-Secret"],
    permission_group="read_search_console",
)
async def list_sites(credentials: dict) -> dict[str, Any]:
    """Return the properties the account can see."""
    data = await google_request(credentials, "GET", f"{WEBMASTERS_URL}/sites")
    sites = [
        {"site_url": s.get("siteUrl"), "permission_level": s.get("permissionLevel")}
        for s in data.get("siteEntry", [])
    ]
    return {"sites": sites, "count": len(sites)}


@server.tool(
    name="get_site",
    description="Get one Search Console property and the connected account's permission on it.",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Google-Refresh-Token", "X-Google-Client-Id", "X-Google-Client-Secret"],
    permission_group="read_search_console",
)
async def get_site(credentials: dict, site_url: SiteUrl) -> dict[str, Any]:
    """Return one property."""
    segment = path_segment(site_url, "site_url")
    data = await google_request(credentials, "GET", f"{WEBMASTERS_URL}/sites/{segment}")
    return {"site_url": data.get("siteUrl"), "permission_level": data.get("permissionLevel")}


@server.tool(
    name="query_search_analytics",
    description=(
        "Search performance for a property: clicks, impressions, click-through rate and average "
        "position, grouped by the dimensions asked for (query, page, country, device, date, "
        "searchAppearance). Dates are inclusive, as YYYY-MM-DD; data goes back 16 months and the "
        "last day or two may be incomplete. Page through a large result with `start_row`."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Google-Refresh-Token", "X-Google-Client-Id", "X-Google-Client-Secret"],
    permission_group="read_search_console",
)
async def query_search_analytics(
    credentials: dict,
    site_url: SiteUrl,
    start_date: Annotated[str, Field(description="First day, inclusive: YYYY-MM-DD.")],
    end_date: Annotated[str, Field(description="Last day, inclusive: YYYY-MM-DD.")],
    dimensions: Annotated[
        list[str] | None,
        Field(
            description=(
                "What to group by: any of query, page, country, device, date, searchAppearance. "
                "Leave empty for one row of totals."
            )
        ),
    ] = None,
    search_type: Annotated[
        str, Field(description="One of web, image, video, news, discover, googleNews.")
    ] = "web",
    filters: Annotated[
        list[dict[str, Any]] | None,
        Field(
            description=(
                "Narrow the rows. Each filter is {dimension, operator, expression}; operator is "
                "one of contains, equals, notContains, notEquals, includingRegex, excludingRegex. "
                "Filters are combined with AND."
            )
        ),
    ] = None,
    row_limit: Annotated[
        int, Field(description="Rows to return, 1 to 25,000.", ge=1, le=MAX_ROWS)
    ] = 100,
    start_row: Annotated[int, Field(description="Zero-based first row, for paging.", ge=0)] = 0,
    data_state: Annotated[
        str,
        Field(description="'final' for finished days only, or 'all' to include fresh data."),
    ] = "final",
) -> dict[str, Any]:
    """Return search analytics rows."""
    start = _day(start_date, "start_date")
    end = _day(end_date, "end_date")
    if start > end:
        raise ValueError("start_date must not be after end_date.")
    dims = list(dimensions or [])
    bad = [d for d in dims if d not in DIMENSIONS]
    if bad:
        raise ValueError(f"Unknown dimension {bad[0]!r}. Use: {', '.join(DIMENSIONS)}.")
    if len(set(dims)) != len(dims):
        raise ValueError("A dimension may be listed only once.")
    if search_type not in SEARCH_TYPES:
        raise ValueError(f"search_type must be one of: {', '.join(SEARCH_TYPES)}.")
    if data_state not in ("final", "all"):
        raise ValueError("data_state must be 'final' or 'all'.")
    body: dict[str, Any] = {
        "startDate": start,
        "endDate": end,
        "type": API_SEARCH_TYPE[search_type],
        "rowLimit": row_limit,
        "startRow": start_row,
        "dataState": data_state.upper(),
    }
    if dims:
        body["dimensions"] = dims
    if cleaned := _filters(filters):
        body["dimensionFilterGroups"] = [{"groupType": "and", "filters": cleaned}]
    segment = path_segment(site_url, "site_url")
    data = await google_request(
        credentials,
        "POST",
        f"{WEBMASTERS_URL}/sites/{segment}/searchAnalytics/query",
        json=body,
    )
    rows = []
    for row in data.get("rows", []):
        keys = row.get("keys") or []
        shaped: dict[str, Any] = {
            "clicks": row.get("clicks"),
            "impressions": row.get("impressions"),
            "ctr": row.get("ctr"),
            "position": row.get("position"),
        }
        if dims:
            shaped["dimensions"] = dict(zip(dims, keys, strict=False))
        rows.append(shaped)
    result: dict[str, Any] = {"rows": rows, "count": len(rows)}
    # A full page means there may be more: the caller asks again with start_row.
    if len(rows) == row_limit:
        result["next_start_row"] = start_row + row_limit
    return result


@server.tool(
    name="list_sitemaps",
    description="List the sitemaps submitted for a property, with their status and counts.",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Google-Refresh-Token", "X-Google-Client-Id", "X-Google-Client-Secret"],
    permission_group="read_search_console",
)
async def list_sitemaps(
    credentials: dict,
    site_url: SiteUrl,
    sitemap_index: Annotated[
        str | None,
        Field(description="A sitemap index URL, to list only the sitemaps it contains."),
    ] = None,
) -> dict[str, Any]:
    """Return a property's sitemaps."""
    segment = path_segment(site_url, "site_url")
    params = (
        {"sitemapIndex": sitemap_index.strip()} if sitemap_index and sitemap_index.strip() else None
    )
    data = await google_request(
        credentials, "GET", f"{WEBMASTERS_URL}/sites/{segment}/sitemaps", params=params
    )
    sitemaps = [_sitemap(s) for s in data.get("sitemap", [])]
    return {"sitemaps": sitemaps, "count": len(sitemaps)}


@server.tool(
    name="get_sitemap",
    description="Get one submitted sitemap: when it was last read, its errors and warnings.",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Google-Refresh-Token", "X-Google-Client-Id", "X-Google-Client-Secret"],
    permission_group="read_search_console",
)
async def get_sitemap(
    credentials: dict,
    site_url: SiteUrl,
    sitemap_url: Annotated[
        str, Field(description="The sitemap's full URL, as list_sitemaps returns it.")
    ],
) -> dict[str, Any]:
    """Return one sitemap."""
    site = path_segment(site_url, "site_url")
    feed = path_segment(sitemap_url, "sitemap_url")
    data = await google_request(
        credentials, "GET", f"{WEBMASTERS_URL}/sites/{site}/sitemaps/{feed}"
    )
    return _sitemap(data)


def _sitemap(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": item.get("path"),
        "type": item.get("type"),
        "is_pending": item.get("isPending"),
        "is_sitemaps_index": item.get("isSitemapsIndex"),
        "last_submitted": item.get("lastSubmitted"),
        "last_downloaded": item.get("lastDownloaded"),
        "errors": item.get("errors"),
        "warnings": item.get("warnings"),
        "contents": item.get("contents", []),
    }


@server.tool(
    name="inspect_url",
    description=(
        "Ask Google how it sees one URL: whether it is indexed, the canonical it chose, when it "
        "was last crawled, and mobile usability and rich result findings. The URL must belong to "
        "the property."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Google-Refresh-Token", "X-Google-Client-Id", "X-Google-Client-Secret"],
    permission_group="read_search_console",
)
async def inspect_url(
    credentials: dict,
    site_url: SiteUrl,
    inspection_url: Annotated[
        str, Field(description="The full URL to inspect, inside the property.")
    ],
    language_code: Annotated[
        str, Field(description="Language for the messages Google returns, such as 'en-US'.")
    ] = "en-US",
) -> dict[str, Any]:
    """Return Google's index status for one URL."""
    site = (site_url or "").strip()
    target = (inspection_url or "").strip()
    if not site:
        raise ValueError("site_url is missing or not valid. Get one from list_sites.")
    if not target.lower().startswith(("http://", "https://")):
        raise ValueError("inspection_url must be a full URL starting with http:// or https://.")
    data = await google_request(
        credentials,
        "POST",
        INSPECTION_URL,
        json={"inspectionUrl": target, "siteUrl": site, "languageCode": language_code},
    )
    result = data.get("inspectionResult") or {}
    index = result.get("indexStatusResult") or {}
    return {
        "inspection_result_link": result.get("inspectionResultLink"),
        "verdict": index.get("verdict"),
        "coverage_state": index.get("coverageState"),
        "robots_txt_state": index.get("robotsTxtState"),
        "indexing_state": index.get("indexingState"),
        "page_fetch_state": index.get("pageFetchState"),
        "last_crawl_time": index.get("lastCrawlTime"),
        "google_canonical": index.get("googleCanonical"),
        "user_canonical": index.get("userCanonical"),
        "crawled_as": index.get("crawledAs"),
        "sitemaps": index.get("sitemap", []),
        "referring_urls": index.get("referringUrls", []),
        "mobile_usability": result.get("mobileUsabilityResult"),
        "rich_results": result.get("richResultsResult"),
    }
