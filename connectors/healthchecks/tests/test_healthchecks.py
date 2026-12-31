"""No credentials and no network: Healthchecks.io is an httpx.MockTransport.

The fixtures follow the shapes in Healthchecks.io's own API documentation.
"""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.healthchecks.server")
api_module = importlib.import_module("connectors.healthchecks._api")

KEY = "hcFakeReadOnlyKeyForTests0123456789"
CREDS = {"healthchecks_api_key": KEY}
HEADERS = {"x-healthchecks-api-key": KEY}
UKEY = "124f983e0e3dcaeba921cfcef46efd084576e783"
SECRET_URL = "https://hc-ping.com/31365bce-8da9-4729-8ff3-aaa71d56b712"

CHECK = {
    "name": "Database Backup",
    "slug": "database-backup",
    "tags": "production db",
    "desc": "Runs ~/db-backup.sh",
    "grace": 1200,
    "n_pings": 7,
    "status": "down",
    "started": False,
    "last_ping": "2020-03-23T10:19:32+00:00",
    "next_ping": None,
    "manual_resume": False,
    "methods": "",
    "start_kw": "START",
    "success_kw": "SUCCESS",
    "failure_kw": "ERROR",
    "filter_subject": True,
    "filter_body": False,
    "filter_http_body": False,
    "filter_default_fail": False,
    "badge_url": "https://healthchecks.io/b/2/7d3ab93d-836e-4505-bbda-fcbd5e07adf9.svg",
    "unique_key": UKEY,
    "schedule": "15 5 * * *",
    "tz": "UTC",
}
WRITE_CHECK = {
    **CHECK,
    "uuid": "803f680d-e89b-492b-82ef-2be7b774a92d",
    "ping_url": SECRET_URL,
    "update_url": "https://healthchecks.io/api/v3/checks/803f680d",
    "pause_url": "https://healthchecks.io/api/v3/checks/803f680d/pause",
    "resume_url": "https://healthchecks.io/api/v3/checks/803f680d/resume",
    "channels": "1bdea468-03bf-47b8-ab27-29a9dd0e4b94",
}


@pytest.fixture
def hc(monkeypatch):
    """Answer Healthchecks.io; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": "it broke"},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "healthchecks.io" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["X-Api-Key"] == KEY
        assert KEY not in str(request.url) and not request.content
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/api/v3/checks/": {"checks": [CHECK, {**CHECK, "unique_key": "b" * 40, "tags": ""}]},
            f"/api/v3/checks/{UKEY}": CHECK,
            f"/api/v3/checks/{UKEY}/flips/": [
                {"timestamp": "2020-03-23T10:18:23+00:00", "up": 1},
                {"timestamp": "2020-03-23T10:17:15+00:00", "up": 0},
            ],
            "/api/v3/badges/": {
                "badges": {
                    "*": {"svg": "https://healthchecks.io/badge/abc/xyz/-.svg"},
                    "db": {"svg": "https://healthchecks.io/badge/abc/xyz/db.svg"},
                    "backup": {"svg": "https://healthchecks.io/badge/abc/xyz/backup.svg"},
                }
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


def _params(call: httpx.Request) -> list[tuple[str, str]]:
    return list(call.url.params.multi_items())


# --- the key is a header, and the host is fixed -----------------------------------


async def test_the_key_is_a_header_never_in_the_url_or_body(hc):
    await server_module.list_checks(credentials=CREDS)
    request = hc.calls[-1]
    assert KEY not in str(request.url) and request.url.host == "healthchecks.io"
    assert request.url.path == "/api/v3/checks/"


@pytest.mark.parametrize("creds", [None, {}, {"healthchecks_api_key": "  "}])
async def test_a_missing_key_names_the_header(hc, creds):
    with pytest.raises(ValueError, match="X-Healthchecks-Api-Key"):
        await server_module.list_checks(credentials=creds)
    assert not hc.calls


async def test_a_non_ascii_key_is_a_plain_error(hc):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_checks(credentials={"healthchecks_api_key": "kéy"})
    assert not hc.calls


# --- a read-write key is refused, so no ping URL can leave -------------------------


async def test_a_read_write_key_is_refused_and_no_ping_url_is_returned(hc):
    hc.state["data"] = {"checks": [WRITE_CHECK]}
    with pytest.raises(ValueError, match="read-write API key") as caught:
        await server_module.list_checks(credentials=CREDS)
    assert SECRET_URL not in str(caught.value)


@pytest.mark.parametrize("field", ["uuid", "ping_url", "update_url", "pause_url", "resume_url"])
async def test_any_one_write_only_field_is_enough_to_refuse(hc, field):
    hc.state["data"] = {**CHECK, field: "x"}
    with pytest.raises(ValueError, match="read-write API key"):
        await server_module.get_check(credentials=CREDS, check=UKEY)


# --- identifiers and filters are checked before they reach a path or a query ------

BAD_KEYS = [
    "803f680de89b492b82ef2be7b774a92d",
    "",
    "abc",
    "../x",
    f"{UKEY}/pause",
    f"{UKEY}?x=1",
    "803f680d-e89b-492b-82ef-2be7b774a92d",
    "a" * 65,
    "a b c d e f g h",
    None,
    42,
]


@pytest.mark.parametrize("bad", BAD_KEYS)
async def test_a_bad_check_key_is_refused_without_a_request(hc, bad):
    with pytest.raises(ValueError, match="unique_key"):
        await server_module.get_check(credentials=CREDS, check=bad)
    with pytest.raises(ValueError, match="unique_key"):
        await server_module.list_check_flips(credentials=CREDS, check=bad)
    assert not hc.calls


async def test_a_check_key_is_stripped_not_sent_raw(hc):
    await server_module.get_check(credentials=CREDS, check=f" {UKEY}\n")
    assert hc.calls[-1].url.path == f"/api/v3/checks/{UKEY}"


@pytest.mark.parametrize("bad", ["a b", "a,b", "a&b=1", "a#b", "a/b", "a?b", "x" * 101, "a\nb"])
async def test_a_bad_tag_is_refused(hc, bad):
    with pytest.raises(ValueError, match="tag must be one tag name"):
        await server_module.list_checks(credentials=CREDS, tag_filter=bad)
    assert not hc.calls


@pytest.mark.parametrize("bad", ["a b", "a/b", "a&b", "x" * 101, "a;b"])
async def test_a_bad_slug_is_refused(hc, bad):
    with pytest.raises(ValueError, match="slug must be"):
        await server_module.list_checks(credentials=CREDS, check_slug=bad)
    assert not hc.calls


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (1, -1), (1, 100_001), (True, 0)])
async def test_paging_is_bounded_without_a_request(hc, limit, offset):
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_checks(credentials=CREDS, limit=limit, offset=offset)
    assert not hc.calls


@pytest.mark.parametrize(
    "kwargs",
    [
        {"seconds": 0},
        {"seconds": 100_000_001},
        {"seconds": True},
        {"start": -1},
        {"end": 4_102_444_801},
        {"start": 10, "end": 5},
    ],
)
async def test_flip_windows_are_bounded_without_a_request(hc, kwargs):
    with pytest.raises(ValueError, match="must be|must not be after"):
        await server_module.list_check_flips(credentials=CREDS, check=UKEY, **kwargs)
    assert not hc.calls


# --- the tools: path, query and shape --------------------------------------------


async def test_list_checks_sends_filters_and_shapes_rows(hc):
    result = await server_module.list_checks(
        credentials=CREDS, tag_filter="db", check_slug="backups"
    )
    assert _params(hc.calls[-1]) == [("tag", "db"), ("slug", "backups")]
    row = result["checks"][0]
    assert row["unique_key"] == UKEY and row["status"] == "down" and row["grace"] == 1200
    assert row["tags"] == ["production", "db"] and row["description"] == "Runs ~/db-backup.sh"
    assert result["checks"][1]["tags"] == []
    for hidden in ("uuid", "ping_url", "badge_url", "channels", "start_kw", "methods"):
        assert hidden not in row
    assert result["count"] == 2 and result["total"] == 2 and result["has_more"] is False


async def test_list_checks_pages_client_side(hc):
    first = await server_module.list_checks(credentials=CREDS, limit=1)
    assert first["count"] == 1 and first["has_more"] is True and first["total"] == 2
    second = await server_module.list_checks(credentials=CREDS, limit=1, offset=1)
    assert second["checks"][0]["unique_key"] == "b" * 40 and second["has_more"] is False


async def test_a_long_description_and_tag_are_cut(hc):
    hc.state["data"] = {"checks": [{**CHECK, "desc": "d" * 5000, "tags": "t" * 5000}]}
    row = (await server_module.list_checks(credentials=CREDS))["checks"][0]
    assert len(row["description"]) == 303 and len(row["tags"][0]) == 303


async def test_get_check_adds_the_email_keywords_and_hides_the_urls(hc):
    result = await server_module.get_check(credentials=CREDS, check=UKEY)
    assert hc.calls[-1].url.path == f"/api/v3/checks/{UKEY}"
    assert result["success_kw"] == "SUCCESS" and result["filter_subject"] is True
    assert result["schedule"] == "15 5 * * *" and result["tz"] == "UTC"
    assert "badge_url" not in result and "uuid" not in result


async def test_get_check_with_an_empty_answer_is_a_plain_error(hc):
    hc.state["data"] = {}
    with pytest.raises(ValueError, match="no check for that key"):
        await server_module.get_check(credentials=CREDS, check=UKEY)


async def test_list_check_flips_sends_the_window_and_maps_up_to_a_boolean(hc):
    result = await server_module.list_check_flips(
        credentials=CREDS, check=UKEY, seconds=3600, start=100, end=200
    )
    assert hc.calls[-1].url.path == f"/api/v3/checks/{UKEY}/flips/"
    assert _params(hc.calls[-1]) == [("seconds", "3600"), ("start", "100"), ("end", "200")]
    assert result["flips"] == [
        {"timestamp": "2020-03-23T10:18:23+00:00", "up": True},
        {"timestamp": "2020-03-23T10:17:15+00:00", "up": False},
    ]
    assert result["count"] == 2 and result["truncated"] is False


async def test_flips_are_bounded(hc):
    hc.state["data"] = [{"timestamp": "t", "up": 1}] * 600
    result = await server_module.list_check_flips(credentials=CREDS, check=UKEY)
    assert result["count"] == 500 and result["truncated"] is True


async def test_list_tags_returns_names_only(hc):
    result = await server_module.list_tags(credentials=CREDS)
    assert hc.calls[-1].url.path == "/api/v3/badges/"
    assert result["tags"] == ["backup", "db"] and result["truncated"] is False
    assert "healthchecks.io/badge" not in repr(result)


# --- errors and odd answers --------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "read-only API key"), (403, "read-only API key"), (404, "unique_key"), (429, "Rate")],
)
async def test_errors_carry_a_hint(hc, status, hint):
    hc.state["status"] = status
    with pytest.raises(ValueError, match=f"Healthchecks.io answered {status}") as caught:
        await server_module.list_checks(credentials=CREDS)
    assert hint in str(caught.value) and "it broke" in str(caught.value)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(hc):
    hc.state["status"] = 400
    hc.state["body"] = {"error": f"bad key ({KEY}) sorry"}
    with pytest.raises(ValueError, match="answered 400") as caught:
        await server_module.list_checks(credentials=CREDS)
    assert KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("x"), "timed out"), (httpx.ConnectError("x"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(hc, raised, message):
    hc.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_checks(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(hc):
    hc.state["text"] = "<html>nope</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_checks(credentials=CREDS)


async def test_a_scalar_answer_is_a_plain_error(hc):
    hc.state["data"] = 5
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_checks(credentials=CREDS)


async def test_a_redirect_is_not_followed(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "evil.example.com":
            raise AssertionError("a redirect was followed")
        return httpx.Response(302, headers={"location": "https://evil.example.com/x"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(ValueError, match="redirected"):
        await server_module.list_checks(credentials=CREDS)


async def test_odd_shapes_do_not_crash(hc):
    hc.state["data"] = {"checks": "x", "badges": 3}
    assert (await server_module.list_checks(credentials=CREDS))["checks"] == []
    assert (await server_module.list_tags(credentials=CREDS))["tags"] == []
    hc.state["data"] = {"checks": [1, None, {"name": "n", "tags": 5}]}
    row = (await server_module.list_checks(credentials=CREDS))["checks"][0]
    assert row["tags"] == []
    hc.state["data"] = {"flips": 1}
    assert (await server_module.list_check_flips(credentials=CREDS, check=UKEY))["flips"] == []


# --- over the real server ----------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {"list_checks", "get_check", "list_check_flips", "list_tags"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.fixture
def served(hc, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_healthchecks(hc, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_checks", {"limit": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["checks"][0]["unique_key"] == UKEY


async def test_a_refusal_over_the_server_is_an_error_result(hc, served):
    async with Client(server_module.server.mcp) as client:
        bad_key = await client.call_tool("get_check", {"check": "../x"})
        bad_tag = await client.call_tool("list_checks", {"tag_filter": "a b"})
    assert bad_key.is_error is True and bad_tag.is_error is True
    assert not hc.calls


async def test_no_headers_over_the_server_names_the_header(hc, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_checks", {})
    assert result.is_error is True
    assert "X-Healthchecks-Api-Key" in result.content[0].text


async def test_user_typed_fields_are_cut(hc):
    long = "x" * 5000
    hc.state["data"] = {
        **CHECK,
        "schedule": long,
        "tz": long,
        "methods": long,
        "start_kw": long,
        "success_kw": long,
        "failure_kw": long,
    }
    row = await server_module.get_check(credentials=CREDS, check=UKEY)
    for field in ("schedule", "tz", "methods", "start_kw", "success_kw", "failure_kw"):
        assert len(row[field]) == 303, field


async def test_the_star_pseudo_tag_is_not_offered_as_a_filter(hc):
    assert "*" not in (await server_module.list_tags(credentials=CREDS))["tags"]
