"""No credentials and no network: Fathom is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.fathom.server")
api_module = importlib.import_module("connectors.fathom._api")

TOKEN = "fathomFakeTokenForTests0123456789abcdef"
CREDS = {"fathom_api_token": TOKEN}
HEADERS = {"x-fathom-api-token": TOKEN}
MID = "ddc9cdff-ab83-41fa-96c6-dfb276a862e7"

SITE = {
    "id": "CDBUGS",
    "object": "site",
    "name": "Bugs",
    "sharing": "none",
    "created_at": "2020-07-27 12:01:01",
    "timezone": "America/New_York",
    "secret": "do-not-return",
}


def page(rows, has_more=False):
    return {"object": "list", "url": "/v1/x", "has_more": has_more, "data": rows}


@pytest.fixture
def fa(monkeypatch):
    """Answer Fathom; record what was asked. `state` switches behaviour."""
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"message": "boom"},
        "headers": {},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.usefathom.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["Accept"] == "application/json"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"], headers=state["headers"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/v1/sites": page([SITE], has_more=True),
            "/v1/sites/CDBUGS": SITE,
            "/v1/sites/CDBUGS/events": page([{"name": "Buy", "currency": "usd", "x": 1}]),
            "/v1/sites/CDBUGS/milestones": page([{"id": MID, "name": "Launch", "extra": 1}]),
            f"/v1/sites/CDBUGS/milestones/{MID}": {"id": MID, "name": "Launch", "extra": 1},
            "/v1/current_visitors": {
                "total": 3,
                "content": [{"hostname": "a", "pathname": "/p" * 400, "total": "2"}],
                "referrers": [{"referrer": "r", "total": "1"}],
            },
            "/v1/aggregations": [
                {"pathname": "/a", "pageviews": "5", "ssn": "do-not-return"},
                {"pathname": "/b" * 400, "pageviews": "3"},
            ],
            "/v1/token": {"name": "t", "version": 4, "abilities": ["*"], "expires_at": None},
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


async def test_the_token_is_a_header_and_never_in_the_url(fa):
    await server_module.list_sites(credentials=CREDS)
    assert TOKEN not in str(fa.calls[-1].url)


@pytest.mark.parametrize("creds", [None, {}, {"fathom_api_token": " "}])
async def test_a_missing_token_names_the_header(fa, creds):
    with pytest.raises(ValueError, match="X-Fathom-Api-Token"):
        await server_module.list_sites(credentials=creds)
    assert not fa.calls


async def test_a_non_ascii_token_is_a_plain_error(fa):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_sites(credentials={"fathom_api_token": "tökën"})


@pytest.mark.parametrize("bad", ["", "../x", "A/B", "A?x=1", "A B", "A" * 33, "A\nB"])
async def test_a_bad_site_id_is_refused_without_a_request(fa, bad):
    with pytest.raises(ValueError, match="site_id must be"):
        await server_module.get_site(credentials=CREDS, site_id=bad)
    assert not fa.calls


async def test_a_trailing_newline_is_stripped_not_sent(fa):
    await server_module.get_site(credentials=CREDS, site_id="CDBUGS\n")
    assert fa.calls[-1].url.path == "/v1/sites/CDBUGS"


@pytest.mark.parametrize("bad", ["", "x", MID + "x", "../" + MID, MID[:-1]])
async def test_a_bad_milestone_id_is_refused(fa, bad):
    with pytest.raises(ValueError, match="milestone_id must be"):
        await server_module.get_milestone(credentials=CREDS, site_id="CDBUGS", milestone_id=bad)
    assert not fa.calls


async def test_a_milestone_cursor_must_be_an_id(fa):
    with pytest.raises(ValueError, match="starting_after must be"):
        await server_module.list_milestones(credentials=CREDS, site_id="CDBUGS", starting_after="x")


@pytest.mark.parametrize("limit", [0, 101, True])
async def test_limit_is_bounded(fa, limit):
    with pytest.raises(ValueError, match="limit must be"):
        await server_module.list_sites(credentials=CREDS, limit=limit)
    assert not fa.calls


async def test_the_limit_edge_is_accepted(fa):
    await server_module.list_sites(credentials=CREDS, limit=100, starting_after="CDBUGS")
    assert _params(fa.calls[-1]) == {"limit": "100", "starting_after": "CDBUGS"}


async def test_list_sites_is_an_allowlist_with_has_more(fa):
    result = await server_module.list_sites(credentials=CREDS)
    assert result["has_more"] is True and "do-not-return" not in repr(result)
    assert result["data"][0]["timezone"] == "America/New_York" and len(fa.calls) == 1


async def test_list_events_and_milestones(fa):
    events = await server_module.list_events(credentials=CREDS, site_id="CDBUGS")
    assert events["data"] == [{"name": "Buy", "currency": "usd", "created_at": None}]
    ms = await server_module.list_milestones(credentials=CREDS, site_id="CDBUGS")
    assert ms["data"][0]["name"] == "Launch" and "extra" not in ms["data"][0]
    one = await server_module.get_milestone(credentials=CREDS, site_id="CDBUGS", milestone_id=MID)
    assert one["id"] == MID


async def test_current_visitors_plain_and_detailed(fa):
    plain = await server_module.get_current_visitors(credentials=CREDS, site_id="CDBUGS")
    assert plain == {"total": 3} and "detailed" not in _params(fa.calls[-1])
    full = await server_module.get_current_visitors(
        credentials=CREDS, site_id="CDBUGS", detailed=True
    )
    assert _params(fa.calls[-1])["detailed"] == "true"
    assert full["content"][0]["pathname"].endswith("...") and full["referrers"][0]["total"] == "1"


async def test_pageview_report_sends_the_right_query_and_drops_unknown_keys(fa):
    result = await server_module.get_pageview_report(
        credentials=CREDS,
        site_id="CDBUGS",
        aggregates=["pageviews"],
        field_grouping=["pathname"],
        date_from="2026-01-01",
        date_to="2026-01-31 10:00:00",
        date_grouping="day",
        sort_by="pageviews:desc",
        limit=1,
    )
    sent = _params(fa.calls[-1])
    assert sent["entity"] == "pageview" and sent["entity_id"] == "CDBUGS"
    assert sent["aggregates"] == "pageviews" and sent["field_grouping"] == "pathname"
    assert sent["limit"] == "1" and sent["sort_by"] == "pageviews:desc"
    assert result["rows"] == [{"pathname": "/a", "pageviews": "5"}]
    assert (
        result["truncated"] is True and result["count"] == 1 and "do-not-return" not in repr(result)
    )


async def test_a_long_path_is_cut(fa):
    result = await server_module.get_pageview_report(
        credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], field_grouping=["pathname"]
    )
    assert result["rows"][1]["pathname"].endswith("...") and result["truncated"] is False


async def test_event_report_query(fa):
    fa.state["data"] = [{"conversions": "2"}]
    result = await server_module.get_event_report(
        credentials=CREDS, site_id="CDBUGS", event_name="Buy", aggregates=["conversions", "value"]
    )
    sent = _params(fa.calls[-1])
    assert (
        sent["entity"] == "event" and sent["site_id"] == "CDBUGS" and sent["entity_name"] == "Buy"
    )
    assert "entity_id" not in sent and result["rows"] == [{"conversions": "2"}]


@pytest.mark.parametrize(
    "aggs", [[], ["pageviews", "pageviews"], ["conversions"], ["x"], ["pageviews,uniques"]]
)
async def test_bad_pageview_aggregates_are_refused(fa, aggs):
    with pytest.raises(ValueError, match="aggregates"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=aggs
        )
    assert not fa.calls


async def test_event_aggregates_do_not_accept_pageview_ones(fa):
    with pytest.raises(ValueError, match="aggregates must be from"):
        await server_module.get_event_report(
            credentials=CREDS, site_id="CDBUGS", event_name="Buy", aggregates=["pageviews"]
        )


@pytest.mark.parametrize("group", [["domain"], ["pathname,city"], ["nope"]])
async def test_bad_field_grouping_is_refused(fa, group):
    with pytest.raises(ValueError, match="field_grouping"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], field_grouping=group
        )
    assert not fa.calls


@pytest.mark.parametrize("bad", ["2026-1-1", "yesterday", "2026-01-01T00:00:00Z", "2026-01-01\n09"])
async def test_bad_dates_are_refused(fa, bad):
    with pytest.raises(ValueError, match="date_from must look like"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], date_from=bad
        )


async def test_bad_date_grouping_and_limit(fa):
    with pytest.raises(ValueError, match="date_grouping must be one of"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], date_grouping="week"
        )
    for limit in (0, 1001):
        with pytest.raises(ValueError, match="limit must be"):
            await server_module.get_pageview_report(
                credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], limit=limit
            )
    assert not fa.calls


@pytest.mark.parametrize(
    "sort", ["pageviews", "pageviews:up", "uniques:asc", "timestamp:asc", "pathname:desc"]
)
async def test_sort_must_use_a_requested_field(fa, sort):
    with pytest.raises(ValueError, match="sort_by must be one of"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], sort_by=sort
        )


async def test_timestamp_sort_needs_date_grouping(fa):
    await server_module.get_pageview_report(
        credentials=CREDS,
        site_id="CDBUGS",
        aggregates=["pageviews"],
        date_grouping="day",
        sort_by="timestamp:asc",
    )
    assert _params(fa.calls[-1])["sort_by"] == "timestamp:asc"


async def test_filters_are_validated_and_sent_as_json(fa):
    good = [{"property": "pathname", "operator": "is like", "value": "/blog*"}]
    await server_module.get_pageview_report(
        credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], filters=good
    )
    assert json.loads(_params(fa.calls[-1])["filters"]) == good


@pytest.mark.parametrize(
    "bad",
    [
        {"property": "nope", "operator": "is", "value": "x"},
        {"property": "country_code", "operator": "matching", "value": "x"},
        {"property": "pathname", "operator": "contains", "value": "x"},
        {"property": "pathname", "operator": "is", "value": 5},
        {"property": "pathname", "operator": "is"},
        {"property": "pathname", "operator": "is", "value": "x", "extra": "y"},
        {"property": "pathname", "operator": "is", "value": "a\x00"},
    ],
)
async def test_bad_filters_are_refused(fa, bad):
    with pytest.raises(ValueError):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], filters=[bad]
        )
    assert not fa.calls


async def test_too_many_filters_are_refused(fa):
    f = {"property": "pathname", "operator": "is", "value": "x"}
    with pytest.raises(ValueError, match="At most 10"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"], filters=[f] * 11
        )


async def test_a_blank_event_name_is_refused(fa):
    with pytest.raises(ValueError, match="event_name is required"):
        await server_module.get_event_report(
            credentials=CREDS, site_id="CDBUGS", event_name="  ", aggregates=["conversions"]
        )


async def test_token_info_has_no_secret(fa):
    result = await server_module.get_token_info(credentials=CREDS)
    assert result["abilities"] == ["*"] and TOKEN not in repr(result)


async def test_an_error_never_echoes_the_token_and_hints(fa):
    fa.state["status"] = 401
    fa.state["body"] = {"message": f"bad {TOKEN}"}
    with pytest.raises(ValueError) as caught:
        await server_module.list_sites(credentials=CREDS)
    assert TOKEN not in str(caught.value) and "X-Fathom-Api-Token" in str(caught.value)


async def test_a_validation_error_shows_its_fields(fa):
    fa.state["status"] = 400
    fa.state["body"] = {"errors": {"limit": "too big"}}
    with pytest.raises(ValueError, match="limit: too big"):
        await server_module.list_sites(credentials=CREDS)


async def test_a_rate_limit_says_when_to_retry(fa):
    fa.state["status"] = 429
    fa.state["headers"] = {"Retry-After": "30"}
    with pytest.raises(ValueError, match="retry after 30"):
        await server_module.list_sites(credentials=CREDS)


async def test_a_redirect_is_reported_not_followed(fa):
    fa.state["status"] = 302
    fa.state["headers"] = {"Location": "https://app.usefathom.com/login"}
    with pytest.raises(ValueError, match="redirected"):
        await server_module.list_sites(credentials=CREDS)
    assert len(fa.calls) == 1


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c")])
async def test_a_transport_failure_is_a_plain_error(fa, exc):
    fa.state["raise_"] = exc
    with pytest.raises(ValueError, match="Fathom"):
        await server_module.list_sites(credentials=CREDS)


async def test_bad_shapes_are_plain_errors(fa):
    fa.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_sites(credentials=CREDS)
    fa.state["text"] = None
    fa.state["data"] = {"not": "a list"}
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.get_pageview_report(
            credentials=CREDS, site_id="CDBUGS", aggregates=["pageviews"]
        )
    fa.state["data"] = [1]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.get_site(credentials=CREDS, site_id="CDBUGS")


EXPECTED = {
    "list_sites",
    "get_site",
    "list_events",
    "list_milestones",
    "get_milestone",
    "get_current_visitors",
    "get_pageview_report",
    "get_event_report",
    "get_token_info",
}


async def test_every_tool_is_read_only_and_there_are_nine():
    async with Client(server_module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED
    for tool in tools.values():
        a = tool.annotations
        assert a.read_only_hint is True and a.destructive_hint is False
        assert a.idempotent_hint is True and a.open_world_hint is True


@pytest.fixture
def served(fa, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_fathom(fa, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_site", {"site_id": "CDBUGS"})
        bad = await client.call_tool("get_site", {"site_id": "../x"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["id"] == "CDBUGS"
    assert bad.is_error is True and len(fa.calls) == 1


async def test_no_headers_over_the_server_names_the_header(fa, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_sites", {})
    assert result.is_error is True and "X-Fathom-Api-Token" in result.content[0].text


async def test_a_report_that_reaches_its_limit_says_it_may_be_cut(fa):
    fa.state["data"] = [{"pathname": f"/{i}", "pageviews": "1"} for i in range(3)]
    full = await server_module.get_pageview_report(
        credentials=CREDS,
        site_id="CDBUGS",
        aggregates=["pageviews"],
        field_grouping=["pathname"],
        limit=3,
    )
    assert full["count"] == 3 and full["truncated"] is True
    roomy = await server_module.get_pageview_report(
        credentials=CREDS,
        site_id="CDBUGS",
        aggregates=["pageviews"],
        field_grouping=["pathname"],
        limit=4,
    )
    assert roomy["truncated"] is False


async def test_the_default_limit_is_sent_and_reported(fa):
    fa.state["data"] = [{"conversions": "1"}] * 100
    result = await server_module.get_event_report(
        credentials=CREDS, site_id="CDBUGS", event_name="Buy", aggregates=["conversions"]
    )
    assert _params(fa.calls[-1])["limit"] == "100" and result["truncated"] is True


async def test_visitor_and_ability_lists_are_bounded(fa):
    fa.state["data"] = {
        "total": 1,
        "content": [{"pathname": f"/{i}"} for i in range(200)],
        "referrers": [],
    }
    result = await server_module.get_current_visitors(
        credentials=CREDS, site_id="CDBUGS", detailed=True
    )
    assert len(result["content"]) == 150
    fa.state["data"] = {"name": "t", "abilities": [f"read:S{i}" for i in range(80)]}
    info = await server_module.get_token_info(credentials=CREDS)
    assert len(info["abilities"]) == 50
