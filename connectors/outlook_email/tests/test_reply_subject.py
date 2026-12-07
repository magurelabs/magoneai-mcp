"""reply_email can replace the default "RE: <original>" subject and stay on the thread.

Graph sets a reply's subject only on a createReply draft, so a non-empty `subject` takes the
draft path (like `to` and attachments); an empty or whitespace one keeps the one-call reply.
Through a real MCP client, with Graph mocked at the transport.
"""

import httpx
import pytest
from mcp import Client

from connectors.outlook_email.tests._graph_mock import body_of, install, module

pytestmark = pytest.mark.requires_connectors


def router(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/createReply") or path.endswith("/createReplyAll"):
        return httpx.Response(201, json={"id": "draft-1"})
    if path.endswith("/send") or path.endswith("/reply") or path.endswith("/replyAll"):
        return httpx.Response(202)
    return httpx.Response(200, json={})


async def reply(arguments: dict):
    async with Client(module.server.mcp) as client:
        return await client.call_tool("reply_email", {"email_id": "m-1", "body": "hi", **arguments})


async def test_a_subject_is_patched_onto_the_reply_draft(monkeypatch):
    graph = install(monkeypatch, router)

    result = await reply({"subject": "  RE: [REF-1] Your request  "})

    assert result.is_error is False, result.content[0].text
    assert [(r.method, r.url.path) for r in graph] == [
        ("POST", "/v1.0/me/messages/m-1/createReply"),
        ("PATCH", "/v1.0/me/messages/draft-1"),
        ("POST", "/v1.0/me/messages/draft-1/send"),
    ]
    patch = body_of(graph[1])
    assert patch["subject"] == "RE: [REF-1] Your request"
    assert patch["body"] == {"contentType": "Text", "content": "hi"}


@pytest.mark.parametrize("subject", ["", "   "])
async def test_no_subject_keeps_the_one_call_reply(monkeypatch, subject):
    graph = install(monkeypatch, router)

    result = await reply({"subject": subject})

    assert result.is_error is False, result.content[0].text
    assert [(r.method, r.url.path) for r in graph] == [("POST", "/v1.0/me/messages/m-1/reply")]


async def test_a_subject_works_in_a_shared_mailbox(monkeypatch):
    graph = install(monkeypatch, router)

    result = await reply({"subject": "RE: x", "mailbox": "shared@example.com"})

    assert result.is_error is False, result.content[0].text
    assert all(r.url.path.startswith("/v1.0/users/shared@example.com/") for r in graph)
