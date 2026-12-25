"""Google Meet REST API client: refresh-token exchange, one request helper, input parsing.

Credentials are the caller's own, arriving per call as request headers: an
OAuth client id and secret and a refresh token granted the Meet scopes. One
access token is minted per tool call and used for every request that call
makes, so a tool that reads several resources refreshes once.

Errors are raised as ValueError, whose message the framework passes to the
caller (scrubbed). Google puts the useful part in the body
(`{"error": {"code": 404, "message": "...", "status": "NOT_FOUND"}}`), so that
is what is raised: a bare status tells an agent nothing it can act on.
"""

import os
import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

MEET_API_BASE = "https://meet.googleapis.com/v2"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL
REQUEST_TIMEOUT_SECONDS = 30.0

# The names are the wire contract with the platform's connection form, shared
# with the other Google connectors so one Google connection can serve them all.
CREDENTIAL_HEADERS = [
    "X-Google-Refresh-Token",
    "X-Google-Client-Id",
    "X-Google-Client-Secret",
]

SCOPE_CREATED = "https://www.googleapis.com/auth/meetings.space.created"
SCOPE_READONLY = "https://www.googleapis.com/auth/meetings.space.readonly"


def api_base() -> str:
    """The Meet API base URL; overridable for a test."""
    return os.getenv("GOOGLE_MEET_API_BASE", MEET_API_BASE).rstrip("/")


def _google_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return upstream_error(response.text or f"HTTP {response.status_code}", limit=300).rstrip(
            "."
        )
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or error.get("status") or ""
    elif isinstance(error, str):
        # The token endpoint answers {"error": "invalid_grant", "error_description": "..."}.
        message = f"{error}: {body.get('error_description', '')}".rstrip(": ")
    else:
        message = str(body)
    return upstream_error(message, limit=300).rstrip(".")


async def access_token(credentials: dict[str, str]) -> str:
    """Exchange the caller's refresh token for an access token."""
    refresh_token = (credentials.get("google_refresh_token") or "").strip()
    client_id = (credentials.get("google_client_id") or "").strip()
    client_secret = (credentials.get("google_client_secret") or "").strip()
    missing = [
        header
        for header, value in zip(
            CREDENTIAL_HEADERS, (refresh_token, client_id, client_secret), strict=True
        )
        if not value
    ]
    if missing:
        raise ValueError(f"Missing Google credentials. Send the {', '.join(missing)} header(s).")

    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(GOOGLE_OAUTH_TOKEN_URL, data=data)
    except httpx.HTTPError as exc:
        raise ValueError(
            f"Could not reach Google to refresh the token ({type(exc).__name__})."
        ) from None

    if response.status_code >= 400:
        hint = ""
        if response.status_code in (400, 401):
            hint = (
                " Reconnect the Google account: the refresh token is expired, revoked"
                " or for another client."
            )
        raise ValueError(
            f"Google refused the token refresh ({response.status_code}): "
            f"{_google_error(response)}.{hint}"
        )
    try:
        body = response.json()
    except ValueError:
        body = None
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token:
        raise ValueError("Google's token endpoint returned no access_token.")
    return token


async def meet_request(
    token: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One authenticated request to the Meet API. Raises ValueError with Google's reason."""
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.request(
                method,
                f"{api_base()}/{path.lstrip('/')}",
                headers={"Authorization": f"Bearer {token}"},
                params=clean or None,
                json=json_body,
            )
    except httpx.HTTPError as exc:
        raise ValueError(f"Could not reach the Google Meet API ({type(exc).__name__}).") from None

    if response.status_code >= 400:
        hint = ""
        if response.status_code == 403:
            hint = (
                " If this is about access, the Google connection may lack the Meet scopes"
                " or this account cannot see that meeting."
            )
        elif response.status_code == 404:
            hint = " Check the id; conference records also expire 30 days after a meeting ends."
        raise ValueError(
            f"Google Meet answered {response.status_code}: {_google_error(response)}.{hint}"
        )
    if not response.content:
        return {}
    return response.json()


async def list_all(
    token: str, path: str, key: str, *, limit: int, params: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], bool]:
    """Follow `nextPageToken` until `limit` items are collected.

    Returns the items and whether more were left behind, so a caller can say
    the list is partial instead of letting the model treat it as complete.
    """
    items: list[dict[str, Any]] = []
    page_token = None
    while True:
        page = await meet_request(
            token,
            "GET",
            path,
            params={
                **(params or {}),
                "pageSize": min(100, limit - len(items)),
                "pageToken": page_token,
            },
        )
        items.extend(page.get(key, []))
        page_token = page.get("nextPageToken")
        if not page_token:
            return items, False
        if len(items) >= limit:
            return items[:limit], True


# -- input parsing ------------------------------------------------------------

_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_MEETING_CODE = re.compile(r"^[a-z]{3}-[a-z]{4}-[a-z]{3}$")


def space_name(value: str) -> str:
    """`spaces/<id>` from a space name, a bare id, a meeting code or a meet.google.com link.

    The Meet API accepts a meeting code in place of the space id
    (`spaces/abc-mnop-xyz`), so a code is passed through as one.
    """
    text = (value or "").strip()
    if not text:
        raise ValueError("A meeting is required: a space name, a meeting code or a Meet link.")
    match = re.match(r"^(?:https?://)?meet\.google\.com/([A-Za-z0-9_-]+)/?(?:\?.*)?$", text)
    if match:
        text = match.group(1)
    if text.startswith("spaces/"):
        text = text[len("spaces/") :]
    if not _ID.match(text):
        raise ValueError(
            f"{value!r} is not a Meet space name ('spaces/<id>'), "
            "meeting code ('abc-mnop-xyz') or Meet link."
        )
    return f"spaces/{text}"


def conference_record_name(value: str) -> str:
    """`conferenceRecords/<id>` from that name or the bare id."""
    text = (value or "").strip()
    if text.startswith("conferenceRecords/"):
        text = text[len("conferenceRecords/") :]
    if not text or not _ID.match(text):
        raise ValueError(
            f"{value!r} is not a conference record ('conferenceRecords/<id>'); "
            "get one from meet_list_conference_records."
        )
    return f"conferenceRecords/{text}"


def participant_name(value: str) -> str:
    """Validate a full participant name, `conferenceRecords/<id>/participants/<id>`."""
    text = (value or "").strip()
    parts = text.split("/")
    if (
        len(parts) != 4
        or parts[0] != "conferenceRecords"
        or parts[2] != "participants"
        or not all(_ID.match(p) for p in (parts[1], parts[3]))
    ):
        raise ValueError(
            f"{value!r} is not a participant ('conferenceRecords/<id>/participants/<id>'); "
            "get one from meet_list_participants."
        )
    return text


def is_meeting_code(value: str) -> bool:
    return bool(_MEETING_CODE.match(value))


# -- result shapes ------------------------------------------------------------


def participant_view(participant: dict[str, Any]) -> dict[str, Any]:
    """One participant, with whichever of the three identity kinds it has flattened."""
    out: dict[str, Any] = {"name": participant.get("name")}
    if participant.get("signedinUser"):
        user = participant["signedinUser"]
        out.update(kind="signed_in", display_name=user.get("displayName"), user=user.get("user"))
    elif participant.get("anonymousUser"):
        out.update(kind="anonymous", display_name=participant["anonymousUser"].get("displayName"))
    elif participant.get("phoneUser"):
        out.update(kind="phone", display_name=participant["phoneUser"].get("displayName"))
    for key, alias in (("earliestStartTime", "joined_at"), ("latestEndTime", "left_at")):
        if participant.get(key):
            out[alias] = participant[key]
    return out
