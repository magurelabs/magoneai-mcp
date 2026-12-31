"""No credentials and no network: Keycloak is an httpx.MockTransport.

What an agent depends on, pinned here:

* the client signs in once per call with the client credentials grant, the
  secret only in the form body and the token only in the Authorization header;
* a server address the caller sends passes the SSRF check, and one the
  operator configures is trusted;
* ids stay one path segment, so a caller cannot reach another admin endpoint;
* Keycloak's reason survives, with a hint for the setup mistakes it reports;
* writes send only what the caller asked for, and a new user is enabled.
"""

import importlib
import json
import logging

import httpx
import pytest

server_module = importlib.import_module("connectors.keycloak.server")
client_module = importlib.import_module("connectors.keycloak._client")

BASE = "http://keycloak.internal:8080"
SECRET = "FakeClientSecretForTests0123456789"  # noqa: S105 - a fake
TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.ZmFrZXNpZ25hdHVyZQ"  # noqa: S105 - a fake
CREDS = {
    "keycloak_realm": "acme",
    "keycloak_client_id": "agent-client",
    "keycloak_client_secret": SECRET,
}
SIGN_IN_PATH = "/realms/acme/protocol/openid-connect/token"
ADMIN = "/admin/realms/acme/"
USER_ID = "11111111-1111-1111-1111-111111111111"
GROUP_ID = "22222222-2222-2222-2222-222222222222"

USER = {
    "id": USER_ID,
    "username": "ana.test",
    "email": "ana.test@example.com",
    "firstName": "Ana",
    "lastName": "Test",
    "enabled": True,
    "emailVerified": False,
    "createdTimestamp": 1767225600000,
    "access": {"manage": True},
    "requiredActions": ["UPDATE_PASSWORD"],
}


class Keycloak:
    """Records requests and answers admin calls from a (method, path) table."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[tuple[str, str], httpx.Response] = {}
        self.token_answer = httpx.Response(200, json={"access_token": TOKEN, "expires_in": 300})

    def route(self, method: str, path: str, body=None, status: int = 200, headers=None) -> None:
        content = b"" if body is None else json.dumps(body).encode()
        self.answers[(method, path)] = httpx.Response(status, content=content, headers=headers)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == SIGN_IN_PATH:
            return self.token_answer
        path = request.url.raw_path.decode().split("?")[0].removeprefix(ADMIN)
        return self.answers.get(
            (request.method, path), httpx.Response(404, json={"error": "Could not find resource"})
        )

    def admin(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path != SIGN_IN_PATH]

    def last(self) -> httpx.Request:
        return self.requests[-1]


@pytest.fixture
def kc(monkeypatch):
    fake = Keycloak()
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", client)
    monkeypatch.setenv("KEYCLOAK_URL", BASE)
    return fake


# -- where the server is, and who signs in -------------------------------------


async def test_without_a_server_the_header_is_named(monkeypatch):
    monkeypatch.delenv("KEYCLOAK_URL", raising=False)
    with pytest.raises(ValueError, match="X-Keycloak-Url"):
        await server_module.keycloak_list_users(credentials=CREDS)


@pytest.mark.parametrize(
    ("missing", "header"),
    [
        ("keycloak_realm", "X-Keycloak-Realm"),
        ("keycloak_client_id", "X-Keycloak-Client-Id"),
        ("keycloak_client_secret", "X-Keycloak-Client-Secret"),
    ],
)
async def test_each_missing_credential_names_its_header(kc, missing, header):
    with pytest.raises(ValueError, match=header):
        await server_module.keycloak_list_users(credentials={**CREDS, missing: " "})
    assert kc.requests == []


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:8443",
        "https://169.254.169.254",
        "https://10.0.0.5",
        "http://93.184.216.34",
        "file:///etc/passwd",
    ],
)
async def test_a_caller_sent_internal_address_is_refused_before_any_request(kc, url):
    with pytest.raises(ValueError, match="X-Keycloak-Url refused"):
        await server_module.keycloak_list_users(credentials={**CREDS, "keycloak_url": url})
    assert kc.requests == []


async def test_a_caller_sent_public_address_is_used_over_the_operators(kc):
    kc.route("GET", "users", [])
    await server_module.keycloak_list_users(
        credentials={**CREDS, "keycloak_url": "https://93.184.216.34/"}
    )
    assert {r.url.host for r in kc.requests} == {"93.184.216.34"}


class _Peer:
    """What httpx exposes as `network_stream`: the address the socket reached."""

    def __init__(self, address: str) -> None:
        self.address = address

    def get_extra_info(self, name: str):
        return (self.address, 443) if name == "server_addr" else None


@pytest.mark.parametrize(("sent", "refused"), [(True, True), (False, False)])
async def test_a_connection_that_reaches_a_private_address_is_judged_by_who_chose_it(
    kc, sent, refused
):
    # A public name that resolves to a private address when connecting (DNS rebinding).
    kc.token_answer = httpx.Response(
        200, json={"access_token": TOKEN}, extensions={"network_stream": _Peer("10.0.0.5")}
    )
    kc.route("GET", "users", [])
    creds = {**CREDS, "keycloak_url": "https://93.184.216.34"} if sent else CREDS
    result = await server_module.keycloak_list_users(credentials=creds)
    if refused:
        assert "X-Keycloak-Url refused" in result["error"] and kc.admin() == []
    else:
        assert result == {"count": 0, "users": []}


async def test_the_operators_address_may_be_private(kc):
    kc.route("GET", "users", [])
    await server_module.keycloak_list_users(credentials=CREDS)
    assert str(kc.last().url).startswith(f"{BASE}/admin/realms/acme/users")


async def test_the_client_signs_in_once_and_the_secrets_stay_out_of_urls(kc):
    kc.route("GET", f"users/{USER_ID}", USER)
    kc.route("GET", f"users/{USER_ID}/credentials", [])
    await server_module.keycloak_get_user(credentials=CREDS, user_id=USER_ID)
    sign_ins = [r for r in kc.requests if r.url.path == SIGN_IN_PATH]
    assert len(sign_ins) == 1 and len(kc.admin()) == 2
    form = sign_ins[0].content.decode()
    assert "grant_type=client_credentials" in form and f"client_secret={SECRET}" in form
    for request in kc.admin():
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
    for request in kc.requests:
        assert SECRET not in str(request.url) and TOKEN not in str(request.url)
        assert request.headers["user-agent"].startswith("magoneai-keycloak/")


async def test_neither_secret_nor_token_reaches_the_log(kc, caplog, monkeypatch):
    kc.route("GET", "users", [])
    for name in ("httpx", "httpcore"):
        caplog.set_level(logging.DEBUG, logger=name)
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
    await server_module.keycloak_list_users(credentials=CREDS)
    assert caplog.records
    assert SECRET not in caplog.text and TOKEN not in caplog.text


# -- errors --------------------------------------------------------------------


async def test_a_refused_client_says_what_to_check(kc):
    kc.token_answer = httpx.Response(
        401,
        json={"error": "unauthorized_client", "error_description": "Invalid client credentials"},
    )
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert result["status"] == 401
    assert result["error"].startswith("Keycloak answered 401: Invalid client credentials.")
    assert "Service accounts" in result["error"] and SECRET not in result["error"]
    assert kc.admin() == []


async def test_an_unknown_realm_says_to_check_the_realm(kc):
    kc.token_answer = httpx.Response(404, json={"error": "Realm does not exist"})
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert "Realm does not exist" in result["error"] and "X-Keycloak-Realm" in result["error"]


async def test_a_sign_in_without_a_token_is_an_error(kc):
    kc.token_answer = httpx.Response(200, json={})
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert "no access token" in result["error"]


async def test_a_rejected_token_points_at_the_admin_api_scope(kc):
    kc.route("GET", "users", {"error": "HTTP 401 Unauthorized"}, status=401)
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert result["status"] == 401 and "kc-admin-api" in result["error"]


async def test_a_missing_role_names_the_roles_to_grant(kc):
    kc.route("POST", "users", {"error": "HTTP 403 Forbidden"}, status=403)
    result = await server_module.keycloak_create_user(credentials=CREDS, username="x")
    assert result["status"] == 403 and "manage-users" in result["error"]


async def test_a_rejected_field_is_named(kc):
    kc.route(
        "POST",
        "users",
        {"field": "email", "errorMessage": "error-invalid-email", "params": ["email", "x"]},
        status=400,
    )
    result = await server_module.keycloak_create_user(credentials=CREDS, username="x", email="x")
    assert result["error"] == "Keycloak answered 400: email: error-invalid-email."


async def test_a_redirect_says_to_fix_the_base_url(kc):
    kc.token_answer = httpx.Response(302, headers={"location": f"{BASE}/auth/"})
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert result["status"] == 302 and "base URL" in result["error"]


async def test_a_secret_echoed_in_an_error_is_masked(kc):
    kc.route("GET", "users", {"errorMessage": f"bad request client_secret={SECRET}"}, status=400)
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert SECRET not in result["error"]


async def test_a_transport_failure_names_only_the_exception_class(kc):
    def boom(request):
        raise httpx.ConnectError(f"cannot connect, secret {SECRET}")

    kc.handler = boom
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert result == {"error": "Could not reach Keycloak (ConnectError). Try again."}


# -- ids stay one path segment ---------------------------------------------------


async def test_an_id_with_a_slash_stays_one_segment(kc):
    await server_module.keycloak_get_user(credentials=CREDS, user_id="x/../../master/users")
    assert kc.admin()[0].url.raw_path.decode() == f"{ADMIN}users/x%2F..%2F..%2Fmaster%2Fusers"


@pytest.mark.parametrize("bad", ["", " ", ".", "..", "x" * 256])
async def test_an_impossible_id_is_refused_before_any_request(kc, bad):
    with pytest.raises(ValueError, match="not a valid Keycloak user id"):
        await server_module.keycloak_delete_user(credentials=CREDS, user_id=bad)
    assert kc.requests == []


async def test_a_realm_is_encoded_too(kc):
    kc.route("GET", "users", [])
    await server_module.keycloak_list_users(credentials={**CREDS, "keycloak_realm": "a/b"})
    assert kc.requests[0].url.raw_path.decode() == "/realms/a%2Fb/protocol/openid-connect/token"


# -- reading -------------------------------------------------------------------


async def test_list_users_filters_pages_and_shapes(kc):
    kc.route("GET", "users", [USER, {**USER, "id": "u2"}])
    result = await server_module.keycloak_list_users(
        credentials=CREDS, search="ana", enabled=False, first=10, limit=2
    )
    params = kc.last().url.params
    assert params["search"] == "ana" and params["enabled"] == "false"
    assert (params["first"], params["max"], params["briefRepresentation"]) == ("10", "2", "true")
    assert result["count"] == 2 and result["next_first"] == 12
    assert result["users"][0] == {
        "id": USER_ID,
        "username": "ana.test",
        "email": "ana.test@example.com",
        "first_name": "Ana",
        "last_name": "Test",
        "enabled": True,
        "email_verified": False,
        "created_at": "2026-01-01T00:00:00+00:00",
        "required_actions": ["UPDATE_PASSWORD"],
    }


async def test_a_short_page_offers_no_next_page(kc):
    kc.route("GET", "users", [USER])
    result = await server_module.keycloak_list_users(credentials=CREDS)
    assert "next_first" not in result and "enabled" not in kc.last().url.params


async def test_get_user_says_whether_there_is_a_password(kc):
    kc.route("GET", f"users/{USER_ID}", USER)
    kc.route("GET", f"users/{USER_ID}/credentials", [{"type": "password"}])
    result = await server_module.keycloak_get_user(credentials=CREDS, user_id=USER_ID)
    assert result["user"]["username"] == "ana.test" and result["has_password"] is True


async def test_get_user_still_answers_when_credentials_are_unreadable(kc):
    kc.route("GET", f"users/{USER_ID}", USER)
    kc.route("GET", f"users/{USER_ID}/credentials", {"error": "forbidden"}, status=403)
    result = await server_module.keycloak_get_user(credentials=CREDS, user_id=USER_ID)
    assert "has_password" not in result and result["user"]["id"] == USER_ID


async def test_get_user_of_an_unknown_id(kc):
    kc.route("GET", f"users/{USER_ID}", {"error": "User not found"}, status=404)
    result = await server_module.keycloak_get_user(credentials=CREDS, user_id=USER_ID)
    assert result == {"error": "Keycloak answered 404: User not found.", "status": 404}


async def test_user_access_lists_groups_and_direct_roles(kc):
    kc.route(
        "GET", f"users/{USER_ID}/groups", [{"id": GROUP_ID, "name": "Finance", "path": "/Finance"}]
    )
    kc.route(
        "GET",
        f"users/{USER_ID}/role-mappings/realm",
        [{"id": "r1", "name": "viewer", "description": "Can view", "composite": False}],
    )
    result = await server_module.keycloak_get_user_access(credentials=CREDS, user_id=USER_ID)
    assert result == {
        "user_id": USER_ID,
        "groups": [{"id": GROUP_ID, "name": "Finance", "path": "/Finance"}],
        "realm_roles": [{"name": "viewer", "description": "Can view"}],
    }


async def test_groups_members_and_roles_are_listed(kc):
    kc.route("GET", "groups", [{"id": GROUP_ID, "name": "Finance", "subGroupCount": 2}])
    kc.route("GET", f"groups/{GROUP_ID}/members", [USER])
    kc.route("GET", "roles", [{"name": "admin", "composite": True}])
    groups = await server_module.keycloak_list_groups(credentials=CREDS, search="fin")
    assert groups["groups"] == [{"id": GROUP_ID, "name": "Finance", "subgroup_count": 2}]
    assert kc.last().url.params["search"] == "fin"
    members = await server_module.keycloak_list_group_members(credentials=CREDS, group_id=GROUP_ID)
    assert members["group_id"] == GROUP_ID and members["members"][0]["id"] == USER_ID
    roles = await server_module.keycloak_list_realm_roles(credentials=CREDS)
    assert roles["roles"] == [{"name": "admin", "composite": True}]


async def test_a_group_search_keeps_the_nested_matches(kc):
    kc.route(
        "GET",
        "groups",
        [
            {
                "id": GROUP_ID,
                "name": "Finance",
                "path": "/Finance",
                "subGroupCount": 1,
                "subGroups": [
                    {"id": "g2", "name": "Payroll", "path": "/Finance/Payroll", "subGroups": []}
                ],
            }
        ],
    )
    result = await server_module.keycloak_list_groups(credentials=CREDS, search="pay")
    assert result["groups"][0]["subgroups"] == [
        {"id": "g2", "name": "Payroll", "path": "/Finance/Payroll"}
    ]


async def test_sessions_are_shaped(kc):
    kc.route(
        "GET",
        f"users/{USER_ID}/sessions",
        [
            {
                "id": "s1",
                "ipAddress": "203.0.113.9",
                "start": 1767225600000,
                "lastAccess": 1767225660000,
                "clients": {"c2": "portal", "c1": "admin-cli"},
            }
        ],
    )
    result = await server_module.keycloak_list_user_sessions(credentials=CREDS, user_id=USER_ID)
    assert result["sessions"] == [
        {
            "id": "s1",
            "ip_address": "203.0.113.9",
            "started_at": "2026-01-01T00:00:00+00:00",
            "last_access_at": "2026-01-01T00:01:00+00:00",
            "clients": ["admin-cli", "portal"],
        }
    ]


async def test_odd_list_answers_do_not_break_the_tools(kc):
    kc.route("GET", "users", {"unexpected": "shape"})
    kc.route("GET", "groups", ["not a group", None])
    assert (await server_module.keycloak_list_users(credentials=CREDS))["count"] == 0
    assert (await server_module.keycloak_list_groups(credentials=CREDS))["groups"] == []


# -- writing -------------------------------------------------------------------


async def test_create_user_is_enabled_and_warns_there_is_no_password(kc):
    kc.route(
        "POST", "users", None, status=201, headers={"location": f"{BASE}{ADMIN}users/{USER_ID}"}
    )
    result = await server_module.keycloak_create_user(
        credentials=CREDS, username="ana.test", email="ana.test@example.com"
    )
    assert json.loads(kc.last().content) == {
        "username": "ana.test",
        "email": "ana.test@example.com",
        "enabled": True,
        "emailVerified": False,
    }
    assert result["created"] is True and result["user_id"] == USER_ID
    assert "cannot sign in yet" in result["warning"]


async def test_a_duplicate_user_keeps_keycloaks_reason(kc):
    kc.route("POST", "users", {"errorMessage": "User exists with same username"}, status=409)
    result = await server_module.keycloak_create_user(credentials=CREDS, username="ana.test")
    assert result["error"] == "Keycloak answered 409: User exists with same username."


async def test_update_sends_only_what_changes(kc):
    kc.route("PUT", f"users/{USER_ID}", None, status=204)
    result = await server_module.keycloak_update_user(
        credentials=CREDS, user_id=USER_ID, enabled=False, first_name="Ana"
    )
    assert json.loads(kc.last().content) == {"firstName": "Ana", "enabled": False}
    assert result == {"updated": True, "user_id": USER_ID, "changed": ["enabled", "firstName"]}


async def test_an_empty_update_is_refused(kc):
    with pytest.raises(ValueError, match="Nothing to change"):
        await server_module.keycloak_update_user(credentials=CREDS, user_id=USER_ID)
    assert kc.requests == []


@pytest.mark.parametrize(
    ("tool", "method", "flag"),
    [
        ("keycloak_add_user_to_group", "PUT", "added"),
        ("keycloak_remove_user_from_group", "DELETE", "removed"),
    ],
)
async def test_group_membership(kc, tool, method, flag):
    kc.route(method, f"users/{USER_ID}/groups/{GROUP_ID}", None, status=204)
    result = await getattr(server_module, tool)(
        credentials=CREDS, user_id=USER_ID, group_id=GROUP_ID
    )
    assert kc.last().method == method
    assert result == {flag: True, "user_id": USER_ID, "group_id": GROUP_ID}


@pytest.mark.parametrize(
    ("tool", "method", "flag"),
    [
        ("keycloak_assign_realm_roles", "POST", "assigned"),
        ("keycloak_remove_realm_roles", "DELETE", "removed"),
    ],
)
async def test_roles_are_looked_up_once_each_then_changed_together(kc, tool, method, flag):
    kc.route("GET", "roles/viewer", {"id": "r1", "name": "viewer", "description": "x"})
    kc.route("GET", "roles/team%20lead", {"id": "r2", "name": "team lead"})
    kc.route(method, f"users/{USER_ID}/role-mappings/realm", None, status=204)
    result = await getattr(server_module, tool)(
        credentials=CREDS, user_id=USER_ID, role_names=["viewer", "team lead", "viewer"]
    )
    assert [r.method for r in kc.admin()] == ["GET", "GET", method]
    assert json.loads(kc.last().content) == [
        {"id": "r1", "name": "viewer"},
        {"id": "r2", "name": "team lead"},
    ]
    assert result == {flag: True, "user_id": USER_ID, "roles": ["viewer", "team lead"]}
    assert len([r for r in kc.requests if r.url.path == SIGN_IN_PATH]) == 1


@pytest.mark.parametrize(
    ("tool", "field"),
    [("keycloak_assign_realm_roles", "role_names"), ("keycloak_send_account_email", "actions")],
)
async def test_an_empty_list_is_refused_before_any_request(kc, tool, field):
    with pytest.raises(ValueError, match="at least one"):
        await getattr(server_module, tool)(credentials=CREDS, user_id=USER_ID, **{field: []})
    assert kc.requests == []


async def test_an_unknown_role_changes_nothing(kc):
    result = await server_module.keycloak_assign_realm_roles(
        credentials=CREDS, user_id=USER_ID, role_names=["ghost"]
    )
    assert result["error"] == "No realm role named 'ghost'. See keycloak_list_realm_roles."
    assert [r.method for r in kc.admin()] == ["GET"]


async def test_account_email_sends_the_actions_and_link_lifetime(kc):
    kc.route("PUT", f"users/{USER_ID}/execute-actions-email", None, status=204)
    result = await server_module.keycloak_send_account_email(
        credentials=CREDS,
        user_id=USER_ID,
        actions=["UPDATE_PASSWORD", "VERIFY_EMAIL", "UPDATE_PASSWORD"],
        link_valid_hours=2,
    )
    assert json.loads(kc.last().content) == ["UPDATE_PASSWORD", "VERIFY_EMAIL"]
    assert kc.last().url.params["lifespan"] == "7200"
    assert result == {
        "sent": True,
        "user_id": USER_ID,
        "actions": ["UPDATE_PASSWORD", "VERIFY_EMAIL"],
    }


async def test_logout_and_delete(kc):
    kc.route("POST", f"users/{USER_ID}/logout", None, status=204)
    kc.route("DELETE", f"users/{USER_ID}", None, status=204)
    assert await server_module.keycloak_logout_user(credentials=CREDS, user_id=USER_ID) == {
        "logged_out": True,
        "user_id": USER_ID,
    }
    assert await server_module.keycloak_delete_user(credentials=CREDS, user_id=USER_ID) == {
        "deleted": True,
        "user_id": USER_ID,
    }


# -- registration --------------------------------------------------------------


async def test_the_tools_are_registered_with_described_properties():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert len(tools) == 16
    assert all(name.startswith("keycloak_") for name in tools)
    for tool in tools.values():
        props = tool.input_schema.get("properties", {})
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values()), tool.name


async def test_reads_writes_and_deletes_are_annotated_and_grouped():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    reads = {n for n, t in tools.items() if t.annotations.read_only_hint}
    assert reads == {
        "keycloak_list_users",
        "keycloak_get_user",
        "keycloak_get_user_access",
        "keycloak_list_groups",
        "keycloak_list_group_members",
        "keycloak_list_realm_roles",
        "keycloak_list_user_sessions",
    }
    destructive = {n for n, t in tools.items() if t.annotations.destructive_hint}
    assert destructive == {
        "keycloak_update_user",
        "keycloak_remove_user_from_group",
        "keycloak_remove_realm_roles",
        "keycloak_logout_user",
        "keycloak_delete_user",
    }
    access = {
        "keycloak_add_user_to_group",
        "keycloak_remove_user_from_group",
        "keycloak_assign_realm_roles",
        "keycloak_remove_realm_roles",
    }
    for name, tool in tools.items():
        group = tool.meta["io.magone/permission_group"]
        if name in reads:
            assert group == "read_keycloak"
        elif name in access:
            assert group == "manage_keycloak_access"
        elif name == "keycloak_delete_user":
            assert group == "delete_keycloak_users"
        else:
            assert group == "manage_keycloak_users"


async def test_every_tool_declares_it_only_reaches_the_callers_own_realm():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert tools and all(t.annotations.open_world_hint is False for t in tools.values())
