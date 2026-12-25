"""No credentials and no network: Rollbar is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.rollbar.server")
api_module = importlib.import_module("connectors.rollbar._api")

TOKEN = "rollbarFakeAccessTokenForTests0123456789"
CREDS = {"rollbar_access_token": TOKEN}
HEADERS = {"x-rollbar-access-token": TOKEN}

ITEM = {
    "id": 9001,
    "counter": 456,
    "title": "TypeError: x is undefined",
    "status": "active",
    "level": "error",
    "environment": "production",
    "framework": "node-js",
    "project_id": 7,
    "total_occurrences": 120,
    "unique_occurrences": 4,
    "first_occurrence_timestamp": 1770000000,
    "last_occurrence_timestamp": 1772000000,
    "last_occurrence_id": 55,
    "assigned_user_id": 3,
    "hash": "should-not-appear",
    "integrations": {"slack": {"webhook": "https://hooks.example/secret"}},
}
INSTANCE = {
    "id": 5001,
    "project_id": 7,
    "item_id": 9001,
    "timestamp": 1772000000123,
    "version": 1,
    "billable": 1,
    "data": {
        "environment": "production",
        "level": "error",
        "language": "javascript",
        "framework": "node-js",
        "code_version": "abc123",
        "request": {
            "url": "https://app.example.com/checkout?token=SECRET&email=a@b.c",
            "method": "POST",
            "headers": {"Authorization": "Bearer leak", "Cookie": "sid=leak"},
            "user_ip": "203.0.113.7",
            "body": {"card": "4111111111111111"},
        },
        "person": {"id": "u1", "email": "ada@example.com", "username": "ada"},
        "server": {"host": "internal-host-1", "root": "/srv/app"},
        "body": {
            "trace": {
                "exception": {"class": "TypeError", "message": "x is undefined"},
                "frames": [{"locals": {"password": "leak"}}],
            }
        },
    },
}


def ok(result):
    return {"err": 0, "result": result}


@pytest.fixture
def rb(monkeypatch):
    """Answer Rollbar; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what
    it fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with that non-JSON text, `headers` are added to a failure.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"err": 1, "message": "boom"},
        "raise_": None,
        "data": None,
        "text": None,
        "headers": {},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.rollbar.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["X-Rollbar-Access-Token"] == TOKEN
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"], headers=state["headers"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        path = request.url.path.removeprefix("/api/1")
        pages = {
            "/projects": ok(
                [
                    {
                        "id": 7,
                        "name": "web",
                        "status": "enabled",
                        "date_created": 1,
                        "settings_data": {"integrations": {"x": "secret"}},
                    }
                ]
            ),
            "/items": ok({"page": 1, "total_count": 250, "items": [ITEM]}),
            "/item/9001": ok(ITEM),
            "/item/": ok(ITEM),
            "/item/9001/instances": ok({"page": 1, "instances": [INSTANCE]}),
            "/deploys": ok(
                {
                    "page": 1,
                    "deploys": [
                        {
                            "id": 1,
                            "environment": "production",
                            "revision": "abc",
                            "status": "succeeded",
                            "local_username": "ci-bot",
                            "comment": "ship it",
                            "start_time": 1,
                            "finish_time": 2,
                            "project_id": 7,
                            "user_id": 3,
                        }
                    ],
                }
            ),
            "/environments": ok(
                {
                    "page": 1,
                    "environments": [
                        {"id": 1, "project_id": 7, "environment": "production", "visible": 1}
                    ],
                }
            ),
            "/reports/top_active_items": ok(
                [
                    {
                        "item": {
                            "id": 9001,
                            "counter": 456,
                            "title": "TypeError",
                            "level": 40,
                            "environment": "production",
                            "occurrences": 10,
                            "unique_occurrences": 2,
                            "last_occurrence_timestamp": 5,
                            "project_id": 7,
                        },
                        "counts": [1, 2, 3],
                    }
                ]
            ),
            "/reports/occurrence_counts": ok([[1770000000, 5], [1770086400, 7]]),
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


# --- the token is a header, and the host never moves ---------------------------


async def test_the_token_is_a_header_and_never_in_the_url(rb):
    await server_module.list_items(credentials=CREDS)
    request = rb.calls[-1]
    assert TOKEN not in str(request.url) and request.url.path == "/api/1/items"


@pytest.mark.parametrize("creds", [None, {}, {"rollbar_access_token": " "}])
async def test_a_missing_token_names_the_header(rb, creds):
    with pytest.raises(ValueError, match="X-Rollbar-Access-Token"):
        await server_module.list_items(credentials=creds)
    assert not rb.calls


@pytest.mark.parametrize("bad", ["", "abc", "1/2", "../x", "9001?x=1", "1" * 19, "-1", "9 1"])
async def test_a_bad_item_id_is_refused_without_a_request(rb, bad):
    for call in (server_module.get_item, server_module.list_item_occurrences):
        with pytest.raises(ValueError, match="item_id must be a number"):
            await call(credentials=CREDS, item_id=bad)
    with pytest.raises(ValueError, match="counter must be a number"):
        await server_module.get_item_by_counter(credentials=CREDS, counter=bad)
    assert not rb.calls


@pytest.mark.parametrize("bad", ["abc", "1/2", "7&admin=1", "1" * 19, "-1"])
async def test_a_bad_project_id_is_refused(rb, bad):
    for call in (
        server_module.list_items,
        server_module.list_deploys,
        server_module.list_environments,
        server_module.get_top_active_items,
        server_module.get_occurrence_counts,
    ):
        with pytest.raises(ValueError, match="project_id must be a number"):
            await call(credentials=CREDS, project_id=bad)
    assert not rb.calls


# --- the tools -----------------------------------------------------------------


async def test_list_projects_leaves_out_settings(rb):
    result = await server_module.list_projects(credentials=CREDS)
    assert result["projects"] == [{"id": 7, "name": "web", "status": "enabled", "date_created": 1}]
    assert "secret" not in json.dumps(result)


async def test_list_items_filters_and_shapes(rb):
    result = await server_module.list_items(
        credentials=CREDS,
        status="active",
        level="error",
        environment="production",
        assigned_user="unassigned",
        query="TypeError",
        page=2,
        project_id="7",
    )
    assert _params(rb.calls[-1]) == {
        "status": "active",
        "level": "error",
        "environment": "production",
        "assigned_user": "unassigned",
        "query": "TypeError",
        "page": "2",
        "project_id": "7",
    }
    item = result["items"][0]
    assert item["counter"] == 456 and item["total_occurrences"] == 120
    text = json.dumps(result)
    assert "should-not-appear" not in text and "hooks.example" not in text
    assert result["total_count"] == 250 and result["page"] == 2


async def test_item_titles_are_clipped(rb):
    rb.state["data"] = ok({"items": [{**ITEM, "title": "t" * 900}], "total_count": 1})
    result = await server_module.list_items(credentials=CREDS)
    assert result["items"][0]["title"].endswith("...") and len(result["items"][0]["title"]) < 600


async def test_get_item_and_get_by_counter(rb):
    one = await server_module.get_item(credentials=CREDS, item_id="9001")
    assert rb.calls[-1].url.path == "/api/1/item/9001" and one["id"] == 9001
    two = await server_module.get_item_by_counter(credentials=CREDS, counter="456", project_id="7")
    assert rb.calls[-1].url.path == "/api/1/item/"
    assert _params(rb.calls[-1]) == {"counter": "456", "project_id": "7"}
    assert two["counter"] == 456 and "hash" not in two


async def test_occurrences_are_a_summary_and_never_the_private_parts(rb):
    result = await server_module.list_item_occurrences(
        credentials=CREDS, item_id="9001", limit=20, last_id="6000"
    )
    assert _params(rb.calls[-1]) == {"limit": "20", "last_id": "6000"}
    row = result["occurrences"][0]
    assert row["exception_class"] == "TypeError" and row["code_version"] == "abc123"
    assert row["request_method"] == "POST"
    assert row["request_url"] == "https://app.example.com/checkout"
    assert row["timestamp_ms"] == 1772000000123
    text = json.dumps(result)
    for leak in (
        "SECRET",
        "leak",
        "203.0.113.7",
        "ada@example.com",
        "4111111111111111",
        "internal-host-1",
        "Cookie",
        "locals",
    ):
        assert leak not in text


async def test_next_last_id_only_when_the_page_is_full(rb):
    short = await server_module.list_item_occurrences(credentials=CREDS, item_id="9001")
    assert "next_last_id" not in short
    rb.state["data"] = ok({"instances": [INSTANCE, {**INSTANCE, "id": 4999}]})
    full = await server_module.list_item_occurrences(credentials=CREDS, item_id="9001", limit=2)
    assert full["next_last_id"] == 4999


async def test_an_occurrence_with_no_data_does_not_crash(rb):
    rb.state["data"] = ok({"instances": [{"id": 1, "data": "x"}, {"id": 2}, "junk"]})
    result = await server_module.list_item_occurrences(credentials=CREDS, item_id="9001")
    assert result["count"] == 2 and result["occurrences"][0]["exception_class"] is None


async def test_list_deploys_and_environments(rb):
    deploys = await server_module.list_deploys(credentials=CREDS, page=3)
    assert _params(rb.calls[-1]) == {"page": "3"}
    assert deploys["deploys"][0]["revision"] == "abc" and "user_id" not in deploys["deploys"][0]
    envs = await server_module.list_environments(credentials=CREDS)
    assert envs["environments"] == [{"id": 1, "environment": "production", "visible": 1}]


async def test_top_active_items(rb):
    result = await server_module.get_top_active_items(
        credentials=CREDS, hours=48, environments="production,staging"
    )
    assert _params(rb.calls[-1]) == {
        "hours": "48",
        "environments": "production,staging",
        "sort": "occurrences",
    }
    assert result["items"][0]["hourly_counts"] == [1, 2, 3] and result["items"][0]["level"] == 40


async def test_occurrence_counts(rb):
    result = await server_module.get_occurrence_counts(
        credentials=CREDS,
        bucket_size="3600",
        environments="production",
        min_level="warning",
        max_level="critical",
        item_id="9001",
    )
    assert _params(rb.calls[-1]) == {
        "bucket_size": "3600",
        "environments": "production",
        "min_level": "warning",
        "max_level": "critical",
        "item_id": "9001",
    }
    assert result["buckets"][1] == {"start": 1770086400, "count": 7}
    assert result["bucket_size"] == 3600


async def test_odd_bucket_shapes_are_skipped(rb):
    rb.state["data"] = ok([[1, 2], [1], "x", [1, 2, 3]])
    result = await server_module.get_occurrence_counts(credentials=CREDS)
    assert result["buckets"] == [{"start": 1, "count": 2}]


@pytest.mark.parametrize(
    ("call", "args"),
    [
        (server_module.list_items, {"status": "gone"}),
        (server_module.list_items, {"level": "loud"}),
        (server_module.get_occurrence_counts, {"min_level": "loud"}),
        (server_module.get_occurrence_counts, {"max_level": "loud"}),
        (server_module.get_occurrence_counts, {"bucket_size": "5"}),
    ],
)
async def test_values_outside_the_lists_are_refused(rb, call, args):
    with pytest.raises(ValueError, match="must be"):
        await call(credentials=CREDS, **args)
    assert not rb.calls


@pytest.mark.parametrize("bad", ["a b", "prod;x", "p/../q", "a\nb", "x" * 201, "p&q=1"])
async def test_environment_names_are_checked(rb, bad):
    with pytest.raises(ValueError, match="environment must be names"):
        await server_module.list_items(credentials=CREDS, environment=bad)
    with pytest.raises(ValueError, match="environments must be names"):
        await server_module.get_top_active_items(credentials=CREDS, environments=bad)
    assert not rb.calls


@pytest.mark.parametrize("value", [0, 169, -1, True])
async def test_hours_out_of_range_are_refused(rb, value):
    with pytest.raises(ValueError, match="hours must be 1 to 168"):
        await server_module.get_top_active_items(credentials=CREDS, hours=value)
    assert not rb.calls


@pytest.mark.parametrize("value", [0, 1001, -1, True])
async def test_pages_out_of_range_are_refused(rb, value):
    for call in (
        server_module.list_items,
        server_module.list_deploys,
        server_module.list_environments,
    ):
        with pytest.raises(ValueError, match="page must be 1 to 1000"):
            await call(credentials=CREDS, page=value)
    assert not rb.calls


@pytest.mark.parametrize("value", [0, 101, True])
async def test_occurrence_limits_out_of_range_are_refused(rb, value):
    with pytest.raises(ValueError, match="limit must be 1 to 100"):
        await server_module.list_item_occurrences(credentials=CREDS, item_id="1", limit=value)
    assert not rb.calls


@pytest.mark.parametrize("field", ["assigned_user", "query"])
async def test_free_text_filters_are_limited(rb, field):
    with pytest.raises(ValueError, match="characters; the limit is 200"):
        await server_module.list_items(credentials=CREDS, **{field: "x" * 201})
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_items(credentials=CREDS, **{field: "a\nb"})
    assert not rb.calls


# --- errors --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "read scope"), (403, "read scope"), (404, "Check the id"), (429, "Rate limited")],
)
async def test_errors_carry_a_hint(rb, status, hint):
    rb.state.update(status=status)
    with pytest.raises(ValueError) as err:
        await server_module.list_items(credentials=CREDS)
    assert f"Rollbar answered {status}: boom" in str(err.value) and hint in str(err.value)


async def test_a_rate_limit_says_how_long_to_wait(rb):
    rb.state.update(status=429, headers={"X-Rate-Limit-Remaining-Seconds": "17"})
    with pytest.raises(ValueError, match="try again in 17 seconds"):
        await server_module.list_items(credentials=CREDS)


async def test_the_token_is_scrubbed_from_an_error_whatever_surrounds_it(rb):
    # Plain words around the token, so only an exact match can remove it.
    rb.state.update(status=400, body={"err": 1, "message": f"bad value {TOKEN} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.list_items(credentials=CREDS)
    assert TOKEN not in str(err.value) and "[redacted]" in str(err.value)


async def test_an_error_inside_a_200_is_an_error(rb):
    rb.state["data"] = {"err": 1, "message": f"nope {TOKEN} nope"}
    with pytest.raises(ValueError, match="Rollbar reported an error") as err:
        await server_module.list_items(credentials=CREDS)
    assert TOKEN not in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(rb, raised, message):
    rb.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_items(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(rb):
    rb.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_items(credentials=CREDS)


async def test_a_json_list_answer_is_a_plain_error(rb):
    rb.state["data"] = ["unexpected"]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_items(credentials=CREDS)


async def test_odd_shapes_do_not_crash(rb):
    rb.state["data"] = ok("x")
    assert (await server_module.list_projects(credentials=CREDS))["projects"] == []
    assert (await server_module.list_items(credentials=CREDS))["items"] == []
    assert (await server_module.list_deploys(credentials=CREDS))["deploys"] == []
    assert (await server_module.list_environments(credentials=CREDS))["environments"] == []
    assert (await server_module.get_top_active_items(credentials=CREDS))["items"] == []
    assert (await server_module.get_item(credentials=CREDS, item_id="1"))["id"] is None


# --- over the real server ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_projects",
        "list_items",
        "get_item",
        "get_item_by_counter",
        "list_item_occurrences",
        "list_deploys",
        "list_environments",
        "get_top_active_items",
        "get_occurrence_counts",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(rb, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_rollbar(rb, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_items", {"status": "active"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["items"][0]["counter"] == 456
    assert rb.calls[-1].headers["X-Rollbar-Access-Token"] == TOKEN


async def test_a_refusal_over_the_server_is_an_error_result(rb, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_item", {"item_id": "../x"})
    assert result.is_error is True
    assert not rb.calls


async def test_no_headers_over_the_server_names_the_header(rb, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_projects", {})
    assert result.is_error is True
    assert "X-Rollbar-Access-Token" in result.content[0].text
