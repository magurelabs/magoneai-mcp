"""The keycloak connector: manage the users of one Keycloak realm.

16 tools, 7 of them proposed read-only.

Everything goes through Keycloak's Admin REST API as the service account of
a confidential client in the realm (`X-Keycloak-Url`, `X-Keycloak-Realm`,
`X-Keycloak-Client-Id`, `X-Keycloak-Client-Secret`). The service account
can do exactly what its realm-management roles allow, so a client with only
the view and query roles gets a read-only connection whatever tools a host
offers. Group and role changes, and deleting a user, have permission groups
of their own. No tool sets or returns a password: a person sets their own
through the email `keycloak_send_account_email` sends.
"""

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._client import (
    CREDENTIAL_HEADERS,
    Keycloak,
    as_list,
    call,
    path_part,
    slim_group,
    slim_role,
    slim_session,
    slim_user,
)

SERVER_NAME = "keycloak"
SERVER_VERSION = "0.1.0"

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Manage Keycloak users, their groups, roles and sessions in one realm.",
)

READ_GROUP = "read_keycloak"
WRITE_GROUP = "manage_keycloak_users"
# Groups and realm roles decide what a person may do, so changing them is
# granted apart from editing accounts.
ACCESS_GROUP = "manage_keycloak_access"
# Deleting a person's account cannot be undone, so a host can grant managing
# users without granting it.
DELETE_GROUP = "delete_keycloak_users"

UserId = Annotated[str, Field(description="User id, from keycloak_list_users.")]
GroupId = Annotated[str, Field(description="Group id, from keycloak_list_groups.")]
RoleNames = Annotated[
    list[str],
    Field(description="Realm role names, 1 to 20, from keycloak_list_realm_roles.", max_length=20),
]
Search = Annotated[str | None, Field(description="Only results whose name contains this text.")]
First = Annotated[int, Field(description="Skip this many results, to read the next page.", ge=0)]
Limit = Annotated[int, Field(description="How many results, 1 to 100.", ge=1, le=100)]

AccountAction = Literal["UPDATE_PASSWORD", "VERIFY_EMAIL", "CONFIGURE_TOTP", "UPDATE_PROFILE"]

CANNOT_SIGN_IN_YET = (
    "No password is set, so the person cannot sign in yet. Send them "
    "keycloak_send_account_email with UPDATE_PASSWORD to set their own."
)


def _page(items: list[Any], first: int, max_: int) -> dict[str, Any]:
    """`next_first` when the page is full, so there may be more."""
    return {"next_first": first + max_} if len(items) == max_ else {}


async def _listed(
    credentials: dict, path: str, key: str, shape: Any, params: dict[str, Any]
) -> dict[str, Any]:
    """One page of a list endpoint, shaped."""
    response = await call(credentials, "GET", path, params=params)
    if "error" in response:
        return response
    items = [shape(i) for i in as_list(response["result"]) if isinstance(i, dict)]
    out: dict[str, Any] = {"count": len(items), key: items}
    if "first" in params:
        out.update(_page(items, params["first"], params["max"]))
    return out


async def _realm_roles(kc: Keycloak, names: list[str]) -> dict[str, Any]:
    """The role representations Keycloak's role-mapping calls take, by name."""
    roles = []
    for name in dict.fromkeys(names):
        response = await kc.request("GET", f"roles/{path_part(name, 'role name')}")
        if "error" in response:
            if response.get("status") == 404:
                response["error"] = f"No realm role named {name!r}. See keycloak_list_realm_roles."
            return response
        role = response["result"]
        if isinstance(role, dict):
            roles.append({k: role.get(k) for k in ("id", "name")})
    return {"roles": roles}


async def _change_roles(
    credentials: dict, user_id: str, role_names: list[str], method: str
) -> dict[str, Any]:
    user = path_part(user_id, "user id")
    if not role_names:
        raise ValueError("Give at least one realm role name.")
    async with Keycloak(credentials) as kc:
        found = await _realm_roles(kc, role_names)
        if "error" in found:
            return found
        response = await kc.request(
            method, f"users/{user}/role-mappings/realm", json_body=found["roles"]
        )
    if "error" in response:
        return response
    return {"user_id": user_id, "roles": [r["name"] for r in found["roles"]]}


async def _membership(
    credentials: dict, user_id: str, group_id: str, method: str
) -> dict[str, Any]:
    user = path_part(user_id, "user id")
    group = path_part(group_id, "group id")
    response = await call(credentials, method, f"users/{user}/groups/{group}")
    if "error" in response:
        return response
    return {"user_id": user_id, "group_id": group_id}


# -- reading -------------------------------------------------------------------


@server.tool(
    name="keycloak_list_users",
    description=(
        "List or search the users of the realm. The search matches usernames, "
        "emails and names that start with the text; wrap it in * to match anywhere."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_list_users(
    credentials: dict,
    search: Annotated[
        str | None,
        Field(description="Start of a username, email or name, or *text* to match anywhere."),
    ] = None,
    enabled: Annotated[
        bool | None, Field(description="Only enabled (true) or disabled (false) users.")
    ] = None,
    first: First = 0,
    limit: Limit = 50,
) -> dict[str, Any]:
    """One page of users."""
    params = {
        "search": search,
        "enabled": None if enabled is None else str(enabled).lower(),
        "briefRepresentation": "true",
        "first": first,
        "max": limit,
    }
    return await _listed(credentials, "users", "users", slim_user, params)


@server.tool(
    name="keycloak_get_user",
    description=(
        "Get one user: name, email, whether the account is enabled and verified, "
        "the actions it must complete at next sign-in, and whether it has a password."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_get_user(credentials: dict, user_id: UserId) -> dict[str, Any]:
    """One user and whether they can sign in with a password."""
    user = path_part(user_id, "user id")
    async with Keycloak(credentials) as kc:
        response = await kc.request("GET", f"users/{user}")
        if "error" in response:
            return response
        creds = await kc.request("GET", f"users/{user}/credentials")
    out: dict[str, Any] = {"user": slim_user(response["result"])}
    if "error" not in creds:
        out["has_password"] = any(
            isinstance(c, dict) and c.get("type") == "password" for c in as_list(creds["result"])
        )
    return out


@server.tool(
    name="keycloak_get_user_access",
    description="List the groups a user belongs to and the realm roles assigned to them directly.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_get_user_access(credentials: dict, user_id: UserId) -> dict[str, Any]:
    """A user's groups and direct realm roles."""
    user = path_part(user_id, "user id")
    async with Keycloak(credentials) as kc:
        groups = await kc.request("GET", f"users/{user}/groups")
        if "error" in groups:
            return groups
        roles = await kc.request("GET", f"users/{user}/role-mappings/realm")
    if "error" in roles:
        return roles
    return {
        "user_id": user_id,
        "groups": [slim_group(g) for g in as_list(groups["result"]) if isinstance(g, dict)],
        "realm_roles": [slim_role(r) for r in as_list(roles["result"]) if isinstance(r, dict)],
    }


@server.tool(
    name="keycloak_list_groups",
    description=(
        "List or search the realm's groups. Top-level groups are listed; a search "
        "also finds matching subgroups."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_list_groups(
    credentials: dict,
    search: Search = None,
    first: First = 0,
    limit: Limit = 50,
) -> dict[str, Any]:
    """One page of groups."""
    params = {"search": search, "briefRepresentation": "true", "first": first, "max": limit}
    return await _listed(credentials, "groups", "groups", slim_group, params)


@server.tool(
    name="keycloak_list_group_members",
    description="List the users who are direct members of a group.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_list_group_members(
    credentials: dict,
    group_id: GroupId,
    first: First = 0,
    limit: Limit = 50,
) -> dict[str, Any]:
    """One page of a group's members."""
    group = path_part(group_id, "group id")
    params = {"briefRepresentation": "true", "first": first, "max": limit}
    out = await _listed(credentials, f"groups/{group}/members", "members", slim_user, params)
    return out if "error" in out else {"group_id": group_id, **out}


@server.tool(
    name="keycloak_list_realm_roles",
    description="List or search the realm's roles, the ones keycloak_assign_realm_roles assigns.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_list_realm_roles(
    credentials: dict,
    search: Search = None,
    first: First = 0,
    limit: Limit = 50,
) -> dict[str, Any]:
    """One page of realm roles."""
    params = {"search": search, "briefRepresentation": "true", "first": first, "max": limit}
    return await _listed(credentials, "roles", "roles", slim_role, params)


@server.tool(
    name="keycloak_list_user_sessions",
    description=(
        "List a user's active sign-in sessions: when they started, from where, and into which apps."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def keycloak_list_user_sessions(credentials: dict, user_id: UserId) -> dict[str, Any]:
    """A user's active sessions."""
    user = path_part(user_id, "user id")
    out = await _listed(credentials, f"users/{user}/sessions", "sessions", slim_session, {})
    return out if "error" in out else {"user_id": user_id, **out}


# -- writing -------------------------------------------------------------------


@server.tool(
    name="keycloak_create_user",
    description=(
        "Create a user in the realm, enabled by default. No password is set: send "
        "keycloak_send_account_email with UPDATE_PASSWORD so the person sets their own."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def keycloak_create_user(
    credentials: dict,
    username: Annotated[str, Field(description="Username to sign in with.", min_length=1)],
    email: Annotated[str | None, Field(description="Email address.")] = None,
    first_name: Annotated[str | None, Field(description="First name.")] = None,
    last_name: Annotated[str | None, Field(description="Last name.")] = None,
    enabled: Annotated[
        bool,
        Field(description="Whether the account can sign in. Keycloak's own default is disabled."),
    ] = True,
    email_verified: Annotated[
        bool, Field(description="Mark the email as already verified.")
    ] = False,
) -> dict[str, Any]:
    """Create one user and return their id."""
    body = {
        "username": username,
        "email": email,
        "firstName": first_name,
        "lastName": last_name,
        "enabled": enabled,
        "emailVerified": email_verified,
    }
    response = await call(
        credentials, "POST", "users", json_body={k: v for k, v in body.items() if v is not None}
    )
    if "error" in response:
        return response
    user_id = (response.get("location") or "").rstrip("/").rsplit("/", 1)[-1] or None
    return {
        "created": True,
        "user_id": user_id,
        "username": username,
        "enabled": enabled,
        "warning": CANNOT_SIGN_IN_YET,
    }


@server.tool(
    name="keycloak_update_user",
    description=(
        "Change a user's name, email, or whether the account is enabled. Setting "
        "enabled to false stops the person signing in. Only the fields given change."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def keycloak_update_user(
    credentials: dict,
    user_id: UserId,
    email: Annotated[str | None, Field(description="New email address.")] = None,
    first_name: Annotated[str | None, Field(description="New first name.")] = None,
    last_name: Annotated[str | None, Field(description="New last name.")] = None,
    enabled: Annotated[
        bool | None, Field(description="Enable (true) or disable (false) the account.")
    ] = None,
    email_verified: Annotated[
        bool | None, Field(description="Mark the email as verified or not.")
    ] = None,
) -> dict[str, Any]:
    """Update only the fields given."""
    user = path_part(user_id, "user id")
    body = {
        "email": email,
        "firstName": first_name,
        "lastName": last_name,
        "enabled": enabled,
        "emailVerified": email_verified,
    }
    body = {k: v for k, v in body.items() if v is not None}
    if not body:
        raise ValueError("Nothing to change: give at least one field to update.")
    response = await call(credentials, "PUT", f"users/{user}", json_body=body)
    if "error" in response:
        return response
    return {"updated": True, "user_id": user_id, "changed": sorted(body)}


@server.tool(
    name="keycloak_add_user_to_group",
    description="Add a user to a group, so they get the group's roles.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=ACCESS_GROUP,
)
async def keycloak_add_user_to_group(
    credentials: dict, user_id: UserId, group_id: GroupId
) -> dict[str, Any]:
    """Join one group."""
    out = await _membership(credentials, user_id, group_id, "PUT")
    return out if "error" in out else {"added": True, **out}


@server.tool(
    name="keycloak_remove_user_from_group",
    description="Remove a user from a group, taking away the group's roles.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=ACCESS_GROUP,
)
async def keycloak_remove_user_from_group(
    credentials: dict, user_id: UserId, group_id: GroupId
) -> dict[str, Any]:
    """Leave one group."""
    out = await _membership(credentials, user_id, group_id, "DELETE")
    return out if "error" in out else {"removed": True, **out}


@server.tool(
    name="keycloak_assign_realm_roles",
    description="Assign realm roles to a user directly.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=ACCESS_GROUP,
)
async def keycloak_assign_realm_roles(
    credentials: dict, user_id: UserId, role_names: RoleNames
) -> dict[str, Any]:
    """Give a user realm roles."""
    out = await _change_roles(credentials, user_id, role_names, "POST")
    return out if "error" in out else {"assigned": True, **out}


@server.tool(
    name="keycloak_remove_realm_roles",
    description=(
        "Remove realm roles assigned to a user directly. Roles the user gets "
        "through a group stay until they leave the group."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=ACCESS_GROUP,
)
async def keycloak_remove_realm_roles(
    credentials: dict, user_id: UserId, role_names: RoleNames
) -> dict[str, Any]:
    """Take realm roles away from a user."""
    out = await _change_roles(credentials, user_id, role_names, "DELETE")
    return out if "error" in out else {"removed": True, **out}


@server.tool(
    name="keycloak_send_account_email",
    description=(
        "Email the person a link to complete account actions, such as setting their "
        "password or verifying their email. This sends a real email, so the realm "
        "needs working email settings and the user an email address."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def keycloak_send_account_email(
    credentials: dict,
    user_id: UserId,
    actions: Annotated[
        list[AccountAction],
        Field(description="What the person is asked to do: at least one action."),
    ],
    link_valid_hours: Annotated[
        int, Field(description="How long the link works, 1 to 168 hours.", ge=1, le=168)
    ] = 12,
) -> dict[str, Any]:
    """Send one account-actions email."""
    user = path_part(user_id, "user id")
    chosen = list(dict.fromkeys(actions))
    if not chosen:
        raise ValueError("Give at least one action to ask for.")
    response = await call(
        credentials,
        "PUT",
        f"users/{user}/execute-actions-email",
        params={"lifespan": link_valid_hours * 3600},
        json_body=chosen,
    )
    if "error" in response:
        return response
    return {"sent": True, "user_id": user_id, "actions": chosen}


@server.tool(
    name="keycloak_logout_user",
    description="Sign a user out of every session, in every app. They can sign in again.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def keycloak_logout_user(credentials: dict, user_id: UserId) -> dict[str, Any]:
    """End all of a user's sessions."""
    user = path_part(user_id, "user id")
    response = await call(credentials, "POST", f"users/{user}/logout")
    if "error" in response:
        return response
    return {"logged_out": True, "user_id": user_id}


@server.tool(
    name="keycloak_delete_user",
    description="Delete a user's account permanently. This cannot be undone.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=DELETE_GROUP,
)
async def keycloak_delete_user(credentials: dict, user_id: UserId) -> dict[str, Any]:
    """Delete one user."""
    user = path_part(user_id, "user id")
    response = await call(credentials, "DELETE", f"users/{user}")
    if "error" in response:
        return response
    return {"deleted": True, "user_id": user_id}
