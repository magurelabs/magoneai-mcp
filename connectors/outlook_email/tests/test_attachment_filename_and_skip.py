"""An attachment fetched from a URL keeps its real name, and can be skipped when it cannot be fetched.

A presigned S3 URL names the file in `Content-Disposition: inline; filename*=UTF-8''<name>`.
Reading only the plain `filename=` form dropped that name, so the recipient saw the storage
key. And one unreachable URL used to abort the whole send; `skip_failed_attachments` is the
opt-in to send what could be fetched and say what was left out.

Public IP literals keep the SSRF check off DNS. Through a real MCP client, with the network
replaced at the httpx transport.
"""

import httpx
import pytest
from mcp import Client

from connectors.outlook_email.tests._graph_mock import install, module, payload
from connectors.outlook_email.tools.download import filename_from_disposition

pytestmark = pytest.mark.requires_connectors

GOOD = "http://93.184.216.34/9f2c1e.bin"
BAD = "http://93.184.216.35/gone.bin"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("inline; filename*=UTF-8''Policy%20Renewal.pdf", "Policy Renewal.pdf"),
        ("attachment; filename*=UTF-8'en'caf%C3%A9.txt", "café.txt"),
        ('attachment; filename="report.pdf"', "report.pdf"),
        ("attachment; filename=report.pdf; size=3", "report.pdf"),
        ("inline; filename=\"fallback.pdf\"; filename*=UTF-8''Real%20Name.pdf", "Real Name.pdf"),
        ("inline", None),
        ("", None),
    ],
)
def test_filename_from_disposition(header, expected):
    assert filename_from_disposition(header) == expected


def router(request: httpx.Request) -> httpx.Response:
    if request.url.host == "graph.microsoft.com":
        path = request.url.path
        if path.endswith("/createForward") or path.endswith("/createReply"):
            return httpx.Response(201, json={"id": "draft-1"})
        if path.endswith("/send"):
            return httpx.Response(202)
        return httpx.Response(200, json={"value": []})
    if request.url.host == "93.184.216.34":
        return httpx.Response(
            200,
            content=b"hello",
            headers={
                "content-type": "application/pdf",
                "content-disposition": "inline; filename*=UTF-8''Policy%20Renewal.pdf",
            },
        )
    return httpx.Response(500, text="boom")


async def call(name: str, arguments: dict):
    async with Client(module.server.mcp) as client:
        return await client.call_tool(name, arguments)


FORWARD = {"email_id": "m-1", "to": "a@example.com"}
REPLY = {"email_id": "m-1", "body": "thanks"}


async def test_a_forwarded_file_keeps_its_original_name(monkeypatch):
    install(monkeypatch, router)

    result = await call("forward_email", {**FORWARD, "attachment_urls": [GOOD]})

    assert result.is_error is False, result.content[0].text
    assert [a["name"] for a in payload(result)["attachments"]] == ["Policy_Renewal.pdf"]


async def test_a_failed_url_fails_the_send_by_default(monkeypatch):
    graph = install(monkeypatch, router)

    result = await call("reply_email", {**REPLY, "attachment_urls": [GOOD, BAD]})

    assert result.is_error is True
    assert not any(r.url.path.endswith("/send") for r in graph)


@pytest.mark.parametrize(
    ("tool", "base", "done"),
    [("reply_email", REPLY, "Reply sent"), ("forward_email", FORWARD, "Email forwarded")],
)
async def test_skip_failed_attachments_sends_what_could_be_fetched(monkeypatch, tool, base, done):
    graph = install(monkeypatch, router)

    result = await call(
        tool, {**base, "attachment_urls": [GOOD, BAD], "skip_failed_attachments": True}
    )

    assert result.is_error is False, result.content[0].text
    out = payload(result)
    assert [a["name"] for a in out["attachments"]] == ["Policy_Renewal.pdf"]
    assert [s["name"] for s in out["attachments_skipped"]] == ["93.184.216.35/gone.bin"]
    assert out["attachments_skipped"][0]["reason"].startswith("HTTPStatusError")
    assert "<url>" in out["attachments_skipped"][0]["reason"]
    assert out["message"].startswith(done)
    assert "could NOT be fetched" in out["message"]
    assert "gone.bin" in out["message"]
    assert graph[-1].url.path.endswith("/send")


async def test_the_skip_list_never_carries_the_query_string(monkeypatch):
    install(monkeypatch, router)

    result = await call(
        "reply_email",
        {**REPLY, "attachment_urls": [BAD + "?X-Amz-Signature=secret"], "skip_failed_attachments": True},
    )

    assert result.is_error is False, result.content[0].text
    assert "secret" not in result.content[0].text
