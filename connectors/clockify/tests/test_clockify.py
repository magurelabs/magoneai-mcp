"""No credentials and no network: Clockify is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.clockify.server")
api_module = importlib.import_module("connectors.clockify._api")

KEY = "clockifyFakeKeyForTests0123456789ab"
CREDS = {"clockify_api_key": KEY}
HEADERS = {"x-clockify-api-key": KEY}
WS = "a" * 24
USER = "b" * 24
PROJECT = "c" * 24

USER_BODY = {
    "id": USER,
    "name": "Ada",
    "email": "ada@example.com",
    "defaultWorkspace": WS,
    "activeWorkspace": WS,
    "settings": {"timeZone": "Europe/London", "weekStart": "MONDAY", "alerts": True},
    "memberships": [{"hourlyRate": {"amount": 1}}],
}
WORKSPACES = [{"id": WS, "name": "Acme", "hourlyRate": {"amount": 5000, "currency": "USD"}}]
PROJECTS = [
    {
        "id": PROJECT,
        "name": "Site",
        "archived": False,
        "billable": True,
        "public": True,
        "color": "#fff",
        "note": "n",
        "costRate": {"amount": 99},
    }
]
CLIENTS = [{"id": "d" * 24, "name": "Client", "archived": False, "email": "c@example.com"}]
TAGS = [{"id": "e" * 24, "name": "urgent", "archived": False, "workspaceId": WS}]
USERS = [{"id": USER, "name": "Ada", "email": "ada@example.com", "status": "ACTIVE", "x": 1}]
ENTRIES = [
    {
        "id": "f" * 24,
        "description": "Wrote tests",
        "projectId": PROJECT,
        "taskId": None,
        "tagIds": ["e" * 24],
        "billable": True,
        "userId": USER,
        "timeInterval": {
            "start": "2026-01-01T09:00:00Z",
            "end": "2026-01-01T10:00:00Z",
            "duration": "PT1H",
        },
        "hourlyRate": {"amount": 1},
    },
    {
        "id": "9" * 24,
        "description": "Running",
        "tagIds": None,
        "userId": USER,
        "timeInterval": {"start": "2026-01-02T09:00:00Z", "end": None, "duration": None},
    },
]


@pytest.fixture
def clockify(monkeypatch):
    """Answer Clockify; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is
    what it fails with, `raise_` makes the transport raise, `data` replaces the
    answer, `last` is the Last-Page header to send.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"message": "boom"},
        "raise_": None,
        "data": None,
        "last": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.headers["X-Api-Key"] == KEY
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        path = request.url.path.removeprefix("/api/v1")
        pages = {
            "/user": USER_BODY,
            "/workspaces": WORKSPACES,
            f"/workspaces/{WS}/projects": PROJECTS,
            f"/workspaces/{WS}/clients": CLIENTS,
            f"/workspaces/{WS}/tags": TAGS,
            f"/workspaces/{WS}/users": USERS,
            f"/workspaces/{WS}/user/{USER}/time-entries": ENTRIES,
        }
        data = state["data"] if state["data"] is not None else pages[path]
        headers = {"Last-Page": state["last"]} if state["last"] else {}
        return httpx.Response(200, json=data, headers=headers)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _params(call: httpx.Request) -> dict:
    return dict(call.url.params)


# --- the key is a header, and the host comes from a fixed list ---------------


async def test_the_key_is_a_header_and_never_in_the_url(clockify):
    await server_module.list_workspaces(credentials=CREDS)
    request = clockify.calls[-1]
    assert request.headers["X-Api-Key"] == KEY
    assert KEY not in str(request.url)


@pytest.mark.parametrize(
    ("region", "host"),
    [
        ("global", "api.clockify.me"),
        ("eu", "euc1.clockify.me"),
        ("us", "use2.clockify.me"),
        ("uk", "euw2.clockify.me"),
        ("au", "apse2.clockify.me"),
    ],
)
async def test_each_region_goes_to_its_own_fixed_host(clockify, region, host):
    await server_module.list_workspaces(credentials=CREDS, region=region)
    assert clockify.calls[-1].url.host == host
    assert clockify.calls[-1].url.scheme == "https"


@pytest.mark.parametrize("bad", ["evil.example.com", "https://evil.example.com", "EU", "", "x/y"])
async def test_a_region_outside_the_list_is_refused_without_a_request(clockify, bad):
    with pytest.raises(ValueError, match="region must be one of"):
        await server_module.list_workspaces(credentials=CREDS, region=bad)
    assert not clockify.calls


# --- the tools ---------------------------------------------------------------


async def test_get_current_user_trims_to_what_is_useful(clockify):
    result = await server_module.get_current_user(credentials=CREDS)
    assert result == {
        "id": USER,
        "name": "Ada",
        "email": "ada@example.com",
        "time_zone": "Europe/London",
        "week_start": "MONDAY",
        "default_workspace_id": WS,
        "active_workspace_id": WS,
    }


async def test_list_workspaces(clockify):
    result = await server_module.list_workspaces(credentials=CREDS)
    assert result["count"] == 1
    assert result["workspaces"][0]["hourly_rate"] == {"amount": 5000, "currency": "USD"}


async def test_list_projects_passes_filters_and_leaves_out_rates(clockify):
    result = await server_module.list_projects(
        credentials=CREDS, workspace_id=WS, name=" Site ", archived=True, page=2, page_size=10
    )
    params = _params(clockify.calls[-1])
    assert params == {"page": "2", "page-size": "10", "name": "Site", "archived": "true"}
    project = result["projects"][0]
    assert project["billable"] is True and project["name"] == "Site"
    assert "client_name" not in project and "client_id" not in project
    assert "costRate" not in project and "cost_rate" not in project


async def test_list_clients_sends_archived_as_text(clockify):
    result = await server_module.list_clients(credentials=CREDS, workspace_id=WS)
    # Clockify documents archived only as true or left out, so false is not sent.
    assert "archived" not in _params(clockify.calls[-1])
    await server_module.list_clients(credentials=CREDS, workspace_id=WS, archived=True)
    assert _params(clockify.calls[-1])["archived"] == "true"
    assert result["clients"][0]["email"] == "c@example.com"


async def test_list_tags(clockify):
    result = await server_module.list_tags(credentials=CREDS, workspace_id=WS, name="urg")
    assert result["tags"] == [{"id": "e" * 24, "name": "urgent", "archived": False}]


async def test_list_users_filters_and_validates_status(clockify):
    result = await server_module.list_users(
        credentials=CREDS, workspace_id=WS, status="ALL", email="ada"
    )
    params = _params(clockify.calls[-1])
    assert params["status"] == "ALL" and params["email"] == "ada" and "name" not in params
    assert result["users"][0] == {
        "id": USER,
        "name": "Ada",
        "email": "ada@example.com",
        "status": "ACTIVE",
    }
    with pytest.raises(ValueError, match="status must be one of"):
        await server_module.list_users(credentials=CREDS, workspace_id=WS, status="GONE")


async def test_list_time_entries_marks_the_running_one(clockify):
    result = await server_module.list_time_entries(
        credentials=CREDS,
        workspace_id=WS,
        user_id=USER,
        start="2026-01-01T00:00:00Z",
        end="2026-02-01T00:00:00Z",
        project_id=PROJECT,
        description="tests",
        in_progress=True,
    )
    params = _params(clockify.calls[-1])
    assert params["start"] == "2026-01-01T00:00:00Z" and params["project"] == PROJECT
    assert params["in-progress"] == "true" and params["description"] == "tests"
    done, running = result["time_entries"]
    assert done["duration"] == "PT1H" and done["running"] is False and done["billable"] is True
    assert running["running"] is True and running["tag_ids"] == []
    assert "hourlyRate" not in done and "hourly_rate" not in done


async def test_in_progress_is_left_out_unless_asked_for(clockify):
    await server_module.list_time_entries(credentials=CREDS, workspace_id=WS, user_id=USER)
    assert "in-progress" not in _params(clockify.calls[-1])


# --- paging ------------------------------------------------------------------


async def test_the_last_page_header_decides_whether_there_is_a_next_page(clockify):
    clockify.state["last"] = "false"
    more = await server_module.list_tags(credentials=CREDS, workspace_id=WS, page=3)
    assert more["next_page"] == 4
    clockify.state["last"] = "true"
    done = await server_module.list_tags(credentials=CREDS, workspace_id=WS, page=3)
    assert "next_page" not in done


async def test_without_the_header_a_full_page_means_there_may_be_more(clockify):
    full = await server_module.list_tags(credentials=CREDS, workspace_id=WS, page_size=1)
    assert full["next_page"] == 2
    short = await server_module.list_tags(credentials=CREDS, workspace_id=WS, page_size=50)
    assert "next_page" not in short


async def test_an_empty_page_never_offers_a_next_one(clockify):
    clockify.state.update(data=[], last="false")
    result = await server_module.list_tags(credentials=CREDS, workspace_id=WS)
    assert result["tags"] == [] and "next_page" not in result


# --- arguments are checked in code, not only by the schema -------------------


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"workspace_id": "nope"}, "workspace_id is not a Clockify id"),
        ({"workspace_id": WS.upper()}, "workspace_id is not a Clockify id"),
        ({"workspace_id": WS + "/../x"}, "workspace_id is not a Clockify id"),
        ({"workspace_id": WS, "name": "x" * 201}, "limit is 200"),
        ({"workspace_id": WS, "page": 0}, "page must be"),
        ({"workspace_id": WS, "page": 10001}, "page must be"),
        ({"workspace_id": WS, "page_size": 0}, "page_size must be"),
        ({"workspace_id": WS, "page_size": 201}, "page_size must be"),
    ],
)
async def test_bad_arguments_are_refused_without_a_request(clockify, kwargs, message):
    for call in (
        server_module.list_projects,
        server_module.list_clients,
        server_module.list_tags,
    ):
        with pytest.raises(ValueError, match=message):
            await call(credentials=CREDS, **kwargs)
    assert not clockify.calls


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"user_id": "nope"}, "user_id is not a Clockify id"),
        ({"project_id": "nope"}, "project_id is not a Clockify id"),
        ({"start": "yesterday"}, "start must be a time"),
        ({"end": "2026-13-45T00:00:00Z"}, "not a real time"),
        ({"start": "2026-02-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}, "later than end"),
    ],
)
async def test_bad_time_entry_arguments_are_refused(clockify, kwargs, message):
    args = {"workspace_id": WS, "user_id": USER, **kwargs}
    with pytest.raises(ValueError, match=message):
        await server_module.list_time_entries(credentials=CREDS, **args)
    assert not clockify.calls


@pytest.mark.parametrize(
    "bad",
    ["2026-01-01T00:00:00+05:30", "2026-01-01T00:00:00.123Z", "2026-01-01", "2026-01-01 00:00:00Z"],
)
async def test_only_the_documented_utc_form_is_accepted(clockify, bad):
    with pytest.raises(ValueError, match="start must be a time"):
        await server_module.list_time_entries(
            credentials=CREDS, workspace_id=WS, user_id=USER, start=bad
        )
    assert not clockify.calls


async def test_a_start_after_the_end_is_refused_and_an_equal_one_is_not(clockify):
    same = "2026-01-01T00:00:00Z"
    await server_module.list_time_entries(
        credentials=CREDS, workspace_id=WS, user_id=USER, start=same, end=same
    )
    with pytest.raises(ValueError, match="later than end"):
        await server_module.list_time_entries(
            credentials=CREDS,
            workspace_id=WS,
            user_id=USER,
            start="2026-01-01T00:00:01Z",
            end=same,
        )


async def test_long_free_text_is_cut_short(clockify):
    long = "x" * 5000
    clockify.state["data"] = [{"id": "a" * 24, "description": long, "timeInterval": {}}]
    entries = await server_module.list_time_entries(
        credentials=CREDS, workspace_id=WS, user_id=USER
    )
    text = entries["time_entries"][0]["description"]
    assert len(text) < 600 and text.endswith("...")
    clockify.state["data"] = [{"id": "a" * 24, "name": "p", "note": long}]
    projects = await server_module.list_projects(credentials=CREDS, workspace_id=WS)
    assert len(projects["projects"][0]["note"]) < 600


# --- errors ------------------------------------------------------------------


async def test_a_missing_key_is_a_clear_error(clockify):
    with pytest.raises(ValueError, match="X-Clockify-Api-Key"):
        await server_module.get_current_user(credentials={})
    assert not clockify.calls


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "Check X-Clockify-Api-Key"), (403, "region"), (429, "30 an hour")],
)
async def test_errors_say_what_to_do(clockify, status, hint):
    clockify.state.update(status=status, body={"message": "nope", "code": 1})
    with pytest.raises(ValueError, match=f"answered {status}.*{hint}"):
        await server_module.list_workspaces(credentials=CREDS)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(clockify):
    # Plain words around the key, so only an exact match can remove it.
    clockify.state.update(status=400, body={"message": f"bad value {KEY} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.list_workspaces(credentials=CREDS)
    assert KEY not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(clockify, raised, message):
    clockify.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_workspaces(credentials=CREDS)


async def test_odd_shapes_do_not_crash(clockify):
    clockify.state["data"] = {"unexpected": True}
    assert (await server_module.list_tags(credentials=CREDS, workspace_id=WS))["tags"] == []
    assert (await server_module.get_current_user(credentials=CREDS))["id"] is None
    clockify.state["data"] = [1, "x", {"id": "a" * 24, "name": "ok"}]
    result = await server_module.list_tags(credentials=CREDS, workspace_id=WS)
    assert [t["name"] for t in result["tags"]] == ["ok"]


# --- over the real server ----------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "get_current_user",
        "list_workspaces",
        "list_projects",
        "list_clients",
        "list_tags",
        "list_users",
        "list_time_entries",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(clockify, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_clockify(clockify, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_tags", {"workspace_id": WS})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["count"] == 1
    assert clockify.calls[-1].headers["X-Api-Key"] == KEY


async def test_a_refusal_over_the_server_is_an_error_result(clockify, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_tags", {"workspace_id": "bad"})
    assert result.is_error is True
    assert not clockify.calls


async def test_no_headers_over_the_server_names_the_header(clockify, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_workspaces", {})
    assert result.is_error is True
    assert "X-Clockify-Api-Key" in result.content[0].text
