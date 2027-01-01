"""send_email with several attachments that are too big together.

Graph refuses a single request over 4 MB. Files up to 3 MB travel inside the
request that creates the draft, so three 2 MB photos made one request of about
8 MB. Past the limit they are added to the draft one request each.

Through a real MCP client, with Graph mocked at the transport.
"""

import base64

import httpx
import pytest

from connectors.outlook_email.tests._graph_mock import body_of, install, payload
from connectors.outlook_email.tests.test_send_forward_mark_mailbox import (
    LARGE,
    SEND,
    SHARED,
    call,
    router,
)

pytestmark = pytest.mark.requires_connectors

MB = 1024 * 1024
ME = "/v1.0/me"
IN_SHARED = {**SEND, "mailbox": "shared@example.com"}


def files(count: int, size: int) -> list[dict]:
    return [
        {
            "filename": f"photo{i}.jpg",
            "content_base64": base64.b64encode(bytes([65 + i]) * size).decode(),
            "content_type": "image/jpeg",
        }
        for i in range(count)
    ]


def limited(request: httpx.Request) -> httpx.Response:
    """`router`, refusing any one Graph request over 4 MB as Graph does."""
    if request.url.host == "graph.microsoft.com" and len(request.content) > 4 * MB:
        return httpx.Response(413, json={"error": {"message": "request too large"}})
    return router(request)


@pytest.mark.parametrize(("arguments", "base"), [(SEND, ME), (IN_SHARED, SHARED)])
async def test_files_too_big_together_are_added_one_at_a_time(monkeypatch, arguments, base):
    graph = install(monkeypatch, limited)

    result = await call("send_email", {**arguments, "attachments": files(3, 2 * MB)})

    assert result.is_error is False, result.content[0].text
    assert [(r.method, r.url.path) for r in graph] == [
        ("POST", f"{base}/messages"),
        *[("POST", f"{base}/messages/draft-1/attachments")] * 3,
        ("POST", f"{base}/messages/draft-1/send"),
    ]
    assert "attachments" not in body_of(graph[0])
    assert body_of(graph[0])["subject"] == SEND["subject"]
    assert [body_of(r)["name"] for r in graph[1:4]] == ["photo0.jpg", "photo1.jpg", "photo2.jpg"]
    assert len(payload(result)["attachments"]) == 3


async def test_small_files_still_travel_in_the_one_request(monkeypatch):
    graph = install(monkeypatch, limited)

    result = await call("send_email", {**IN_SHARED, "attachments": files(3, 100)})

    assert result.is_error is False, result.content[0].text
    assert len(body_of(graph[0])["attachments"]) == 3
    assert [r.url.path for r in graph] == [
        f"{SHARED}/messages",
        f"{SHARED}/messages/draft-1/send",
    ]


async def test_a_long_body_counts_towards_the_limit_in_bytes(monkeypatch):
    graph = install(monkeypatch, limited)
    body = "\u0645" * (MB + MB // 4)  # two bytes a letter in UTF-8: 2.5 MB

    result = await call(
        "send_email", {**IN_SHARED, "body": body, "attachments": files(1, MB + MB // 4)}
    )

    assert result.is_error is False, result.content[0].text
    assert "attachments" not in body_of(graph[0])
    assert body_of(graph[0])["body"]["content"] == body


async def test_a_file_over_3_mb_is_uploaded_beside_the_ones_added_singly(monkeypatch):
    graph = install(monkeypatch, limited)

    result = await call("send_email", {**IN_SHARED, "attachments": [*files(2, 2 * MB), LARGE]})

    assert result.is_error is False, result.content[0].text
    paths = [r.url.path for r in graph if r.url.host == "graph.microsoft.com"]
    assert paths == [
        f"{SHARED}/messages",
        *[f"{SHARED}/messages/draft-1/attachments"] * 2,
        f"{SHARED}/messages/draft-1/attachments/createUploadSession",
        f"{SHARED}/messages/draft-1/send",
    ]


async def test_a_file_that_cannot_be_added_deletes_the_draft_and_sends_nothing(monkeypatch):
    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/attachments"):
            return httpx.Response(400, json={"error": {"message": "refused"}})
        return limited(request)

    graph = install(monkeypatch, failing)

    result = await call("send_email", {**IN_SHARED, "attachments": files(3, 2 * MB)})

    assert result.is_error is True
    assert (graph[-1].method, graph[-1].url.path) == ("DELETE", f"{SHARED}/messages/draft-1")
    assert sum(r.url.path.endswith("/attachments") for r in graph) == 1
    assert not any(r.url.path.endswith("/send") for r in graph)
