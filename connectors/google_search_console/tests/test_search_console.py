"""No credentials and no network: Google is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.google_search_console.server")
google_module = importlib.import_module("connectors.google_search_console._google")

CREDS = {
    "google_refresh_token": "refresh-token-xyz",
    "google_client_id": "client-id",
    "google_client_secret": "client-secret-abc",
}
HEADERS = {
    "x-google-refresh-token": "refresh-token-xyz",
    "x-google-client-id": "client-id",
    "x-google-client-secret": "client-secret-abc",
}
SITE = "https://example.com/"
ANALYTICS = {
    "rows": [
        {
            "keys": ["shoes", "2026-01-02"],
            "clicks": 10,
            "impressions": 200,
            "ctr": 0.05,
            "position": 3.2,
        },
        {
            "keys": ["boots", "2026-01-02"],
            "clicks": 1,
            "impressions": 90,
            "ctr": 0.011,
            "position": 8.0,
        },
    ]
}
SITEMAP = {
    "path": "https://example.com/sitemap.xml",
    "type": "sitemap",
    "isPending": False,
    "lastDownloaded": "2026-01-01T00:00:00Z",
    "errors": "0",
    "warnings": "2",
    "contents": [{"type": "web", "submitted": "10", "indexed": "9"}],
}
INSPECTION = {
    "inspectionResult": {
        "inspectionResultLink": "https://search.google.com/search-console/inspect?x=1",
        "indexStatusResult": {
            "verdict": "PASS",
            "coverageState": "Submitted and indexed",
            "googleCanonical": "https://example.com/a",
            "lastCrawlTime": "2026-01-01T00:00:00Z",
        },
    }
}


@pytest.fixture
def google(monkeypatch):
    """Answer the token endpoint and Search Console; record what was asked.

    `state` switches behaviour: `status` makes every API call fail with it,
    `error_body` is what it fails with, `raise_` makes the transport raise.
    """
    calls: list[httpx.Request] = []
    tokens: list[httpx.Request] = []
    state = {
        "status": 200,
        "error_body": {"error": {"message": "boom"}},
        "raise_": None,
        "token_status": 200,
        "rows": ANALYTICS,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        if request.url.host == "oauth2.googleapis.com":
            tokens.append(request)
            body = request.content.decode()
            assert "refresh-token-xyz" in body
            assert "webmasters.readonly" in body
            if state["token_status"] != 200:
                return httpx.Response(
                    state["token_status"],
                    json={
                        "error": "invalid_grant",
                        "error_description": "bad refresh_token=refresh-token-xyz",
                    },
                )
            return httpx.Response(200, json={"access_token": "access-token-123"})
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer access-token-123"
        if state["status"] != 200:
            return httpx.Response(state["status"], json=state["error_body"])
        path = request.url.raw_path.decode().split("?")[0]
        if path.endswith("/searchAnalytics/query"):
            return httpx.Response(200, json=state["rows"])
        if path.endswith("/sitemaps"):
            return httpx.Response(200, json={"sitemap": [SITEMAP]})
        if "/sitemaps/" in path:
            return httpx.Response(200, json=SITEMAP)
        if path.endswith("/sites"):
            return httpx.Response(
                200,
                json={
                    "siteEntry": [
                        {"siteUrl": SITE, "permissionLevel": "siteOwner"},
                        {"siteUrl": "sc-domain:example.com", "permissionLevel": "siteFullUser"},
                    ]
                },
            )
        if path.endswith("index:inspect"):
            return httpx.Response(200, json=INSPECTION)
        return httpx.Response(200, json={"siteUrl": SITE, "permissionLevel": "siteOwner"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        google_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, tokens=tokens, state=state)


def _json(request: httpx.Request):
    return json.loads(request.content)


def _raw(request: httpx.Request) -> str:
    return request.url.raw_path.decode()


# --- sites ------------------------------------------------------------------


async def test_list_sites(google):
    result = await server_module.list_sites(credentials=CREDS)
    assert result["count"] == 2
    assert result["sites"][0] == {"site_url": SITE, "permission_level": "siteOwner"}
    assert len(google.tokens) == 1


async def test_get_site_encodes_the_url_as_one_segment(google):
    result = await server_module.get_site(credentials=CREDS, site_url=SITE)
    assert result["permission_level"] == "siteOwner"
    assert _raw(google.calls[-1]) == "/webmasters/v3/sites/https%3A%2F%2Fexample.com%2F"


async def test_a_domain_property_is_one_segment(google):
    await server_module.get_site(credentials=CREDS, site_url="sc-domain:example.com")
    assert _raw(google.calls[-1]) == "/webmasters/v3/sites/sc-domain%3Aexample.com"


@pytest.mark.parametrize("bad", ["", "  ", ".", "..", None])
async def test_dot_and_empty_site_urls_are_refused_before_any_request(google, bad):
    with pytest.raises(ValueError, match="site_url"):
        await server_module.get_site(credentials=CREDS, site_url=bad)
    assert not google.calls and not google.tokens


async def test_a_dot_sitemap_is_refused(google):
    for bad in ("", "..", "."):
        with pytest.raises(ValueError, match="sitemap_url"):
            await server_module.get_sitemap(credentials=CREDS, site_url=SITE, sitemap_url=bad)
    assert not google.calls


# --- search analytics -------------------------------------------------------


async def test_query_shapes_rows_by_dimension(google):
    result = await server_module.query_search_analytics(
        credentials=CREDS,
        site_url=SITE,
        start_date="2026-01-01",
        end_date="2026-01-31",
        dimensions=["query", "date"],
    )
    assert result["count"] == 2
    assert result["rows"][0]["dimensions"] == {"query": "shoes", "date": "2026-01-02"}
    assert result["rows"][0]["clicks"] == 10
    request = google.calls[-1]
    assert request.method == "POST"
    body = _json(request)
    assert body["dimensions"] == ["query", "date"]
    assert body["type"] == "WEB" and body["dataState"] == "FINAL"
    assert body["rowLimit"] == 100 and body["startRow"] == 0
    assert "dimensionFilterGroups" not in body


@pytest.mark.parametrize(
    ("friendly", "sent"),
    [
        ("web", "WEB"),
        ("image", "IMAGE"),
        ("news", "NEWS"),
        ("discover", "DISCOVER"),
        ("googleNews", "GOOGLE_NEWS"),
        ("video", "VIDEO"),
    ],
)
async def test_search_types_are_sent_in_the_enum_spelling(google, friendly, sent):
    await server_module.query_search_analytics(
        credentials=CREDS,
        site_url=SITE,
        start_date="2026-01-01",
        end_date="2026-01-31",
        search_type=friendly,
        data_state="all",
    )
    body = _json(google.calls[-1])
    assert body["type"] == sent and body["dataState"] == "ALL"


async def test_query_without_dimensions_returns_totals(google):
    google.state["rows"] = {"rows": [{"clicks": 5, "impressions": 50, "ctr": 0.1, "position": 2}]}
    result = await server_module.query_search_analytics(
        credentials=CREDS, site_url=SITE, start_date="2026-01-01", end_date="2026-01-31"
    )
    assert result["rows"] == [{"clicks": 5, "impressions": 50, "ctr": 0.1, "position": 2}]
    assert "dimensions" not in _json(google.calls[-1])


async def test_a_full_page_offers_the_next_start_row(google):
    result = await server_module.query_search_analytics(
        credentials=CREDS,
        site_url=SITE,
        start_date="2026-01-01",
        end_date="2026-01-31",
        dimensions=["query", "date"],
        row_limit=2,
        start_row=4,
    )
    assert result["next_start_row"] == 6


async def test_a_short_page_has_no_next_start_row(google):
    result = await server_module.query_search_analytics(
        credentials=CREDS,
        site_url=SITE,
        start_date="2026-01-01",
        end_date="2026-01-31",
        dimensions=["query", "date"],
        row_limit=50,
    )
    assert "next_start_row" not in result


async def test_filters_are_sent_as_one_and_group(google):
    await server_module.query_search_analytics(
        credentials=CREDS,
        site_url=SITE,
        start_date="2026-01-01",
        end_date="2026-01-31",
        filters=[{"dimension": "country", "operator": "equals", "expression": "ind"}],
    )
    group = _json(google.calls[-1])["dimensionFilterGroups"][0]
    assert group["groupType"] == "and"
    assert group["filters"] == [{"dimension": "country", "operator": "equals", "expression": "ind"}]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"start_date": "01/01/2026"}, "start_date"),
        ({"end_date": "2026-02-30"}, "end_date"),
        ({"start_date": "2026-02-01", "end_date": "2026-01-01"}, "after"),
        ({"dimensions": ["color"]}, "Unknown dimension"),
        ({"dimensions": ["query", "query"]}, "only once"),
        ({"search_type": "audio"}, "search_type"),
        ({"data_state": "fresh"}, "data_state"),
        ({"filters": [{"dimension": "color", "expression": "x"}]}, "dimension"),
        ({"filters": [{"dimension": "query", "operator": "like", "expression": "x"}]}, "operator"),
        (
            {"filters": [{"dimension": "query", "operator": "equals", "expression": ""}]},
            "expression",
        ),
        ({"filters": ["query=shoes"]}, "object"),
        ({"filters": [{"dimension": "query", "expression": "x"}] * 21}, "At most"),
    ],
)
async def test_bad_arguments_are_refused_without_a_request(google, kwargs, message):
    args = {"site_url": SITE, "start_date": "2026-01-01", "end_date": "2026-01-31"} | kwargs
    with pytest.raises(ValueError, match=message):
        await server_module.query_search_analytics(credentials=CREDS, **args)
    assert not google.calls and not google.tokens


# --- sitemaps ---------------------------------------------------------------


async def test_list_sitemaps(google):
    result = await server_module.list_sitemaps(credentials=CREDS, site_url=SITE)
    assert result["count"] == 1
    assert result["sitemaps"][0]["path"] == "https://example.com/sitemap.xml"
    assert result["sitemaps"][0]["warnings"] == "2"
    assert "sitemapIndex" not in google.calls[-1].url.params


async def test_list_sitemaps_can_scope_to_an_index(google):
    await server_module.list_sitemaps(
        credentials=CREDS, site_url=SITE, sitemap_index="https://example.com/index.xml"
    )
    assert google.calls[-1].url.params["sitemapIndex"] == "https://example.com/index.xml"


async def test_get_sitemap_encodes_both_urls(google):
    result = await server_module.get_sitemap(
        credentials=CREDS, site_url=SITE, sitemap_url="https://example.com/sitemap.xml"
    )
    assert result["type"] == "sitemap"
    assert _raw(google.calls[-1]) == (
        "/webmasters/v3/sites/https%3A%2F%2Fexample.com%2F"
        "/sitemaps/https%3A%2F%2Fexample.com%2Fsitemap.xml"
    )


# --- URL inspection ---------------------------------------------------------


async def test_inspect_url(google):
    result = await server_module.inspect_url(
        credentials=CREDS, site_url=SITE, inspection_url="https://example.com/a"
    )
    assert result["verdict"] == "PASS"
    assert result["google_canonical"] == "https://example.com/a"
    body = _json(google.calls[-1])
    assert body == {
        "inspectionUrl": "https://example.com/a",
        "siteUrl": SITE,
        "languageCode": "en-US",
    }


@pytest.mark.parametrize("bad", ["", "example.com/a", "javascript:alert(1)", "file:///etc/passwd"])
async def test_inspect_url_wants_a_web_url(google, bad):
    with pytest.raises(ValueError, match="inspection_url"):
        await server_module.inspect_url(credentials=CREDS, site_url=SITE, inspection_url=bad)
    assert not google.calls


async def test_inspect_url_needs_a_site(google):
    with pytest.raises(ValueError, match="site_url"):
        await server_module.inspect_url(
            credentials=CREDS, site_url="", inspection_url="https://example.com/a"
        )


# --- credentials and errors -------------------------------------------------


async def test_missing_credentials_name_the_header(google):
    with pytest.raises(ValueError, match="X-Google-Client-Secret"):
        await server_module.list_sites(
            credentials={k: v for k, v in CREDS.items() if k != "google_client_secret"}
        )
    assert not google.tokens


async def test_no_credentials_at_all(google):
    with pytest.raises(ValueError, match="X-Google-Refresh-Token"):
        await server_module.list_sites(credentials=None)


async def test_the_missing_header_message_is_not_redacted_over_the_server(google, monkeypatch):
    """The server scrubs text after `credentials:`; the message must name the headers intact."""
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_sites", {})
    assert result.is_error is True
    assert "redacted" not in result.content[0].text.lower()
    assert "X-Google-Refresh-Token" in result.content[0].text


async def test_a_refused_token_is_reported_without_the_secret(google):
    google.state["token_status"] = 400
    with pytest.raises(ValueError) as caught:
        await server_module.list_sites(credentials=CREDS)
    assert "400" in str(caught.value)
    assert "refresh-token-xyz" not in str(caught.value)


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"message": "The caller does not have permission"}},
        {"error": "forbidden"},
        {"unexpected": True},
        ["a", "list"],
    ],
)
async def test_api_errors_of_any_shape_reach_the_caller(google, body):
    google.state["status"] = 403
    google.state["error_body"] = body
    with pytest.raises(ValueError, match="403"):
        await server_module.list_sites(credentials=CREDS)


async def test_an_error_body_is_scrubbed(google):
    google.state["status"] = 400
    google.state["error_body"] = {"error": {"message": "bad Bearer access-token-123 here"}}
    with pytest.raises(ValueError) as caught:
        await server_module.list_sites(credentials=CREDS)
    assert "access-token-123" not in str(caught.value)


async def test_a_non_json_error_is_reported(google, monkeypatch):
    google.state["status"] = 502
    google.state["error_body"] = None
    with pytest.raises(ValueError, match="502"):
        await server_module.list_sites(credentials=CREDS)


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (httpx.ReadTimeout("slow"), "timed out"),
        (httpx.ConnectError("down"), "Could not reach"),
    ],
)
async def test_network_failures_are_readable(google, exc, text):
    google.state["raise_"] = exc
    with pytest.raises(ValueError, match=text):
        await server_module.list_sites(credentials=CREDS)


# --- over the real server ---------------------------------------------------


async def test_every_tool_is_read_only_and_grouped():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_sites",
        "get_site",
        "query_search_analytics",
        "list_sitemaps",
        "get_sitemap",
        "inspect_url",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


async def test_a_call_over_the_server_uses_the_headers(google, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_sites", {})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["count"] == 2


async def test_a_bad_argument_over_the_server_is_an_error_result(google, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool(
            "query_search_analytics",
            {"site_url": SITE, "start_date": "nope", "end_date": "2026-01-31"},
        )
    assert result.is_error is True
