"""Microsoft Graph access for the To Do connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller sends a Microsoft OAuth refresh token and the app registration it
was issued to, as headers on every call. Nothing here stores a token: a tool
exchanges the refresh token once for a short-lived access token and reuses it
for the Graph calls that one tool makes.
"""

from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse

import httpx

from magone_mcp_core.redact import upstream_error

GRAPH_API_URL = "https://graph.microsoft.com/v1.0"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"  # noqa: S105
TIMEOUT = 30.0

# The only query parameters a page cursor may carry back to Graph. A cursor is
# opaque to the caller, so it must never be able to steer a request elsewhere.
CURSOR_KEYS = ("$skiptoken", "$skip")
MAX_CURSOR_CHARS = 2000


class GraphNotFoundError(ValueError):
    """A real Graph 404, so "that list or task does not exist" is not guessed from text."""


def path_segment(value: str | None, what: str) -> str:
    """An id as exactly one URL path segment.

    Graph ids can contain `=`, so the id is percent-encoded. That alone is not
    enough: `..` and `.` survive encoding, and an HTTP client then collapses
    them, so `DELETE .../tasks/..` would become `DELETE .../lists/<id>` and
    delete the whole list. An empty id would address the collection itself.
    """
    text = (value or "").strip()
    if not text or text in (".", ".."):
        raise ValueError(f"{what} is missing or not a valid id. Get one from the list tools.")
    return quote(text, safe="")


def next_cursor(data: dict[str, Any]) -> str | None:
    """An opaque cursor for the page after this one, or None on the last page."""
    link = data.get("@odata.nextLink")
    if not link:
        return None
    query = dict(parse_qsl(urlparse(link).query))
    kept = {key: query[key] for key in CURSOR_KEYS if key in query}
    return urlencode(kept) if kept else None


def cursor_params(cursor: str | None) -> dict[str, str]:
    """The query parameters a cursor stands for, or ValueError if it is not one of ours."""
    if not cursor:
        return {}
    if len(cursor) > MAX_CURSOR_CHARS:
        raise ValueError("cursor is not valid. Use the next_cursor a previous call returned.")
    pairs = parse_qsl(cursor, keep_blank_values=True)
    if not pairs or any(key not in CURSOR_KEYS for key, _ in pairs):
        raise ValueError("cursor is not valid. Use the next_cursor a previous call returned.")
    return dict(pairs)


async def access_token(credentials: dict) -> str:
    """Exchange the caller's refresh token for an access token."""
    refresh_token = credentials.get("microsoft_refresh_token")
    if not refresh_token:
        raise ValueError("Missing X-Microsoft-Refresh-Token header.")
    client_id = credentials.get("microsoft_client_id")
    client_secret = credentials.get("microsoft_client_secret")
    if not client_id or not client_secret:
        raise ValueError(
            "Missing OAuth app credentials. Send X-Microsoft-Client-Id and "
            "X-Microsoft-Client-Secret."
        )
    tenant = credentials.get("microsoft_tenant_id") or "common"

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                TOKEN_URL.format(tenant=tenant),
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                    "scope": "https://graph.microsoft.com/.default offline_access",
                },
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Microsoft's sign-in service timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Microsoft's sign-in service. Try again.") from exc
    if response.status_code >= 400:
        raise ValueError(
            f"Microsoft rejected the token refresh ({response.status_code}): "
            f"{upstream_error(_error_text(response))}"
        )
    token = response.json().get("access_token")
    if not token:
        raise ValueError("Microsoft's token endpoint returned no access_token.")
    return token


def _error_text(response: httpx.Response) -> str:
    """The vendor's own message from an error body, whatever shape the body has."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or "")
        description = body.get("error_description")
        if description:
            return str(description)
        if error:
            return str(error)
    return response.text[:300]


async def graph_request(
    credentials: dict,
    method: str,
    endpoint: str,
    *,
    json_data: dict | None = None,
    params: dict | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    """Call Graph as the caller. A 204 comes back as `{}`.

    Pass `token` to reuse an access token a tool already fetched, instead of
    exchanging the refresh token again for every call.
    """
    if token is None:
        token = await access_token(credentials)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.request(
                method,
                f"{GRAPH_API_URL}{endpoint}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=json_data,
                params=params,
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Microsoft Graph timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Microsoft Graph. Try again.") from exc
    if response.status_code == 401:
        raise ValueError("Microsoft rejected the access token. Re-authenticate the connection.")
    if response.status_code == 403:
        raise ValueError(
            "Access denied. The connection needs the Tasks.ReadWrite delegated permission "
            "(Tasks.Read for the read tools)."
        )
    if response.status_code == 404:
        raise GraphNotFoundError("That task list or task does not exist.")
    if response.status_code == 429:
        raise ValueError("Microsoft is rate limiting this connection. Try again shortly.")
    if response.status_code >= 400:
        raise ValueError(
            f"Graph error ({response.status_code}): {upstream_error(_error_text(response))}"
        )
    if response.status_code == 204 or not response.content:
        return {}
    return response.json()
