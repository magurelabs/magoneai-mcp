"""No credentials and no network: Mailjet is an httpx.MockTransport."""

# The key and secret in these tests are made-up fixture strings, not secrets.
# ruff: noqa: S105, S106

import base64
import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.mailjet.server")
api_module = importlib.import_module("connectors.mailjet._api")

KEY = "mjFakePublicKeyForTests0123456789"
SECRET = "mjFakeSecretKeyForTests9876543210"
CREDS = {"mailjet_api_key": KEY, "mailjet_api_secret": SECRET}
HEADERS = {"x-mailjet-api-key": KEY, "x-mailjet-api-secret": SECRET}
BASIC = "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode()


def env(rows):
    return {"Count": len(rows), "Data": rows, "Total": len(rows)}


@pytest.fixture
def mj(monkeypatch):
    """Answer Mailjet; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"ErrorMessage": "boom"},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.mailjet.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == BASIC
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        path = request.url.path
        pages = {
            "/v3/REST/sender": env(
                [
                    {
                        "ID": 1,
                        "Email": "a@example.com",
                        "Status": "Active",
                        "CreatedAt": "x",
                        "DNSID": 4,
                        "Filename": "f",
                        "Secret": "no",
                    }
                ]
            ),
            "/v3/REST/contactslist": env(
                [
                    {
                        "ID": 7,
                        "Name": "n" * 900,
                        "Address": "abc",
                        "SubscriberCount": 5,
                        "CreatedAt": "x",
                        "IsDeleted": False,
                        "Webhook": "no",
                    }
                ]
            ),
            "/v3/REST/contactslist/7": env(
                [{"ID": 7, "Name": "List", "Address": "abc", "SubscriberCount": 5}]
            ),
            "/v3/REST/contact": env(
                [
                    {
                        "ID": 3,
                        "Email": "ada@example.com",
                        "Name": "Ada",
                        "CreatedAt": "x",
                        "DeliveredCount": 9,
                        "IsOptInPending": False,
                        "IsSpamComplaining": False,
                        "UnsubscribedAt": "",
                        "Properties": {"phone": "+4400000"},
                        "ContactData": "secret",
                    }
                ]
            ),
            "/v3/REST/campaign": env(
                [
                    {
                        "ID": 11,
                        "Subject": "s" * 900,
                        "FromEmail": "a@example.com",
                        "FromName": "Ada",
                        "ListID": 7,
                        "Status": 3,
                        "SendStartAt": "x",
                        "ClickTracked": 1,
                        "CustomValue": "internal-note",
                        "SpamassScore": 1.0,
                    }
                ]
            ),
            "/v3/REST/campaignoverview": env(
                [
                    {
                        "ID": 5,
                        "IDType": "Campaign",
                        "Title": "T",
                        "Subject": "S",
                        "Status": 3,
                        "DeliveredCount": 9,
                        "OpenedCount": 4,
                        "ClickedCount": 1,
                        "ProcessedCount": 10,
                        "Starred": False,
                    }
                ]
            ),
            "/v3/REST/statcounters": env(
                [
                    {
                        "SourceID": 11,
                        "Timeslice": "2026-01-01",
                        "Total": 10,
                        "MessageSentCount": 9,
                        "APIKeyID": 99,
                        "MessageOpenedCount": 4,
                    }
                ]
            ),
            "/v3/REST/message": env(
                [
                    {
                        "ID": 21,
                        "Status": "opened",
                        "Subject": "Hi",
                        "ArrivedAt": "x",
                        "CampaignID": 11,
                        "ContactID": 3,
                        "SenderID": 1,
                        "StateID": 1,
                        "AttemptCount": 1,
                        "ContactAlt": "ada@example.com",
                        "SpamassRules": "RULE_TEXT",
                        "UUID": "uuid-no",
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


# --- the credentials are headers, and the host never moves ---------------------


async def test_the_pair_is_basic_auth_and_never_in_the_url(mj):
    await server_module.list_senders(credentials=CREDS)
    url = str(mj.calls[-1].url)
    assert KEY not in url and SECRET not in url and mj.calls[-1].url.path == "/v3/REST/sender"


@pytest.mark.parametrize(
    "creds",
    [
        None,
        {},
        {"mailjet_api_key": KEY},
        {"mailjet_api_secret": SECRET},
        {"mailjet_api_key": " ", "mailjet_api_secret": SECRET},
    ],
)
async def test_a_missing_half_names_both_headers(mj, creds):
    with pytest.raises(ValueError, match="X-Mailjet-Api-Key.*X-Mailjet-Api-Secret"):
        await server_module.list_senders(credentials=creds)
    assert not mj.calls


@pytest.mark.parametrize(
    "creds",
    [
        {"mailjet_api_key": "kéy", "mailjet_api_secret": SECRET},
        {"mailjet_api_key": KEY, "mailjet_api_secret": "sécret"},
    ],
)
async def test_non_ascii_credentials_are_a_plain_error(mj, creds):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_senders(credentials=creds)
    assert not mj.calls


async def test_a_key_with_a_colon_is_refused(mj):
    with pytest.raises(ValueError, match="colon"):
        await server_module.list_senders(
            credentials={"mailjet_api_key": "a:b", "mailjet_api_secret": SECRET}
        )
    assert not mj.calls


# --- ids, times and counts are checked before they reach a query ----------------


@pytest.mark.parametrize("bad", ["", "abc", "1/2", "../x", "7&x=1", "1" * 19, "-1", "7 8"])
async def test_a_bad_id_is_refused_without_a_request(mj, bad):
    with pytest.raises(ValueError, match="list_id must be a number"):
        await server_module.get_contact_list(credentials=CREDS, list_id=bad)
    for field in ("contact_list_id", "campaign_id"):
        if bad:
            with pytest.raises(ValueError, match=f"{field} must be a number"):
                await server_module.list_contacts(credentials=CREDS, **{field: bad})
    for field in ("campaign_id", "contact_id", "sender_id"):
        if bad:
            with pytest.raises(ValueError, match=f"{field} must be a number"):
                await server_module.list_messages(credentials=CREDS, **{field: bad})
    assert not mj.calls


@pytest.mark.parametrize(
    "bad", ["yesterday", "2026-1-1", "1" * 12, "12345678", "2026-01-31 00:00", "1;2"]
)
async def test_a_bad_time_is_refused(mj, bad):
    with pytest.raises(ValueError, match="sent_after must be a Unix timestamp"):
        await server_module.list_campaigns(credentials=CREDS, sent_after=bad)
    with pytest.raises(ValueError, match="sent_before must be a Unix timestamp"):
        await server_module.list_messages(credentials=CREDS, sent_before=bad)
    with pytest.raises(ValueError, match="from_time must be a Unix timestamp"):
        await server_module.get_statistics(credentials=CREDS, from_time=bad)
    assert not mj.calls


@pytest.mark.parametrize(
    "good",
    ["1767225600", "2026-01-31T00:00:00", "2026-01-31T00:00:00Z", "2026-01-31T00:00:00+01:00"],
)
async def test_both_time_forms_are_accepted(mj, good):
    await server_module.list_campaigns(credentials=CREDS, sent_after=good)
    assert _params(mj.calls[-1])["FromTS"] == good


@pytest.mark.parametrize("value", [0, 201, -1, True])
async def test_limits_out_of_range_are_refused(mj, value):
    for call in (
        server_module.list_senders,
        server_module.list_contact_lists,
        server_module.list_contacts,
        server_module.list_campaigns,
        server_module.list_campaign_overviews,
        server_module.get_statistics,
        server_module.list_messages,
    ):
        with pytest.raises(ValueError, match="limit must be 1 to 200"):
            await call(credentials=CREDS, limit=value)
    assert not mj.calls


@pytest.mark.parametrize("value", [-1, 100_001, True])
async def test_offsets_out_of_range_are_refused(mj, value):
    with pytest.raises(ValueError, match="offset must be 0 to 100000"):
        await server_module.list_senders(credentials=CREDS, offset=value)
    assert not mj.calls


async def test_the_edges_of_limit_and_offset_are_allowed(mj):
    await server_module.list_senders(credentials=CREDS, limit=200, offset=100_000)
    await server_module.list_senders(credentials=CREDS, limit=1, offset=0)
    assert _params(mj.calls[0]) == {"Limit": "200", "Offset": "100000"}


# --- the tools ------------------------------------------------------------------


async def test_list_senders_filters_and_shapes(mj):
    result = await server_module.list_senders(
        credentials=CREDS, status="Active", limit=10, offset=20
    )
    assert _params(mj.calls[-1]) == {"Limit": "10", "Offset": "20", "Status": "Active"}
    assert result["senders"][0]["Email"] == "a@example.com" and "Secret" not in result["senders"][0]
    with pytest.raises(ValueError, match="status must be a single word"):
        await server_module.list_senders(credentials=CREDS, status="Active&x=1")


async def test_lists_are_clipped_and_whitelisted(mj):
    result = await server_module.list_contact_lists(credentials=CREDS)
    row = result["contact_lists"][0]
    assert len(row["Name"]) < 600 and row["SubscriberCount"] == 5 and "Webhook" not in row
    one = await server_module.get_contact_list(credentials=CREDS, list_id="7")
    assert mj.calls[-1].url.path == "/v3/REST/contactslist/7" and one["Name"] == "List"


async def test_a_missing_list_is_a_clear_error(mj):
    mj.state["data"] = env([])
    with pytest.raises(ValueError, match="no contact list with that id"):
        await server_module.get_contact_list(credentials=CREDS, list_id="7")


async def test_contacts_never_return_their_data(mj):
    result = await server_module.list_contacts(
        credentials=CREDS, contact_list_id="7", campaign_id="11"
    )
    assert _params(mj.calls[-1]) == {
        "Limit": "50",
        "Offset": "0",
        "ContactsList": "7",
        "Campaign": "11",
    }
    row = result["contacts"][0]
    assert row["Email"] == "ada@example.com" and row["Name"] == "Ada"
    text = json.dumps(result)
    assert "+4400000" not in text and "ContactData" not in text and "Properties" not in text


async def test_campaigns_are_whitelisted_and_clipped(mj):
    result = await server_module.list_campaigns(
        credentials=CREDS, sent_after="1767225600", sent_before="1769904000"
    )
    assert _params(mj.calls[-1]) == {
        "Limit": "50",
        "Offset": "0",
        "FromTS": "1767225600",
        "ToTS": "1769904000",
    }
    row = result["campaigns"][0]
    assert len(row["Subject"]) < 600 and row["ClickTracked"] == 1
    assert "internal-note" not in json.dumps(result) and "SpamassScore" not in row


@pytest.mark.parametrize(
    ("kind", "param"),
    [
        ("sent", "Sent"),
        ("drafts", "Drafts"),
        ("programmed", "Programmed"),
        ("archived", "Archived"),
        ("starred", "Starred"),
    ],
)
async def test_overview_kind_maps_to_one_flag(mj, kind, param):
    result = await server_module.list_campaign_overviews(credentials=CREDS, kind=kind)
    assert _params(mj.calls[-1]) == {"Limit": "50", "Offset": "0", param: "true"}
    assert result["campaigns"][0]["OpenedCount"] == 4


async def test_overview_without_a_kind_sends_no_flag_and_bad_kind_is_refused(mj):
    await server_module.list_campaign_overviews(credentials=CREDS)
    assert _params(mj.calls[-1]) == {"Limit": "50", "Offset": "0"}
    with pytest.raises(ValueError, match="kind must be one of"):
        await server_module.list_campaign_overviews(credentials=CREDS, kind="all")


async def test_messages_never_return_recipients_or_filter_text(mj):
    result = await server_module.list_messages(
        credentials=CREDS, campaign_id="11", contact_id="3", sender_id="1", status=3
    )
    assert _params(mj.calls[-1]) == {
        "Limit": "50",
        "Offset": "0",
        "Campaign": "11",
        "Contact": "3",
        "SenderID": "1",
        "MessageStatus": "3",
        "ShowSubject": "true",
    }
    text = json.dumps(result)
    for leak in ("ada@example.com", "RULE_TEXT", "uuid-no", "ContactAlt"):
        assert leak not in text
    assert result["messages"][0]["Subject"] == "Hi" and result["messages"][0]["ContactID"] == 3


@pytest.mark.parametrize("bad", [-1, 10, True])
async def test_message_status_must_be_a_small_number(mj, bad):
    with pytest.raises(ValueError, match="status must be 0 to 9"):
        await server_module.list_messages(credentials=CREDS, status=bad)
    assert not mj.calls


async def test_message_status_zero_is_sent(mj):
    await server_module.list_messages(credentials=CREDS, status=0)
    assert _params(mj.calls[-1])["MessageStatus"] == "0"


# --- statistics rules -----------------------------------------------------------


async def test_statistics_for_the_whole_key(mj):
    result = await server_module.get_statistics(credentials=CREDS)
    assert _params(mj.calls[-1]) == {
        "Limit": "50",
        "Offset": "0",
        "CounterSource": "APIKey",
        "CounterResolution": "Lifetime",
        "CounterTiming": "Message",
    }
    row = result["statistics"][0]
    assert row["MessageSentCount"] == 9 and "APIKeyID" not in row


async def test_statistics_for_campaigns_by_day(mj):
    await server_module.get_statistics(
        credentials=CREDS,
        source="Campaign",
        source_ids="11, 12",
        resolution="Day",
        timing="Event",
        from_time="2026-01-01T00:00:00",
        to_time="2026-01-31T00:00:00",
    )
    assert _params(mj.calls[-1]) == {
        "Limit": "50",
        "Offset": "0",
        "CounterSource": "Campaign",
        "CounterResolution": "Day",
        "CounterTiming": "Event",
        "SourceID": "11,12",
        "FromTS": "2026-01-01T00:00:00",
        "ToTS": "2026-01-31T00:00:00",
    }


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"source": "Campaign"}, "source_ids is needed when source is Campaign"),
        ({"source": "List"}, "source_ids is needed when source is List"),
        ({"source": "Sender"}, "source_ids is needed when source is Sender"),
        ({"source_ids": "11"}, "source_ids is only used with"),
        ({"resolution": "Day"}, "from_time is needed unless"),
        ({"resolution": "Hour"}, "from_time is needed unless"),
        ({"timing": "Event"}, "Event timing needs a resolution"),
        (
            {
                "source": "List",
                "source_ids": "7",
                "timing": "Event",
                "resolution": "Day",
                "from_time": "1767225600",
            },
            "List works only with",
        ),
        (
            {"source": "List", "source_ids": "7", "resolution": "Day", "from_time": "1767225600"},
            "List works only with",
        ),
        (
            {
                "source": "Sender",
                "source_ids": "7",
                "timing": "Event",
                "resolution": "Day",
                "from_time": "1767225600",
            },
            "Sender works only with",
        ),
        ({"source": "Other"}, "source must be one of"),
        ({"resolution": "Week", "from_time": "1767225600"}, "resolution must be one of"),
        ({"timing": "Never"}, "timing must be one of"),
        ({"source": "Campaign", "source_ids": "1,2,3,4,5,6,7,8,9,10,11"}, "up to 10 numbers"),
        ({"source": "Campaign", "source_ids": "1;2"}, "up to 10 numbers"),
        ({"source": "Campaign", "source_ids": "a"}, "up to 10 numbers"),
    ],
)
async def test_statistics_combinations_mailjet_refuses_are_refused_here(mj, args, message):
    with pytest.raises(ValueError, match=message):
        await server_module.get_statistics(credentials=CREDS, **args)
    assert not mj.calls


async def test_list_statistics_lifetime_is_allowed(mj):
    await server_module.get_statistics(credentials=CREDS, source="List", source_ids="7")
    assert _params(mj.calls[-1])["CounterSource"] == "List"
    await server_module.get_statistics(credentials=CREDS, source="Sender", source_ids="7")
    assert _params(mj.calls[-1])["CounterSource"] == "Sender"


# --- paging ---------------------------------------------------------------------


async def test_a_full_page_carries_next_offset_and_a_short_one_does_not(mj):
    mj.state["data"] = env([{"ID": 1}, {"ID": 2}])
    full = await server_module.list_senders(credentials=CREDS, limit=2, offset=10)
    assert full["next_offset"] == 12
    short = await server_module.list_senders(credentials=CREDS, limit=3, offset=10)
    assert "next_offset" not in short and short["offset"] == 10


async def test_odd_shapes_do_not_crash(mj):
    mj.state["data"] = {"Data": "x", "Count": "n"}
    assert (await server_module.list_senders(credentials=CREDS))["senders"] == []
    mj.state["data"] = {"Data": [1, "x", None, {}]}
    result = await server_module.list_contacts(credentials=CREDS)
    assert result["count"] == 1


# --- errors ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "matching pair"), (403, "matching pair"), (404, "Check the id"), (429, "Rate limited")],
)
async def test_errors_carry_a_hint(mj, status, hint):
    mj.state.update(status=status)
    with pytest.raises(ValueError) as err:
        await server_module.list_senders(credentials=CREDS)
    assert f"Mailjet answered {status}: boom" in str(err.value) and hint in str(err.value)


@pytest.mark.parametrize("secret", [KEY, SECRET])
async def test_both_halves_are_scrubbed_from_an_error(mj, secret):
    mj.state.update(status=400, body={"ErrorMessage": f"bad value {secret} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.list_senders(credentials=CREDS)
    assert KEY not in str(err.value) and SECRET not in str(err.value)
    assert "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(mj, raised, message):
    mj.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_senders(credentials=CREDS)


async def test_non_json_and_non_object_answers_are_plain_errors(mj):
    mj.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_senders(credentials=CREDS)
    mj.state["text"] = None
    mj.state["data"] = ["unexpected"]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_senders(credentials=CREDS)


# --- over the real server -------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_senders",
        "list_contact_lists",
        "get_contact_list",
        "list_contacts",
        "list_campaigns",
        "list_campaign_overviews",
        "get_statistics",
        "list_messages",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(mj, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_mailjet(mj, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_senders", {"status": "Active"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["senders"][0]["ID"] == 1
    assert mj.calls[-1].headers["Authorization"] == BASIC


async def test_a_refusal_over_the_server_is_an_error_result(mj, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_contact_list", {"list_id": "../x"})
    assert result.is_error is True and not mj.calls


async def test_one_header_over_the_server_names_both(mj, monkeypatch):
    monkeypatch.setattr(
        "magone_mcp_core.server._request_headers", lambda ctx: {"x-mailjet-api-key": KEY}
    )
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_senders", {})
    assert result.is_error is True and "X-Mailjet-Api-Secret" in result.content[0].text
