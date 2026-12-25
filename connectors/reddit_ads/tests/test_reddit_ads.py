"""No credentials and no network: Reddit Ads is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.reddit_ads.server")
api_module = importlib.import_module("connectors.reddit_ads._api")

TOKEN = "redditFakeAccessTokenForTests-0123456789"
CREDS = {"reddit_ads_access_token": TOKEN}
HEADERS = {"x-reddit-ads-access-token": TOKEN}
ACCOUNT = "a2_abc123"
BIZ = "b1b2c3d4"
NEXT = "https://ads-api.reddit.com/api/v3/ad_accounts/a2_abc123/campaigns?page.size=2&page.token=TOK%3D%3D1"

ME = {
    "data": {
        "id": "u1",
        "reddit_username": "ada",
        "reddit_user_id": "t2_x",
        "type": "MEMBER",
        "email": "a@example.com",
        "phone": "1",
    }
}
BUSINESSES = {
    "data": [
        {
            "id": BIZ,
            "name": "Acme",
            "industry": "AUTO",
            "country": "US",
            "website_url": "https://acme.example",
            "created_at": "2026-01-01",
            "phone": "555",
        }
    ],
    "pagination": {"next_url": None, "previous_url": None},
}
ACCOUNTS = {
    "data": [
        {
            "id": ACCOUNT,
            "name": "Acme US",
            "currency": "USD",
            "time_zone_id": "America/New_York",
            "type": "SELF_SERVE",
            "admin_approval": "VALID",
            "suspension_reason": None,
            "click_attribution_window": "DAY",
            "view_attribution_window": "DAY",
            "created_at": "2026-01-01",
            "primary_contact_member_id": "m1",
        }
    ],
    "pagination": {"next_url": None},
}
CAMPAIGNS = {
    "data": [
        {
            "id": "c1",
            "name": "Spring",
            "objective": "CLICKS",
            "configured_status": "ACTIVE",
            "effective_status": "ACTIVE",
            "start_time": "2026-03-01T00:00:00Z",
            "goal_value": 5000,
            "spend_cap": 100,
            "bid_value": 300,
            "funding_instrument_id": "f1",
            "created_at": "2026-01-01",
        }
    ],
    "pagination": {"next_url": NEXT, "previous_url": None},
}
AD_GROUPS = {
    "data": [
        {
            "id": "g1",
            "name": "Group",
            "campaign_id": "c1",
            "type": "MANUAL",
            "effective_status": "ACTIVE",
            "targeting": {"big": "blob"},
        }
    ],
    "pagination": {"next_url": None},
}
ADS = {
    "data": [
        {
            "id": "ad1",
            "name": "Ad",
            "ad_group_id": "g1",
            "campaign_id": "c1",
            "configured_status": "PAUSED",
            "post_id": "t3_p",
            "click_url": "https://acme.example/x",
            "rejection_reason": None,
            "preview_url": "https://p",
        }
    ],
    "pagination": {"next_url": None},
}
REPORT = {
    "data": {
        "metrics": [
            {
                "date": "2026-01-01",
                "campaign_id": "c1",
                "impressions": 1000,
                "clicks": 20,
                "spend": 2500000,
                "cpc": 125000.0,
                "ecpm": 2500000.0,
                "ctr": 0.02,
            },
            {
                "date": "2026-01-02",
                "campaign_id": "c1",
                "impressions": 0,
                "clicks": 0,
                "spend": None,
                "cpc": None,
                "ecpm": None,
                "ctr": None,
            },
        ],
        "metrics_updated_at": "2026-01-03T00:00:00Z",
    },
    "pagination": {"next_url": None},
}


@pytest.fixture
def reddit(monkeypatch):
    """Answer Reddit Ads; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is
    what it fails with, `raise_` makes the transport raise, `data` replaces the
    answer, `text` answers with that non-JSON text.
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
        assert request.url.host == "ads-api.reddit.com" and request.url.scheme == "https"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["User-Agent"].startswith("magone-mcp-reddit-ads")
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        path = request.url.path.removeprefix("/api/v3")
        pages = {
            "/me": ME,
            "/me/businesses": BUSINESSES,
            f"/businesses/{BIZ}/ad_accounts": ACCOUNTS,
            f"/ad_accounts/{ACCOUNT}/campaigns": CAMPAIGNS,
            f"/ad_accounts/{ACCOUNT}/ad_groups": AD_GROUPS,
            f"/ad_accounts/{ACCOUNT}/ads": ADS,
            f"/ad_accounts/{ACCOUNT}/reports": REPORT,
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


def _body(call: httpx.Request) -> dict:
    return json.loads(call.content)


# --- the token is a header, and the host never moves ---------------------------


async def test_the_token_is_a_header_and_never_in_the_url(reddit):
    await server_module.get_me(credentials=CREDS)
    request = reddit.calls[-1]
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(request.url)


@pytest.mark.parametrize("bad", ["", "a b", "a/b", "../x", "a?x=1", "x" * 65, "aé"])
async def test_a_bad_id_is_refused_without_a_request(reddit, bad):
    with pytest.raises(ValueError, match="is not a Reddit Ads id"):
        await server_module.list_campaigns(credentials=CREDS, ad_account_id=bad)
    with pytest.raises(ValueError, match="is not a Reddit Ads id"):
        await server_module.list_ad_accounts(credentials=CREDS, business_id=bad)
    assert not reddit.calls


# --- the tools -----------------------------------------------------------------


async def test_get_me_leaves_out_email_and_phone(reddit):
    result = await server_module.get_me(credentials=CREDS)
    assert result == {
        "id": "u1",
        "reddit_username": "ada",
        "reddit_user_id": "t2_x",
        "type": "MEMBER",
    }


async def test_list_businesses_and_accounts(reddit):
    biz = await server_module.list_businesses(credentials=CREDS, page_size=5)
    assert _params(reddit.calls[-1])["page.size"] == "5"
    assert biz["businesses"][0]["name"] == "Acme" and "phone" not in biz["businesses"][0]
    assert "next_page_token" not in biz
    accounts = await server_module.list_ad_accounts(credentials=CREDS, business_id=BIZ)
    assert accounts["ad_accounts"][0]["currency"] == "USD"
    assert "primary_contact_member_id" not in accounts["ad_accounts"][0]


async def test_list_campaigns_shapes_pages_and_passes_ids(reddit):
    result = await server_module.list_campaigns(
        credentials=CREDS, ad_account_id=ACCOUNT, campaign_ids=["c1", "c2"], page_size=2
    )
    request = reddit.calls[-1]
    # One comma-joined value (style: form, explode: false), not a repeated key.
    assert request.url.params.get_list("id") == ["c1,c2"]
    assert _params(request)["page.size"] == "2"
    campaign = result["campaigns"][0]
    assert campaign["objective"] == "CLICKS" and campaign["goal_value"] == 5000
    assert "funding_instrument_id" not in campaign
    # Only the token inside next_url is kept, never the URL.
    assert result["next_page_token"] == "TOK==1"


async def test_the_page_token_goes_back_as_a_query_value(reddit):
    await server_module.list_campaigns(
        credentials=CREDS, ad_account_id=ACCOUNT, page_token="TOK==1"
    )
    assert _params(reddit.calls[-1])["page.token"] == "TOK==1"


async def test_a_next_url_that_points_elsewhere_gives_only_its_token(reddit):
    reddit.state["data"] = {
        "data": [],
        "pagination": {"next_url": "https://evil.example/steal?page.token=abc&x=1"},
    }
    result = await server_module.list_campaigns(credentials=CREDS, ad_account_id=ACCOUNT)
    assert result["next_page_token"] == "abc"
    assert all(c.url.host == "ads-api.reddit.com" for c in reddit.calls)
    reddit.state["data"] = {"data": [], "pagination": {"next_url": "https://x.example/?y=1"}}
    again = await server_module.list_campaigns(credentials=CREDS, ad_account_id=ACCOUNT)
    assert "next_page_token" not in again


async def test_list_ad_groups_and_ads(reddit):
    groups = await server_module.list_ad_groups(
        credentials=CREDS, ad_account_id=ACCOUNT, campaign_id="c1", ad_group_ids=["g1"]
    )
    params = reddit.calls[-1].url.params
    assert params["campaign_id"] == "c1" and params.get_list("id") == ["g1"]
    assert groups["ad_groups"][0]["type"] == "MANUAL" and "targeting" not in groups["ad_groups"][0]
    ads = await server_module.list_ads(
        credentials=CREDS, ad_account_id=ACCOUNT, campaign_ids=["c1"], ad_group_ids=["g1", "g2"]
    )
    params = reddit.calls[-1].url.params
    assert params.get_list("campaign_id") == ["c1"]
    assert params.get_list("ad_group_id") == ["g1,g2"]
    assert ads["ads"][0]["post_id"] == "t3_p" and "preview_url" not in ads["ads"][0]


# --- get_report ----------------------------------------------------------------

REPORT_ARGS = {
    "ad_account_id": ACCOUNT,
    "starts_at": "2026-01-01T00:00:00Z",
    "ends_at": "2026-01-08T00:00:00Z",
    "fields": ["IMPRESSIONS", "SPEND"],
}


async def test_report_sends_a_post_body_and_converts_micro_amounts(reddit):
    result = await server_module.get_report(
        credentials=CREDS,
        **REPORT_ARGS,
        breakdowns=["DATE", "CAMPAIGN_ID", "DATE"],
        time_zone_id="America/New_York",
        page_size=50,
    )
    request = reddit.calls[-1]
    assert request.method == "POST"
    assert _body(request) == {
        "data": {
            "starts_at": "2026-01-01T00:00:00Z",
            "ends_at": "2026-01-08T00:00:00Z",
            "fields": ["IMPRESSIONS", "SPEND"],
            "breakdowns": ["DATE", "CAMPAIGN_ID"],
            "time_zone_id": "America/New_York",
        }
    }
    assert _params(request)["page.size"] == "50"
    first, second = result["rows"]
    # Only spend is microcurrency in the spec; cpc and ecpm pass through unchanged.
    assert first["spend"] == 2.5 and first["cpc"] == 125000.0 and first["ecpm"] == 2500000.0
    assert first["impressions"] == 1000 and first["ctr"] == 0.02
    assert second["spend"] is None and second["cpc"] is None
    assert result["metrics_updated_at"] == "2026-01-03T00:00:00Z"
    assert "returned exactly as Reddit sent them" in result["amounts_note"]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"starts_at": "2026-01-01"}, "whole hour in UTC"),
        ({"starts_at": "2026-01-01T00:30:00Z"}, "whole hour in UTC"),
        ({"ends_at": "2026-01-08T00:00:00+02:00"}, "whole hour in UTC"),
        ({"starts_at": "2026-13-45T00:00:00Z"}, "not a real time"),
        ({"starts_at": "2026-01-08T00:00:00Z"}, "earlier than"),
        ({"starts_at": "2026-02-01T00:00:00Z"}, "earlier than"),
        ({"fields": []}, "at least one"),
        ({"fields": ["APP_INSTALL_MMP_REVENUE"]}, "is not one of"),
        ({"breakdowns": ["DATE", "CAMPAIGN_ID", "AD_ID", "AD_GROUP_ID"]}, "At most 3"),
        ({"breakdowns": ["NOPE"]}, "is not one of"),
        ({"breakdowns": ["HOUR"], "ends_at": "2026-01-10T00:00:00Z"}, "at most 7 days"),
        ({"time_zone_id": "../etc"}, "IANA zone"),
        ({"page_size": 0}, "page_size must be"),
        ({"page_size": 1001}, "page_size must be"),
        ({"ad_account_id": "a b"}, "is not a Reddit Ads id"),
    ],
)
async def test_bad_report_arguments_are_refused_without_a_request(reddit, kwargs, message):
    args = {**REPORT_ARGS, **kwargs}
    with pytest.raises(ValueError, match=message):
        await server_module.get_report(credentials=CREDS, **args)
    assert not reddit.calls


async def test_an_hourly_breakdown_is_allowed_up_to_seven_days(reddit):
    args = {**REPORT_ARGS, "ends_at": "2026-01-08T00:00:00Z", "breakdowns": ["HOUR"]}
    await server_module.get_report(credentials=CREDS, **args)
    assert reddit.calls
    args["ends_at"] = "2026-01-08T01:00:00Z"
    with pytest.raises(ValueError, match="at most 7 days"):
        await server_module.get_report(credentials=CREDS, **args)


@pytest.mark.parametrize("bad", [0, -1, 1001, True])
async def test_a_direct_call_with_a_bad_page_size_is_refused(reddit, bad):
    for call, kwargs in (
        (server_module.list_campaigns, {"ad_account_id": ACCOUNT}),
        (server_module.list_ad_groups, {"ad_account_id": ACCOUNT}),
        (server_module.list_ads, {"ad_account_id": ACCOUNT}),
        (server_module.list_ad_accounts, {"business_id": BIZ}),
    ):
        with pytest.raises(ValueError, match="page_size must be"):
            await call(credentials=CREDS, page_size=bad, **kwargs)
    assert not reddit.calls


async def test_too_many_ids_are_refused(reddit):
    with pytest.raises(ValueError, match="at most 100"):
        await server_module.list_campaigns(
            credentials=CREDS, ad_account_id=ACCOUNT, campaign_ids=[f"c{i}" for i in range(101)]
        )
    with pytest.raises(ValueError, match="page_token is not valid"):
        await server_module.list_campaigns(
            credentials=CREDS, ad_account_id=ACCOUNT, page_token="x" * 501
        )
    assert not reddit.calls


# --- errors --------------------------------------------------------------------


async def test_a_missing_token_is_a_clear_error(reddit):
    with pytest.raises(ValueError, match="X-Reddit-Ads-Access-Token"):
        await server_module.get_me(credentials={})
    assert not reddit.calls


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "may have expired"), (403, "adsread scope"), (429, "Too many requests")],
)
async def test_errors_say_what_to_do(reddit, status, hint):
    reddit.state.update(status=status, body={"error": {"message": "nope"}})
    with pytest.raises(ValueError, match=f"answered {status}.*{hint}"):
        await server_module.get_me(credentials=CREDS)


async def test_the_token_is_scrubbed_from_an_error_whatever_surrounds_it(reddit):
    # Plain words around the token, so only an exact match can remove it.
    reddit.state.update(status=400, body={"message": f"bad value {TOKEN} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.get_me(credentials=CREDS)
    assert TOKEN not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(reddit, raised, message):
    reddit.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.get_me(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(reddit):
    reddit.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.get_me(credentials=CREDS)


async def test_odd_shapes_do_not_crash(reddit):
    reddit.state["data"] = {"data": "unexpected", "pagination": "x"}
    assert (await server_module.list_campaigns(credentials=CREDS, ad_account_id=ACCOUNT))[
        "count"
    ] == 0
    assert (await server_module.get_me(credentials=CREDS))["id"] is None
    report = await server_module.get_report(credentials=CREDS, **REPORT_ARGS)
    assert report["rows"] == []


# --- over the real server ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "get_me",
        "list_businesses",
        "list_ad_accounts",
        "list_campaigns",
        "list_ad_groups",
        "list_ads",
        "get_report",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(reddit, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_reddit(reddit, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_me", {})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["reddit_username"] == "ada"
    assert reddit.calls[-1].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_a_refusal_over_the_server_is_an_error_result(reddit, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_campaigns", {"ad_account_id": "bad id"})
    assert result.is_error is True
    assert not reddit.calls


async def test_no_headers_over_the_server_names_the_header(reddit, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_me", {})
    assert result.is_error is True
    assert "X-Reddit-Ads-Access-Token" in result.content[0].text
