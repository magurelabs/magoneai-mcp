# ruff: noqa: S105, S106
"""No credentials and no network: LinkedIn is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.linkedin_ads.server")
api_module = importlib.import_module("connectors.linkedin_ads._api")

TOKEN = "AQXlinkedinFakeTokenForTests0123456789abcdefgh"
CREDS = {"linkedin_ads_access_token": TOKEN}
HEADERS = {"x-linkedin-ads-access-token": TOKEN}
ACCOUNT = "123456789"

ACCOUNTS = {
    "elements": [
        {
            "id": 123456789,
            "name": "Acme Ads",
            "status": "ACTIVE",
            "type": "BUSINESS",
            "currency": "USD",
            "reference": "urn:li:organization:42",
            "test": False,
            "notifiedOnCreativeApproval": True,
            "changeAuditStamps": {"created": {"time": 1}},
        }
    ],
    "metadata": {"nextPageToken": "TOK+/=1"},
}
CAMPAIGN = {
    "id": 555,
    "name": "Spring launch",
    "status": "ACTIVE",
    "type": "SPONSORED_UPDATES",
    "objectiveType": "WEBSITE_VISIT",
    "costType": "CPC",
    "account": "urn:li:sponsoredAccount:123456789",
    "campaignGroup": "urn:li:sponsoredCampaignGroup:9",
    "dailyBudget": {"amount": "50", "currencyCode": "USD"},
    "runSchedule": {"start": 1767225600000},
    "targetingCriteria": {"include": {"and": [{"or": {"x": ["secret-audience"]}}]}},
    "test": False,
}
GROUP = {
    "id": 9,
    "name": "Q1",
    "status": "ACTIVE",
    "account": "urn:li:sponsoredAccount:123456789",
    "totalBudget": {"amount": "1000", "currencyCode": "USD"},
    "audit": {"x": 1},
}
ANALYTICS = {
    "elements": [
        {
            "pivotValues": ["urn:li:sponsoredCampaign:555"],
            "dateRange": {"start": {"year": 2026, "month": 1, "day": 1}},
            "impressions": 1000,
            "clicks": 20,
            "costInLocalCurrency": "12.50",
            "extra": "dropped?",
        }
    ]
}


@pytest.fixture
def linkedin(monkeypatch):
    """Answer LinkedIn; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is
    what it fails with, `raise_` makes the transport raise, `data` replaces the answer.
    """
    calls: list[httpx.Request] = []
    state = {"status": None, "body": {"message": "boom"}, "raise_": None, "data": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        path = request.url.path.removeprefix("/rest")
        pages = {
            "/adAccounts": ACCOUNTS,
            f"/adAccounts/{ACCOUNT}": ACCOUNTS["elements"][0],
            f"/adAccounts/{ACCOUNT}/adCampaigns": {"elements": [CAMPAIGN]},
            f"/adAccounts/{ACCOUNT}/adCampaigns/555": CAMPAIGN,
            f"/adAccounts/{ACCOUNT}/adCampaignGroups": {"elements": [GROUP]},
            "/adAnalytics": ANALYTICS,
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


def _query(call: httpx.Request) -> str:
    """The query exactly as sent, because LinkedIn wants it unescaped."""
    return call.url.query.decode()


# --- the token is a header, the host is fixed, the version is pinned ----------


async def test_the_token_is_a_header_and_never_in_the_url(linkedin):
    await server_module.list_ad_accounts(credentials=CREDS)
    request = linkedin.calls[-1]
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(request.url)
    assert request.url.host == "api.linkedin.com" and request.url.path == "/rest/adAccounts"
    assert request.headers["Linkedin-Version"] == PINNED_VERSION
    assert request.headers["X-Restli-Protocol-Version"] == "2.0.0"


PINNED_VERSION = "202611"  # LinkedIn retires 202601 on 2027-01-15; a lower pin must fail here.


@pytest.mark.parametrize("creds", [{}, {"linkedin_ads_access_token": "  "}, None])
async def test_a_missing_token_names_the_header_and_sends_nothing(linkedin, creds):
    with pytest.raises(ValueError, match="X-Linkedin-Ads-Access-Token"):
        await server_module.list_ad_accounts(credentials=creds)
    assert not linkedin.calls


# --- accounts ---------------------------------------------------------------


async def test_list_ad_accounts_shapes_the_page_and_keeps_only_the_token(linkedin):
    result = await server_module.list_ad_accounts(credentials=CREDS)
    account = result["ad_accounts"][0]
    assert account["id"] == 123456789 and account["name"] == "Acme Ads"
    assert "changeAuditStamps" not in account and "notifiedOnCreativeApproval" not in account
    assert result["count"] == 1 and result["next_page_token"] == "TOK+/=1"
    assert _query(linkedin.calls[-1]) == "q=search&pageSize=100"


async def test_filters_use_linkedin_query_syntax_unescaped(linkedin):
    await server_module.list_ad_accounts(
        credentials=CREDS, status=["ACTIVE", "DRAFT"], account_type=["BUSINESS"], page_size=5
    )
    assert _query(linkedin.calls[-1]) == (
        "q=search&pageSize=5&search=(status:(values:List(ACTIVE,DRAFT)),"
        "type:(values:List(BUSINESS)))"
    )


async def test_a_page_token_goes_back_percent_encoded(linkedin):
    await server_module.list_ad_accounts(credentials=CREDS, page_token="TOK+/=1")
    assert "pageToken=TOK%2B%2F%3D1" in _query(linkedin.calls[-1])


async def test_get_ad_account_returns_the_shaped_account(linkedin):
    result = await server_module.get_ad_account(credentials=CREDS, account_id=ACCOUNT)
    assert result["currency"] == "USD" and "changeAuditStamps" not in result
    assert linkedin.calls[-1].url.path == f"/rest/adAccounts/{ACCOUNT}"
    assert _query(linkedin.calls[-1]) == ""


# --- campaigns and groups ---------------------------------------------------


async def test_list_campaigns_drops_targeting_and_filters_by_status_and_type(linkedin):
    result = await server_module.list_campaigns(
        credentials=CREDS,
        account_id=ACCOUNT,
        status=["ACTIVE"],
        campaign_type=["SPONSORED_UPDATES"],
    )
    campaign = result["campaigns"][0]
    assert campaign["objectiveType"] == "WEBSITE_VISIT"
    assert campaign["dailyBudget"] == {"amount": "50", "currencyCode": "USD"}
    assert "targetingCriteria" not in campaign
    assert "secret-audience" not in json.dumps(result)
    assert "search=(status:(values:List(ACTIVE)),type:(values:List(SPONSORED_UPDATES)))" in _query(
        linkedin.calls[-1]
    )
    assert linkedin.calls[-1].url.path == f"/rest/adAccounts/{ACCOUNT}/adCampaigns"


async def test_get_campaign_and_campaign_groups(linkedin):
    one = await server_module.get_campaign(credentials=CREDS, account_id=ACCOUNT, campaign_id="555")
    assert one["name"] == "Spring launch" and "targetingCriteria" not in one
    groups = await server_module.list_campaign_groups(
        credentials=CREDS, account_id=ACCOUNT, status=["PAUSED"]
    )
    assert groups["campaign_groups"][0]["name"] == "Q1"
    assert "audit" not in groups["campaign_groups"][0]
    assert "search=(status:(values:List(PAUSED)))" in _query(linkedin.calls[-1])


@pytest.mark.parametrize(
    "bad",
    ["", "12a", "1/2", "../1", "1?x=1", "1 2", "-1", "9" * 21, "1\n2"],
)
async def test_an_id_that_is_not_digits_is_refused_without_a_request(linkedin, bad):
    with pytest.raises(ValueError, match="digits only"):
        await server_module.get_ad_account(credentials=CREDS, account_id=bad)
    with pytest.raises(ValueError, match="digits only"):
        await server_module.get_campaign(credentials=CREDS, account_id=ACCOUNT, campaign_id=bad)
    assert not linkedin.calls


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"status": ["ACTIVE)),x:(values:List(Y"]}, "status"),
        ({"status": ["active"]}, "status"),
        ({"account_type": ["NOPE"]}, "account_type"),
        ({"page_size": 0}, "page_size"),
        ({"page_size": 1001}, "page_size"),
        ({"page_token": "a b"}, "page_token"),
        ({"page_token": "a\nb"}, "page_token"),
    ],
)
async def test_bad_filters_are_refused_without_a_request(linkedin, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.list_ad_accounts(credentials=CREDS, **kwargs)
    assert not linkedin.calls


# --- analytics --------------------------------------------------------------


async def test_get_analytics_builds_the_rest_li_query(linkedin):
    result = await server_module.get_analytics(
        credentials=CREDS,
        entity="campaign",
        entity_ids=["555", "556"],
        start_date="2026-01-01",
        end_date="2026-01-31",
        pivot="CAMPAIGN",
        time_granularity="DAILY",
        fields=["impressions", "clicks", "costInLocalCurrency"],
    )
    assert _query(linkedin.calls[-1]) == (
        "q=analytics&pivot=CAMPAIGN&timeGranularity=DAILY"
        "&dateRange=(start:(year:2026,month:1,day:1),end:(year:2026,month:1,day:31))"
        "&campaigns=List(urn%3Ali%3AsponsoredCampaign%3A555,urn%3Ali%3AsponsoredCampaign%3A556)"
        "&fields=impressions,clicks,costInLocalCurrency,dateRange,pivotValues"
    )
    assert result["count"] == 1 and result["rows"][0]["clicks"] == 20


async def test_analytics_facet_follows_the_entity_kind(linkedin):
    await server_module.get_analytics(
        credentials=CREDS, entity="account", entity_ids=[ACCOUNT], start_date="2026-02-03"
    )
    query = _query(linkedin.calls[-1])
    assert f"accounts=List(urn%3Ali%3AsponsoredAccount%3A{ACCOUNT})" in query
    assert "dateRange=(start:(year:2026,month:2,day:3))" in query
    assert "fields=" not in query
    await server_module.get_analytics(
        credentials=CREDS, entity="campaign_group", entity_ids=["9"], start_date="2026-02-03"
    )
    assert "campaignGroups=List(urn%3Ali%3AsponsoredCampaignGroup%3A9)" in _query(
        linkedin.calls[-1]
    )


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"entity": "creative"}, "entity"),
        ({"entity_ids": []}, "at least one"),
        ({"entity_ids": ["1"] * 1 + ["2)"]}, "digits only"),
        ({"entity_ids": [str(i) for i in range(21)]}, "At most 20|List should have at most"),
        ({"start_date": "01/02/2026"}, "start_date"),
        ({"start_date": "2026-13-01"}, "start_date"),
        ({"end_date": "2025-12-31"}, "end_date must not be before"),
        ({"end_date": "tomorrow"}, "end_date"),
        ({"pivot": "CAMPAIGN)&x=(1"}, "pivot"),
        ({"time_granularity": "HOURLY"}, "time_granularity"),
        ({"fields": ["impressions,dateRange"]}, "fields"),
        ({"fields": ["notAMetric"]}, "fields"),
    ],
)
async def test_bad_analytics_arguments_are_refused_without_a_request(linkedin, kwargs, message):
    base = {
        "entity": "campaign",
        "entity_ids": ["555"],
        "start_date": "2026-01-01",
    }
    with pytest.raises(ValueError, match=message):
        await server_module.get_analytics(credentials=CREDS, **{**base, **kwargs})
    assert not linkedin.calls


# --- errors -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (401, "Check X-Linkedin-Ads-Access-Token"),
        (403, "Advertising API product"),
        (426, "retired"),
        (429, "Too many requests"),
        (500, "LinkedIn answered 500"),
    ],
)
async def test_http_errors_say_what_to_do(linkedin, status, text):
    linkedin.state["status"] = status
    with pytest.raises(ValueError, match=text):
        await server_module.list_ad_accounts(credentials=CREDS)


async def test_the_token_is_removed_from_an_error_whatever_surrounds_it(linkedin):
    linkedin.state["status"] = 400
    linkedin.state["body"] = {"message": f"bad value for {TOKEN} here"}
    with pytest.raises(ValueError) as caught:
        await server_module.list_ad_accounts(credentials=CREDS)
    assert TOKEN not in str(caught.value) and "[redacted]" in str(caught.value)


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (httpx.ReadTimeout("slow"), "timed out"),
        (httpx.ConnectError("down"), "Could not reach"),
    ],
)
async def test_network_failures_are_readable(linkedin, exc, text):
    linkedin.state["raise_"] = exc
    with pytest.raises(ValueError, match=text):
        await server_module.list_ad_accounts(credentials=CREDS)


@pytest.mark.parametrize("data", [[], "x", {"elements": "no"}, {"elements": [1, None]}])
async def test_an_odd_response_gives_an_empty_page_not_a_crash(linkedin, data):
    linkedin.state["data"] = data
    result = await server_module.list_ad_accounts(credentials=CREDS)
    assert result["ad_accounts"] == [] and result["count"] == 0


# --- the server itself ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_ad_accounts",
        "get_ad_account",
        "list_campaign_groups",
        "list_campaigns",
        "get_campaign",
        "get_analytics",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(linkedin, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_linkedin(linkedin, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_ad_account", {"account_id": ACCOUNT})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["name"] == "Acme Ads"
    assert linkedin.calls[-1].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_a_refusal_over_the_server_is_an_error_result(linkedin, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_ad_account", {"account_id": "bad"})
    assert result.is_error is True
    assert not linkedin.calls


async def test_no_headers_over_the_server_is_an_error_naming_the_header(linkedin, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_ad_accounts", {})
    assert result.is_error is True
    assert "X-Linkedin-Ads-Access-Token" in result.content[0].text


# --- review fixes -------------------------------------------------------------


async def test_the_pivot_is_sent_as_asked(linkedin):
    for pivot in ("ACCOUNT", "CAMPAIGN_GROUP", "CAMPAIGN", "CREATIVE"):
        await server_module.get_analytics(
            credentials=CREDS,
            entity="campaign",
            entity_ids=["555"],
            start_date="2026-01-01",
            pivot=pivot,
        )
        assert f"&pivot={pivot}&" in _query(linkedin.calls[-1])


async def test_campaign_groups_take_their_own_status_list(linkedin):
    await server_module.list_campaign_groups(
        credentials=CREDS, account_id=ACCOUNT, status=["ARCHIVED", "PAUSED"]
    )
    assert "List(ARCHIVED,PAUSED)" in _query(linkedin.calls[-1])
    with pytest.raises(ValueError, match="status"):
        await server_module.list_campaign_groups(
            credentials=CREDS, account_id=ACCOUNT, status=["COMPLETED"]
        )
    # Campaigns do have COMPLETED.
    await server_module.list_campaigns(credentials=CREDS, account_id=ACCOUNT, status=["COMPLETED"])


@pytest.mark.parametrize("day", ["20260101", "2026-W01-1", "2026-1-1", "2026-01-01T00:00", " "])
async def test_only_a_plain_yyyy_mm_dd_date_is_accepted(linkedin, day):
    with pytest.raises(ValueError, match="start_date"):
        await server_module.get_analytics(
            credentials=CREDS, entity="campaign", entity_ids=["1"], start_date=day
        )
    assert not linkedin.calls


async def test_the_analytics_description_names_every_metric():
    tool = {t.name: t for t in await server_module.server.mcp.list_tools()}["get_analytics"]
    for metric in api_module.METRICS:
        assert metric in tool.description
    assert str(api_module.MAX_FIELDS) in tool.description
