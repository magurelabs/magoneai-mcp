"""No credentials and no network: Microsoft is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.microsoft_todo.server")
graph_module = importlib.import_module("connectors.microsoft_todo._graph")

CREDS = {
    "microsoft_refresh_token": "refresh-token-xyz",
    "microsoft_client_id": "client-id",
    "microsoft_client_secret": "client-secret-abc",
    "microsoft_tenant_id": "tenant-1",
}
HEADERS = {
    "x-microsoft-refresh-token": "refresh-token-xyz",
    "x-microsoft-client-id": "client-id",
    "x-microsoft-client-secret": "client-secret-abc",
    "x-microsoft-tenant-id": "tenant-1",
}
DEFAULT_LIST = {"id": "LIST=default", "displayName": "Tasks", "wellknownListName": "defaultList"}
OTHER_LIST = {
    "id": "LIST=work",
    "displayName": "Work",
    "wellknownListName": "none",
    "isShared": True,
}
TASK = {
    "id": "TASK=1",
    "title": "Write report",
    "status": "notStarted",
    "importance": "high",
    "body": {"content": "Q4 numbers", "contentType": "text"},
    "dueDateTime": {"dateTime": "2026-08-21T00:00:00.0000000", "timeZone": "UTC"},
    "categories": [],
}
NEXT_TASKS = "https://graph.microsoft.com/v1.0/me/todo/lists/L/tasks?%24top=10&%24skip=10"
NEXT_LISTS = "https://graph.microsoft.com/v1.0/me/todo/lists?%24skip=1"


@pytest.fixture
def graph(monkeypatch):
    """Answer the token endpoint and the To Do endpoints; record what was asked.

    `state` switches behaviour: `status` makes every Graph call fail with it,
    `lists` is the pages of task lists, `more_tasks` adds a next link to a task
    page, and `raise_` makes the transport raise.
    """
    calls: list[httpx.Request] = []
    tokens: list[httpx.Request] = []
    state = {
        "status": 200,
        "lists": [[DEFAULT_LIST, OTHER_LIST]],
        "more_tasks": True,
        "raise_": None,
        "error_body": {"error": {"message": "boom"}},
        "token_status": 200,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        if request.url.host == "login.microsoftonline.com":
            tokens.append(request)
            assert "refresh-token-xyz" in request.content.decode()
            assert request.url.path.startswith("/tenant-1/")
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
        if request.method == "GET" and path.endswith("/todo/lists"):
            pages = state["lists"]
            page = int(request.url.params.get("$skip", 0))
            body: dict = {"value": pages[page]}
            if page + 1 < len(pages):
                body["@odata.nextLink"] = (
                    f"https://graph.microsoft.com/v1.0/me/todo/lists?%24skip={page + 1}"
                )
            return httpx.Response(200, json=body)
        if request.method == "GET" and path.endswith("/tasks"):
            body = {"value": [TASK]}
            if state["more_tasks"]:
                body["@odata.nextLink"] = NEXT_TASKS
            return httpx.Response(200, json=body)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.method == "PATCH":
            return httpx.Response(200, json=TASK | {"status": "completed"})
        return httpx.Response(200, json=TASK)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        graph_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, tokens=tokens, state=state)


def _json(request: httpx.Request):
    return json.loads(request.content)


def _raw(request: httpx.Request) -> str:
    return request.url.raw_path.decode()


# --- lists ------------------------------------------------------------------


async def test_list_task_lists_marks_the_default(graph):
    result = await server_module.list_task_lists(credentials=CREDS)
    assert result["count"] == 2
    assert result["lists"][0] == {
        "id": "LIST=default",
        "name": "Tasks",
        "is_default": True,
        "is_shared": False,
    }
    assert result["lists"][1]["is_shared"] is True


async def test_list_task_lists_follows_every_page(graph):
    graph.state["lists"] = [[DEFAULT_LIST], [OTHER_LIST]]
    result = await server_module.list_task_lists(credentials=CREDS)
    assert [item["name"] for item in result["lists"]] == ["Tasks", "Work"]
    assert len(graph.tokens) == 1


async def test_the_default_list_is_found_on_a_later_page(graph):
    graph.state["lists"] = [[OTHER_LIST], [DEFAULT_LIST]]
    await server_module.list_tasks(credentials=CREDS, list_id="default")
    assert _raw(graph.calls[-1]).startswith("/v1.0/me/todo/lists/LIST%3Ddefault/tasks")


async def test_no_default_list_is_an_error(graph):
    graph.state["lists"] = [[OTHER_LIST]]
    with pytest.raises(ValueError, match="No default Tasks list"):
        await server_module.list_tasks(credentials=CREDS, list_id="default")


async def test_one_token_exchange_serves_the_whole_tool_call(graph):
    await server_module.list_tasks(credentials=CREDS, list_id="default")
    assert len(graph.calls) == 2  # the lists lookup, then the tasks
    assert len(graph.tokens) == 1


# --- tasks ------------------------------------------------------------------


async def test_list_tasks_filters_open_tasks_and_shapes_them(graph):
    result = await server_module.list_tasks(credentials=CREDS, list_id="default", limit=10)
    task_call = graph.calls[-1]
    assert task_call.url.params["$filter"] == "status ne 'completed'"
    assert task_call.url.params["$top"] == "10"
    assert result["tasks"][0]["title"] == "Write report"
    assert result["tasks"][0]["notes"] == "Q4 numbers"
    assert result["tasks"][0]["importance"] == "high"


async def test_list_tasks_completed_and_all_filters(graph):
    await server_module.list_tasks(credentials=CREDS, list_id="L1", status="completed")
    assert graph.calls[-1].url.params["$filter"] == "status eq 'completed'"
    await server_module.list_tasks(credentials=CREDS, list_id="L1", status="all")
    assert "$filter" not in graph.calls[-1].url.params


async def test_list_tasks_hands_back_a_cursor_for_the_next_page(graph):
    first = await server_module.list_tasks(credentials=CREDS, list_id="L1", limit=10)
    assert first["next_cursor"] == "%24skip=10"
    await server_module.list_tasks(
        credentials=CREDS, list_id="L1", limit=10, cursor=first["next_cursor"]
    )
    assert graph.calls[-1].url.params["$skip"] == "10"
    assert graph.calls[-1].url.params["$top"] == "10"


async def test_the_last_page_has_no_cursor(graph):
    graph.state["more_tasks"] = False
    result = await server_module.list_tasks(credentials=CREDS, list_id="L1")
    assert "next_cursor" not in result


@pytest.mark.parametrize(
    "cursor",
    [
        "https://evil.example/steal",
        "%24top=1000",
        "foo=bar",
        "%24skip=1&%24filter=anything",
        "x" * 3000,
    ],
)
async def test_a_cursor_that_is_not_ours_is_refused(graph, cursor):
    with pytest.raises(ValueError, match="cursor"):
        await server_module.list_tasks(credentials=CREDS, list_id="L1", cursor=cursor)
    assert graph.calls == []


# --- ids can not steer the request ------------------------------------------


async def test_an_id_cannot_add_path_segments(graph):
    await server_module.get_task(credentials=CREDS, list_id="L1", task_id="../../me/messages")
    assert _raw(graph.calls[-1]).startswith("/v1.0/me/todo/lists/L1/tasks/..%2F..%2Fme%2Fmessages")


@pytest.mark.parametrize("task_id", ["..", ".", "", "   "])
@pytest.mark.parametrize("tool", ["get_task", "update_task", "complete_task", "delete_task"])
async def test_a_dot_or_empty_task_id_is_refused_before_any_graph_call(graph, tool, task_id):
    """`..` would collapse into `DELETE /me/todo/lists/<id>`, which deletes the whole list."""
    kwargs = {"title": "x"} if tool == "update_task" else {}
    with pytest.raises(ValueError, match="task_id"):
        await getattr(server_module, tool)(
            credentials=CREDS, list_id="L1", task_id=task_id, **kwargs
        )
    assert graph.calls == []


@pytest.mark.parametrize("list_id", ["..", "."])
async def test_a_dot_list_id_is_refused(graph, list_id):
    with pytest.raises(ValueError, match="list_id"):
        await server_module.list_tasks(credentials=CREDS, list_id=list_id)
    assert graph.calls == []


async def test_an_encoded_dot_id_stays_one_harmless_segment(graph):
    await server_module.delete_task(credentials=CREDS, list_id="L1", task_id="%2e%2e")
    assert _raw(graph.calls[-1]) == "/v1.0/me/todo/lists/L1/tasks/%252e%252e"


# --- writes -----------------------------------------------------------------


async def test_create_task_sends_a_date_as_midnight_utc_whatever_the_zone(graph):
    await server_module.create_task(
        credentials=CREDS,
        list_id="L1",
        title="  Write report ",
        notes="Q4 numbers",
        importance="high",
        due_date="2026-08-21",
        timezone="Asia/Dubai",
    )
    assert graph.calls[-1].method == "POST"
    assert _json(graph.calls[-1]) == {
        "title": "Write report",
        "importance": "high",
        "body": {"content": "Q4 numbers", "contentType": "text"},
        "dueDateTime": {"dateTime": "2026-08-21T00:00:00", "timeZone": "UTC"},
    }


@pytest.mark.parametrize("zone", ["Asia/Dubai", "Pacific/Auckland", "America/Los_Angeles"])
async def test_a_date_only_due_never_shifts_a_day_in_any_zone(graph, zone):
    await server_module.create_task(
        credentials=CREDS, list_id="L1", title="t", due_date="2026-08-21", timezone=zone
    )
    assert _json(graph.calls[-1])["dueDateTime"] == {
        "dateTime": "2026-08-21T00:00:00",
        "timeZone": "UTC",
    }


async def test_update_task_sends_a_date_only_due_as_utc_too(graph):
    await server_module.update_task(
        credentials=CREDS, list_id="L1", task_id="T1", due_date="2026-08-21", timezone="Asia/Dubai"
    )
    assert _json(graph.calls[-1])["dueDateTime"]["timeZone"] == "UTC"


async def test_update_task_sends_only_the_fields_given(graph):
    await server_module.update_task(credentials=CREDS, list_id="L1", task_id="T1", importance="low")
    assert graph.calls[-1].method == "PATCH"
    assert _json(graph.calls[-1]) == {"importance": "low"}


async def test_update_task_sends_status_and_a_due_datetime_in_its_zone(graph):
    await server_module.update_task(
        credentials=CREDS,
        list_id="L1",
        task_id="T1",
        status="inProgress",
        due_date="2026-08-21T09:30:00",
        timezone="Asia/Dubai",
    )
    assert _json(graph.calls[-1]) == {
        "status": "inProgress",
        "dueDateTime": {"dateTime": "2026-08-21T09:30:00", "timeZone": "Asia/Dubai"},
    }


async def test_update_task_can_clear_the_due_date(graph):
    await server_module.update_task(credentials=CREDS, list_id="L1", task_id="T1", due_date="")
    assert _json(graph.calls[-1]) == {"dueDateTime": None}


async def test_complete_task_sets_the_status(graph):
    result = await server_module.complete_task(credentials=CREDS, list_id="L1", task_id="T1")
    assert _json(graph.calls[-1]) == {"status": "completed"}
    assert result["status"] == "completed"


async def test_delete_task(graph):
    result = await server_module.delete_task(credentials=CREDS, list_id="L1", task_id="T1")
    assert graph.calls[-1].method == "DELETE"
    assert _raw(graph.calls[-1]) == "/v1.0/me/todo/lists/L1/tasks/T1"
    assert result == {"deleted": True, "task_id": "T1"}


@pytest.mark.parametrize(
    ("call", "kwargs"),
    [
        ("create_task", {"title": "  "}),
        ("create_task", {"title": "x", "importance": "urgent"}),
        ("create_task", {"title": "x", "due_date": "tomorrow"}),
        ("create_task", {"title": "x", "due_date": "2026-13-45"}),
        ("create_task", {"title": "x", "due_date": "2026-08-21T09:00:00Z"}),
        ("create_task", {"title": "x", "due_date": "2026-08-21T25:99:99"}),
        ("update_task", {"task_id": "T1"}),
        ("update_task", {"task_id": "T1", "status": "done"}),
        ("list_tasks", {"status": "everything"}),
    ],
)
async def test_bad_arguments_are_refused_before_any_graph_call(graph, call, kwargs):
    with pytest.raises(ValueError):
        await getattr(server_module, call)(credentials=CREDS, list_id="L1", **kwargs)
    assert graph.calls == []


# --- vendor and network failures --------------------------------------------


async def test_a_missing_token_says_which_header_to_send():
    with pytest.raises(ValueError, match="X-Microsoft-Refresh-Token"):
        await server_module.list_task_lists(credentials={})
    with pytest.raises(ValueError, match="X-Microsoft-Client-Id"):
        await server_module.list_task_lists(credentials={"microsoft_refresh_token": "r"})


async def test_a_rejected_token_refresh_is_reported_without_the_token(graph):
    graph.state["token_status"] = 400
    with pytest.raises(ValueError, match="rejected the token refresh") as caught:
        await server_module.list_task_lists(credentials=CREDS)
    assert "refresh-token-xyz" not in str(caught.value)


async def test_a_404_on_a_task_is_a_refusal_not_a_crash(graph):
    graph.state["status"] = 404
    for call in (server_module.get_task, server_module.complete_task, server_module.delete_task):
        result = await call(credentials=CREDS, list_id="L1", task_id="gone")
        assert "does not exist" in result["error"]
    result = await server_module.update_task(
        credentials=CREDS, list_id="L1", task_id="gone", title="x"
    )
    assert "does not exist" in result["error"]


async def test_a_403_names_the_permission_to_grant(graph):
    graph.state["status"] = 403
    with pytest.raises(ValueError, match="Tasks.ReadWrite"):
        await server_module.list_task_lists(credentials=CREDS)


async def test_a_429_asks_the_caller_to_retry(graph):
    graph.state["status"] = 429
    with pytest.raises(ValueError, match="rate limiting"):
        await server_module.list_task_lists(credentials=CREDS)


@pytest.mark.parametrize(
    "body", [{"error": "plain string"}, {"error": {"code": "x"}}, {"unexpected": True}, []]
)
async def test_any_shape_of_error_body_becomes_a_message(graph, body):
    graph.state["status"] = 500
    graph.state["error_body"] = body
    with pytest.raises(ValueError, match="Graph error \\(500\\)"):
        await server_module.list_task_lists(credentials=CREDS)


async def test_a_vendor_error_body_is_scrubbed(graph):
    graph.state["status"] = 400
    graph.state["error_body"] = {"error": {"message": "bad Bearer sk-live-abcdefghijklmnop1234"}}
    with pytest.raises(ValueError) as caught:
        await server_module.list_task_lists(credentials=CREDS)
    assert "sk-live-abcdefghijklmnop1234" not in str(caught.value)


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (httpx.ReadTimeout("slow"), "timed out"),
        (httpx.ConnectError("down"), "Could not reach"),
    ],
)
async def test_network_failures_say_what_happened(graph, failure, message):
    graph.state["raise_"] = failure
    with pytest.raises(ValueError, match=message):
        await server_module.list_task_lists(credentials=CREDS)


# --- over the real server ---------------------------------------------------


@pytest.fixture
def served(graph, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_refusal_reaches_the_caller_as_an_error(served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("delete_task", {"list_id": "L1", "task_id": ".."})
    assert result.is_error is True
    assert "task_id" in result.content[0].text


async def test_a_vendor_404_reaches_the_caller_as_an_error(graph, served):
    graph.state["status"] = 404
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_task", {"list_id": "L1", "task_id": "gone"})
    assert result.is_error is True
    assert "does not exist" in result.content[0].text


async def test_a_call_over_the_server_reaches_graph(graph, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_tasks", {"list_id": "L1", "limit": 5})
    assert result.is_error is False, result.content[0].text
    assert graph.calls[-1].url.params["$top"] == "5"


async def test_the_tools_are_registered_with_the_right_annotations_and_groups():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_task_lists",
        "list_tasks",
        "get_task",
        "create_task",
        "update_task",
        "complete_task",
        "delete_task",
    }
    read_only = {n for n, t in tools.items() if t.annotations.read_only_hint}
    assert read_only == {"list_task_lists", "list_tasks", "get_task"}
    destructive = {n for n, t in tools.items() if t.annotations.destructive_hint}
    assert destructive == {"update_task", "complete_task", "delete_task"}
    for tool in tools.values():
        props = tool.input_schema["properties"]
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values())
