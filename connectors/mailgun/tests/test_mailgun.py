"""No credentials and no network: Mailgun is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import base64
import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.mailgun.server")
api_module = importlib.import_module("connectors.mailgun._api")

KEY = "mailgunFakePrivateKeyForTests0123456789"
CREDS = {"mailgun_api_key": KEY}
HEADERS = {"x-mailgun-api-key": KEY}
DOM = "mg.example.com"
BASIC = "Basic " + base64.b64encode(f"api:{KEY}".encode()).decode()

DOMAIN = {
    "name": DOM,
    "state": "active",
    "type": "custom",
    "created_at": "Mon, 01 Jan 2026 00:00:00 GMT",
    "is_disabled": False,
    "spam_action": "disabled",
    "require_tls": False,
    "skip_verification": False,
    "wildcard": False,
    "web_scheme": "https",
    "web_prefix": "email",
    "smtp_login": "postmaster@mg.example.com",
    "smtp_password": "super-secret-smtp-password",
    "id": "abc",
}
EVENT = {
    "id": "evt1",
    "event": "failed",
    "severity": "permanent",
    "timestamp": 1772000000.5,
    "recipient": "ada@example.com",
    "recipient-domain": "example.com",
    "ip": "203.0.113.9",
    "geolocation": {"country": "US", "city": "Austin"},
    "client-info": {"user-agent": "Mozilla"},
    "tags": ["welcome"],
    "message": {
        "headers": {"message-id": "m1@x", "from": "hi@mg.example.com", "subject": "Welcome"},
        "size": 1234,
    },
    "delivery-status": {
        "code": 550,
        "message": "mailbox unavailable",
        "description": "",
        "enhanced-code": "5.1.1",
        "attempt-no": 1,
        "mxhost": "mx.example.com",
    },
    "reject": {"reason": "hard bounce", "description": "x"},
}


@pytest.fixture
def mg(monkeypatch):
    """Answer Mailgun; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what
    it fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"message": "boom"},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host in ("api.mailgun.net", "api.eu.mailgun.net")
        assert request.url.scheme == "https" and request.method == "GET"
        assert request.headers["Authorization"] == BASIC
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/v4/domains": {"total_count": 60, "items": [DOMAIN]},
            f"/v4/domains/{DOM}": {
                "domain": DOMAIN,
                "receiving_dns_records": [
                    {
                        "record_type": "MX",
                        "name": DOM,
                        "priority": "10",
                        "valid": "valid",
                        "value": "mxa.mailgun.org",
                        "is_active": True,
                        "cached": [],
                    }
                ],
                "sending_dns_records": [
                    {
                        "record_type": "TXT",
                        "name": DOM,
                        "value": "v=spf1 include:mailgun.org ~all",
                        "valid": "unknown",
                    }
                ],
            },
            f"/v3/{DOM}/events": {"items": [EVENT], "paging": {"next": "https://evil.test/x"}},
            f"/v3/{DOM}/bounces": {
                "items": [
                    {
                        "address": "bad@example.com",
                        "code": "550",
                        "error": "no such user",
                        "created_at": "Mon, 01 Jan 2026 00:00:00 UTC",
                    }
                ],
                "paging": {"next": "https://evil.test/x"},
            },
            f"/v3/{DOM}/complaints": {
                "items": [{"address": "c@example.com", "created_at": "x"}],
                "paging": {},
            },
            f"/v3/{DOM}/unsubscribes": {
                "items": [{"address": "u@example.com", "tags": ["news"], "created_at": "x"}],
                "paging": {},
            },
        }
        data = state["data"] if state["data"] is not None else pages[request.url.path]
        return httpx.Response(200, json=data)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _params(call: httpx.Request) -> dict:
    return dict(call.url.params)


# --- the key is basic auth, and the host comes from a fixed table --------------


async def test_the_key_is_basic_auth_and_never_in_the_url(mg):
    await server_module.list_domains(credentials=CREDS)
    request = mg.calls[-1]
    assert request.headers["Authorization"] == BASIC
    assert KEY not in str(request.url)
    assert request.url.host == "api.mailgun.net"


async def test_the_eu_region_uses_the_eu_host(mg):
    await server_module.list_domains(credentials=CREDS, region="eu")
    assert mg.calls[-1].url.host == "api.eu.mailgun.net"


@pytest.mark.parametrize("bad", ["", "US", "evil.example.com", "eu/../x", None, "api.mailgun.net"])
async def test_any_other_region_is_refused_without_a_request(mg, bad):
    with pytest.raises(ValueError, match="region must be us or eu"):
        await server_module.list_domains(credentials=CREDS, region=bad)
    assert not mg.calls


@pytest.mark.parametrize("creds", [None, {}, {"mailgun_api_key": " "}])
async def test_a_missing_key_names_the_header(mg, creds):
    with pytest.raises(ValueError, match="X-Mailgun-Api-Key"):
        await server_module.list_domains(credentials=creds)
    assert not mg.calls


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "example",
        "../v4/domains",
        "a.com/../x",
        "a.com?x=1",
        "a.com#x",
        "a b.com",
        "a..com",
        "-a.com",
        "a.com\nb",
        "a@b.com",
        "evil.com:8080",
        "x" * 64 + ".com",
        ("a." * 130) + "com",
    ],
)
async def test_a_bad_domain_is_refused_without_a_request(mg, bad):
    calls = (
        server_module.get_domain,
        server_module.list_events,
        server_module.list_bounces,
        server_module.list_complaints,
        server_module.list_unsubscribes,
    )
    for call in calls:
        with pytest.raises(ValueError, match="domain must be a sending domain"):
            await call(credentials=CREDS, domain=bad)
    assert not mg.calls


# --- the tools -----------------------------------------------------------------


async def test_list_domains_leaves_out_smtp_credentials_and_pages(mg):
    result = await server_module.list_domains(
        credentials=CREDS, limit=10, skip=10, state="active", search="example"
    )
    assert _params(mg.calls[-1]) == {
        "limit": "10",
        "skip": "10",
        "state": "active",
        "search": "example",
    }
    assert result["domains"][0]["name"] == DOM and result["total_count"] == 60
    assert result["next_skip"] == 11
    text = json.dumps(result)
    assert "super-secret" not in text and "smtp_" not in text and "postmaster@" not in text


async def test_the_last_page_has_no_next_skip(mg):
    mg.state["data"] = {"total_count": 1, "items": [DOMAIN]}
    assert "next_skip" not in await server_module.list_domains(credentials=CREDS)
    mg.state["data"] = {"total_count": 5, "items": []}
    assert "next_skip" not in await server_module.list_domains(credentials=CREDS, skip=9)


async def test_get_domain_returns_dns_records(mg):
    result = await server_module.get_domain(credentials=CREDS, domain=DOM)
    assert mg.calls[-1].url.path == f"/v4/domains/{DOM}"
    assert result["name"] == DOM and "smtp_password" not in json.dumps(result)
    assert result["receiving_dns_records"][0] == {
        "type": "MX",
        "name": DOM,
        "value": "mxa.mailgun.org",
        "priority": "10",
        "valid": "valid",
        "is_active": True,
    }
    assert result["sending_dns_records"][0]["type"] == "TXT"


async def test_list_events_filters_and_shapes(mg):
    result = await server_module.list_events(
        credentials=CREDS,
        domain=DOM,
        event="failed",
        recipient="ada@example.com",
        from_address="hi@mg.example.com",
        message_id="m1@x",
        severity="permanent",
        begin=1771000000,
        end=1772000000,
        ascending=True,
        limit=20,
    )
    assert _params(mg.calls[-1]) == {
        "event": "failed",
        "recipient": "ada@example.com",
        "from": "hi@mg.example.com",
        "message-id": "m1@x",
        "severity": "permanent",
        "begin": "1771000000",
        "end": "1772000000",
        "ascending": "yes",
        "limit": "20",
    }
    event = result["events"][0]
    assert event["recipient"] == "ada@example.com" and event["subject"] == "Welcome"
    assert event["delivery_status"]["code"] == 550 and event["reject_reason"] == "hard bounce"
    text = json.dumps(result)
    assert "203.0.113.9" not in text and "Austin" not in text and "evil.test" not in text
    assert result["truncated"] is False


async def test_list_events_always_sends_a_direction(mg):
    await server_module.list_events(credentials=CREDS, domain=DOM)
    assert _params(mg.calls[-1]) == {"ascending": "no", "limit": "50"}


async def test_truncated_is_true_when_the_limit_is_filled(mg):
    mg.state["data"] = {"items": [EVENT, EVENT]}
    result = await server_module.list_events(credentials=CREDS, domain=DOM, limit=2)
    assert result["truncated"] is True and result["count"] == 2


async def test_an_event_without_a_status_has_none(mg):
    mg.state["data"] = {"items": [{"id": "x", "event": "delivered"}]}
    result = await server_module.list_events(credentials=CREDS, domain=DOM)
    assert result["events"][0]["delivery_status"] is None
    assert result["events"][0]["reject_reason"] is None


async def test_failure_text_from_remote_servers_is_clipped(mg):
    long = {**EVENT, "delivery-status": {"code": 550, "message": "x" * 900}}
    mg.state["data"] = {"items": [long]}
    result = await server_module.list_events(credentials=CREDS, domain=DOM)
    shown = result["events"][0]["delivery_status"]["message"]
    assert len(shown) < 600 and shown.endswith("...")


@pytest.mark.parametrize("limit", [0, 301, -1, True])
async def test_event_limits_out_of_range_are_refused(mg, limit):
    with pytest.raises(ValueError, match="limit must be 1 to 300"):
        await server_module.list_events(credentials=CREDS, domain=DOM, limit=limit)
    assert not mg.calls


@pytest.mark.parametrize("limit", [0, 101, True])
async def test_list_limits_out_of_range_are_refused(mg, limit):
    for call in (
        server_module.list_domains,
        server_module.list_bounces,
        server_module.list_complaints,
        server_module.list_unsubscribes,
    ):
        kwargs = {} if call is server_module.list_domains else {"domain": DOM}
        with pytest.raises(ValueError, match="limit must be 1 to 100"):
            await call(credentials=CREDS, limit=limit, **kwargs)
    assert not mg.calls


@pytest.mark.parametrize("skip", [-1, 100_001, True])
async def test_skip_out_of_range_is_refused(mg, skip):
    with pytest.raises(ValueError, match="skip must be 0 to 100000"):
        await server_module.list_domains(credentials=CREDS, skip=skip)
    assert not mg.calls


@pytest.mark.parametrize("value", [-1, 4_102_444_801, True, 1.5, "1"])
async def test_event_times_must_be_unix_seconds(mg, value):
    with pytest.raises(ValueError, match="begin must be a Unix time"):
        await server_module.list_events(credentials=CREDS, domain=DOM, begin=value)
    with pytest.raises(ValueError, match="end must be a Unix time"):
        await server_module.list_events(credentials=CREDS, domain=DOM, end=value)
    assert not mg.calls


async def test_events_outside_the_lists_are_refused(mg):
    with pytest.raises(ValueError, match="event must be one of"):
        await server_module.list_events(credentials=CREDS, domain=DOM, event="deleted")
    with pytest.raises(ValueError, match="severity must be"):
        await server_module.list_events(credentials=CREDS, domain=DOM, severity="bad")
    with pytest.raises(ValueError, match="state must be"):
        await server_module.list_domains(credentials=CREDS, state="gone")
    assert not mg.calls


async def test_the_paging_link_in_a_response_is_never_followed(mg):
    result = await server_module.list_bounces(credentials=CREDS, domain=DOM)
    assert len(mg.calls) == 1
    assert "evil.test" not in json.dumps(result)


async def test_list_bounces_shapes_and_sends_term(mg):
    result = await server_module.list_bounces(credentials=CREDS, domain=DOM, term="bad@", limit=5)
    assert _params(mg.calls[-1]) == {"limit": "5", "term": "bad@"}
    assert result["items"] == [
        {
            "address": "bad@example.com",
            "created_at": "Mon, 01 Jan 2026 00:00:00 UTC",
            "code": "550",
            "error": "no such user",
        }
    ]
    assert result["truncated"] is False


async def test_list_complaints_and_unsubscribes(mg):
    complaints = await server_module.list_complaints(credentials=CREDS, domain=DOM)
    assert complaints["items"] == [{"address": "c@example.com", "created_at": "x"}]
    unsubscribes = await server_module.list_unsubscribes(credentials=CREDS, domain=DOM)
    assert unsubscribes["items"][0]["tags"] == ["news"]
    assert mg.calls[-2].url.path.endswith("/complaints")
    assert mg.calls[-1].url.path.endswith("/unsubscribes")


async def test_bounce_error_text_is_clipped(mg):
    mg.state["data"] = {"items": [{"address": "a@b.c", "code": "5", "error": "y" * 900}]}
    result = await server_module.list_bounces(credentials=CREDS, domain=DOM)
    assert result["items"][0]["error"].endswith("...") and len(result["items"][0]["error"]) < 600


@pytest.mark.parametrize("field", ["recipient", "from_address", "message_id"])
async def test_free_text_filters_are_limited(mg, field):
    with pytest.raises(ValueError, match="characters; the limit is 200"):
        await server_module.list_events(credentials=CREDS, domain=DOM, **{field: "x" * 201})
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_events(credentials=CREDS, domain=DOM, **{field: "a\nb"})
    with pytest.raises(ValueError, match="term is 201 characters"):
        await server_module.list_bounces(credentials=CREDS, domain=DOM, term="x" * 201)
    assert not mg.calls


# --- errors --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "private key"), (404, "Check the domain"), (429, "Too many")],
)
async def test_errors_carry_a_hint(mg, status, hint):
    mg.state.update(status=status, body={"message": "Nope"})
    with pytest.raises(ValueError) as err:
        await server_module.list_domains(credentials=CREDS)
    assert f"Mailgun answered {status}" in str(err.value) and hint in str(err.value)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(mg):
    # Plain words around the key, so only an exact match can remove it.
    mg.state.update(status=400, body={"message": f"bad value {KEY} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.list_domains(credentials=CREDS)
    assert KEY not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(mg, raised, message):
    mg.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_domains(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(mg):
    mg.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_domains(credentials=CREDS)


async def test_a_json_list_answer_is_a_plain_error(mg):
    mg.state["data"] = ["unexpected"]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_domains(credentials=CREDS)


async def test_odd_shapes_do_not_crash(mg):
    mg.state["data"] = {"items": "x", "domain": None, "receiving_dns_records": 3}
    assert (await server_module.list_domains(credentials=CREDS))["domains"] == []
    assert (await server_module.list_events(credentials=CREDS, domain=DOM))["events"] == []
    assert (await server_module.list_bounces(credentials=CREDS, domain=DOM))["items"] == []
    assert (await server_module.get_domain(credentials=CREDS, domain=DOM))[
        "receiving_dns_records"
    ] == []


# --- over the real server ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_domains",
        "get_domain",
        "list_events",
        "list_bounces",
        "list_complaints",
        "list_unsubscribes",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(mg, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_mailgun(mg, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_bounces", {"domain": DOM, "region": "eu"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["items"][0]["address"] == "bad@example.com"
    assert mg.calls[-1].url.host == "api.eu.mailgun.net"


async def test_a_refusal_over_the_server_is_an_error_result(mg, served):
    async with Client(server_module.server.mcp) as client:
        bad_domain = await client.call_tool("list_events", {"domain": "../x"})
        bad_region = await client.call_tool("list_domains", {"region": "evil.example.com"})
    assert bad_domain.is_error is True and bad_region.is_error is True
    assert not mg.calls


async def test_no_headers_over_the_server_names_the_header(mg, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_domains", {})
    assert result.is_error is True
    assert "X-Mailgun-Api-Key" in result.content[0].text


async def test_newest_first_needs_begin_to_be_the_later_time(mg):
    with pytest.raises(ValueError, match="Newest first, begin must be the later time"):
        await server_module.list_events(credentials=CREDS, domain=DOM, begin=100, end=200)
    with pytest.raises(ValueError, match="Newest first, begin must be the later time"):
        await server_module.list_events(credentials=CREDS, domain=DOM, begin=99, end=100)
    assert not mg.calls
    await server_module.list_events(credentials=CREDS, domain=DOM, begin=200, end=100)
    assert _params(mg.calls[-1])["ascending"] == "no"
    assert _params(mg.calls[-1])["begin"] == "200" and _params(mg.calls[-1])["end"] == "100"


async def test_ascending_needs_begin_to_be_the_earlier_time(mg):
    with pytest.raises(ValueError, match="With ascending, begin must be the earlier time"):
        await server_module.list_events(
            credentials=CREDS, domain=DOM, begin=200, end=100, ascending=True
        )
    with pytest.raises(ValueError, match="With ascending, begin must be the earlier time"):
        await server_module.list_events(
            credentials=CREDS, domain=DOM, begin=101, end=100, ascending=True
        )
    assert not mg.calls
    await server_module.list_events(
        credentials=CREDS, domain=DOM, begin=100, end=200, ascending=True
    )
    assert _params(mg.calls[-1])["ascending"] == "yes"


async def test_equal_begin_and_end_is_allowed_either_way(mg):
    await server_module.list_events(credentials=CREDS, domain=DOM, begin=100, end=100)
    await server_module.list_events(
        credentials=CREDS, domain=DOM, begin=100, end=100, ascending=True
    )
    assert len(mg.calls) == 2


async def test_a_single_edge_needs_no_ordering(mg):
    await server_module.list_events(credentials=CREDS, domain=DOM, begin=100)
    await server_module.list_events(credentials=CREDS, domain=DOM, end=100, ascending=True)
    assert len(mg.calls) == 2


async def test_tags_are_bounded_as_well_as_clipped(mg):
    mg.state["data"] = {
        "items": [{"address": "u@example.com", "tags": ["t" * 900] * 50, "created_at": "x"}]
    }
    result = await server_module.list_unsubscribes(credentials=CREDS, domain=DOM)
    tags = result["items"][0]["tags"]
    assert len(tags) == 20 and all(len(t) < 600 and t.endswith("...") for t in tags)


async def test_the_lists_say_when_the_limit_was_filled(mg):
    row = {"address": "a@b.c", "created_at": "x", "code": "5", "error": "e", "tags": []}
    mg.state["data"] = {"items": [row, row]}
    for call in (
        server_module.list_bounces,
        server_module.list_complaints,
        server_module.list_unsubscribes,
    ):
        full = await call(credentials=CREDS, domain=DOM, limit=2)
        short = await call(credentials=CREDS, domain=DOM, limit=3)
        assert full["truncated"] is True and short["truncated"] is False


async def test_term_is_sent_on_every_list(mg):
    for call in (
        server_module.list_bounces,
        server_module.list_complaints,
        server_module.list_unsubscribes,
    ):
        await call(credentials=CREDS, domain=DOM, term="ada@")
        assert _params(mg.calls[-1])["term"] == "ada@"


async def test_the_disabled_domain_state_is_sent(mg):
    await server_module.list_domains(credentials=CREDS, state="disabled")
    assert _params(mg.calls[-1])["state"] == "disabled"


async def test_a_non_ascii_key_is_a_plain_error_not_a_crash(mg):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_domains(credentials={"mailgun_api_key": "k\u00e9y"})
    assert not mg.calls
