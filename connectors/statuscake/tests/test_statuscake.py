"""No credentials and no network: StatusCake's API is an httpx.MockTransport.

What an agent depends on, pinned here:

* each tool calls the endpoint it claims, with the key as a bearer token;
* writes are form-encoded with list fields as repeated `name[]`, as StatusCake reads them;
* StatusCake's message and each rejected field's reason survive;
* paging forward in time is offered only when there is an older page.
"""

import importlib
import json
from urllib.parse import parse_qsl

import httpx
import pytest

server_module = importlib.import_module("connectors.statuscake.server")
client_module = importlib.import_module("connectors.statuscake._client")

KEY = "FakeStatusCakeKey123"
CREDS = {"statuscake_api_key": KEY}

CHECK = {
    "id": "1000001",
    "name": "Site",
    "website_url": "https://example.com",
    "test_type": "HTTP",
    "status": "up",
    "paused": False,
    "check_rate": 900,
    "uptime": 100,
    "tags": [],
    "contact_groups": ["1"],
    "status_codes": ["500", "502"],
    "servers": [],
    "dns_ips": [],
    "last_tested_at": "2026-01-01T00:00:00+00:00",
    "find_string": "",
}


class StatusCake:
    """Records requests and answers from a (method, path) table."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[tuple[str, str], httpx.Response] = {}

    def route(self, method: str, path: str, body=None, status: int = 200) -> None:
        content = b"" if body is None else json.dumps(body).encode()
        self.answers[(method, path)] = httpx.Response(status, content=content)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/v1/")
        return self.answers.get(
            (request.method, path),
            httpx.Response(404, json={"message": "No results found.", "errors": {}}),
        )

    def last(self) -> httpx.Request:
        return self.requests[-1]

    def last_form(self) -> list[tuple[str, str]]:
        return parse_qsl(self.last().content.decode(), keep_blank_values=True)


@pytest.fixture
def sc(monkeypatch):
    fake = StatusCake()
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", client)
    return fake


# -- credentials and errors --------------------------------------------------


async def test_a_missing_key_names_the_header():
    with pytest.raises(ValueError, match="X-StatusCake-Api-Key"):
        await server_module.statuscake_list_uptime_checks(credentials={})


async def test_the_key_is_a_bearer_token(sc):
    sc.route("GET", "uptime", {"data": [], "metadata": {"page": 1, "page_count": 1}})
    await server_module.statuscake_list_uptime_checks(credentials=CREDS)
    assert sc.last().headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in str(sc.last().url)


async def test_a_rejected_key_says_where_to_find_it(sc):
    sc.answers[("GET", "uptime")] = httpx.Response(403, content=b"")
    result = await server_module.statuscake_list_uptime_checks(credentials=CREDS)
    assert result["status"] == 403
    assert result["error"].startswith("StatusCake answered 403. The API key was rejected")


async def test_rejected_fields_carry_their_reasons(sc):
    sc.route(
        "POST",
        "uptime",
        {
            "message": "The provided parameters are invalid.",
            "errors": {"check_rate": ["check rate must be at least 300"]},
        },
        status=400,
    )
    result = await server_module.statuscake_create_uptime_check(
        credentials=CREDS, name="n", website_url="https://example.com", check_rate=60
    )
    assert result["error"].startswith(
        "StatusCake answered 400: The provided parameters are invalid."
    )
    assert "check_rate: check rate must be at least 300" in result["error"]


async def test_rate_limiting_says_to_wait(sc):
    sc.route("GET", "uptime", {"message": "Too Many Requests"}, status=429)
    result = await server_module.statuscake_list_uptime_checks(credentials=CREDS)
    assert "wait a moment" in result["error"]


async def test_a_transport_error_names_only_its_class(monkeypatch):
    real = httpx.AsyncClient

    def boom(request):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(
        client_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(boom), **kw),
    )
    result = await server_module.statuscake_list_uptime_checks(credentials=CREDS)
    assert result == {"error": "Could not reach StatusCake (ConnectTimeout). Try again."}


@pytest.mark.parametrize("bad", ["", "abc", "12/../ssl", "-1", "1.5"])
async def test_check_ids_are_checked_before_they_reach_a_url(sc, bad):
    with pytest.raises(ValueError, match="not a StatusCake check id"):
        await server_module.statuscake_get_uptime_check(credentials=CREDS, check_id=bad)
    assert sc.requests == []


# -- reading -----------------------------------------------------------------


async def test_list_uptime_checks_filters_and_pages(sc):
    sc.route(
        "GET",
        "uptime",
        {
            "data": [CHECK],
            "metadata": {"page": 2, "per_page": 1, "page_count": 3, "total_count": 3},
        },
    )
    result = await server_module.statuscake_list_uptime_checks(
        credentials=CREDS, status="down", tag="prod", page=2, limit=1
    )
    params = sc.last().url.params
    assert dict(params) == {"status": "down", "tags": "prod", "page": "2", "limit": "1"}
    assert result["page"] == 2 and result["page_count"] == 3 and result["total_count"] == 3
    check = result["checks"][0]
    assert check["id"] == "1000001" and check["status"] == "up" and check["paused"] is False
    assert "status_codes" not in check and "contact_groups" not in check


async def test_status_any_sends_no_filter(sc):
    sc.route("GET", "uptime", {"data": [], "metadata": {}})
    await server_module.statuscake_list_uptime_checks(credentials=CREDS)
    assert "status" not in sc.last().url.params


async def test_get_uptime_check_returns_the_useful_detail(sc):
    sc.route("GET", "uptime/1000001", {"data": CHECK})
    result = await server_module.statuscake_get_uptime_check(credentials=CREDS, check_id="1000001")
    check = result["check"]
    assert check["last_tested_at"] == "2026-01-01T00:00:00+00:00"
    assert check["contact_groups"] == ["1"]
    assert "status_codes" not in check and "find_string" not in check


async def test_an_unknown_check_reports_statuscakes_message(sc):
    result = await server_module.statuscake_get_uptime_check(credentials=CREDS, check_id="1")
    assert result["error"] == "StatusCake answered 404: No results found."


@pytest.mark.parametrize("what", ["history", "periods", "alerts"])
async def test_timelines_page_back_with_next_before(sc, what):
    sc.route(
        "GET",
        f"uptime/1000001/{what}",
        {
            "data": [{"created_at": "2026-01-01T00:00:00+00:00", "status": "up"}],
            "links": {
                "self": "https://api.statuscake.com/v1/x?limit=1&before=1767225600",
                "next": "https://api.statuscake.com/v1/x?limit=1&before=1767225000",
            },
        },
    )
    tool = getattr(server_module, f"statuscake_get_uptime_{what}")
    result = await tool(credentials=CREDS, check_id="1000001", limit=1, before=1767225600)
    assert sc.last().url.params["before"] == "1767225600"
    assert result["count"] == 1 and result[what][0]["status"] == "up"
    assert result["next_before"] == 1767225000


async def test_a_short_page_offers_no_older_page(sc):
    sc.route(
        "GET",
        "uptime/1000001/history",
        {"data": [{"created_at": "t"}], "links": {"self": "x", "next": "x?before=5"}},
    )
    result = await server_module.statuscake_get_uptime_history(
        credentials=CREDS, check_id="1000001", limit=25
    )
    assert result["count"] == 1 and "next_before" not in result


@pytest.mark.parametrize("links", [["not", "a", "dict"], {"next": 5}, None])
async def test_an_odd_links_value_is_not_a_crash(sc, links):
    sc.route("GET", "uptime/1000001/alerts", {"data": [{"id": "1"}], "links": links})
    result = await server_module.statuscake_get_uptime_alerts(
        credentials=CREDS, check_id="1000001", limit=1
    )
    assert result["count"] == 1 and "next_before" not in result


async def test_a_timeline_without_an_older_page_has_no_cursor(sc):
    sc.route("GET", "uptime/1000001/alerts", {"data": [], "links": {"self": "x"}})
    result = await server_module.statuscake_get_uptime_alerts(credentials=CREDS, check_id="1000001")
    assert result == {"check_id": "1000001", "count": 0, "alerts": []}


async def test_ssl_and_pagespeed_lists(sc):
    sc.route(
        "GET",
        "ssl",
        {
            "data": [
                {
                    "id": "1",
                    "website_url": "https://example.com",
                    "certificate_status": "CERT_OK",
                    "valid_until": "2027-01-01T00:00:00Z",
                    "mixed_content": [],
                }
            ],
            "metadata": {"page": 1, "page_count": 1, "total_count": 1},
        },
    )
    sc.route(
        "GET",
        "pagespeed",
        {
            "data": [{"id": "2", "name": "Home", "latest_stats": {"loadtime": 900}}],
            "metadata": {"page": 1, "page_count": 1, "total_count": 1},
        },
    )
    ssl = await server_module.statuscake_list_ssl_checks(credentials=CREDS)
    assert ssl["checks"][0]["certificate_status"] == "CERT_OK"
    assert "mixed_content" not in ssl["checks"][0]
    speed = await server_module.statuscake_list_pagespeed_checks(credentials=CREDS)
    assert speed["checks"][0]["latest_stats"] == {"loadtime": 900}


# -- writing -----------------------------------------------------------------


async def test_create_is_form_encoded_with_lists_as_repeated_fields(sc):
    sc.route("POST", "uptime", {"data": {"new_id": "999"}}, status=201)
    result = await server_module.statuscake_create_uptime_check(
        credentials=CREDS,
        name="Home",
        website_url="https://example.com",
        check_rate=300,
        tags=["prod", "web"],
        contact_group_ids=["5"],
        paused=True,
    )
    assert result == {"created": True, "check_id": "999", "name": "Home", "paused": True}
    assert sc.last().headers["content-type"] == "application/x-www-form-urlencoded"
    assert sc.last_form() == [
        ("name", "Home"),
        ("test_type", "HTTP"),
        ("website_url", "https://example.com"),
        ("check_rate", "300"),
        ("tags[]", "prod"),
        ("tags[]", "web"),
        ("contact_groups[]", "5"),
        ("paused", "true"),
    ]


async def test_create_refuses_a_non_web_address_for_an_http_check(sc):
    result = await server_module.statuscake_create_uptime_check(
        credentials=CREDS, name="n", website_url="example.com"
    )
    assert "http or https URL" in result["error"]
    assert sc.requests == []


async def test_a_tcp_check_takes_a_host_and_port(sc):
    sc.route("POST", "uptime", {"data": {"new_id": "7"}}, status=201)
    await server_module.statuscake_create_uptime_check(
        credentials=CREDS, name="db", website_url="db.example.com", test_type="TCP", port=5432
    )
    form = dict(sc.last_form())
    assert form["test_type"] == "TCP" and form["port"] == "5432"


async def test_create_without_a_contact_group_warns_that_nobody_is_alerted(sc):
    # StatusCake attaches no contact group by default, so the check stays silent.
    sc.route("POST", "uptime", {"data": {"new_id": "8"}}, status=201)
    result = await server_module.statuscake_create_uptime_check(
        credentials=CREDS, name="Home", website_url="https://example.com"
    )
    assert result["created"] is True and "alerts nobody" in result["warning"]
    assert "contact_groups[]" not in dict(sc.last_form())


async def test_update_sends_only_what_changes(sc):
    sc.route("PUT", "uptime/1000001", None, status=204)
    result = await server_module.statuscake_update_uptime_check(
        credentials=CREDS, check_id="1000001", paused=False, check_rate=1800
    )
    assert result == {"updated": True, "check_id": "1000001", "changed": ["check_rate", "paused"]}
    assert sc.last_form() == [("check_rate", "1800"), ("paused", "false")]


async def test_update_with_an_empty_tag_list_clears_the_tags(sc):
    sc.route("PUT", "uptime/1000001", None, status=204)
    await server_module.statuscake_update_uptime_check(
        credentials=CREDS, check_id="1000001", tags=[]
    )
    assert sc.last_form() == [("tags[]", "")]


async def test_update_with_nothing_to_change_is_refused(sc):
    result = await server_module.statuscake_update_uptime_check(
        credentials=CREDS, check_id="1000001"
    )
    assert result == {"error": "Give at least one field to change."}
    assert sc.requests == []


async def test_delete(sc):
    sc.route("DELETE", "uptime/1000001", None, status=204)
    result = await server_module.statuscake_delete_uptime_check(
        credentials=CREDS, check_id="1000001"
    )
    assert result == {"deleted": True, "check_id": "1000001"}


# -- registration ------------------------------------------------------------


async def test_the_tools_are_registered_with_described_properties():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert len(tools) == 10
    assert all(name.startswith("statuscake_") for name in tools)
    for tool in tools.values():
        props = tool.input_schema.get("properties", {})
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values()), tool.name


async def test_reads_and_writes_are_annotated_and_grouped():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    reads = {n for n, t in tools.items() if t.annotations.read_only_hint}
    assert reads == {
        "statuscake_list_uptime_checks",
        "statuscake_get_uptime_check",
        "statuscake_get_uptime_history",
        "statuscake_get_uptime_periods",
        "statuscake_get_uptime_alerts",
        "statuscake_list_ssl_checks",
        "statuscake_list_pagespeed_checks",
    }
    destructive = {n for n, t in tools.items() if t.annotations.destructive_hint}
    assert destructive == {"statuscake_delete_uptime_check", "statuscake_update_uptime_check"}
    for name, tool in tools.items():
        group = tool.meta["io.magone/permission_group"]
        assert group == ("read_statuscake" if name in reads else "write_statuscake")
