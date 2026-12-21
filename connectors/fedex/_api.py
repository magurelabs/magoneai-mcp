"""FedEx API access for the FedEx connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own FedEx developer project keys arrive as headers on every call.
Each call swaps them for a short-lived bearer token at `/oauth/token` and uses
it once; nothing is kept between calls. The host is one of two fixed FedEx
hosts chosen by the `X-Fedex-Environment` header, never a URL from the caller,
so a header cannot point a request somewhere else.
"""

import re
from datetime import date
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

HOSTS = {
    "production": "https://apis.fedex.com",
    "sandbox": "https://apis-sandbox.fedex.com",
}
TIMEOUT = 30.0

_TRACKING = re.compile(r"^[A-Za-z0-9~-]{6,40}$")
_ACCOUNT = re.compile(r"^[0-9]{5,9}$")
_COUNTRY = re.compile(r"^[A-Za-z]{2}$")
_POSTAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 -]{0,13}$")
_STATE = re.compile(r"^[A-Za-z0-9]{1,3}$")
_SHIP_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ENUM = re.compile(r"^[A-Z0-9_]{2,60}$")

MAX_TEXT = 100


def settings(credentials: dict | None) -> tuple[str, str, str]:
    """(host, client id, client secret) for this call, or ValueError."""
    creds = credentials or {}
    client_id = (creds.get("fedex_client_id") or "").strip()
    secret = (creds.get("fedex_client_secret") or "").strip()
    if not client_id or not secret:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No FedEx keys. Send the X-Fedex-Client-Id and X-Fedex-Client-Secret headers "
            "(the API key and secret key of a project on the FedEx Developer Portal)."
        )
    environment = (creds.get("fedex_environment") or "production").strip().lower()
    if environment not in HOSTS:
        raise ValueError("X-Fedex-Environment must be 'production' or 'sandbox'.")
    return HOSTS[environment], client_id, secret


def account_number(credentials: dict | None) -> str:
    number = ((credentials or {}).get("fedex_account_number") or "").strip()
    if not _ACCOUNT.match(number):
        raise ValueError(
            "Rates need a FedEx account number. Send it as the X-Fedex-Account-Number header "
            "(digits only, as shown in the FedEx Developer Portal project)."
        )
    return number


def tracking_number(value: str | None) -> str:
    text = (value or "").strip()
    if not _TRACKING.match(text):
        raise ValueError(f"{text[:40]!r} is not a FedEx tracking number.")
    return text


def country(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _COUNTRY.match(text):
        raise ValueError(f"{name} must be a two-letter country code such as 'US'.")
    return text.upper()


def postal(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _POSTAL.match(text):
        raise ValueError(f"{name} is not a postal code.")
    return text


def state(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _STATE.match(text):
        raise ValueError(f"{name} must be a state or province code such as 'TX'.")
    return text.upper()


def short_text(value: str | None, name: str, *, limit: int = MAX_TEXT) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > limit or not text.isprintable():
        raise ValueError(f"{name} is too long or has control characters.")
    return text


def enum(value: str | None, name: str) -> str:
    text = (value or "").strip().upper()
    if not _ENUM.match(text):
        raise ValueError(f"{name} must be a FedEx code such as 'YOUR_PACKAGING'.")
    return text


def ship_date(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _SHIP_DATE.match(text):
        raise ValueError("ship_date must be a date like 2026-01-31.")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("ship_date is not a real date.") from exc
    return text


def _message(response: httpx.Response) -> str:
    """The first message of a FedEx error body of any shape."""
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            code = errors[0].get("code")
            text = errors[0].get("message") or ""
            return f"{code}: {text}" if code else str(text)
        if isinstance(body.get("error_description"), str):
            return body["error_description"]
    return response.text


def _scrub(text: str, *secrets: str) -> str:
    # upstream_error only recognises credential-shaped text; the caller's own keys are
    # known exactly, so they are removed whatever the text around them looks like.
    for secret in secrets:
        text = text.replace(secret, "[redacted]")
    return upstream_error(text)


async def post(credentials: dict | None, path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Get a bearer token with the caller's keys, then POST `body` to a FedEx path."""
    host, client_id, secret = settings(credentials)
    try:
        async with httpx.AsyncClient(base_url=host, timeout=TIMEOUT) as client:
            token_response = await client.post(
                "/oauth/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": client_id,
                    "client_secret": secret,
                },
            )
            if token_response.is_error:
                text = _scrub(_message(token_response), client_id, secret)
                hint = (
                    " Check the keys, and that X-Fedex-Environment matches them: sandbox keys "
                    "only work with 'sandbox'."
                    if token_response.status_code in (400, 401, 403)
                    else ""
                )
                raise ValueError(
                    f"FedEx refused the keys ({token_response.status_code}): {text}.{hint}"
                )
            try:
                token = str(token_response.json()["access_token"]).strip()
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError("FedEx sent no access token.") from exc
            if not token:
                raise ValueError("FedEx sent no access token.")
            response = await client.post(
                path,
                json=body,
                headers={"Authorization": f"Bearer {token}", "X-locale": "en_US"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("FedEx timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach FedEx. Try again.") from exc
    if response.is_error:
        text = _scrub(_message(response), client_id, secret, token)
        raise ValueError(f"FedEx answered {response.status_code}: {text}")
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError("FedEx returned a response that was not JSON.") from exc
    return data if isinstance(data, dict) else {}
