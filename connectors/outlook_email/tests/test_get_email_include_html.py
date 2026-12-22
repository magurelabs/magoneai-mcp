"""get_email(include_html=true): the original HTML beside the stripped text, from one read.

A renderer needs the message as sent (inline pictures refer to their files by cid), while a
classifier needs the text. Asking for both used to mean two reads, or a raw body cut at the
text budget's 10000 characters - mid-markup, losing every picture past the cut.
"""

import httpx
import pytest
from mcp import Client

from connectors.outlook_email.server import _last_tag_boundary, truncate_html
from connectors.outlook_email.tests._graph_mock import install, module, payload
from connectors.outlook_email.tools._constants import MAX_HTML_BODY_CHARS

pytestmark = pytest.mark.requires_connectors

HTML = '<html><body><p>See the dent:</p><img src="cid:ii_abc"><p>Regards</p></body></html>'


def _message(content_type="html", content=HTML):
    return {
        "id": "m-1",
        "subject": "Hello",
        "from": {"emailAddress": {"address": "a@example.com", "name": "A"}},
        "toRecipients": [],
        "receivedDateTime": "2026-12-22T10:00:00Z",
        "body": {"contentType": content_type, "content": content},
        "hasAttachments": True,
    }


async def get_email(arguments: dict):
    async with Client(module.server.mcp) as client:
        return await client.call_tool("get_email", arguments)


async def test_off_by_default_the_response_is_unchanged(monkeypatch):
    install(monkeypatch, lambda r: httpx.Response(200, json=_message()))

    result = payload(await get_email({"email_id": "m-1", "strip_html": True}))

    assert "body_html" not in result


async def test_on_it_returns_the_html_beside_the_stripped_text_in_one_read(monkeypatch):
    graph = install(monkeypatch, lambda r: httpx.Response(200, json=_message()))

    result = payload(
        await get_email({"email_id": "m-1", "strip_html": True, "include_html": True})
    )

    assert result["body_html"] == HTML
    assert "See the dent" in result["body"] and "<img" not in result["body"]
    assert len(graph) == 1


async def test_the_text_is_the_same_with_or_without_it(monkeypatch):
    install(monkeypatch, lambda r: httpx.Response(200, json=_message()))

    off = payload(await get_email({"email_id": "m-1", "strip_html": True}))
    on = payload(await get_email({"email_id": "m-1", "strip_html": True, "include_html": True}))

    assert on["body"] == off["body"]


async def test_a_plain_text_message_has_empty_html(monkeypatch):
    install(monkeypatch, lambda r: httpx.Response(200, json=_message("text", "just text")))

    result = payload(await get_email({"email_id": "m-1", "include_html": True}))

    assert result["body_html"] == ""


async def test_html_past_the_text_budget_is_kept_whole(monkeypatch):
    big = "<p>" + "x" * 20000 + '</p><img src="cid:late">'
    install(monkeypatch, lambda r: httpx.Response(200, json=_message(content=big)))

    result = payload(await get_email({"email_id": "m-1", "strip_html": True, "include_html": True}))

    assert result["body_html"] == big


def test_truncation_never_cuts_inside_a_tag():
    html = '<p>one</p><img alt="a > b" src="cid:x"><p>two</p>'
    cut = truncate_html(html, html.index("cid:x") + 3)
    assert cut == "<p>one</p>"


def test_a_gt_inside_a_quoted_attribute_is_not_a_boundary():
    assert _last_tag_boundary('<img alt="a > b') == -1


def test_short_html_is_untouched():
    assert truncate_html(HTML, MAX_HTML_BODY_CHARS) == HTML
