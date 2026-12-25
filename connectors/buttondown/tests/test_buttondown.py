"""No credentials and no network: Buttondown is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.buttondown.server")
api_module = importlib.import_module("connectors.buttondown._api")

KEY = "buttondownFakeApiKeyForTests0123456789"
CREDS = {"buttondown_api_key": KEY}
HEADERS = {"x-buttondown-api-key": KEY}
SUB = "11111111-2222-3333-4444-555555555555"
EMAIL = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
TAG = "99999999-8888-7777-6666-555555555555"

SUBSCRIBER = {
    "id": SUB,
    "email_address": "ada@example.com",
    "creation_date": "2026-01-02T03:04:05Z",
    "type": "regular",
    "source": "form",
    "country": "GB",
    "tags": ["vip", "beta"],
    "open_count": 5,
    "clicked_count": 2,
    "open_rate": 0.5,
    "click_rate": 0.2,
    "unsubscription_reason": "x" * 900,
    "utm_source": "twitter",
    "referrer_url": "https://example.com/post?token=SECRETREFERRER#frag",
    "ip_address": "203.0.113.7",
    "notes": "PRIVATE NOTE ABOUT ADA",
    "metadata": {"plan": "secret-plan"},
    "stripe_customer_id": "cus_SECRET",
    "gift_subscription_message": "PRIVATE GIFT",
    "firewall_reasons": ["x"],
    "transitions": [{"to": "regular"}],
}
EMAIL_OBJ = {
    "id": EMAIL,
    "subject": "Weekly",
    "status": "sent",
    "email_type": "public",
    "creation_date": "2026-01-01T00:00:00Z",
    "modification_date": "2026-01-02T00:00:00Z",
    "publish_date": "2026-01-03T00:00:00Z",
    "source": "api",
    "archival_mode": "enabled",
    "featured": False,
    "slug": "weekly",
    "absolute_url": "https://news.example.com/archive/weekly/?utm=SECRETURL",
    "description": "d" * 900,
    "body": "BODY " * 2000,
    "analytics": {
        "recipients": 10,
        "opens": 4,
        "clicks": 1,
        "temporary_failure_breakdown": [{"a": 1}],
    },
}


def page(results, nxt=None, count=None):
    return {
        "count": len(results) if count is None else count,
        "next": nxt,
        "previous": None,
        "results": results,
    }


@pytest.fixture
def bd(monkeypatch):
    """Answer Buttondown; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {"status": None, "body": {"detail": "boom"}, "raise_": None, "data": None, "text": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.buttondown.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Token {KEY}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        path = request.url.path.removeprefix("/v1")
        pages = {
            "/newsletters": page(
                [
                    {
                        "id": SUB,
                        "name": "News",
                        "username": "news",
                        "description": "d",
                        "domain": "news.example.com",
                        "email_domain": "mail.example.com",
                        "timezone": "UTC",
                        "creation_date": "x",
                        "api_key": "LEAKED-NEWSLETTER-KEY",
                        "css": "body{}",
                        "subscription_redirect_url": "https://secret.example/redirect",
                    }
                ],
                nxt="https://evil.example/v1/newsletters?page=2",
                count=3,
            ),
            "/subscribers": page([SUBSCRIBER]),
            f"/subscribers/{SUB}": SUBSCRIBER,
            "/subscribers/ada@example.com": SUBSCRIBER,
            "/emails": page([EMAIL_OBJ]),
            f"/emails/{EMAIL}": EMAIL_OBJ,
            f"/emails/{EMAIL}/analytics": {
                "recipients": 10,
                "opens": 4,
                "clicks": 1,
                "deliveries": 9,
                "x": 1,
            },
            "/tags": page(
                [
                    {
                        "id": TAG,
                        "name": "vip",
                        "color": "#fff",
                        "description": "d",
                        "subscriber_editable": False,
                        "creation_date": "x",
                        "secondary_id": 4,
                    }
                ]
            ),
            f"/tags/{TAG}/analytics": {
                "created_subscribers": 7,
                "open_rate": 0.4,
                "click_rate": 0.1,
                "other": 1,
            },
            "/events": page(
                [
                    {
                        "id": "e1",
                        "creation_date": "x",
                        "event_type": "subscriber.clicked",
                        "subscriber_id": SUB,
                        "email_id": EMAIL,
                        "automation_id": None,
                        "metadata": {
                            "url": "https://x/reset?token=EVENTSECRET",
                            "ip": "203.0.113.9",
                        },
                        "subscriber": SUBSCRIBER,
                    }
                ]
            ),
            "/automations": page(
                [
                    {
                        "id": "a1",
                        "name": "Welcome",
                        "status": "active",
                        "trigger": "subscriber.confirmed",
                        "creation_date": "x",
                        "actions": [{"url": "https://hook.example/secret"}],
                        "filters": {},
                        "metadata": {},
                    }
                ]
            ),
        }
        data = state["data"] if state["data"] is not None else pages[path]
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


# --- the key is a header, and the host never moves ------------------------------


async def test_the_key_is_a_header_and_never_in_the_url(bd):
    await server_module.list_tags(credentials=CREDS)
    assert KEY not in str(bd.calls[-1].url) and bd.calls[-1].url.path == "/v1/tags"


@pytest.mark.parametrize("creds", [None, {}, {"buttondown_api_key": "  "}])
async def test_a_missing_key_names_the_header(bd, creds):
    with pytest.raises(ValueError, match="X-Buttondown-Api-Key"):
        await server_module.list_tags(credentials=creds)
    assert not bd.calls


async def test_a_non_ascii_key_is_a_plain_error(bd):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_tags(credentials={"buttondown_api_key": "kéy"})
    assert not bd.calls


# --- ids and addresses are checked before they reach a URL ----------------------

BAD_IDS = [
    "",
    "abc",
    "..",
    "../x",
    "1234",
    SUB + "/x",
    SUB + "?a=1",
    SUB[:-1],
    SUB + "0",
    SUB[:-12] + "g" * 12,
    "%2e%2e",
]


@pytest.mark.parametrize("bad", BAD_IDS)
async def test_a_bad_id_is_refused_without_a_request(bd, bad):
    with pytest.raises(ValueError, match="email_id must be a Buttondown id"):
        await server_module.get_email(credentials=CREDS, email_id=bad)
    with pytest.raises(ValueError, match="email_id must be a Buttondown id"):
        await server_module.get_email_analytics(credentials=CREDS, email_id=bad)
    with pytest.raises(ValueError, match="tag_id must be a Buttondown id"):
        await server_module.get_tag_analytics(credentials=CREDS, tag_id=bad)
    assert not bd.calls


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "..",
        "a",
        "a@b",
        "a@b.c",
        "a b@example.com",
        "a/b@example.com",
        "a@exa/mple.com",
        "a@example.com/x",
        "a@example.com?x=1",
        "a@b@example.com",
        "a%40b@example.com",
        "x@example.com\n..",
    ],
)
async def test_a_bad_subscriber_reference_is_refused(bd, bad):
    with pytest.raises(ValueError, match="subscriber must be a subscriber id"):
        await server_module.get_subscriber(credentials=CREDS, subscriber=bad)
    assert not bd.calls


async def test_a_subscriber_can_be_looked_up_by_id_or_address(bd):
    by_id = await server_module.get_subscriber(credentials=CREDS, subscriber=SUB)
    assert bd.calls[-1].url.path == f"/v1/subscribers/{SUB}" and by_id["id"] == SUB
    await server_module.get_subscriber(credentials=CREDS, subscriber=" ada@example.com ")
    assert bd.calls[-1].url.path == "/v1/subscribers/ada@example.com"


async def test_event_filters_take_only_ids(bd):
    for field in ("email_id", "subscriber_id", "automation_id"):
        with pytest.raises(ValueError, match=f"{field} must be a Buttondown id"):
            await server_module.list_events(credentials=CREDS, **{field: "1 OR 1"})
    assert not bd.calls


# --- the tools ------------------------------------------------------------------


async def test_list_newsletters_never_returns_the_newsletter_key(bd):
    result = await server_module.list_newsletters(credentials=CREDS)
    assert result["newsletters"][0]["username"] == "news"
    text = json.dumps(result)
    for leak in ("LEAKED-NEWSLETTER-KEY", "body{}", "secret.example"):
        assert leak not in text
    assert result["total_count"] == 3 and result["next_page"] == 2


async def test_list_subscribers_sends_every_filter(bd):
    await server_module.list_subscribers(
        credentials=CREDS,
        type="regular",
        email_contains="ada",
        tag="vip",
        email_domain="Example.COM",
        country_code="gb",
        source="form",
        joined_from="2026-01-01",
        joined_before="2026-02-01T00:00:00Z",
        ordering="-open_rate",
        page=3,
    )
    assert _params(bd.calls[-1]) == {
        "type": "regular",
        "email_address": "ada",
        "tag": "vip",
        "domain": "example.com",
        "country": "GB",
        "source": "form",
        "date__start": "2026-01-01",
        "date__end": "2026-02-01T00:00:00Z",
        "ordering": "-open_rate",
        "page": "3",
    }


async def test_subscribers_never_return_the_private_parts(bd):
    for result in (
        (await server_module.list_subscribers(credentials=CREDS))["subscribers"][0],
        await server_module.get_subscriber(credentials=CREDS, subscriber=SUB),
    ):
        text = json.dumps(result)
        for leak in (
            "203.0.113.7",
            "PRIVATE NOTE",
            "secret-plan",
            "cus_SECRET",
            "PRIVATE GIFT",
            "SECRETREFERRER",
            "firewall",
            "transitions",
        ):
            assert leak not in text
        assert result["email_address"] == "ada@example.com" and result["tags"] == ["vip", "beta"]
        assert result["referrer_url"] == "https://example.com/post"
        assert len(result["unsubscription_reason"]) < 600


async def test_tags_are_bounded_in_count_and_length(bd):
    bd.state["data"] = page([{**SUBSCRIBER, "tags": ["t" * 900] * 80}])
    result = await server_module.list_subscribers(credentials=CREDS)
    tags = result["subscribers"][0]["tags"]
    assert len(tags) == 50 and all(len(t) < 600 for t in tags)


async def test_next_page_comes_from_the_flag_never_the_url(bd):
    bd.state["data"] = page([SUBSCRIBER], nxt="https://evil.example/steal?page=9", count=500)
    result = await server_module.list_subscribers(credentials=CREDS, page=4)
    assert result["next_page"] == 5 and "evil" not in json.dumps(result)
    assert all(c.url.host == "api.buttondown.com" for c in bd.calls)
    bd.state["data"] = page([SUBSCRIBER])
    assert "next_page" not in await server_module.list_subscribers(credentials=CREDS)


async def test_list_emails_leaves_bodies_out(bd):
    result = await server_module.list_emails(
        credentials=CREDS,
        status="sent",
        subject_contains="Weekly",
        published_from="2026-01-01",
        published_before="2026-02-01",
        ordering="-publish_date",
    )
    assert _params(bd.calls[-1]) == {
        "status": "sent",
        "subject": "Weekly",
        "publish_date__start": "2026-01-01",
        "publish_date__end": "2026-02-01",
        "ordering": "-publish_date",
        "excluded_fields": "body",
        "page": "1",
    }
    row = result["emails"][0]
    assert "body" not in row and "BODY" not in json.dumps(result)
    assert row["absolute_url"] == "https://news.example.com/archive/weekly/"
    assert row["analytics"]["opens"] == 4 and "temporary_failure_breakdown" not in row["analytics"]
    assert len(row["description"]) < 600


async def test_get_email_cuts_the_body(bd):
    result = await server_module.get_email(credentials=CREDS, email_id=EMAIL)
    assert len(result["body"]) == 4000 and result["body_truncated"] is True
    bd.state["data"] = {**EMAIL_OBJ, "body": "short"}
    result = await server_module.get_email(credentials=CREDS, email_id=EMAIL)
    assert result["body"] == "short" and result["body_truncated"] is False
    bd.state["data"] = {**EMAIL_OBJ, "body": "b" * 4000}
    assert (await server_module.get_email(credentials=CREDS, email_id=EMAIL))[
        "body_truncated"
    ] is False
    bd.state["data"] = {**EMAIL_OBJ, "body": None}
    assert (await server_module.get_email(credentials=CREDS, email_id=EMAIL))["body"] == ""


async def test_analytics_tools_keep_only_known_counts(bd):
    result = await server_module.get_email_analytics(credentials=CREDS, email_id=EMAIL)
    assert result["analytics"]["opens"] == 4 and "x" not in result["analytics"]
    tag = await server_module.get_tag_analytics(credentials=CREDS, tag_id=TAG)
    assert tag == {"tag_id": TAG, "created_subscribers": 7, "open_rate": 0.4, "click_rate": 0.1}


async def test_list_tags_and_automations_are_summaries(bd):
    tags = await server_module.list_tags(credentials=CREDS, page=2)
    assert _params(bd.calls[-1]) == {"page": "2"}
    assert tags["tags"][0]["name"] == "vip" and "secondary_id" not in tags["tags"][0]
    autos = await server_module.list_automations(credentials=CREDS)
    assert autos["automations"][0]["trigger"] == "subscriber.confirmed"
    assert "hook.example" not in json.dumps(autos)


async def test_events_never_return_their_metadata(bd):
    result = await server_module.list_events(
        credentials=CREDS,
        event_type_filter="subscriber.clicked",
        email_id=EMAIL,
        subscriber_id=SUB,
        automation_id=TAG,
    )
    assert _params(bd.calls[-1]) == {
        "event_type": "subscriber.clicked",
        "email_id": EMAIL,
        "subscriber_id": SUB,
        "automation_id": TAG,
        "ordering": "-creation_date",
        "page": "1",
    }
    text = json.dumps(result)
    for leak in ("EVENTSECRET", "203.0.113.9", "ada@example.com"):
        assert leak not in text
    assert result["events"][0]["event_type"] == "subscriber.clicked"


# --- filters outside their lists are refused ------------------------------------


@pytest.mark.parametrize(
    ("call", "args", "message"),
    [
        ("list_subscribers", {"type": "vip"}, "type must be one of"),
        ("list_subscribers", {"source": "elsewhere"}, "source must be one of"),
        ("list_subscribers", {"ordering": "risk_score"}, "ordering must be one of"),
        ("list_subscribers", {"country_code": "USA"}, "two-letter country"),
        ("list_subscribers", {"email_domain": "a b.com"}, "domain must be"),
        ("list_subscribers", {"email_domain": "ex/ample.com"}, "domain must be"),
        ("list_subscribers", {"joined_from": "yesterday"}, "joined_from must be a date"),
        ("list_subscribers", {"joined_before": "2026-1-1"}, "joined_before must be a date"),
        ("list_emails", {"status": "gone"}, "status must be one of"),
        ("list_emails", {"ordering": "body"}, "ordering must be one of"),
        ("list_emails", {"published_from": "x"}, "published_from must be a date"),
        ("list_events", {"event_type_filter": "Subscriber.Opened"}, "event_type must look like"),
        ("list_events", {"event_type_filter": "opened"}, "event_type must look like"),
        ("list_events", {"event_type_filter": "a.b&x=1"}, "event_type must look like"),
    ],
)
async def test_values_outside_their_shape_are_refused(bd, call, args, message):
    with pytest.raises(ValueError, match=message):
        await getattr(server_module, call)(credentials=CREDS, **args)
    assert not bd.calls


@pytest.mark.parametrize("field", ["email_contains", "tag"])
async def test_free_text_filters_are_limited(bd, field):
    with pytest.raises(ValueError, match="characters; the limit is 200"):
        await server_module.list_subscribers(credentials=CREDS, **{field: "x" * 201})
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_subscribers(credentials=CREDS, **{field: "a\nb"})
    with pytest.raises(ValueError, match="characters; the limit is 200"):
        await server_module.list_emails(credentials=CREDS, subject_contains="x" * 201)
    assert not bd.calls


@pytest.mark.parametrize("value", [0, 1001, -1, True])
async def test_pages_out_of_range_are_refused(bd, value):
    for call in (
        server_module.list_newsletters,
        server_module.list_subscribers,
        server_module.list_emails,
        server_module.list_tags,
        server_module.list_events,
        server_module.list_automations,
    ):
        with pytest.raises(ValueError, match="page must be 1 to 1000"):
            await call(credentials=CREDS, page=value)
    assert not bd.calls


# --- errors ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [
        (401, "Check X-Buttondown-Api-Key"),
        (403, "lack access"),
        (404, "Check the id"),
        (429, "600 requests"),
    ],
)
async def test_errors_carry_a_hint(bd, status, hint):
    bd.state.update(status=status)
    with pytest.raises(ValueError) as err:
        await server_module.list_tags(credentials=CREDS)
    assert f"Buttondown answered {status}: boom" in str(err.value) and hint in str(err.value)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(bd):
    bd.state.update(status=400, body={"detail": f"bad value {KEY} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.list_tags(credentials=CREDS)
    assert KEY not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(bd, raised, message):
    bd.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_tags(credentials=CREDS)


async def test_non_json_and_non_object_answers_are_plain_errors(bd):
    bd.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_tags(credentials=CREDS)
    bd.state["text"] = None
    bd.state["data"] = ["unexpected"]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_tags(credentials=CREDS)


async def test_odd_shapes_do_not_crash(bd):
    bd.state["data"] = {"results": "x", "count": True}
    assert (await server_module.list_tags(credentials=CREDS))["tags"] == []
    bd.state["data"] = {"results": [1, "x", None, {}], "count": "n"}
    result = await server_module.list_subscribers(credentials=CREDS)
    assert result["count"] == 1 and "total_count" not in result
    bd.state["data"] = {"analytics": "x"}
    assert (await server_module.get_email(credentials=CREDS, email_id=EMAIL))["analytics"] is None


# --- over the real server -------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_newsletters",
        "list_subscribers",
        "get_subscriber",
        "list_emails",
        "get_email",
        "get_email_analytics",
        "list_tags",
        "get_tag_analytics",
        "list_events",
        "list_automations",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(bd, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_buttondown(bd, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_subscribers", {"type": "regular"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["subscribers"][0]["id"] == SUB
    assert bd.calls[-1].headers["Authorization"] == f"Token {KEY}"


async def test_a_refusal_over_the_server_is_an_error_result(bd, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_email", {"email_id": "../x"})
    assert result.is_error is True and not bd.calls


async def test_no_headers_over_the_server_names_the_header(bd, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_tags", {})
    assert result.is_error is True and "X-Buttondown-Api-Key" in result.content[0].text


async def test_a_trailing_newline_is_stripped_not_sent(bd):
    await server_module.get_email(credentials=CREDS, email_id=EMAIL + "\n")
    assert bd.calls[-1].url.path == f"/v1/emails/{EMAIL}"
