"""Microsoft Graph access for the To Do connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller sends a Microsoft OAuth refresh token and the app registration it
was issued to, as headers on every call. Nothing here stores a token: each call
exchanges the refresh token for a short-lived access token.
"""

from typing import Any
from urllib.parse import quote

import httpx

GRAPH_API_URL = "https://graph.microsoft.com/v1.0"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"  # noqa: S105
TIMEOUT = 30.0


class GraphNotFoundError(ValueError):
    """A real Graph 404, so "that list or task does not exist" is not guessed from text."""


def path_segment(value: str) -> str:
    """An id as one URL path segment: Graph ids can contain `=`, and an id must
    never be able to add a path of its own."""
    return quote(value, safe="")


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
    if response.status_code >= 400:
        try:
            description = response.json().get("error_description", "")
        except ValueError:
            description = ""
        raise ValueError(
            f"Microsoft rejected the token refresh ({response.status_code}): "
            f"{description or response.text[:300]}"
        )
    token = response.json().get("access_token")
    if not token:
        raise ValueError("Microsoft's token endpoint returned no access_token.")
    return token


async def graph_request(
    credentials: dict,
    method: str,
    endpoint: str,
    *,
    json_data: dict | None = None,
    params: dict | None = None,
) -> dict[str, Any]:
    """Call Graph as the caller. A 204 comes back as `{}`."""
    token = await access_token(credentials)
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.request(
            method,
            f"{GRAPH_API_URL}{endpoint}",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=json_data,
            params=params,
        )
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
        try:
            message = response.json().get("error", {}).get("message", "")
        except ValueError:
            message = ""
        raise ValueError(f"Graph error ({response.status_code}): {message or response.text[:300]}")
    if response.status_code == 204 or not response.content:
        return {}
    return response.json()
