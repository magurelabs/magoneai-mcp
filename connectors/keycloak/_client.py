"""Keycloak Admin REST API client: which server, the token, one request helper.

The connector signs in as a confidential client's service account (the
client credentials grant) and calls the realm's admin API with that token.
The client secret travels only in the token request's form body and the
token only in the `Authorization` header, never in a URL, so httpx's request
log carries neither.

A server address the caller sends (`X-Keycloak-Url`) is fetched by this
server, so it must be https and pass the repository's one SSRF check before
the first request, and every connection is checked again for the address it
actually reached.
An address the operator sets (`KEYCLOAK_URL`) is trusted as configured, so
an operator can point the connector at a Keycloak on a private network.
"""

import os
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from magone_mcp_core import InvalidURL, SSRFBlocked, validate_url
from magone_mcp_core.net import reject_blocked_peer
from magone_mcp_core.redact import upstream_error

REQUEST_TIMEOUT_SECONDS = 30.0

URL_HEADER = "X-Keycloak-Url"
REALM_HEADER = "X-Keycloak-Realm"
CLIENT_ID_HEADER = "X-Keycloak-Client-Id"
SECRET_HEADER = "X-Keycloak-Client-Secret"  # noqa: S105 - a header name
CREDENTIAL_HEADERS = [URL_HEADER, REALM_HEADER, CLIENT_ID_HEADER, SECRET_HEADER]

USER_AGENT = "magoneai-keycloak/0.1.0 (+https://github.com/magurelabs/magoneai-mcp)"

# The realm-management roles the tools use, for the hint on a 403.
SERVICE_ACCOUNT_ROLES = "view-users, query-users, manage-users, query-groups and view-realm"


def _required(credentials: dict[str, str], key: str, header: str, what: str) -> str:
    value = (credentials.get(key) or "").strip()
    if not value:
        raise ValueError(f"No Keycloak {what}. Send it as the {header} header.")
    return value


def path_part(value: str, what: str) -> str:
    """One URL path segment (an id, a realm or a role name), encoded so it stays one."""
    text = (value or "").strip()
    if not text or text in (".", "..") or len(text) > 255:
        raise ValueError(f"{value!r} is not a valid Keycloak {what}.")
    return quote(text, safe="")


def server_url(credentials: dict[str, str]) -> tuple[str, bool]:
    """The server's base URL, and whether it came from the caller and is checked."""
    sent = (credentials.get("keycloak_url") or "").strip()
    if sent:
        try:
            # https only: the client secret goes to this address.
            validate_url(sent, allowed_schemes={"https"})
        except (InvalidURL, SSRFBlocked) as exc:
            raise ValueError(f"{URL_HEADER} refused: {exc}.") from None
        return sent.rstrip("/"), True
    configured = os.getenv("KEYCLOAK_URL", "").strip()
    if configured:
        return configured.rstrip("/"), False
    raise ValueError(
        f"No Keycloak server. Send its base URL as the {URL_HEADER} header, "
        "for example https://sso.example.com."
    )


def _body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _message(body: Any, response: httpx.Response) -> str:
    """Keycloak's reason, from whichever of its error shapes it used."""
    if isinstance(body, dict):
        text = body.get("errorMessage") or body.get("error_description") or body.get("error")
        if text:
            field = body.get("field")
            return f"{field}: {text}" if field else str(text)
    return response.text or "no body"


def _error(response: httpx.Response, *, signing_in: bool = False) -> dict[str, Any]:
    status = response.status_code
    message = upstream_error(_message(_body(response), response), limit=300).rstrip(".")
    text = f"Keycloak answered {status}: {message}."
    if signing_in and status in (400, 401):
        text += (
            f" The client was refused: check {CLIENT_ID_HEADER} and {SECRET_HEADER}, and "
            "that the client has Client authentication and Service accounts turned on."
        )
    elif signing_in and status == 404:
        text += f" Check {REALM_HEADER} and that {URL_HEADER} is the server's base URL."
    elif status == 401:
        text += (
            " The admin API did not accept the client's token. On Keycloak 26.8.2 and "
            "later, add the kc-admin-api client scope to the client."
        )
    elif status == 403:
        text += (
            " The client's service account lacks a role this needs; give it the "
            f"realm-management roles {SERVICE_ACCOUNT_ROLES}."
        )
    elif 300 <= status < 400:
        text = (
            f"Keycloak answered {status}, a redirect. Set {URL_HEADER} to the server's "
            "base URL (some servers serve Keycloak under /auth)."
        )
    return {"error": text, "status": status}


class Keycloak:
    """One signed-in connection, for the length of one tool call."""

    def __init__(self, credentials: dict[str, str]) -> None:
        self.base, self.checked = server_url(credentials)
        self.realm = path_part(
            _required(credentials, "keycloak_realm", REALM_HEADER, "realm"), "realm"
        )
        self._login_form = {
            "grant_type": "client_credentials",
            "client_id": _required(
                credentials, "keycloak_client_id", CLIENT_ID_HEADER, "client id"
            ),
            "client_secret": _required(
                credentials, "keycloak_client_secret", SECRET_HEADER, "client secret"
            ),
        }
        self._token: str | None = None
        # Created last, so a refused credential above leaves nothing to close.
        self._http = httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}
        )

    async def __aenter__(self) -> "Keycloak":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        response = await self._http.request(method, url, **kwargs)
        if self.checked:
            reject_blocked_peer(response)
        return response

    async def _sign_in(self) -> dict[str, Any] | None:
        """Fetch the service account's token; an error dict if that failed."""
        response = await self._send(
            "POST",
            f"{self.base}/realms/{self.realm}/protocol/openid-connect/token",
            data=self._login_form,
        )
        if response.status_code >= 300:
            return _error(response, signing_in=True)
        body = _body(response)
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            return {"error": "Keycloak signed the client in but returned no access token."}
        self._token = token
        return None

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> dict[str, Any]:
        """One admin API call: `{"result": ..., "location": ...}` or `{"error": ...}`."""
        try:
            if self._token is None and (failed := await self._sign_in()):
                return failed
            response = await self._send(
                method,
                f"{self.base}/admin/realms/{self.realm}/{path.lstrip('/')}",
                headers={"Authorization": f"Bearer {self._token}"},
                params={k: v for k, v in (params or {}).items() if v is not None} or None,
                json=json_body,
            )
        except SSRFBlocked as exc:
            return {"error": f"{URL_HEADER} refused: {exc}."}
        except httpx.HTTPError as exc:
            return {"error": f"Could not reach Keycloak ({type(exc).__name__}). Try again."}
        if response.status_code >= 300:
            return _error(response)
        out: dict[str, Any] = {"result": _body(response) if response.content else None}
        if response.headers.get("location"):
            out["location"] = response.headers["location"]
        return out


async def call(
    credentials: dict[str, str], method: str, path: str, **kwargs: Any
) -> dict[str, Any]:
    """A single admin API call on its own connection."""
    async with Keycloak(credentials) as kc:
        return await kc.request(method, path, **kwargs)


# -- result shapes ------------------------------------------------------------
# Keycloak objects carry admin-console fields an agent never acts on; the tools
# return the ones that matter, in snake_case.


def iso_time(millis: Any) -> str | None:
    """Keycloak's epoch milliseconds as an ISO 8601 UTC time."""
    if not isinstance(millis, int | float) or isinstance(millis, bool):
        return None
    return datetime.fromtimestamp(millis / 1000, tz=UTC).isoformat()


def slim_user(user: Any) -> dict[str, Any] | None:
    if not isinstance(user, dict):
        return None
    out = {
        "id": user.get("id"),
        "username": user.get("username"),
        "email": user.get("email"),
        "first_name": user.get("firstName"),
        "last_name": user.get("lastName"),
        "enabled": user.get("enabled"),
        "email_verified": user.get("emailVerified"),
        "created_at": iso_time(user.get("createdTimestamp")),
    }
    if user.get("requiredActions"):
        out["required_actions"] = user["requiredActions"]
    return {k: v for k, v in out.items() if v is not None}


def slim_group(group: Any) -> dict[str, Any] | None:
    if not isinstance(group, dict):
        return None
    out = {
        "id": group.get("id"),
        "name": group.get("name"),
        "path": group.get("path"),
        "subgroup_count": group.get("subGroupCount"),
    }
    # A search answers with the top-level groups and the matches nested inside.
    nested = [slim_group(g) for g in group.get("subGroups") or [] if isinstance(g, dict)]
    if nested:
        out["subgroups"] = nested
    return {k: v for k, v in out.items() if v is not None}


def slim_role(role: Any) -> dict[str, Any] | None:
    if not isinstance(role, dict):
        return None
    out = {"name": role.get("name"), "description": role.get("description")}
    if role.get("composite"):
        out["composite"] = True
    return {k: v for k, v in out.items() if v is not None}


def slim_session(session: Any) -> dict[str, Any] | None:
    if not isinstance(session, dict):
        return None
    clients = session.get("clients")
    out = {
        "id": session.get("id"),
        "ip_address": session.get("ipAddress"),
        "started_at": iso_time(session.get("start")),
        "last_access_at": iso_time(session.get("lastAccess")),
        "clients": sorted(clients.values()) if isinstance(clients, dict) else None,
    }
    return {k: v for k, v in out.items() if v is not None}


def as_list(result: Any) -> list[Any]:
    return result if isinstance(result, list) else []
