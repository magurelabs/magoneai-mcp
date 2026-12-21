"""The recipient domain policy refuses a send before it reaches Graph.

Unit cases pin parsing and matching. The tool cases go through a real MCP
client with Graph mocked at the transport, one per send path: send_email,
the one-call forward, the draft flow (reply, reply-all, forward) and
send_draft, whose recipients are read from the draft.
"""

import json

import httpx
import pytest
from magone_mcp_core import credentials as core_credentials
from mcp import Client

from connectors.outlook_email.tests._graph_mock import HEADERS, body_of, install, module, payload
from connectors.outlook_email.tools._recipient_policy import (
    RECIPIENT_POLICY_HEADERS,
    RecipientPolicy,
    RecipientPolicyRefused,
    check_addresses,
    domain_of,
    final_draft_recipients,
    normalize_domain,
    policy_from,
)


def _policy(allowed: str = "", blocked: str = "") -> RecipientPolicy:
    policy = policy_from(
        {"recipient_domain_allowlist": allowed, "recipient_domain_blocklist": blocked}
    )
    assert policy is not None
    return policy


def _refused(policy: RecipientPolicy, address: str) -> bool:
    try:
        check_addresses(policy, [address])
    except RecipientPolicyRefused:
        return True
    return False


# -- parsing ---------------------------------------------------------------


def test_no_headers_is_no_policy():
    assert policy_from({}) is None
    assert (
        policy_from({"recipient_domain_allowlist": " , ", "recipient_domain_blocklist": ""}) is None
    )


def test_entries_are_normalized():
    policy = _policy(allowed=" Example.COM. , *.Partner.example")
    assert policy.allowed == frozenset({"example.com", "*.partner.example"})


def test_an_internationalized_domain_is_punycoded():
    assert normalize_domain("bücher.de") == "xn--bcher-kva.de"


@pytest.mark.parametrize(
    "entry",
    [
        "a@example.com",
        "exa mple.com",
        "*example.com",
        "ex*.com",
        "localhost",
        "a..com",
        "*.",
        "https://gmail.com",
        "gmail.com/",
        "gmail.com:25",
        "exa_mple.com",
        "-bad.com",
        "*.a*b.com",
        "1.2.3.4",
    ],
)
def test_a_malformed_entry_refuses_every_send(entry):
    with pytest.raises(RecipientPolicyRefused, match="malformed"):
        policy_from({"recipient_domain_allowlist": entry})


def test_domain_length_limit():
    label = "a" * 63
    at_limit = ".".join([label, label, label, "a" * 61])  # 253 chars
    assert len(at_limit) == 253
    assert normalize_domain(at_limit) == at_limit
    assert normalize_domain(at_limit + "a") is None


# -- matching --------------------------------------------------------------


def test_allowlist_exact_match_only():
    policy = _policy(allowed="example.com")
    assert not _refused(policy, "a@example.com")
    assert not _refused(policy, "A@EXAMPLE.COM")
    assert _refused(policy, "a@mail.example.com")
    assert _refused(policy, "a@other.example")


def test_wildcard_matches_subdomains_not_the_apex():
    policy = _policy(allowed="*.example.com")
    assert not _refused(policy, "a@mail.example.com")
    assert not _refused(policy, "a@x.mail.example.com")
    assert _refused(policy, "a@example.com")
    assert _refused(policy, "a@badexample.com")


def test_blocklist_only_allows_everything_else():
    policy = _policy(blocked="gmail.com")
    assert _refused(policy, "a@gmail.com")
    assert not _refused(policy, "a@example.com")


def test_blocked_wins_over_allowed():
    policy = _policy(allowed="*.example.com", blocked="leaky.example.com")
    assert _refused(policy, "a@leaky.example.com")
    assert not _refused(policy, "a@mail.example.com")


def test_display_name_cannot_hide_the_real_domain():
    assert domain_of('"a@good.example" <b@evil.example>') == "evil.example"
    assert _refused(_policy(allowed="good.example"), '"a@good.example" <b@evil.example>')


@pytest.mark.parametrize("address", ["", "no-at-sign", "@example.com", "a@"])
def test_an_unreadable_address_is_refused(address):
    assert _refused(_policy(blocked="gmail.com"), address)


def test_the_error_names_the_domain_not_the_lists():
    with pytest.raises(RecipientPolicyRefused) as info:
        check_addresses(_policy(allowed="secret-partner.example"), ["a@other.example"])
    assert "other.example" in str(info.value)
    assert "secret-partner.example" not in str(info.value)


def test_final_draft_recipients_prefers_the_patch():
    created = {"toRecipients": [{"emailAddress": {"address": "a@x.example"}}], "ccRecipients": None}
    patch = {"ccRecipients": [{"emailAddress": {"address": "c@y.example"}}]}
    final = final_draft_recipients(created, patch)
    assert final == {
        "toRecipients": created["toRecipients"],
        "ccRecipients": patch["ccRecipients"],
        "bccRecipients": [],
    }


def test_an_address_with_no_domain_is_refused_even_by_a_blocklist():
    # An Exchange X500 address on a thread: no list can say it is allowed.
    x500 = "/o=ExchangeLabs/ou=Exchange Administrative Group/cn=Recipients/cn=boss"
    assert _refused(_policy(blocked="gmail.com"), x500)


# -- under a credentials file ----------------------------------------------

_FILE_SECRET = {"microsoft_refresh_token": "rt-file", "microsoft_client_secret": "cs-file"}
_DECLARED = [*(h for h in HEADERS), *RECIPIENT_POLICY_HEADERS]


def _build_with_file(tmp_path, file_values: dict, headers: dict):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({**_FILE_SECRET, **file_values}))
    return core_credentials.build(headers, _DECLARED, file_path=str(path))


def test_a_header_list_still_applies_when_the_file_holds_a_secret(tmp_path):
    # An empty list means any domain, so a header dropped here would widen the
    # connection. The keys are not target keys, so the header fills them.
    built = _build_with_file(
        tmp_path,
        {},
        {
            "x-recipient-domain-allowlist": "example.com",
            "x-recipient-domain-blocklist": "gmail.com",
        },
    )
    policy = policy_from(built)
    assert policy == RecipientPolicy(
        allowed=frozenset({"example.com"}), blocked=frozenset({"gmail.com"})
    )


def test_a_list_the_file_sets_wins_over_the_header(tmp_path):
    built = _build_with_file(
        tmp_path,
        {"recipient_domain_allowlist": "example.com"},
        {"x-recipient-domain-allowlist": "example.com, gmail.com"},
    )
    assert policy_from(built).allowed == frozenset({"example.com"})


# -- through the tools -----------------------------------------------------

pytestmark_tools = pytest.mark.requires_connectors


def _recipient(address: str) -> dict:
    return {"emailAddress": {"address": address}}


def router(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/createReplyAll"):
        return httpx.Response(
            201,
            json={
                "id": "draft-1",
                "toRecipients": [_recipient("boss@example.com")],
                "ccRecipients": [_recipient("outsider@gmail.com")],
            },
        )
    if path.endswith("/createReply"):
        return httpx.Response(
            201, json={"id": "draft-1", "toRecipients": [_recipient("boss@example.com")]}
        )
    if path.endswith("/createForward"):
        return httpx.Response(201, json={"id": "draft-1"})
    if path.endswith("/messages"):
        return httpx.Response(201, json={"id": "draft-1"})
    if path.endswith("/messages/user-draft") and request.method == "GET":
        return httpx.Response(200, json={"toRecipients": [_recipient("x@gmail.com")]})
    if path.endswith("/messages/ok-draft") and request.method == "GET":
        return httpx.Response(200, json={"toRecipients": [_recipient("x@example.com")]})
    if path.endswith(("/send", "/sendMail", "/forward")):
        return httpx.Response(202)
    return httpx.Response(200, json={})


def _with_policy(**policy: str) -> dict:
    headers = dict(HEADERS)
    if "allowed" in policy:
        headers["x-recipient-domain-allowlist"] = policy["allowed"]
    if "blocked" in policy:
        headers["x-recipient-domain-blocklist"] = policy["blocked"]
    return headers


async def call(name: str, arguments: dict):
    async with Client(module.server.mcp) as client:
        return await client.call_tool(name, arguments)


def _sent(graph: list[httpx.Request]) -> list[str]:
    return [
        r.url.path
        for r in graph
        if r.method == "POST" and r.url.path.endswith(("/send", "/sendMail", "/forward"))
    ]


SEND = {"to": "a@example.com", "subject": "s", "body": "b"}


@pytestmark_tools
async def test_send_email_to_an_allowed_domain_goes_out(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("send_email", SEND)

    assert payload(result)["success"] is True, result.content[0].text
    assert _sent(graph) == ["/v1.0/me/messages/draft-1/send"]


@pytestmark_tools
@pytest.mark.parametrize("field", ["to", "cc", "bcc"])
async def test_send_email_refuses_a_blocked_recipient_in_any_field(monkeypatch, field):
    graph = install(monkeypatch, router, _with_policy(blocked="gmail.com"))

    result = await call("send_email", {**SEND, field: "leak@gmail.com"})

    data = payload(result)
    assert data["success"] is False
    assert data["error"] == (
        "Failed to send email: Recipient domain 'gmail.com' is blocked by the recipient policy"
    )
    assert graph == []


@pytestmark_tools
async def test_send_email_without_a_policy_is_unchanged(monkeypatch):
    graph = install(monkeypatch, router)

    result = await call("send_email", {**SEND, "to": "anyone@gmail.com"})

    assert payload(result)["success"] is True
    assert _sent(graph) == ["/v1.0/me/messages/draft-1/send"]


@pytestmark_tools
async def test_a_malformed_policy_refuses_the_send(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="not a domain"))

    result = await call("send_email", SEND)

    assert "malformed" in payload(result)["error"]
    assert graph == []


@pytestmark_tools
async def test_one_call_forward_is_checked(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("forward_email", {"email_id": "m-1", "to": "x@gmail.com"})

    assert payload(result)["success"] is False
    assert graph == []


@pytestmark_tools
async def test_reply_all_is_checked_on_the_thread_recipients(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("reply_email", {"email_id": "m-1", "body": "thanks", "reply_all": True})

    data = payload(result)
    assert data["success"] is False
    assert data["error"] == (
        "Failed to reply to email: "
        "Recipient domain 'gmail.com' is not allowed by the recipient policy"
    )
    assert _sent(graph) == []
    # The half-built reply draft is removed.
    assert ("DELETE", "/v1.0/me/messages/draft-1") in [(r.method, r.url.path) for r in graph]


@pytestmark_tools
async def test_reply_to_an_allowed_thread_goes_out(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("reply_email", {"email_id": "m-1", "body": "thanks"})

    assert payload(result)["success"] is True, result.content[0].text
    assert _sent(graph) == ["/v1.0/me/messages/draft-1/send"]


@pytestmark_tools
async def test_draft_forward_with_cc_is_checked(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(blocked="gmail.com"))

    result = await call(
        "forward_email",
        {"email_id": "m-1", "to": "boss@example.com", "cc": "leak@gmail.com", "body": "fyi"},
    )

    assert payload(result)["success"] is False
    assert _sent(graph) == []


@pytestmark_tools
async def test_send_draft_reads_the_draft_and_keeps_it_when_refused(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("send_draft", {"draft_id": "user-draft"})

    assert payload(result)["success"] is False
    assert _sent(graph) == []
    assert [r.method for r in graph] == ["GET"]
    assert "toRecipients" in graph[0].url.params["$select"]


@pytestmark_tools
async def test_send_draft_to_an_allowed_domain_goes_out(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("send_draft", {"draft_id": "ok-draft"})

    assert payload(result)["success"] is True
    assert _sent(graph) == ["/v1.0/me/messages/ok-draft/send"]


@pytestmark_tools
async def test_send_draft_without_a_policy_skips_the_read(monkeypatch):
    graph = install(monkeypatch, router)

    result = await call("send_draft", {"draft_id": "user-draft"})

    assert payload(result)["success"] is True
    assert [r.method for r in graph] == ["POST"]


@pytestmark_tools
async def test_patched_recipients_reach_the_draft_body(monkeypatch):
    graph = install(monkeypatch, router, _with_policy(allowed="example.com"))

    result = await call("forward_email", {"email_id": "m-1", "to": "x@example.com", "body": "fyi"})

    assert payload(result)["success"] is True, result.content[0].text
    patch = next(r for r in graph if r.method == "PATCH")
    assert body_of(patch)["toRecipients"][0]["emailAddress"]["address"] == "x@example.com"


@pytestmark_tools
@pytest.mark.parametrize("blocked", ["https://gmail.com", "gmail.com/", "gmail.com:25"])
async def test_a_url_shaped_blocklist_refuses_the_send(monkeypatch, blocked):
    graph = install(monkeypatch, router, _with_policy(blocked=blocked))

    result = await call("send_email", {"to": "x@gmail.com", "subject": "s", "body": "b"})

    assert payload(result)["success"] is False
    assert "malformed" in payload(result)["error"]
    assert _sent(graph) == []
