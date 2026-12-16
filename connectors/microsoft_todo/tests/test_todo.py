"""No credentials and no network: Microsoft is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest

server_module = importlib.import_module("connectors.microsoft_todo.server")
graph_module = importlib.import_module("connectors.microsoft_todo._graph")

CREDS = {
    "microsoft_refresh_token": "refresh-token-xyz",
    "microsoft_client_id": "client-id",
    "microsoft_client_secret": "client-secret-abc",
    "microsoft_tenant_id": "tenant-1",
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


@pytest.fixture
def graph(monkeypatch):
    """Answer the token endpoint and the To Do endpoints; record the Graph calls."""
    calls: list[httpx.Request] = []
    state = {"graph_status": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            body = request.content.decode()
            assert "refresh-token-xyz" in body and request.url.path.startswith("/tenant-1/")
            return httpx.Response(200, json={"access_token": "access-token-123"})
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer access-token-123"
        if state["graph_status"] != 200:
            return httpx.Response(state["graph_status"], json={"error": {"message": "boom"}})
        path = request.url.raw_path.decode().split("?")[0]
        if request.method == "GET" and path.endswith("/todo/lists"):
            return httpx.Response(200, json={"value": [DEFAULT_LIST, OTHER_LIST]})
        if request.method == "GET" and path.endswith("/tasks"):
            return httpx.Response(200, json={"value": [TASK], "@odata.nextLink": "https://next"})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(
            200, json=TASK | {"status": "completed"} if request.method == "PATCH" else TASK
        )

    real = httpx.AsyncClient
    monkeypatch.setattr(
        graph_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _json(request: httpx.Request):
    return json.loads(request.content)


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


async def test_list_tasks_resolves_default_and_filters_open_tasks(graph):
    result = await server_module.list_tasks(credentials=CREDS, list_id="default", limit=10)
    task_call = graph.calls[-1]
    assert task_call.url.raw_path.decode().startswith("/v1.0/me/todo/lists/LIST%3Ddefault/tasks")
    assert task_call.url.params["$filter"] == "status ne 'completed'"
    assert task_call.url.params["$top"] == "10"
    assert result["has_more"] is True
    assert result["tasks"][0]["title"] == "Write report"
    assert result["tasks"][0]["notes"] == "Q4 numbers"
    assert result["tasks"][0]["importance"] == "high"


async def test_list_tasks_completed_and_all_filters(graph):
    await server_module.list_tasks(credentials=CREDS, list_id="L1", status="completed")
    assert graph.calls[-1].url.params["$filter"] == "status eq 'completed'"
    await server_module.list_tasks(credentials=CREDS, list_id="L1", status="all")
    assert "$filter" not in graph.calls[-1].url.params


async def test_an_id_cannot_add_path_segments(graph):
    await server_module.get_task(credentials=CREDS, list_id="L1", task_id="../../me/messages")
    assert (
        graph.calls[-1]
        .url.raw_path.decode()
        .startswith("/v1.0/me/todo/lists/L1/tasks/..%2F..%2Fme%2Fmessages")
    )


async def test_create_task_sends_a_date_as_a_day_in_the_given_zone(graph):
    await server_module.create_task(
        credentials=CREDS,
        list_id="L1",
        title="  Write report ",
        notes="Q4 numbers",
        importance="high",
        due_date="2026-08-21",
        timezone="Asia/Dubai",
    )
    sent = _json(graph.calls[-1])
    assert graph.calls[-1].method == "POST"
    assert sent == {
        "title": "Write report",
        "importance": "high",
        "body": {"content": "Q4 numbers", "contentType": "text"},
        "dueDateTime": {"dateTime": "2026-08-21T00:00:00", "timeZone": "Asia/Dubai"},
    }


async def test_update_task_sends_only_the_fields_given(graph):
    await server_module.update_task(credentials=CREDS, list_id="L1", task_id="T1", importance="low")
    assert graph.calls[-1].method == "PATCH"
    assert _json(graph.calls[-1]) == {"importance": "low"}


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
    assert result == {"deleted": True, "task_id": "T1"}


@pytest.mark.parametrize(
    ("call", "kwargs"),
    [
        ("create_task", {"title": "  "}),
        ("create_task", {"title": "x", "importance": "urgent"}),
        ("create_task", {"title": "x", "due_date": "tomorrow"}),
        ("update_task", {"task_id": "T1"}),
        ("update_task", {"task_id": "T1", "status": "done"}),
        ("list_tasks", {"status": "everything"}),
    ],
)
async def test_bad_arguments_are_refused_before_any_graph_call(graph, call, kwargs):
    with pytest.raises(ValueError):
        await getattr(server_module, call)(credentials=CREDS, list_id="L1", **kwargs)
    assert graph.calls == []


async def test_a_missing_token_says_which_header_to_send():
    with pytest.raises(ValueError, match="X-Microsoft-Refresh-Token"):
        await server_module.list_task_lists(credentials={})
    with pytest.raises(ValueError, match="X-Microsoft-Client-Id"):
        await server_module.list_task_lists(credentials={"microsoft_refresh_token": "r"})


async def test_a_404_on_a_task_is_a_refusal_not_a_crash(graph):
    graph.state["graph_status"] = 404
    result = await server_module.get_task(credentials=CREDS, list_id="L1", task_id="gone")
    assert "does not exist" in result["error"]


async def test_a_403_names_the_permission_to_grant(graph):
    graph.state["graph_status"] = 403
    with pytest.raises(ValueError, match="Tasks.ReadWrite"):
        await server_module.list_task_lists(credentials=CREDS)


async def test_the_tools_are_registered_with_the_right_annotations():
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
    assert tools["delete_task"].annotations.destructive_hint is True
    for tool in tools.values():
        props = tool.input_schema["properties"]
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values())
