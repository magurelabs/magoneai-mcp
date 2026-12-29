"""set_category_color creates or updates a category's entry in the Master Category List.

A category name with no entry renders without a color in Outlook. The tool looks
the name up (an exact displayName first, then ignoring case), then POSTs a new entry or PATCHes the existing
one, in either the signed-in or a shared mailbox. Through a real MCP client,
with Graph mocked at the transport.
"""

import httpx
import pytest
from mcp import Client

from connectors.outlook_email.tests._graph_mock import HEADERS, body_of, install, module, payload

pytestmark = pytest.mark.requires_connectors


def graph_with(existing: list[dict]):
    def router(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"value": existing})
        return httpx.Response(200, json={"id": "cat-1"})

    return router


async def call(arguments: dict):
    async with Client(module.server.mcp) as client:
        return await client.call_tool("set_category_color", arguments)


async def test_the_tool_is_listed_as_a_destructive_write():
    async with Client(module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}

    tool = tools["set_category_color"]
    assert tool.annotations.read_only_hint is False
    assert tool.annotations.destructive_hint is True
    assert tool.input_schema["required"] == ["category_name", "color"]


async def test_a_new_category_is_created_with_the_mapped_preset(monkeypatch):
    graph = install(
        monkeypatch, graph_with([{"id": "c9", "displayName": "Other", "color": "preset0"}])
    )

    result = await call({"category_name": "Processed", "color": "blue"})

    assert result.is_error is False, result.content[0].text
    assert result.structured_content == {
        "success": True,
        "category_name": "Processed",
        "color": "preset7",
        "action": "created",
    }
    get, post = graph
    assert get.method == "GET" and get.url.path == "/v1.0/me/outlook/masterCategories"
    assert post.method == "POST" and post.url.path == "/v1.0/me/outlook/masterCategories"
    assert body_of(post) == {"displayName": "Processed", "color": "preset7"}


async def test_an_existing_category_is_updated_by_id(monkeypatch):
    graph = install(
        monkeypatch, graph_with([{"id": "cat-7", "displayName": "Processed", "color": "preset0"}])
    )

    result = await call({"category_name": "Processed", "color": "green"})

    assert result.structured_content["action"] == "updated"
    patch = graph[-1]
    assert patch.method == "PATCH" and patch.url.path == "/v1.0/me/outlook/masterCategories/cat-7"
    assert body_of(patch) == {"color": "preset4"}


async def test_a_name_differing_only_in_case_updates_the_existing_entry(monkeypatch):
    graph = install(
        monkeypatch, graph_with([{"id": "cat-7", "displayName": "Urgent", "color": "preset0"}])
    )

    result = await call({"category_name": "urgent", "color": "blue"})

    assert result.structured_content == {
        "success": True,
        "category_name": "Urgent",
        "color": "preset7",
        "action": "updated",
    }
    assert [r.method for r in graph] == ["GET", "PATCH"]
    assert graph[-1].url.path == "/v1.0/me/outlook/masterCategories/cat-7"


async def test_an_exact_name_wins_over_one_differing_in_case(monkeypatch):
    graph = install(
        monkeypatch,
        graph_with(
            [
                {"id": "c1", "displayName": "urgent", "color": "preset0"},
                {"id": "c2", "displayName": "Urgent", "color": "preset0"},
            ]
        ),
    )

    result = await call({"category_name": "Urgent", "color": "blue"})

    assert result.structured_content["category_name"] == "Urgent"
    assert graph[-1].url.path == "/v1.0/me/outlook/masterCategories/c2"


async def test_a_raw_preset_is_accepted(monkeypatch):
    graph = install(monkeypatch, graph_with([]))

    result = await call({"category_name": "Processed", "color": "preset12"})

    assert result.is_error is False, result.content[0].text
    assert body_of(graph[-1])["color"] == "preset12"


async def test_an_unknown_color_is_refused_without_calling_graph(monkeypatch):
    graph = install(monkeypatch, graph_with([]))

    result = await call({"category_name": "Processed", "color": "turquoise"})

    assert result.is_error is True
    assert "Unrecognized color" in payload(result)["error"]
    assert graph == []


async def test_a_blank_name_is_refused_without_calling_graph(monkeypatch):
    graph = install(monkeypatch, graph_with([]))

    result = await call({"category_name": "   ", "color": "blue"})

    assert result.is_error is True
    assert "category_name is required" in payload(result)["error"]
    assert graph == []


async def test_a_shared_mailbox_goes_app_only(monkeypatch):
    graph = install(monkeypatch, graph_with([]))

    result = await call({"category_name": "Done", "color": "blue", "mailbox": "shared@example.com"})

    assert result.is_error is False, result.content[0].text
    assert [r.url.path for r in graph] == [
        "/v1.0/users/shared@example.com/outlook/masterCategories"
    ] * 2
    assert all(r.headers["authorization"] == "Bearer app-token" for r in graph)


async def test_a_delegated_connection_uses_the_user_token(monkeypatch):
    headers = {**HEADERS, "x-shared-mailbox-access": "delegated"}
    graph = install(monkeypatch, graph_with([]), headers=headers)

    result = await call({"category_name": "Done", "color": "blue", "mailbox": "shared@example.com"})

    assert result.is_error is False, result.content[0].text
    assert [r.url.path for r in graph] == [
        "/v1.0/users/shared@example.com/outlook/masterCategories"
    ] * 2
    assert all(r.headers["authorization"] == "Bearer user-token" for r in graph)


async def test_a_mailbox_outside_the_allowlist_is_refused(monkeypatch):
    graph = install(monkeypatch, graph_with([]))

    result = await call({"category_name": "Done", "color": "blue", "mailbox": "other@example.com"})

    assert result.is_error is True
    assert "not permitted" in payload(result)["error"]
    assert graph == []


async def test_read_only_mode_refuses_it(monkeypatch):
    graph = install(monkeypatch, graph_with([]))
    monkeypatch.setenv("MCP_READ_ONLY", "1")

    result = await call({"category_name": "Done", "color": "blue"})

    assert result.is_error is True
    assert graph == []
