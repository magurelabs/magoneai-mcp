"""Google access for the Search Console connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller sends a Google OAuth refresh token and the OAuth client it was
issued to, as headers on every call. Nothing here stores a token: a tool
exchanges the refresh token once for a short-lived access token and reuses it
for the calls that one tool makes.
"""

from typing import Any
from urllib.parse import quote

import httpx

from magone_mcp_core.redact import upstream_error

TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
WEBMASTERS_URL = "https://www.googleapis.com/webmasters/v3"
INSPECTION_URL = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
# Search Console is read here and nowhere written, so the narrowest scope is asked for.
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
TIMEOUT = 30.0


def path_segment(value: str | None, what: str) -> str:
    """A site URL or sitemap URL as exactly one URL path segment.

    These values are URLs (`https://example.com/`) or `sc-domain:example.com`,
    full of characters that would otherwise add path segments, so they are
    percent-encoded as one. Encoding leaves `.` and `..` alone and an HTTP
    client then collapses them, so those and an empty value are refused.
    """
    text = (value or "").strip()
    if not text or text in (".", ".."):
        raise ValueError(f"{what} is missing or not valid. Get one from list_sites.")
    return quote(text, safe="")


def _message(response: httpx.Response) -> str:
    """The reason Google gave, whatever shape the error body has."""
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("status") or response.text)
        if isinstance(error, str):
            return str(body.get("error_description") or error)
    return response.text


async def access_token(credentials: dict | None) -> str:
    """Exchange the caller's refresh token for an access token."""
    creds = credentials or {}
    missing = [
        header
        for key, header in (
            ("google_refresh_token", "X-Google-Refresh-Token"),
            ("google_client_id", "X-Google-Client-Id"),
            ("google_client_secret", "X-Google-Client-Secret"),
        )
        if not (creds.get(key) or "").strip()
    ]
    if missing:
        raise ValueError(f"No Google login. Send the {', '.join(missing)} header(s).")
    form = {
        "client_id": creds["google_client_id"],
        "client_secret": creds["google_client_secret"],
        "refresh_token": creds["google_refresh_token"],
        "grant_type": "refresh_token",
        "scope": SCOPE,
    }
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(TOKEN_URL, data=form)
    except httpx.TimeoutException as exc:
        raise ValueError("Google timed out issuing a token. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Google to issue a token. Try again.") from exc
    if response.is_error:
        raise ValueError(
            f"Google refused the token request ({response.status_code}): "
            f"{upstream_error(_message(response))}"
        )
    try:
        token = response.json().get("access_token")
    except (ValueError, AttributeError):
        token = None
    if not token:
        raise ValueError("Google's token endpoint returned no access token.")
    return str(token)


async def google_request(
    credentials: dict | None,
    method: str,
    url: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    """One authenticated call. Pass `token` to reuse an access token already issued."""
    bearer = token or await access_token(credentials)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {bearer}"},
                json=json,
                params=params,
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Google timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Google. Try again.") from exc
    if response.is_error:
        raise ValueError(
            f"Search Console answered {response.status_code}: {upstream_error(_message(response))}"
        )
    if not response.content:
        return {}
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("Search Console returned a response that was not JSON.") from exc
    return body if isinstance(body, dict) else {}
