"""The sendgrid connector: send email and read templates, suppressions and stats.

5 tools, 4 of them proposed read-only. Each one sends the caller's own SendGrid
API key to the SendGrid v3 API (`https://api.sendgrid.com/v3`).

## Credentials

One header, per call: `X-Sendgrid-Api-Key`, read as
`credentials["sendgrid_api_key"]`. Create a key under Settings > API Keys in
SendGrid; a key with Mail Send, Template Engine, Suppressions and Stats read
access is enough. `send_mail` can only send from a sender or domain the
caller has verified in SendGrid.

## Sending is the one tool that reaches other people

`send_mail` emails real recipients, and every `to` and `cc` recipient sees the others
(`bcc` is hidden), so it is bounded: at most 20 recipients
across to, cc and bcc, no header-injection characters in the subject or names,
and a `dry_run` mode that has SendGrid validate the message without delivering
it. It is a write tool, so `MCP_READ_ONLY=1` removes it.
"""

import re
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

import structlog
from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._api import clean_cursor, page_token, path_segment, request

SERVER_NAME = "sendgrid"
SERVER_VERSION = "0.1.0"

logger = structlog.get_logger(f"mcp.{SERVER_NAME}")

MAX_RECIPIENTS = 20
MAX_SUBJECT_CHARS = 998
MAX_BODY_CHARS = 1_000_000
MAX_PAGE = 100
SUPPRESSION_KINDS = {
    "bounces": "/suppression/bounces",
    "blocks": "/suppression/blocks",
    "spam_reports": "/suppression/spam_reports",
    "invalid_emails": "/suppression/invalid_emails",
    "unsubscribes": "/suppression/unsubscribes",
}
# Deliberately plain: one address, no display name, no angle brackets, no whitespace.
_EMAIL = re.compile(r"^[^\s@<>\",;]+@[^\s@<>\",;]+\.[^\s@<>\",;]+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Send email with SendGrid and read its templates, suppressions and stats.",
)


def _address(value: str | None, what: str) -> str:
    text = (value or "").strip()
    if len(text) > 320 or not _EMAIL.match(text):
        raise ValueError(f"{what} is not a valid email address.")
    return text


def _addresses(values: list[str] | None, what: str) -> list[str]:
    return [_address(v, what) for v in (values or [])]


def _one_line(value: str | None, what: str, limit: int) -> str:
    text = (value or "").strip()
    if "\r" in text or "\n" in text or "\0" in text:
        raise ValueError(f"{what} must be a single line.")
    if len(text) > limit:
        raise ValueError(f"{what} is {len(text):,} characters; the limit is {limit:,}.")
    return text


def _day(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _DATE.match(text):
        raise ValueError(f"{name} must be a date like 2026-01-31.")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} must be a real date like 2026-01-31.") from exc
    return text


def _epoch(day: str, *, end_of_day: bool) -> int:
    """SendGrid wants epoch seconds; the end day is inclusive, so it runs to 23:59:59 UTC."""
    moment = time(23, 59, 59) if end_of_day else time(0, 0, 0)
    return int(datetime.combine(date.fromisoformat(day), moment, tzinfo=UTC).timestamp())


@server.tool(
    name="send_mail",
    description=(
        "Send one email through SendGrid, from a sender or domain verified in the caller's "
        "account. Give either `text`/`html` content or a dynamic `template_id` with "
        "`template_data`. At most 20 recipients in total. Set `dry_run` to have SendGrid "
        "validate the message without delivering it. Every `to` and `cc` recipient sees the other "
        "`to` and `cc` addresses; `bcc` recipients are hidden. This emails real people: confirm "
        "the recipients and content before calling."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
    ),
    credential_headers=["X-Sendgrid-Api-Key"],
    permission_group="send_mail",
    required_scopes=["mail.send"],
)
async def send_mail(
    credentials: dict,
    from_email: Annotated[str, Field(description="A verified sender address.")],
    to: Annotated[list[str], Field(description="Recipient addresses, at least one.")],
    subject: Annotated[
        str | None,
        Field(description="Subject line. Required unless the template supplies one."),
    ] = None,
    text: Annotated[str | None, Field(description="Plain-text body.")] = None,
    html: Annotated[str | None, Field(description="HTML body.")] = None,
    template_id: Annotated[
        str | None, Field(description="A dynamic template id (starts with d-), instead of a body.")
    ] = None,
    template_data: Annotated[
        dict[str, Any] | None,
        Field(description="Values for the template's {{handlebars}} variables."),
    ] = None,
    from_name: Annotated[str | None, Field(description="Display name for the sender.")] = None,
    reply_to: Annotated[str | None, Field(description="Reply-to address.")] = None,
    cc: Annotated[list[str] | None, Field(description="Cc addresses.")] = None,
    bcc: Annotated[list[str] | None, Field(description="Bcc addresses.")] = None,
    dry_run: Annotated[
        bool, Field(description="Validate with SendGrid's sandbox mode; nothing is delivered.")
    ] = False,
) -> dict[str, Any]:
    """Send one message."""
    sender = _address(from_email, "from_email")
    to_list = _addresses(to, "A `to` address")
    cc_list = _addresses(cc, "A `cc` address")
    bcc_list = _addresses(bcc, "A `bcc` address")
    if not to_list:
        raise ValueError("At least one `to` address is required.")
    total = len(to_list) + len(cc_list) + len(bcc_list)
    if total > MAX_RECIPIENTS:
        raise ValueError(f"{total} recipients; the limit is {MAX_RECIPIENTS} per call.")
    clean_subject = _one_line(subject, "subject", MAX_SUBJECT_CHARS)
    name = _one_line(from_name, "from_name", 200)

    template = (template_id or "").strip()
    has_body = bool((text or "").strip() or (html or "").strip())
    if template and has_body:
        raise ValueError("Give a template_id or a text/html body, not both.")
    if not template and not has_body:
        raise ValueError("Give a text or html body, or a template_id.")
    if not template and not clean_subject:
        raise ValueError("subject is required when there is no template.")
    for label, body in (("text", text), ("html", html)):
        if body and len(body) > MAX_BODY_CHARS:
            raise ValueError(
                f"{label} is {len(body):,} characters; the limit is {MAX_BODY_CHARS:,}."
            )

    personalization: dict[str, Any] = {"to": [{"email": e} for e in to_list]}
    if cc_list:
        personalization["cc"] = [{"email": e} for e in cc_list]
    if bcc_list:
        personalization["bcc"] = [{"email": e} for e in bcc_list]
    if template and template_data:
        personalization["dynamic_template_data"] = template_data

    payload: dict[str, Any] = {
        "from": {"email": sender, **({"name": name} if name else {})},
        "personalizations": [personalization],
    }
    if reply_to:
        payload["reply_to"] = {"email": _address(reply_to, "reply_to")}
    if template:
        payload["template_id"] = template
        if clean_subject:
            payload["subject"] = clean_subject
    else:
        payload["subject"] = clean_subject
        payload["content"] = [
            {"type": kind, "value": body}
            for kind, body in (("text/plain", text), ("text/html", html))
            if body and body.strip()
        ]
    if dry_run:
        payload["mail_settings"] = {"sandbox_mode": {"enable": True}}

    _, headers = await request(credentials, "POST", "/mail/send", json=payload)
    result: dict[str, Any] = {"accepted": True, "recipients": total, "dry_run": dry_run}
    if message_id := headers.get("x-message-id"):
        result["message_id"] = message_id
    return result


@server.tool(
    name="list_templates",
    description=(
        "List the account's transactional templates. When `next_cursor` is in the result there "
        "are more: call again with it as `cursor`."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Sendgrid-Api-Key"],
    permission_group="read_sendgrid",
    required_scopes=["templates.read"],
)
async def list_templates(
    credentials: dict,
    generations: Annotated[
        str, Field(description="'dynamic' (handlebars), 'legacy' or 'legacy,dynamic'.")
    ] = "dynamic",
    limit: Annotated[
        int, Field(description="Templates per page, 1 to 100.", ge=1, le=MAX_PAGE)
    ] = 20,
    cursor: Annotated[
        str | None, Field(description="The next_cursor from the previous call.")
    ] = None,
) -> dict[str, Any]:
    """Return a page of templates."""
    if generations not in ("dynamic", "legacy", "legacy,dynamic"):
        raise ValueError("generations must be 'dynamic', 'legacy' or 'legacy,dynamic'.")
    params: dict[str, Any] = {"generations": generations, "page_size": limit}
    if token := clean_cursor(cursor):
        params["page_token"] = token
    data, _ = await request(credentials, "GET", "/templates", params=params)
    templates = [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "generation": t.get("generation"),
            "updated_at": t.get("updated_at"),
        }
        for t in data.get("result", [])
    ]
    result: dict[str, Any] = {"templates": templates, "count": len(templates)}
    if next_token := page_token(data):
        result["next_cursor"] = next_token
    return result


@server.tool(
    name="get_template",
    description="Get one template with its versions, subjects and which version is active.",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Sendgrid-Api-Key"],
    permission_group="read_sendgrid",
    required_scopes=["templates.read"],
)
async def get_template(
    credentials: dict,
    template_id: Annotated[str, Field(description="A template id from list_templates.")],
) -> dict[str, Any]:
    """Return one template."""
    data, _ = await request(
        credentials, "GET", f"/templates/{path_segment(template_id, 'template_id')}"
    )
    versions = [
        {
            "id": v.get("id"),
            "name": v.get("name"),
            "subject": v.get("subject"),
            "active": bool(v.get("active")),
            "updated_at": v.get("updated_at"),
        }
        for v in data.get("versions", [])
    ]
    return {
        "id": data.get("id"),
        "name": data.get("name"),
        "generation": data.get("generation"),
        "updated_at": data.get("updated_at"),
        "versions": versions,
    }


@server.tool(
    name="list_suppressions",
    description=(
        "List addresses SendGrid will not send to, by kind: bounces, blocks, spam_reports, "
        "invalid_emails or unsubscribes. Page with `offset` while `next_offset` is returned."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Sendgrid-Api-Key"],
    permission_group="read_sendgrid",
    required_scopes=["suppression.read"],
)
async def list_suppressions(
    credentials: dict,
    kind: Annotated[
        str,
        Field(description="One of bounces, blocks, spam_reports, invalid_emails, unsubscribes."),
    ],
    limit: Annotated[int, Field(description="Rows to return, 1 to 100.", ge=1, le=MAX_PAGE)] = 50,
    offset: Annotated[int, Field(description="How many rows to skip.", ge=0)] = 0,
    start_date: Annotated[
        str | None, Field(description="Only entries created on or after this day: YYYY-MM-DD.")
    ] = None,
    end_date: Annotated[
        str | None, Field(description="Only entries created on or before this day: YYYY-MM-DD.")
    ] = None,
) -> dict[str, Any]:
    """Return suppressed addresses of one kind."""
    if kind not in SUPPRESSION_KINDS:
        raise ValueError(f"kind must be one of: {', '.join(SUPPRESSION_KINDS)}.")
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if start_date:
        params["start_time"] = _epoch(_day(start_date, "start_date"), end_of_day=False)
    if end_date:
        params["end_time"] = _epoch(_day(end_date, "end_date"), end_of_day=True)
    data, _ = await request(credentials, "GET", SUPPRESSION_KINDS[kind], params=params)
    rows = [
        {
            "email": r.get("email"),
            "created": r.get("created"),
            "reason": r.get("reason"),
            "status": r.get("status"),
        }
        for r in data.get("items", [])
        if isinstance(r, dict)
    ]
    result: dict[str, Any] = {"kind": kind, "suppressions": rows, "count": len(rows)}
    if len(rows) == limit:
        result["next_offset"] = offset + limit
    return result


@server.tool(
    name="get_stats",
    description=(
        "Global email statistics for a date range: requests, delivered, opens, clicks, bounces, "
        "blocks, spam reports and unsubscribes, per day, week or month."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
    credential_headers=["X-Sendgrid-Api-Key"],
    permission_group="read_sendgrid",
    required_scopes=["stats.read"],
)
async def get_stats(
    credentials: dict,
    start_date: Annotated[str, Field(description="First day, inclusive: YYYY-MM-DD.")],
    end_date: Annotated[
        str | None, Field(description="Last day, inclusive: YYYY-MM-DD. Defaults to today.")
    ] = None,
    aggregated_by: Annotated[str, Field(description="'day', 'week' or 'month'.")] = "day",
) -> dict[str, Any]:
    """Return global statistics."""
    start = _day(start_date, "start_date")
    params: dict[str, Any] = {"start_date": start, "aggregated_by": aggregated_by}
    if aggregated_by not in ("day", "week", "month"):
        raise ValueError("aggregated_by must be 'day', 'week' or 'month'.")
    if end_date:
        end = _day(end_date, "end_date")
        if end < start:
            raise ValueError("start_date must not be after end_date.")
        params["end_date"] = end
    data, _ = await request(credentials, "GET", "/stats", params=params)
    rows = []
    for item in data.get("items", []):
        if not isinstance(item, dict):
            continue
        metrics = {}
        for entry in item.get("stats", []):
            if isinstance(entry, dict) and isinstance(entry.get("metrics"), dict):
                metrics = entry["metrics"]
        rows.append({"date": item.get("date"), **metrics})
    return {"stats": rows, "count": len(rows)}
