"""The statuscake connector: read and manage website uptime monitoring.

10 tools, 7 of them proposed read-only.

Everything goes through StatusCake's API (v1) with the caller's own API key,
sent per call as the `X-StatusCake-Api-Key` header. The tools read the
account's uptime checks, their recent results, up and down periods and
alerts, and its SSL and page speed checks; they create, change, pause and
delete uptime checks. StatusCake does the checking from its own servers, so
nothing here ever requests the monitored site.
"""

from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._client import (
    CREDENTIAL_HEADERS,
    UPTIME_DETAIL,
    UPTIME_SUMMARY,
    call,
    data_list,
    data_of,
    form_fields,
    next_before,
    parse_check_id,
    pick,
)

SERVER_NAME = "statuscake"
SERVER_VERSION = "0.1.0"

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Read and manage StatusCake uptime, SSL and page speed monitoring.",
)

READ_GROUP = "read_statuscake"
WRITE_GROUP = "write_statuscake"

CheckId = Annotated[str, Field(description="Uptime check id, from statuscake_list_uptime_checks.")]
Limit = Annotated[int, Field(description="How many results, 1 to 100.", ge=1, le=100)]
Page = Annotated[int, Field(description="Page of results, from 1.", ge=1)]
Before = Annotated[
    int | None,
    Field(
        description=(
            "Only results before this UNIX timestamp, to page back in time: pass the "
            "next_before value of the previous answer."
        ),
        ge=0,
    ),
]
# 0 (constant checking) is left out: it is a paid feature not verified here.
CheckRate = Literal[30, 60, 300, 900, 1800, 3600, 86400]
CHECK_RATE_HELP = "Seconds between checks: 30, 60, 300, 900, 1800, 3600 or 86400."


def _page(result: Any) -> dict[str, Any]:
    meta = result.get("metadata") if isinstance(result, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    return {k: meta.get(k) for k in ("page", "page_count", "total_count") if k in meta}


async def _timeline(
    credentials: dict, check: str, what: str, limit: int, before: int | None
) -> dict[str, Any]:
    """history, periods and alerts share one shape: a page and a link to the older one."""
    response = await call(
        credentials, "GET", f"uptime/{check}/{what}", params={"limit": limit, "before": before}
    )
    if "error" in response:
        return response
    items = data_list(response["result"])
    out: dict[str, Any] = {"check_id": check, "count": len(items), what: items}
    # StatusCake always links an older page; only a full page suggests there is one.
    older = next_before(response["result"])
    if older is not None and len(items) == limit:
        out["next_before"] = older
    return out


@server.tool(
    name="statuscake_list_uptime_checks",
    description=(
        "List the account's uptime checks with each one's status (up or down), "
        "uptime percentage, URL and how often it runs."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_list_uptime_checks(
    credentials: dict,
    status: Annotated[
        Literal["any", "up", "down"],
        Field(description="Only checks that are 'up' or 'down' now, or 'any'."),
    ] = "any",
    tag: Annotated[str | None, Field(description="Only checks with this tag.")] = None,
    page: Page = 1,
    limit: Limit = 25,
) -> dict[str, Any]:
    """One page of uptime checks."""
    params = {
        "status": None if status == "any" else status,
        "tags": tag,
        "page": page,
        "limit": limit,
    }
    response = await call(credentials, "GET", "uptime", params=params)
    if "error" in response:
        return response
    checks = [pick(c, UPTIME_SUMMARY) for c in data_list(response["result"])]
    return {"count": len(checks), "checks": checks, **_page(response["result"])}


@server.tool(
    name="statuscake_get_uptime_check",
    description=(
        "Get one uptime check in full: its settings, current status, uptime and when "
        "it was last tested."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_get_uptime_check(credentials: dict, check_id: CheckId) -> dict[str, Any]:
    """One uptime check."""
    check = parse_check_id(check_id)
    response = await call(credentials, "GET", f"uptime/{check}")
    if "error" in response:
        return response
    data = data_of(response["result"])
    return {"check": pick(data, UPTIME_DETAIL) if isinstance(data, dict) else None}


@server.tool(
    name="statuscake_get_uptime_history",
    description=(
        "Recent results of an uptime check, newest first: when it ran, from where, "
        "the HTTP status code and the response time in milliseconds."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_get_uptime_history(
    credentials: dict, check_id: CheckId, limit: Limit = 25, before: Before = None
) -> dict[str, Any]:
    """One page of check results."""
    return await _timeline(credentials, parse_check_id(check_id), "history", limit, before)


@server.tool(
    name="statuscake_get_uptime_periods",
    description=(
        "The up and down periods of an uptime check, newest first, with when each "
        "started and ended and how long it lasted. Use it to find outages."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_get_uptime_periods(
    credentials: dict, check_id: CheckId, limit: Limit = 25, before: Before = None
) -> dict[str, Any]:
    """One page of up and down periods."""
    return await _timeline(credentials, parse_check_id(check_id), "periods", limit, before)


@server.tool(
    name="statuscake_get_uptime_alerts",
    description="The alerts an uptime check has sent, newest first: when, and up or down.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_get_uptime_alerts(
    credentials: dict, check_id: CheckId, limit: Limit = 25, before: Before = None
) -> dict[str, Any]:
    """One page of alerts."""
    return await _timeline(credentials, parse_check_id(check_id), "alerts", limit, before)


@server.tool(
    name="statuscake_list_ssl_checks",
    description=(
        "List the account's SSL certificate checks with each certificate's status, "
        "issuer and expiry date."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_list_ssl_checks(
    credentials: dict,
    page: Page = 1,
    limit: Limit = 25,
) -> dict[str, Any]:
    """One page of SSL checks."""
    response = await call(credentials, "GET", "ssl", params={"page": page, "limit": limit})
    if "error" in response:
        return response
    keys = (
        "id",
        "website_url",
        "certificate_status",
        "issuer_common_name",
        "valid_from",
        "valid_until",
        "paused",
        "check_rate",
    )
    checks = [pick(c, keys) for c in data_list(response["result"])]
    return {"count": len(checks), "checks": checks, **_page(response["result"])}


@server.tool(
    name="statuscake_list_pagespeed_checks",
    description=(
        "List the account's page speed checks with each page's latest load time and size."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def statuscake_list_pagespeed_checks(
    credentials: dict,
    page: Page = 1,
    limit: Limit = 25,
) -> dict[str, Any]:
    """One page of page speed checks."""
    response = await call(credentials, "GET", "pagespeed", params={"page": page, "limit": limit})
    if "error" in response:
        return response
    keys = ("id", "name", "website_url", "location", "check_rate", "paused", "latest_stats")
    checks = [pick(c, keys) for c in data_list(response["result"])]
    return {"count": len(checks), "checks": checks, **_page(response["result"])}


@server.tool(
    name="statuscake_create_uptime_check",
    description=(
        "Create an uptime check: StatusCake starts requesting the address on the "
        "chosen schedule and alerts the given contact groups when it goes down. "
        "Without contact_group_ids it alerts nobody."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def statuscake_create_uptime_check(
    credentials: dict,
    name: Annotated[str, Field(description="Name shown in StatusCake.", min_length=1)],
    website_url: Annotated[
        str,
        Field(
            description=(
                "What to check: an http(s) URL for HTTP and HEAD checks, a host name "
                "or IP address for the others."
            ),
            min_length=1,
        ),
    ],
    test_type: Annotated[
        Literal["HTTP", "HEAD", "TCP", "DNS", "SMTP", "SSH", "PING"],
        Field(description="Kind of check. HTTP requests the page; HEAD only its headers."),
    ] = "HTTP",
    check_rate: Annotated[CheckRate, Field(description=CHECK_RATE_HELP)] = 900,
    port: Annotated[
        int | None,
        Field(description="Port to connect to, for TCP, SMTP and SSH checks.", ge=1, le=65535),
    ] = None,
    find_string: Annotated[
        str | None,
        Field(description="Mark the check down unless the page contains this text."),
    ] = None,
    tags: Annotated[list[str] | None, Field(description="Tags to group checks by.")] = None,
    contact_group_ids: Annotated[
        list[str] | None,
        Field(
            description=(
                "Contact groups to alert when the check goes down. StatusCake adds none "
                "by default, so without this the check alerts nobody. The ids are in "
                "StatusCake under Alerting, Contact Groups."
            )
        ),
    ] = None,
    paused: Annotated[
        bool, Field(description="Create it paused, so it does not run until resumed.")
    ] = False,
) -> dict[str, Any]:
    """Create one uptime check."""
    if test_type in ("HTTP", "HEAD") and urlparse(website_url).scheme not in ("http", "https"):
        return {"error": "website_url must be an http or https URL for HTTP and HEAD checks."}
    form = form_fields(
        {
            "name": name,
            "test_type": test_type,
            "website_url": website_url,
            "check_rate": check_rate,
            "port": port,
            "find_string": find_string,
            "tags": tags or None,
            "contact_groups": contact_group_ids or None,
            "paused": paused,
        }
    )
    response = await call(credentials, "POST", "uptime", form=form)
    if "error" in response:
        return response
    data = data_of(response["result"])
    new_id = data.get("new_id") if isinstance(data, dict) else None
    out = {"created": True, "check_id": new_id, "name": name, "paused": paused}
    if not contact_group_ids:
        out["warning"] = (
            "No contact group was set, so this check alerts nobody when it goes down. "
            "Add one with contact_group_ids, or in StatusCake under Alerting."
        )
    return out


@server.tool(
    name="statuscake_update_uptime_check",
    description=(
        "Change an uptime check: rename it, point it at another address, change how "
        "often it runs, set its tags, or pause and resume it. Only the fields given change."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def statuscake_update_uptime_check(
    credentials: dict,
    check_id: CheckId,
    name: Annotated[str | None, Field(description="New name.")] = None,
    website_url: Annotated[str | None, Field(description="New address to check.")] = None,
    check_rate: Annotated[CheckRate | None, Field(description=CHECK_RATE_HELP)] = None,
    paused: Annotated[
        bool | None, Field(description="true pauses the check, false resumes it.")
    ] = None,
    tags: Annotated[
        list[str] | None,
        Field(description="Replace the tags with these; an empty list removes them all."),
    ] = None,
) -> dict[str, Any]:
    """Change one uptime check."""
    check = parse_check_id(check_id)
    fields = {
        "name": name,
        "website_url": website_url,
        "check_rate": check_rate,
        "paused": paused,
        "tags": tags,
    }
    changed = {k: v for k, v in fields.items() if v is not None}
    if not changed:
        return {"error": "Give at least one field to change."}
    response = await call(credentials, "PUT", f"uptime/{check}", form=form_fields(changed))
    if "error" in response:
        return response
    return {"updated": True, "check_id": check, "changed": sorted(changed)}


@server.tool(
    name="statuscake_delete_uptime_check",
    description="Delete an uptime check and its history. This cannot be undone.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def statuscake_delete_uptime_check(credentials: dict, check_id: CheckId) -> dict[str, Any]:
    """Delete one uptime check."""
    check = parse_check_id(check_id)
    response = await call(credentials, "DELETE", f"uptime/{check}")
    if "error" in response:
        return response
    return {"deleted": True, "check_id": check}
