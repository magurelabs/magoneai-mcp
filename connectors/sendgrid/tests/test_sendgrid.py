"""No credentials and no network: SendGrid is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.sendgrid.server")
api_module = importlib.import_module("connectors.sendgrid._api")

CREDS = {"sendgrid_api_key": "SG.secret-key-123"}
HEADERS = {"x-sendgrid-api-key": "SG.secret-key-123"}
TEMPLATE = {
    "id": "d-abc",
    "name": "Welcome",
    "generation": "dynamic",
    "updated_at": "2026-01-01 00:00:00",
    "versions": [{"id": "v1", "name": "v1", "subject": "Hi", "active": 1, "updated_at": "x"}],
}


@pytest.fixture
def sg(monkeypatch):
    """Answer SendGrid; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it,
    `error_body` is what it fails with, `raise_` makes the transport raise,
    `suppressions` is the rows a suppression list returns.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "error_body": {"errors": [{"message": "boom", "field": "from"}]},
        "raise_": None,
        "suppressions": [
            {"email": "a@example.com", "created": 1, "reason": "550", "status": "5.1.1"}
        ],
        "next_page": True,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.sendgrid.com"
        assert request.headers["Authorization"] == "Bearer SG.secret-key-123"
        if state["status"]:
            return httpx.Response(state["status"], json=state["error_body"])
        path = request.url.path
        if path == "/v3/mail/send":
            return httpx.Response(202, headers={"X-Message-Id": "msg-1"})
        if path == "/v3/templates":
            body = {"result": [TEMPLATE]}
            if state["next_page"]:
                body["_metadata"] = {
                    "next": "https://api.sendgrid.com/v3/templates?page_size=1&page_token=TOK2&x=evil"
                }
            return httpx.Response(200, json=body)
        if path.startswith("/v3/templates/"):
            return httpx.Response(200, json=TEMPLATE)
        if path.startswith("/v3/suppression/"):
            return httpx.Response(200, json=state["suppressions"])
        if path == "/v3/stats":
            return httpx.Response(
                200,
                json=[
                    {
                        "date": "2026-01-01",
                        "stats": [{"metrics": {"requests": 10, "delivered": 9, "opens": 4}}],
                    }
                ],
            )
        return httpx.Response(404, json={"errors": [{"message": "not found"}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _json(request: httpx.Request):
    return json.loads(request.content)


# --- send_mail --------------------------------------------------------------


async def test_send_a_text_mail(sg):
    result = await server_module.send_mail(
        credentials=CREDS,
        from_email="me@example.com",
        to=["a@example.com", "b@example.com"],
        subject="Hello",
        text="Body",
        from_name="Me",
        reply_to="reply@example.com",
    )
    assert result == {"accepted": True, "recipients": 2, "dry_run": False, "message_id": "msg-1"}
    body = _json(sg.calls[-1])
    assert body["from"] == {"email": "me@example.com", "name": "Me"}
    assert body["personalizations"] == [
        {"to": [{"email": "a@example.com"}, {"email": "b@example.com"}]}
    ]
    assert body["subject"] == "Hello"
    assert body["content"] == [{"type": "text/plain", "value": "Body"}]
    assert body["reply_to"] == {"email": "reply@example.com"}
    assert "mail_settings" not in body


async def test_text_and_html_are_both_sent(sg):
    await server_module.send_mail(
        credentials=CREDS,
        from_email="me@example.com",
        to=["a@example.com"],
        subject="S",
        text="t",
        html="<b>h</b>",
    )
    assert [c["type"] for c in _json(sg.calls[-1])["content"]] == ["text/plain", "text/html"]


async def test_dry_run_turns_on_the_sandbox(sg):
    result = await server_module.send_mail(
        credentials=CREDS,
        from_email="me@example.com",
        to=["a@example.com"],
        subject="S",
        text="t",
        dry_run=True,
    )
    assert result["dry_run"] is True
    assert _json(sg.calls[-1])["mail_settings"] == {"sandbox_mode": {"enable": True}}


async def test_the_description_says_recipients_see_each_other():
    tool = {t.name: t for t in await server_module.server.mcp.list_tools()}["send_mail"]
    assert "sees the other" in tool.description and "bcc" in tool.description


async def test_a_template_mail_carries_the_data_and_no_content(sg):
    await server_module.send_mail(
        credentials=CREDS,
        from_email="me@example.com",
        to=["a@example.com"],
        template_id="d-abc",
        template_data={"name": "Ann"},
    )
    body = _json(sg.calls[-1])
    assert body["template_id"] == "d-abc"
    assert body["personalizations"][0]["dynamic_template_data"] == {"name": "Ann"}
    assert "content" not in body and "subject" not in body


async def test_cc_and_bcc_count_toward_the_limit(sg):
    result = await server_module.send_mail(
        credentials=CREDS,
        from_email="me@example.com",
        to=["a@example.com"],
        cc=["c@example.com"],
        bcc=["d@example.com"],
        subject="S",
        text="t",
    )
    assert result["recipients"] == 3
    person = _json(sg.calls[-1])["personalizations"][0]
    assert person["cc"] == [{"email": "c@example.com"}]
    assert person["bcc"] == [{"email": "d@example.com"}]


BASE = {"from_email": "me@example.com", "to": ["a@example.com"], "subject": "S", "text": "t"}


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"from_email": "not-an-address"}, "from_email"),
        ({"from_email": "Me <me@example.com>"}, "from_email"),
        ({"to": []}, "At least one"),
        ({"to": ["a@example.com\nbcc:evil@example.com"]}, "valid email"),
        ({"to": ["a@example.com, b@example.com"]}, "valid email"),
        ({"to": [f"u{i}@example.com" for i in range(21)]}, "21 recipients"),
        ({"cc": [f"u{i}@example.com" for i in range(20)]}, "21 recipients"),
        ({"subject": "Hi\r\nBcc: evil@example.com"}, "single line"),
        ({"subject": "x" * 999}, "limit"),
        ({"from_name": "Me\nX-Evil: 1"}, "single line"),
        ({"subject": None}, "subject is required"),
        ({"text": None}, "text or html body"),
        ({"text": "   "}, "text or html body"),
        ({"template_id": "d-abc"}, "not both"),
        ({"text": "x" * 1_000_001}, "limit"),
        ({"reply_to": "nope"}, "reply_to"),
    ],
)
async def test_bad_messages_are_refused_without_a_request(sg, override, message):
    with pytest.raises(ValueError, match=message):
        await server_module.send_mail(credentials=CREDS, **(BASE | override))
    assert not sg.calls


async def test_a_rejected_send_reaches_the_caller_scrubbed(sg):
    sg.state["status"] = 403
    sg.state["error_body"] = {
        "errors": [{"message": "The from address does not match a verified Sender Identity"}]
    }
    with pytest.raises(ValueError, match="403.*verified Sender Identity"):
        await server_module.send_mail(credentials=CREDS, **BASE)


# --- templates --------------------------------------------------------------


async def test_list_templates_pages_by_token_only(sg):
    result = await server_module.list_templates(credentials=CREDS, limit=1)
    assert result["templates"][0]["id"] == "d-abc"
    # Only the page token is carried; the rest of the link is never followed or echoed.
    assert result["next_cursor"] == "TOK2"
    request = sg.calls[-1]
    assert "evil" not in str(request.url) and "x" not in request.url.params
    assert request.url.params["generations"] == "dynamic"
    assert request.url.params["page_size"] == "1"


async def test_the_cursor_goes_back_as_the_page_token(sg):
    sg.state["next_page"] = False
    result = await server_module.list_templates(credentials=CREDS, cursor="TOK2")
    assert sg.calls[-1].url.params["page_token"] == "TOK2"  # noqa: S105
    assert "next_cursor" not in result


@pytest.mark.parametrize("bad", ["x" * 501, " pad ", "a\nb"])
async def test_a_bad_cursor_is_refused(sg, bad):
    with pytest.raises(ValueError, match="cursor"):
        await server_module.list_templates(credentials=CREDS, cursor=bad)
    assert not sg.calls


async def test_list_templates_validates_generations(sg):
    with pytest.raises(ValueError, match="generations"):
        await server_module.list_templates(credentials=CREDS, generations="all")


async def test_get_template(sg):
    result = await server_module.get_template(credentials=CREDS, template_id="d-abc")
    assert result["versions"] == [
        {"id": "v1", "name": "v1", "subject": "Hi", "active": True, "updated_at": "x"}
    ]
    assert sg.calls[-1].url.raw_path.decode() == "/v3/templates/d-abc"


@pytest.mark.parametrize("bad", ["", "  ", ".", "..", None])
async def test_dot_and_empty_template_ids_are_refused(sg, bad):
    with pytest.raises(ValueError, match="template_id"):
        await server_module.get_template(credentials=CREDS, template_id=bad)
    assert not sg.calls


async def test_a_slash_in_a_template_id_stays_one_segment(sg):
    await server_module.get_template(credentials=CREDS, template_id="a/../b")
    assert sg.calls[-1].url.raw_path.decode() == "/v3/templates/a%2F..%2Fb"


# --- suppressions and stats -------------------------------------------------


async def test_list_suppressions(sg):
    result = await server_module.list_suppressions(credentials=CREDS, kind="bounces", limit=1)
    assert result["suppressions"][0]["email"] == "a@example.com"
    assert result["next_offset"] == 1
    assert sg.calls[-1].url.path == "/v3/suppression/bounces"


async def test_a_short_suppression_page_has_no_next_offset(sg):
    result = await server_module.list_suppressions(credentials=CREDS, kind="blocks")
    assert "next_offset" not in result


async def test_suppression_dates_become_inclusive_epoch_seconds(sg):
    await server_module.list_suppressions(
        credentials=CREDS, kind="bounces", start_date="2026-01-01", end_date="2026-01-01"
    )
    params = sg.calls[-1].url.params
    assert params["start_time"] == "1767225600"
    assert params["end_time"] == "1767311999"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"kind": "everything"}, "kind"),
        ({"kind": "../mail/send"}, "kind"),
        ({"kind": "bounces", "start_date": "yesterday"}, "start_date"),
        ({"kind": "bounces", "end_date": "2026-13-01"}, "end_date"),
    ],
)
async def test_bad_suppression_arguments(sg, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.list_suppressions(credentials=CREDS, **kwargs)
    assert not sg.calls


async def test_get_stats_flattens_the_metrics(sg):
    result = await server_module.get_stats(
        credentials=CREDS, start_date="2026-01-01", end_date="2026-01-31", aggregated_by="week"
    )
    assert result["stats"] == [{"date": "2026-01-01", "requests": 10, "delivered": 9, "opens": 4}]
    params = sg.calls[-1].url.params
    assert params["aggregated_by"] == "week" and params["end_date"] == "2026-01-31"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"start_date": "01-01-2026"}, "start_date"),
        ({"start_date": "2026-01-01", "aggregated_by": "year"}, "aggregated_by"),
        ({"start_date": "2026-02-01", "end_date": "2026-01-01"}, "after"),
    ],
)
async def test_bad_stats_arguments(sg, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.get_stats(credentials=CREDS, **kwargs)
    assert not sg.calls


# --- credentials and errors -------------------------------------------------


@pytest.mark.parametrize("creds", [None, {}, {"sendgrid_api_key": "  "}])
async def test_a_missing_key_names_the_header(sg, creds):
    with pytest.raises(ValueError, match="X-Sendgrid-Api-Key"):
        await server_module.list_templates(credentials=creds)
    assert not sg.calls


@pytest.mark.parametrize(
    "body",
    [
        {"errors": [{"message": "bad key"}]},
        {"errors": []},
        {"error": "denied"},
        {"unexpected": True},
        ["a", "list"],
    ],
)
async def test_errors_of_any_shape_reach_the_caller(sg, body):
    sg.state["status"] = 401
    sg.state["error_body"] = body
    with pytest.raises(ValueError, match="401"):
        await server_module.list_templates(credentials=CREDS)


@pytest.mark.parametrize(
    "message",
    [
        "key SG.secret-key-123 is bad",  # plain text, nothing credential-shaped around it
        "Bearer SG.secret-key-123 was refused",
        "x" + "SG.secret-key-123" * 2,
    ],
)
async def test_the_key_never_appears_in_an_error(sg, message):
    sg.state["status"] = 400
    sg.state["error_body"] = {"errors": [{"message": message}]}
    with pytest.raises(ValueError) as caught:
        await server_module.list_templates(credentials=CREDS)
    assert "SG.secret-key-123" not in str(caught.value)
    assert "400" in str(caught.value)


async def test_rate_limiting_is_reported_plainly(sg):
    sg.state["status"] = 429
    with pytest.raises(ValueError, match="rate limiting"):
        await server_module.list_templates(credentials=CREDS)


@pytest.mark.parametrize(
    ("exc", "text"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_network_failures_are_readable(sg, exc, text):
    sg.state["raise_"] = exc
    with pytest.raises(ValueError, match=text):
        await server_module.list_templates(credentials=CREDS)


# --- over the real server ---------------------------------------------------


async def test_the_tools_carry_the_right_annotations_and_groups():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "send_mail",
        "list_templates",
        "get_template",
        "list_suppressions",
        "get_stats",
    }
    for name, tool in tools.items():
        assert tool.annotations.read_only_hint is (name != "send_mail")
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(sg, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_sendgrid(sg, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_stats", {"start_date": "2026-01-01"})
    assert result.is_error is False, result.content[0].text
    assert sg.calls[-1].url.path == "/v3/stats"


async def test_a_refusal_over_the_server_is_an_error_result(sg, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool(
            "send_mail", {"from_email": "bad", "to": ["a@example.com"], "subject": "S", "text": "t"}
        )
    assert result.is_error is True
    assert "from_email" in result.content[0].text
    assert not sg.calls
