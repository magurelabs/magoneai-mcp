"""Microsoft Graph access for the microsoft_excel connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

Delegated flow, as the other Microsoft connectors here: the caller sends the
signed-in user's refresh token and the Azure app's client id, secret and tenant,
and each call exchanges them for an access token. Nothing is cached. Both hosts
are fixed (`login.microsoftonline.com` and `graph.microsoft.com`); the tenant is
only a path segment and is checked to look like one. Every id, name and address
that goes into a Graph path is checked, and then percent-encoded, so caller text
cannot add a segment or a query.
"""

import re
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import httpx

from magone_mcp_core import UpstreamError
from magone_mcp_core.redact import upstream_error

GRAPH_URL = "https://graph.microsoft.com/v1.0"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"  # noqa: S105 (a URL)
# Ask for whatever the app was consented for; a token without Files.Read then fails at
# Graph with a 403 that says so, not at the token endpoint with a consent error.
REFRESH_SCOPE = "https://graph.microsoft.com/.default offline_access"
TIMEOUT = 30.0
MAX_CELLS = 5000
MAX_TEXT_CHARS = 500
MAX_PAGE_SIZE = 200
MAX_QUERY_CHARS = 200

_ID = re.compile(r"^[A-Za-z0-9!_-]{1,200}$")
_TENANT = re.compile(
    r"^(?:common|organizations|consumers|[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
    r"|[A-Za-z0-9][A-Za-z0-9.-]{0,252})$"
)
# Excel itself forbids / \ ? * : [ ] in a sheet name; `#` is legal and is percent-encoded.
_NAME = re.compile(r"^[^\x00-\x1f/\\?\[\]*:]{1,255}$")
# Letters of any language (a table may be called "Données" or "مبيعات"), digits, _ . { } -
_TABLE = re.compile(r"^[\w.{}-]{1,255}$")
_CELL = r"[A-Za-z]{1,3}[1-9][0-9]{0,6}"
_ADDRESS = re.compile(rf"^({_CELL})(?::({_CELL}))?$")


def credential_set(credentials: dict | None) -> dict[str, str]:
    creds = credentials or {}
    refresh = (creds.get("microsoft_refresh_token") or "").strip()
    client_id = (creds.get("microsoft_client_id") or "").strip()
    secret = (creds.get("microsoft_client_secret") or "").strip()
    tenant = (creds.get("microsoft_tenant_id") or "").strip() or "common"
    if not refresh:
        raise ValueError("Missing X-Microsoft-Refresh-Token header.")
    if not client_id or not secret:
        raise ValueError(
            "Missing OAuth credentials. Pass X-Microsoft-Client-Id and "
            "X-Microsoft-Client-Secret headers."
        )
    if not _TENANT.match(tenant):
        raise ValueError("X-Microsoft-Tenant-Id is not a tenant id or domain.")
    return {"refresh": refresh, "client_id": client_id, "secret": secret, "tenant": tenant}


def _scrub(text: str, secrets: list[str]) -> str:
    """Known secrets removed exactly, then anything credential-shaped."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return upstream_error(text)


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json() if response.content else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def access_token(credentials: dict | None) -> tuple[str, list[str]]:
    """Exchange the refresh token for an access token; also return every secret in play."""
    c = credential_set(credentials)
    secrets = [c["refresh"], c["secret"], c["client_id"]]
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                TOKEN_URL.format(tenant=c["tenant"]),
                data={
                    "client_id": c["client_id"],
                    "client_secret": c["secret"],
                    "refresh_token": c["refresh"],
                    "grant_type": "refresh_token",
                    "scope": REFRESH_SCOPE,
                },
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Microsoft sign-in timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Microsoft sign-in. Try again.") from exc
    body = _json(response)
    if response.is_error:
        detail = str(body.get("error_description") or body.get("error") or "no detail")
        raise ValueError(
            f"Microsoft refused the refresh token ({response.status_code}): "
            f"{_scrub(detail, secrets)[:MAX_TEXT_CHARS]}"
        )
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise ValueError("Microsoft sign-in returned no access token.")
    return token, [*secrets, token]


def item_id(value: str | None, name: str) -> str:
    text = (value or "").strip()
    if not _ID.match(text):
        raise ValueError(f"{name} is not a OneDrive or SharePoint id (letters, digits, ! _ -).")
    return text


def _segment(value: str | None, name: str, pattern: re.Pattern[str]) -> str:
    text = (value or "").strip()
    if not pattern.match(text) or ".." in text or not text.strip("."):
        raise ValueError(f"{name} is not a valid name or id.")
    return quote(text, safe="")


def worksheet_segment(value: str | None) -> str:
    return _segment(value, "worksheet", _NAME)


def table_segment(value: str | None) -> str:
    return _segment(value, "table", _TABLE)


def drive_item(item: str, drive: str | None) -> str:
    """`/me/drive/items/{id}` or, for a file in another drive, `/drives/{drive}/items/{id}`."""
    file_id = item_id(item, "item_id")
    if drive is None or not drive.strip():
        return f"/me/drive/items/{file_id}"
    return f"/drives/{item_id(drive, 'drive_id')}/items/{file_id}"


def a1_address(value: str | None) -> tuple[str, int]:
    """A cell or block like 'A1' or 'B2:F40', and how many cells it covers."""
    text = (value or "").strip().upper()
    match = _ADDRESS.match(text)
    if not match:
        raise ValueError("address must be a cell or block like A1 or B2:F40.")
    first, last = match.group(1), match.group(2)
    if last is None:
        return text, 1
    cells = (_cells(first), _cells(last))
    rows = abs(cells[1][0] - cells[0][0]) + 1
    cols = abs(cells[1][1] - cells[0][1]) + 1
    return text, rows * cols


def _cells(ref: str) -> tuple[int, int]:
    letters = re.match(r"[A-Z]+", ref).group(0)
    column = 0
    for char in letters:
        column = column * 26 + (ord(char) - 64)
    return int(ref[len(letters) :]), column


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def clip(value: Any) -> Any:
    """Cell text a person typed, cut to a sane length for a model to read."""
    if isinstance(value, str) and len(value) > MAX_TEXT_CHARS:
        return value[:MAX_TEXT_CHARS] + "..."
    return value


def skip_token(next_link: Any) -> str | None:
    """The `$skiptoken` out of a Graph `@odata.nextLink`; the link itself is never followed."""
    if not isinstance(next_link, str):
        return None
    values = parse_qs(urlsplit(next_link).query)
    for key, found in values.items():
        if key.lower() == "$skiptoken" and found:
            return found[0]
    return None


async def get(
    credentials: dict | None,
    path: str,
    params: dict[str, Any] | None = None,
    signed_in: tuple[str, list[str]] | None = None,
) -> dict[str, Any]:
    """One authenticated Graph GET, `path` already built from checked parts.

    `signed_in` reuses a sign-in from `access_token` so a tool that makes several calls
    exchanges the refresh token once.
    """
    token, secrets = signed_in or await access_token(credentials)
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                f"{GRAPH_URL}{path}",
                params=clean,
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Microsoft Graph timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Microsoft Graph. Try again.") from exc
    if response.is_error:
        raise graph_error(response, secrets)
    return _json(response)


def graph_error(response: httpx.Response, secrets: list[str]) -> UpstreamError:
    status = response.status_code
    error = _json(response).get("error")
    detail = ""
    if isinstance(error, dict):
        detail = str(error.get("message") or error.get("code") or "")
    detail = _scrub(detail or response.text[:300], secrets)[:300]
    if status == 401:
        message = "Authentication failed. Check the Microsoft credential headers."
    elif status == 403:
        message = (
            "Access denied. The app needs the Files.Read.All permission to read files in other "
            "drives or SharePoint (Files.Read covers only the user's own OneDrive; Files.ReadWrite "
            "if Microsoft refuses both), and the user needs access to the file. Personal OneDrive "
            "is not supported by Microsoft's Excel API."
        )
    elif status == 404:
        message = (
            "Not found. Check the item, worksheet or table: it must be an .xlsx file in "
            "OneDrive or SharePoint."
        )
    elif status == 429:
        message = "Microsoft Graph says too many requests. Try again later."
    else:
        message = f"Microsoft Graph answered {status}: {detail}"
    return UpstreamError.from_status(message, status, response.headers)
