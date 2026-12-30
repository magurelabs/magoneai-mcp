"""No credentials and no network: Postmark is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.postmark.server")
api_module = importlib.import_module("connectors.postmark._api")

TOKEN = "postmarkFakeServerTokenForTests0123456789"
CREDS = {"postmark_server_token": TOKEN}
HEADERS = {"x-postmark-server-token": TOKEN}
MID = "883953f4-6105-42a2-a16a-77a8eac79483"

MESSAGE = {
    "Tag": "welcome",
    "MessageID": MID,
    "MessageStream": "outbound",
    "To": [{"Email": "ada@example.com", "Name": "Ada"}],
    "Cc": [],
    "Bcc": [],
    "Recipients": ["ada@example.com"],
    "ReceivedAt": "2026-03-01T10:00:00.000-05:00",
    "From": "hi@acme.test",
    "Subject": "Welcome",
    "Attachments": [{"Name": "a.pdf"}, {"Name": "b.pdf"}],
    "Status": "Sent",
    "TrackOpens": True,
    "TrackLinks": "None",
    "Metadata": {"secret_ref": "x"},
    "Sandboxed": False,
}
DETAILS = {
    **MESSAGE,
    "TextBody": "private body text",
    "HtmlBody": "<p>private</p>",
    "Body": "raw private source",
    "MessageEvents": [
        {
            "Type": "Delivered",
            "Recipient": "ada@example.com",
            "ReceivedAt": "2026-03-01T10:00:05Z",
            "Details": {"DeliveryMessage": "250 OK", "DestinationServer": "mx.example.com"},
        },
        {"Type": "Opened", "Recipient": "ada@example.com", "ReceivedAt": "x", "Details": None},
    ],
}
BOUNCE = {
    "RecordType": "Bounce",
    "ID": 692560173,
    "Type": "HardBounce",
    "TypeCode": 1,
    "Name": "Hard bounce",
    "Tag": "welcome",
    "MessageID": MID,
    "ServerID": 23,
    "MessageStream": "outbound",
    "Description": "The server was unable to deliver your message",
    "Details": "Test bounce details",
    "Email": "bad@example.com",
    "From": "hi@acme.test",
    "BouncedAt": "2026-03-01T11:00:00Z",
    "DumpAvailable": True,
    "Inactive": True,
    "CanActivate": True,
    "Subject": "Welcome",
}
SERVER = {
    "ID": 1,
    "Name": "Production",
    "ApiTokens": ["secret-token-1"],
    "Color": "red",
    "SmtpApiActivated": True,
    "RawEmailEnabled": False,
    "DeliveryType": "Live",
    "InboundHookUrl": "https://user:hookpass@example.com/in",
    "BounceHookUrl": "https://user:hookpass@example.com/bounce",
    "TrackOpens": True,
    "TrackLinks": "HtmlOnly",
    "PostFirstOpenOnly": False,
    "InboundDomain": "",
}
STREAM = {
    "ID": "outbound",
    "ServerID": 1,
    "Name": "Transactional Stream",
    "Description": "Default",
    "MessageStreamType": "Transactional",
    "CreatedAt": "2026-01-01T00:00:00Z",
    "ArchivedAt": None,
    "SubscriptionManagementConfiguration": {"UnsubscribeHandlingType": "None"},
}


@pytest.fixture
def pm(monkeypatch):
    """Answer Postmark; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what
    it fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"Message": "boom"},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.postmarkapp.com" and request.url.scheme == "https"
        assert request.headers["X-Postmark-Server-Token"] == TOKEN
        assert request.headers["Accept"] == "application/json"
        assert request.method == "GET"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/server": SERVER,
            "/message-streams": {"MessageStreams": [STREAM], "TotalCount": 1},
            "/messages/outbound": {"TotalCount": 95, "Messages": [MESSAGE]},
            f"/messages/outbound/{MID}/details": DETAILS,
            "/bounces": {"TotalCount": 3, "Bounces": [BOUNCE]},
            "/deliverystats": {
                "InactiveMails": 4,
                "Bounces": [
                    {"Name": "All", "Count": 9},
                    {"Type": "HardBounce", "Name": "Hard", "Count": 5},
                ],
            },
            "/stats/outbound": {"Sent": 100, "Bounced": 2, "BounceRate": 2.0},
            "/stats/outbound/sends": {"Days": [{"Date": "2026-03-01", "Sent": 5}], "Sent": 5},
            "/stats/outbound/opens": {"Days": [], "Opens": 0, "Unique": 0},
            "/stats/outbound/clicks": {"Days": [], "Clicks": 0, "Unique": 0},
            "/stats/outbound/bounces": {"Days": [], "HardBounce": 1},
            "/stats/outbound/spam": {"Days": [], "SpamComplaint": 0},
            "/templates": {
                "TotalCount": 1,
                "Templates": [
                    {
                        "Active": True,
                        "TemplateId": 7,
                        "Name": "Welcome",
                        "Alias": "welcome",
                        "TemplateType": "Standard",
                        "LayoutTemplate": "main",
                        "HtmlBody": "must not leak",
                    }
                ],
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


# --- the token is a header, and the host never moves ---------------------------


async def test_the_token_is_a_header_and_never_in_the_url(pm):
    await server_module.get_server(credentials=CREDS)
    request = pm.calls[-1]
    assert request.headers["X-Postmark-Server-Token"] == TOKEN
    assert TOKEN not in str(request.url)
    assert request.url.path == "/server"


@pytest.mark.parametrize("creds", [None, {}, {"postmark_server_token": "  "}])
async def test_a_missing_token_names_the_header(pm, creds):
    with pytest.raises(ValueError, match="X-Postmark-Server-Token"):
        await server_module.get_server(credentials=creds)
    assert not pm.calls


@pytest.mark.parametrize(
    "bad",
    ["", "../server", "a/b", "id?x=1", "id\n1", "x" * 65, "has space", "%2e%2e"],
)
async def test_a_bad_message_id_is_refused_without_a_request(pm, bad):
    with pytest.raises(ValueError, match="message_id must be"):
        await server_module.get_outbound_message(credentials=CREDS, message_id=bad)
    assert not pm.calls


@pytest.mark.parametrize("bad", ["../x", "a/b", "x y", "o?x", "a\nb"])
async def test_a_bad_stream_id_is_refused_without_a_request(pm, bad):
    for call in (
        server_module.search_outbound_messages,
        server_module.list_bounces,
        server_module.get_outbound_stats,
    ):
        with pytest.raises(ValueError, match="message_stream must be"):
            await call(credentials=CREDS, message_stream=bad)
    assert not pm.calls


# --- the tools -----------------------------------------------------------------


async def test_get_server_leaves_out_tokens_and_hook_urls(pm):
    result = await server_module.get_server(credentials=CREDS)
    assert result["name"] == "Production" and result["delivery_type"] == "Live"
    text = json.dumps(result)
    assert "secret-token-1" not in text and "hookpass" not in text
    assert "ApiTokens" not in text and "HookUrl" not in text


async def test_list_message_streams_sends_the_filters(pm):
    result = await server_module.list_message_streams(
        credentials=CREDS, stream_type="Broadcasts", include_archived=True
    )
    assert _params(pm.calls[-1]) == {
        "MessageStreamType": "Broadcasts",
        "IncludeArchivedStreams": "true",
    }
    assert result["streams"][0]["id"] == "outbound"
    assert result["streams"][0]["unsubscribe_handling"] == "None"


async def test_search_outbound_messages_shapes_and_filters(pm):
    result = await server_module.search_outbound_messages(
        credentials=CREDS,
        count=10,
        offset=20,
        recipient="ada@example.com",
        from_email="hi@acme.test",
        tag="welcome",
        subject="Welcome",
        status="sent",
        message_stream="outbound",
        from_date="2026-03-01",
        to_date="2026-03-02T12:00:00",
    )
    assert _params(pm.calls[-1]) == {
        "count": "10",
        "offset": "20",
        "recipient": "ada@example.com",
        "fromemail": "hi@acme.test",
        "tag": "welcome",
        "subject": "Welcome",
        "status": "sent",
        "messagestream": "outbound",
        "fromdate": "2026-03-01",
        "todate": "2026-03-02T12:00:00",
    }
    message = result["messages"][0]
    assert message["to"] == [{"email": "ada@example.com", "name": "Ada"}]
    assert message["attachment_count"] == 2 and message["status"] == "Sent"
    assert "Metadata" not in message and "metadata" not in message
    assert result["total_count"] == 95 and result["next_offset"] == 21


async def test_the_last_page_has_no_next_offset(pm):
    pm.state["data"] = {"TotalCount": 1, "Messages": [MESSAGE]}
    result = await server_module.search_outbound_messages(credentials=CREDS)
    assert "next_offset" not in result


async def test_next_offset_stops_at_the_ten_thousand_limit(pm):
    pm.state["data"] = {"TotalCount": 50_000, "Messages": [MESSAGE]}
    result = await server_module.search_outbound_messages(credentials=CREDS, count=1, offset=9_998)
    assert result["next_offset"] == 9_999
    with pytest.raises(ValueError, match="at most 10,000"):
        await server_module.search_outbound_messages(credentials=CREDS, count=2, offset=9_999)


async def test_search_defaults_send_only_count_and_offset(pm):
    await server_module.search_outbound_messages(credentials=CREDS)
    assert _params(pm.calls[-1]) == {"count": "25", "offset": "0"}


async def test_get_outbound_message_returns_events_and_never_the_body(pm):
    result = await server_module.get_outbound_message(credentials=CREDS, message_id=MID)
    assert pm.calls[-1].url.path == f"/messages/outbound/{MID}/details"
    assert [e["type"] for e in result["events"]] == ["Delivered", "Opened"]
    assert result["events"][0]["details"]["DeliveryMessage"] == "250 OK"
    assert result["events"][1]["details"] is None
    text = json.dumps(result)
    assert "private body" not in text and "private source" not in text
    assert "<p>private</p>" not in text


async def test_list_bounces_shapes_and_filters(pm):
    result = await server_module.list_bounces(
        credentials=CREDS,
        bounce_type="HardBounce",
        inactive=False,
        email="bad@example.com",
        tag="welcome",
        related_message_id=MID,
        message_stream="outbound",
        from_date="2026-03-01",
        to_date="2026-03-02",
    )
    assert _params(pm.calls[-1]) == {
        "count": "25",
        "offset": "0",
        "type": "HardBounce",
        "inactive": "false",
        "emailFilter": "bad@example.com",
        "tag": "welcome",
        "messageID": MID,
        "messagestream": "outbound",
        "fromdate": "2026-03-01",
        "todate": "2026-03-02",
    }
    bounce = result["bounces"][0]
    assert bounce["email"] == "bad@example.com" and bounce["inactive"] is True
    assert result["total_count"] == 3 and result["next_offset"] == 1


async def test_inactive_true_is_sent_as_true(pm):
    await server_module.list_bounces(credentials=CREDS, inactive=True)
    assert _params(pm.calls[-1])["inactive"] == "true"


async def test_bounce_text_from_remote_servers_is_clipped(pm):
    pm.state["data"] = {"TotalCount": 1, "Bounces": [{**BOUNCE, "Details": "x" * 900}]}
    result = await server_module.list_bounces(credentials=CREDS)
    assert len(result["bounces"][0]["details"]) < 600
    assert result["bounces"][0]["details"].endswith("...")


async def test_a_bounce_type_outside_the_list_is_refused(pm):
    with pytest.raises(ValueError, match="bounce_type must be"):
        await server_module.list_bounces(credentials=CREDS, bounce_type="Nope")
    assert not pm.calls


async def test_get_delivery_stats(pm):
    result = await server_module.get_delivery_stats(credentials=CREDS)
    assert result["inactive_addresses"] == 4
    assert result["bounces"][1] == {"name": "Hard", "type": "HardBounce", "count": 5}


@pytest.mark.parametrize(
    ("metric", "path"),
    [
        ("overview", "/stats/outbound"),
        ("sends", "/stats/outbound/sends"),
        ("opens", "/stats/outbound/opens"),
        ("clicks", "/stats/outbound/clicks"),
        ("bounces", "/stats/outbound/bounces"),
        ("spam", "/stats/outbound/spam"),
    ],
)
async def test_each_stat_goes_to_its_own_path(pm, metric, path):
    result = await server_module.get_outbound_stats(
        credentials=CREDS, metric=metric, tag="t", from_date="2026-03-01", to_date="2026-03-31"
    )
    assert pm.calls[-1].url.path == path
    assert _params(pm.calls[-1]) == {"tag": "t", "fromdate": "2026-03-01", "todate": "2026-03-31"}
    assert result["metric"] == metric and result["time_zone"] == "Eastern Time"


async def test_an_unknown_metric_is_refused(pm):
    with pytest.raises(ValueError, match="metric must be"):
        await server_module.get_outbound_stats(credentials=CREDS, metric="all")
    assert not pm.calls


@pytest.mark.parametrize(
    "bad",
    [
        "2026-3-1",
        "yesterday",
        "2026-03-01T12:00:00",
        "2026-03-01; x",
        "2026-03-0\n1",
    ],
)
async def test_stats_dates_must_be_plain_days(pm, bad):
    with pytest.raises(ValueError, match="from_date must be a date"):
        await server_module.get_outbound_stats(credentials=CREDS, from_date=bad)
    assert not pm.calls


@pytest.mark.parametrize(
    "bad",
    ["2026-3-1", "now", "2026-03-01 12:00:00", "2026-03-01T12:00", "2026-03-01T12:00:00Z", "a\nb"],
)
async def test_search_dates_must_be_a_day_or_a_day_and_time(pm, bad):
    with pytest.raises(ValueError, match="from_date must be"):
        await server_module.search_outbound_messages(credentials=CREDS, from_date=bad)
    with pytest.raises(ValueError, match="to_date must be"):
        await server_module.list_bounces(credentials=CREDS, to_date=bad)
    assert not pm.calls


async def test_list_templates_never_returns_bodies(pm):
    result = await server_module.list_templates(credentials=CREDS, template_type="Standard")
    assert _params(pm.calls[-1]) == {"Count": "50", "Offset": "0", "TemplateType": "Standard"}
    assert result["templates"][0] == {
        "id": 7,
        "name": "Welcome",
        "alias": "welcome",
        "type": "Standard",
        "layout": "main",
        "active": True,
    }
    assert "must not leak" not in json.dumps(result)
    assert "next_offset" not in result


@pytest.mark.parametrize("count", [0, 101, -1, True])
async def test_counts_out_of_range_are_refused(pm, count):
    for call in (
        server_module.search_outbound_messages,
        server_module.list_bounces,
        server_module.list_templates,
    ):
        with pytest.raises(ValueError, match="count must be 1 to 100"):
            await call(credentials=CREDS, count=count)
    assert not pm.calls


@pytest.mark.parametrize("offset", [-1, 10_000, True])
async def test_offsets_out_of_range_are_refused(pm, offset):
    for call in (
        server_module.search_outbound_messages,
        server_module.list_bounces,
        server_module.list_templates,
    ):
        with pytest.raises(ValueError, match="offset must be 0 to 9999"):
            await call(credentials=CREDS, offset=offset)
    assert not pm.calls


@pytest.mark.parametrize("field", ["recipient", "from_email", "tag", "subject"])
async def test_free_text_filters_are_limited(pm, field):
    with pytest.raises(ValueError, match="characters; the limit is 200"):
        await server_module.search_outbound_messages(credentials=CREDS, **{field: "x" * 201})
    with pytest.raises(ValueError, match="control characters"):
        await server_module.search_outbound_messages(credentials=CREDS, **{field: "a\nb"})
    assert not pm.calls


async def test_a_status_outside_the_list_is_refused(pm):
    with pytest.raises(ValueError, match="status must be"):
        await server_module.search_outbound_messages(credentials=CREDS, status="deleted")
    assert not pm.calls


# --- errors --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "server token"), (404, "Check the id"), (429, "Too many")],
)
async def test_errors_carry_a_hint(pm, status, hint):
    pm.state.update(status=status, body={"ErrorCode": 10, "Message": "Nope"})
    with pytest.raises(ValueError) as err:
        await server_module.get_server(credentials=CREDS)
    assert f"Postmark answered {status}" in str(err.value) and hint in str(err.value)


async def test_the_token_is_scrubbed_from_an_error_whatever_surrounds_it(pm):
    # Plain words around the token, so only an exact match can remove it.
    pm.state.update(status=422, body={"Message": f"bad value {TOKEN} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.get_server(credentials=CREDS)
    assert TOKEN not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(pm, raised, message):
    pm.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.get_server(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(pm):
    pm.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.get_server(credentials=CREDS)


async def test_a_json_list_answer_is_a_plain_error(pm):
    pm.state["data"] = ["unexpected"]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.get_server(credentials=CREDS)


async def test_odd_shapes_do_not_crash(pm):
    pm.state["data"] = {"Messages": "x", "Bounces": 5, "MessageStreams": None, "Templates": {}}
    assert (await server_module.search_outbound_messages(credentials=CREDS))["messages"] == []
    assert (await server_module.list_bounces(credentials=CREDS))["bounces"] == []
    assert (await server_module.list_message_streams(credentials=CREDS))["streams"] == []
    assert (await server_module.list_templates(credentials=CREDS))["templates"] == []
    assert (await server_module.get_delivery_stats(credentials=CREDS))["bounces"] == []
    assert (await server_module.get_outbound_message(credentials=CREDS, message_id=MID))[
        "events"
    ] == []


# --- over the real server ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "get_server",
        "list_message_streams",
        "search_outbound_messages",
        "get_outbound_message",
        "list_bounces",
        "get_delivery_stats",
        "get_outbound_stats",
        "list_templates",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.fixture
def served(pm, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_postmark(pm, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_bounces", {"count": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["bounces"][0]["type"] == "HardBounce"
    assert pm.calls[-1].headers["X-Postmark-Server-Token"] == TOKEN
    assert _params(pm.calls[-1])["count"] == "5"


async def test_message_id_is_the_argument_name_over_the_server(pm, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_outbound_message", {"message_id": MID})
    assert result.is_error is False, result.content[0].text
    assert pm.calls[-1].url.path == f"/messages/outbound/{MID}/details"


async def test_a_refusal_over_the_server_is_an_error_result(pm, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_outbound_message", {"message_id": "../x"})
    assert result.is_error is True
    assert not pm.calls


async def test_no_headers_over_the_server_names_the_header(pm, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_server", {})
    assert result.is_error is True
    assert "X-Postmark-Server-Token" in result.content[0].text


async def test_a_stream_id_has_a_length_limit(pm):
    with pytest.raises(ValueError, match="message_stream must be"):
        await server_module.list_bounces(credentials=CREDS, message_stream="s" * 101)
    await server_module.list_bounces(credentials=CREDS, message_stream="s" * 100)
    assert _params(pm.calls[-1])["messagestream"] == "s" * 100


async def test_event_details_are_clipped(pm):
    long = {**DETAILS, "MessageEvents": [{"Type": "Bounced", "Details": {"Summary": "z" * 900}}]}
    pm.state["data"] = long
    result = await server_module.get_outbound_message(credentials=CREDS, message_id=MID)
    summary = result["events"][0]["details"]["Summary"]
    assert len(summary) < 600 and summary.endswith("...")


async def test_templates_send_the_offset(pm):
    await server_module.list_templates(credentials=CREDS, count=5, offset=10)
    assert _params(pm.calls[-1])["Offset"] == "10" and _params(pm.calls[-1])["Count"] == "5"


CLICK_DETAILS = {
    "Link": "https://app.example.com/reset?token=SECRETRESETTOKEN123",
    "Summary": "Clicked https://app.example.com/reset?token=SECRETRESETTOKEN123",
    "Geo": {"City": "Austin"},
}


async def test_a_clicked_link_is_never_returned(pm):
    events = [
        {
            "Type": "LinkClicked",
            "Recipient": "ada@example.com",
            "ReceivedAt": "t",
            "Details": CLICK_DETAILS,
        },
        {
            "Type": "Opened",
            "Recipient": "ada@example.com",
            "ReceivedAt": "t",
            "Details": {
                "Client": "Gmail",
                "OS": "macOS",
                "Platform": "WebMail",
                "Geo": {"City": "Austin"},
                "UserAgent": "Mozilla secret-agent",
                "Link": "https://app.example.com/reset?token=SECRETRESETTOKEN123",
            },
        },
    ]
    pm.state["data"] = {**DETAILS, "MessageEvents": events}
    result = await server_module.get_outbound_message(credentials=CREDS, message_id=MID)
    text = json.dumps(result)
    for leak in ("SECRETRESETTOKEN123", "Austin", "secret-agent", "reset?token"):
        assert leak not in text
    click, opened = result["events"]
    assert click["type"] == "LinkClicked" and click["details"] is None
    assert opened["details"] == {"Client": "Gmail", "OS": "macOS", "Platform": "WebMail"}


async def test_delivery_details_keep_the_allowlisted_fields(pm):
    result = await server_module.get_outbound_message(credentials=CREDS, message_id=MID)
    assert result["events"][0]["details"] == {
        "DeliveryMessage": "250 OK",
        "DestinationServer": "mx.example.com",
    }


async def test_the_stats_description_makes_no_retention_claim():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert "year" not in tools["get_outbound_stats"].description


async def test_a_non_ascii_token_is_a_plain_error_not_a_crash(pm):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.get_server(credentials={"postmark_server_token": "t\u00f6ken"})
    assert not pm.calls


@pytest.mark.parametrize("bad", ["..", ".", "a.b", "../details", "%2e%2e", "a%2Fb"])
async def test_dots_and_encoded_dots_are_not_a_message_id(pm, bad):
    with pytest.raises(ValueError, match="message_id must be"):
        await server_module.get_outbound_message(credentials=CREDS, message_id=bad)
    with pytest.raises(ValueError, match="message_id must be"):
        await server_module.list_bounces(credentials=CREDS, related_message_id=bad)
    assert not pm.calls


async def test_the_ten_thousand_edge(pm):
    pm.state["data"] = {"TotalCount": 50_000, "Messages": [MESSAGE] * 1}
    await server_module.search_outbound_messages(credentials=CREDS, count=1, offset=9_999)
    await server_module.search_outbound_messages(credentials=CREDS, count=100, offset=9_900)
    with pytest.raises(ValueError, match="at most 10,000"):
        await server_module.search_outbound_messages(credentials=CREDS, count=100, offset=9_901)
    with pytest.raises(ValueError, match="at most 10,000"):
        await server_module.list_bounces(credentials=CREDS, count=2, offset=9_999)


async def test_next_offset_is_never_past_the_ten_thousand_window(pm):
    pm.state["data"] = {"TotalCount": 50_000, "Messages": [MESSAGE] * 100}
    result = await server_module.search_outbound_messages(
        credentials=CREDS, count=100, offset=9_900
    )
    assert "next_offset" not in result
    pm.state["data"] = {"TotalCount": 50_000, "Bounces": [BOUNCE] * 100}
    result = await server_module.list_bounces(credentials=CREDS, count=100, offset=9_800)
    assert result["next_offset"] == 9_900
