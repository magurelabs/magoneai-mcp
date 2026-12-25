"""Shared-mailbox access with the signed-in user's own rights.

`X-Shared-Mailbox-Access: delegated` sends every `mailbox` call to
`/users/{mailbox}` with the user's refresh-token token, so Exchange applies
that user's rights. `app_only`, or no header, keeps the app's own token as
before. A 403 in delegated mode says whether consent or Exchange rights are
missing, and never retries as the app.

Through a real MCP client, with Graph mocked at the transport.
"""

import base64

import httpx
import pytest
from mcp import Client

from connectors.outlook_email.tests._graph_mock import HEADERS, body_of, install, module, payload
from connectors.outlook_email.tools._mailbox_access import (
    ACCESS_APP_ONLY,
    ACCESS_DELEGATED,
    InvalidMailboxAccessMode,
    SharedMailboxAccessDenied,
    SharedPermissionNotGranted,
    denied_error,
    granted_scopes,
    shared_mailbox_access,
)

SHARED = "shared@example.com"
SHARED_PATH = f"/v1.0/users/{SHARED}"
DELEGATED = {**HEADERS, "x-shared-mailbox-access": "delegated"}
APP_ONLY = {**HEADERS, "x-shared-mailbox-access": "app_only"}
SHARED_SCOPES = (
    "https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send "
    "https://graph.microsoft.com/Mail.ReadWrite.Shared https://graph.microsoft.com/Mail.Send.Shared"
)
OWN_SCOPES = "https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send"

MESSAGE = {
    "id": "m-1",
    "conversationId": "c-1",
    "subject": "Hello",
    "from": {"emailAddress": {"address": "a@example.com", "name": "A"}},
    "toRecipients": [],
    "receivedDateTime": "2026-09-20T10:00:00Z",
    "body": {"contentType": "text", "content": "hi"},
    "value": [],
    "unreadItemCount": 0,
    "totalItemCount": 0,
    "displayName": "Inbox",
}


def router(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.method == "POST" and (path.endswith("/send") or path.endswith("/sendMail")):
        return httpx.Response(202)
    if request.method == "POST":
        return httpx.Response(201, json={"id": "draft-1", "webLink": "https://outlook/d"})
    if request.method == "DELETE":
        return httpx.Response(204)
    return httpx.Response(200, json=MESSAGE)


def forbidden_in_shared(request: httpx.Request) -> httpx.Response:
    """Exchange refuses the account anywhere under the shared mailbox."""
    if request.url.path.startswith(SHARED_PATH):
        return httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}})
    return router(request)


async def call(name: str, arguments: dict):
    async with Client(module.server.mcp) as client:
        return await client.call_tool(name, arguments)


# The 13 tools that gained `mailbox`, each with the arguments it needs and the
# shared-mailbox path its first Graph call must reach.
NEW_MAILBOX_TOOLS = [
    ("create_draft", {"to": "a@example.com", "subject": "s", "body": "b"}, "/messages"),
    ("delete_email", {"email_id": "m-1"}, "/messages/m-1"),
    ("get_email_bodies", {"email_ids": ["m-1"]}, "/messages/m-1"),
    ("get_email_thread", {"email_id": "m-1"}, "/messages/m-1"),
    ("get_unread_count", {}, "/mailFolders/inbox"),
    ("list_drafts", {}, "/mailFolders/drafts/messages"),
    ("list_email_headers", {}, "/mailFolders/inbox/messages"),
    ("list_emails", {}, "/mailFolders/inbox/messages"),
    ("list_folders", {}, "/mailFolders"),
    ("match_emails", {"search_terms": ["hello"]}, "/mailFolders/inbox/messages"),
    ("move_email", {"email_id": "m-1", "destination_folder": "archive"}, "/messages/m-1/move"),
    ("search_emails", {"query": "invoice"}, "/messages"),
    ("send_draft", {"draft_id": "draft-1"}, "/messages/draft-1/send"),
]


# -- the setting --------------------------------------------------------------


def test_absent_or_empty_mode_is_app_only():
    assert shared_mailbox_access({}) == ACCESS_APP_ONLY
    assert shared_mailbox_access({"shared_mailbox_access": "  "}) == ACCESS_APP_ONLY


def test_mode_is_read_case_insensitively():
    assert shared_mailbox_access({"shared_mailbox_access": " Delegated "}) == ACCESS_DELEGATED
    assert shared_mailbox_access({"shared_mailbox_access": "APP_ONLY"}) == ACCESS_APP_ONLY


def test_an_unknown_mode_is_refused_not_guessed():
    with pytest.raises(InvalidMailboxAccessMode):
        shared_mailbox_access({"shared_mailbox_access": "user"})


def test_granted_scopes_accepts_uris_and_bare_names():
    assert granted_scopes(
        "https://graph.microsoft.com/Mail.ReadWrite.Shared Mail.Send offline_access"
    ) == {"mail.readwrite.shared", "mail.send", "offline_access"}
    assert granted_scopes(None) == set()


def test_a_403_without_any_shared_scope_means_consent_is_missing():
    assert isinstance(denied_error(SHARED, OWN_SCOPES), SharedPermissionNotGranted)


def test_a_403_with_the_shared_scope_means_exchange_refused_the_user():
    error = denied_error(SHARED, SHARED_SCOPES)
    assert isinstance(error, SharedMailboxAccessDenied)
    assert "Full Access" in str(error)


def test_a_403_with_no_scope_in_the_token_response_names_both_causes():
    error = denied_error(SHARED, None)
    assert isinstance(error, SharedMailboxAccessDenied)
    assert "Full Access" in str(error) and "Mail.ReadWrite.Shared" in str(error)


# -- routing ------------------------------------------------------------------


@pytest.mark.parametrize(("tool", "arguments", "suffix"), NEW_MAILBOX_TOOLS)
async def test_delegated_mailbox_calls_use_the_user_token(monkeypatch, tool, arguments, suffix):
    tokens: list[httpx.Request] = []
    graph = install(monkeypatch, router, DELEGATED, SHARED_SCOPES, tokens)

    result = await call(tool, {**arguments, "mailbox": SHARED})

    assert result.is_error is False, result.content[0].text
    assert payload(result).get("success") is True, payload(result)
    assert graph[0].url.path == f"{SHARED_PATH}{suffix}"
    assert all(r.url.path.startswith(SHARED_PATH) for r in graph)
    assert all(r.headers["authorization"] == "Bearer user-token" for r in graph)
    assert not any(b"client_credentials" in r.content for r in tokens)


@pytest.mark.parametrize(("tool", "arguments", "suffix"), NEW_MAILBOX_TOOLS)
async def test_app_only_mailbox_calls_use_the_app_token(monkeypatch, tool, arguments, suffix):
    graph = install(monkeypatch, router, APP_ONLY)

    result = await call(tool, {**arguments, "mailbox": SHARED})

    assert payload(result).get("success") is True, payload(result)
    assert graph[0].url.path == f"{SHARED_PATH}{suffix}"
    assert all(r.headers["authorization"] == "Bearer app-token" for r in graph)


@pytest.mark.parametrize(("tool", "arguments", "suffix"), NEW_MAILBOX_TOOLS)
async def test_without_mailbox_the_tools_stay_on_me(monkeypatch, tool, arguments, suffix):
    graph = install(monkeypatch, router, DELEGATED)

    result = await call(tool, arguments)

    assert payload(result).get("success") is True, payload(result)
    assert graph[0].url.path == f"/v1.0/me{suffix}"
    assert all(r.headers["authorization"] == "Bearer user-token" for r in graph)


async def test_no_header_keeps_mailbox_on_the_app_token(monkeypatch):
    graph = install(monkeypatch, router)  # HEADERS carries no X-Shared-Mailbox-Access

    result = await call("get_email", {"email_id": "m-1", "mailbox": SHARED})

    assert payload(result)["success"] is True
    assert graph[0].url.path == f"{SHARED_PATH}/messages/m-1"
    assert graph[0].headers["authorization"] == "Bearer app-token"


async def test_existing_mailbox_tools_honour_delegated_mode(monkeypatch):
    graph = install(monkeypatch, router, DELEGATED, SHARED_SCOPES)

    result = await call("get_email", {"email_id": "m-1", "mailbox": SHARED})

    assert payload(result)["success"] is True
    assert graph[0].url.path == f"{SHARED_PATH}/messages/m-1"
    assert graph[0].headers["authorization"] == "Bearer user-token"


async def test_one_token_refresh_serves_every_call_in_a_tool(monkeypatch):
    tokens: list[httpx.Request] = []
    graph = install(monkeypatch, router, DELEGATED, SHARED_SCOPES, tokens)

    result = await call(
        "get_email_bodies", {"email_ids": ["m-1", "m-2", "m-3"], "mailbox": SHARED}
    )

    assert payload(result)["count"] == 3
    assert len(graph) == 3
    assert len(tokens) == 1


async def test_a_mailbox_outside_the_allowlist_never_reaches_graph(monkeypatch):
    graph = install(monkeypatch, router, DELEGATED)

    result = await call("list_emails", {"mailbox": "other@example.com"})

    assert payload(result) == {
        "success": False,
        "error": "mailbox 'other@example.com' is not permitted for this connection",
    }
    assert graph == []


async def test_an_empty_allowlist_disables_shared_access_in_delegated_mode(monkeypatch):
    headers = {k: v for k, v in DELEGATED.items() if k != "x-allowed-mailboxes"}
    graph = install(monkeypatch, router, headers)

    result = await call("list_emails", {"mailbox": SHARED})

    assert "shared mailbox access is disabled" in payload(result)["error"]
    assert graph == []


async def test_a_malformed_mailbox_is_refused(monkeypatch):
    graph = install(monkeypatch, router, DELEGATED)

    result = await call("search_emails", {"query": "x", "mailbox": "not-an-address"})

    assert payload(result)["error"] == "mailbox must be a valid email address"
    assert graph == []


async def test_an_unknown_mode_fails_the_call_with_its_reason(monkeypatch):
    graph = install(monkeypatch, router, {**HEADERS, "x-shared-mailbox-access": "user"})

    result = await call("list_emails", {"mailbox": SHARED})

    body = payload(result)
    assert body["success"] is False
    assert "must be 'delegated' or 'app_only'" in body["error"]
    assert body["error_code"] == "invalid_shared_mailbox_access"
    assert graph == []


@pytest.mark.parametrize("headers", [DELEGATED, APP_ONLY], ids=["delegated", "app_only"])
async def test_a_blank_mailbox_on_a_reply_draft_stays_on_me(monkeypatch, headers):
    graph = install(monkeypatch, router, headers, SHARED_SCOPES)

    result = await call(
        "create_draft",
        {"to": "a@example.com", "subject": "s", "body": "b", "reply_to_id": "m-1", "mailbox": "  "},
    )

    assert payload(result)["success"] is True, payload(result)
    assert [(r.method, r.url.path) for r in graph] == [
        ("POST", "/v1.0/me/messages/m-1/createReply"),
        ("PATCH", "/v1.0/me/messages/draft-1"),
    ]
    assert all(r.headers["authorization"] == "Bearer user-token" for r in graph)


async def test_search_in_a_shared_mailbox_reads_me_as_that_mailbox(monkeypatch):
    graph = install(monkeypatch, router, DELEGATED, SHARED_SCOPES)

    result = await call("search_emails", {"query": "from:me invoice", "mailbox": SHARED})

    assert payload(result)["success"] is True
    assert [r.url.path for r in graph] == [f"{SHARED_PATH}/messages"]
    assert f"from:{SHARED}" in graph[0].url.params["$search"]


# -- delegated 403s -------------------------------------------------------------


async def test_missing_consent_is_reported_as_its_own_error(monkeypatch):
    graph = install(monkeypatch, forbidden_in_shared, DELEGATED, OWN_SCOPES)

    result = await call("list_emails", {"mailbox": SHARED})

    body = payload(result)
    assert body["success"] is False
    assert body["error_code"] == "shared_permission_not_granted"
    assert "Mail.ReadWrite.Shared" in body["error"]
    assert len(graph) == 1


async def test_exchange_refusal_names_the_missing_right(monkeypatch):
    tokens: list[httpx.Request] = []
    graph = install(monkeypatch, forbidden_in_shared, DELEGATED, SHARED_SCOPES, tokens)

    result = await call("get_email", {"email_id": "m-1", "mailbox": SHARED})

    body = payload(result)
    assert body["error_code"] == "shared_mailbox_access_denied"
    assert f"Full Access on {SHARED}" in body["error"]
    # No retry as the app.
    assert len(graph) == 1
    assert not any(b"client_credentials" in r.content for r in tokens)


async def test_app_only_403_is_not_turned_into_a_delegated_error(monkeypatch):
    install(monkeypatch, forbidden_in_shared, APP_ONLY)

    result = await call("list_emails", {"mailbox": SHARED})

    body = payload(result)
    assert body["success"] is False
    assert "error_code" not in body


# -- sending ------------------------------------------------------------------

SEND = {"to": "a@example.com", "subject": "s", "body": "b", "mailbox": SHARED}


def refuses_drafts_in_shared(request: httpx.Request) -> httpx.Response:
    """Send As without Full Access: no draft, and no sendMail, in the shared mailbox."""
    if request.url.path in (f"{SHARED_PATH}/messages", f"{SHARED_PATH}/sendMail"):
        return httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}})
    return router(request)


async def test_delegated_send_with_full_access_drafts_in_the_shared_mailbox(monkeypatch):
    graph = install(monkeypatch, router, DELEGATED, SHARED_SCOPES)

    result = await call("send_email", SEND)

    body = payload(result)
    assert body["success"] is True
    assert body["message_id"] == "draft-1"
    assert [(r.method, r.url.path) for r in graph] == [
        ("POST", f"{SHARED_PATH}/messages"),
        ("POST", f"{SHARED_PATH}/messages/draft-1/send"),
    ]


async def test_send_as_without_full_access_sends_from_the_users_own_mailbox(monkeypatch):
    graph = install(monkeypatch, refuses_drafts_in_shared, DELEGATED, SHARED_SCOPES)

    result = await call("send_email", SEND)

    body = payload(result)
    assert body["success"] is True, body
    assert body["message_id"] is None
    assert [(r.method, r.url.path) for r in graph] == [
        ("POST", f"{SHARED_PATH}/messages"),
        ("POST", "/v1.0/me/sendMail"),
    ]
    sent = body_of(graph[1])
    assert sent["message"]["from"] == {"emailAddress": {"address": SHARED}}
    assert sent["saveToSentItems"] is True
    assert graph[1].headers["authorization"] == "Bearer user-token"


async def test_send_as_path_honours_save_to_sent_false(monkeypatch):
    graph = install(monkeypatch, refuses_drafts_in_shared, DELEGATED, SHARED_SCOPES)

    result = await call("send_email", {**SEND, "save_to_sent": False})

    assert payload(result)["success"] is True
    sendmail = [r for r in graph if r.url.path.endswith("/sendMail")]
    assert [r.url.path for r in sendmail] == [f"{SHARED_PATH}/sendMail", "/v1.0/me/sendMail"]
    assert body_of(sendmail[1])["saveToSentItems"] is False


async def test_no_send_right_at_all_reports_the_refusal(monkeypatch):
    def also_refuse_send_as(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1.0/me/sendMail":
            return httpx.Response(403, json={"error": {"code": "ErrorSendAsDenied"}})
        return forbidden_in_shared(request)

    graph = install(monkeypatch, also_refuse_send_as, DELEGATED, SHARED_SCOPES)

    result = await call("send_email", SEND)

    body = payload(result)
    assert body["success"] is False
    assert body["error_code"] == "shared_mailbox_access_denied"
    assert "Send As or Send on Behalf" in body["error"]
    assert [r.url.path for r in graph] == [f"{SHARED_PATH}/messages", "/v1.0/me/sendMail"]


async def test_large_attachments_cannot_take_the_send_as_path(monkeypatch):
    graph = install(monkeypatch, refuses_drafts_in_shared, DELEGATED, SHARED_SCOPES)
    large = {
        "filename": "big.bin",
        "content_base64": base64.b64encode(b"x" * (3 * 1024 * 1024 + 10)).decode(),
        "content_type": "application/octet-stream",
    }

    result = await call("send_email", {**SEND, "attachments": [large]})

    body = payload(result)
    assert body["success"] is False
    assert body["error_code"] == "shared_mailbox_access_denied"
    assert not any(r.url.path.endswith("/sendMail") for r in graph)


async def test_missing_consent_does_not_take_the_send_as_path(monkeypatch):
    graph = install(monkeypatch, refuses_drafts_in_shared, DELEGATED, OWN_SCOPES)

    result = await call("send_email", SEND)

    body = payload(result)
    assert body["error_code"] == "shared_permission_not_granted"
    assert not any(r.url.path.endswith("/sendMail") for r in graph)


async def test_app_only_send_refusal_never_tries_the_users_mailbox(monkeypatch):
    graph = install(monkeypatch, refuses_drafts_in_shared, APP_ONLY)

    result = await call("send_email", SEND)

    assert payload(result)["success"] is False
    assert not any(r.url.path.startswith("/v1.0/me") for r in graph)


async def test_delegated_reply_uses_the_user_token(monkeypatch):
    graph = install(monkeypatch, router, DELEGATED, SHARED_SCOPES)

    result = await call(
        "reply_email", {"email_id": "m-1", "body": "thanks", "mailbox": SHARED}
    )

    assert payload(result)["success"] is True, payload(result)
    assert all(r.url.path.startswith(SHARED_PATH) for r in graph)
    assert all(r.headers["authorization"] == "Bearer user-token" for r in graph)


# -- mailbox watching -------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        (
            "watch_mailbox",
            {
                "mailbox": SHARED,
                "notification_url": "https://hooks.example.com/n",
                "client_state": "s3cret",
            },
        ),
        ("list_mailbox_subscriptions", {}),
        ("renew_mailbox_subscription", {"subscription_id": "sub-1"}),
        ("stop_watching_mailbox", {"subscription_id": "sub-1"}),
    ],
)
async def test_watching_refuses_delegated_connections(monkeypatch, tool, arguments):
    tokens: list[httpx.Request] = []
    graph = install(monkeypatch, router, DELEGATED, None, tokens)

    result = await call(tool, arguments)

    body = payload(result)
    assert body["success"] is False
    assert "needs app-only access" in body["error"]
    assert graph == [] and tokens == []
