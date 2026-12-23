"""No credentials and no network: PageSpeed Insights is an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.google_pagespeed.server")
api_module = importlib.import_module("connectors.google_pagespeed._api")

KEY = "AIzaFakeKeyForPageSpeedTests_01234567"
CREDS = {"pagespeed_api_key": KEY}
HEADERS = {"x-pagespeed-api-key": KEY}
URL = "https://example.com/"


def _audit(title, score, mode="numeric", **extra):
    return {
        "title": title,
        "description": "Why. " * 100,
        "score": score,
        "scoreDisplayMode": mode,
        **extra,
    }


BODY = {
    "id": URL,
    "loadingExperience": {
        "id": URL,
        "overall_category": "AVERAGE",
        "metrics": {
            "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 2800, "category": "AVERAGE"},
            "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 12, "category": "AVERAGE"},
            "INTERACTION_TO_NEXT_PAINT": {"percentile": 180, "category": "FAST"},
        },
    },
    "originLoadingExperience": {
        "id": "https://example.com",
        "overall_category": "FAST",
        "metrics": {},
    },
    "lighthouseResult": {
        "finalDisplayedUrl": URL,
        "fetchTime": "2026-12-22T00:00:00.000Z",
        "lighthouseVersion": "12.0.0",
        "runWarnings": ["a warning"],
        "categories": {
            "performance": {
                "score": 0.87,
                "auditRefs": [
                    {"id": "render-blocking-resources"},
                    {"id": "unused-css-rules"},
                    {"id": "informative"},
                    {"id": "first-contentful-paint"},
                ],
            },
            "seo": {"score": 1, "auditRefs": [{"id": "meta-description"}]},
        },
        "audits": {
            "first-contentful-paint": {
                "numericValue": 1200.5,
                "displayValue": "1.2 s",
                "score": 0.91,
            },
            "largest-contentful-paint": {
                "numericValue": 3000,
                "displayValue": "3.0 s",
                "score": 0.5,
            },
            "cumulative-layout-shift": {"numericValue": 0.12, "displayValue": "0.12", "score": 0.8},
            "render-blocking-resources": _audit(
                "Eliminate render-blocking resources",
                0.4,
                "metricSavings",
                displayValue="Potential savings of 300 ms",
                details={"overallSavingsMs": 300},
            ),
            "unused-css-rules": _audit(
                "Reduce unused CSS",
                0.5,
                details={"overallSavingsMs": 100, "overallSavingsBytes": 40000},
            ),
            "meta-description": _audit("Has a meta description", 1, "binary"),
            "uses-http2": _audit("Uses HTTP/2", 0, "binary"),  # failed but not in a chosen category
            "informative": _audit("Just information", 0.2, "informative"),
        },
    },
}


@pytest.fixture
def psi(monkeypatch):
    """Answer PageSpeed Insights; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is
    what it fails with, `raise_` makes the transport raise, `data` replaces the answer,
    `text` answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"message": "boom"}},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "pagespeedonline.googleapis.com"
        assert request.headers["X-Goog-Api-Key"] == KEY
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        return httpx.Response(200, json=state["data"] if state["data"] is not None else BODY)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _query(call: httpx.Request) -> list[tuple[str, str]]:
    return list(call.url.params.multi_items())


# --- the key never travels in the URL ---------------------------------------


async def test_the_key_is_a_header_and_never_in_the_url(psi):
    await server_module.run_pagespeed(credentials=CREDS, url=URL)
    request = psi.calls[-1]
    assert request.headers["X-Goog-Api-Key"] == KEY
    assert "key" not in request.url.params
    assert KEY not in str(request.url)


# --- run_pagespeed -----------------------------------------------------------


async def test_run_shapes_scores_lab_and_field_data(psi):
    result = await server_module.run_pagespeed(credentials=CREDS, url=URL)
    assert result["scores"] == {"performance": 87}
    assert result["strategy"] == "mobile" and result["lighthouse_version"] == "12.0.0"
    assert result["warnings"] == ["a warning"]
    lab = result["lab_metrics"]
    assert lab["first_contentful_paint"] == {"value": 1200.5, "display": "1.2 s", "score": 91}
    assert lab["cumulative_layout_shift"]["score"] == 80
    page = result["field_data"]["page"]
    assert page["overall"] == "AVERAGE"
    assert page["metrics"]["largest_contentful_paint_ms"] == {"p75": 2800, "rating": "AVERAGE"}
    # Google sends the layout-shift percentile times 100.
    assert page["metrics"]["cumulative_layout_shift"]["p75"] == 0.12
    assert page["metrics"]["interaction_to_next_paint_ms"] == {"p75": 180, "rating": "FAST"}
    assert page["is_site_wide_fallback"] is False
    assert result["field_data"]["site"]["overall"] == "FAST"


async def test_run_asks_for_the_chosen_categories_in_google_form(psi):
    result = await server_module.run_pagespeed(
        credentials=CREDS,
        url=URL,
        strategy="desktop",
        categories=["seo", "best-practices", "seo"],
        locale="pt_BR",
    )
    query = _query(psi.calls[-1])
    assert query.count(("category", "SEO")) == 1
    assert ("category", "BEST_PRACTICES") in query
    assert ("strategy", "desktop") in query and ("locale", "pt-BR") in query
    assert ("url", URL) in query
    assert result["scores"] == {"seo": 100, "best-practices": None}
    assert "lab_metrics" not in result


async def test_a_page_with_no_field_data_says_so(psi):
    psi.state["data"] = {"id": URL, "lighthouseResult": {"categories": {}, "audits": {}}}
    result = await server_module.run_pagespeed(credentials=CREDS, url=URL)
    assert result["field_data"] == {"page": None, "site": None}
    assert result["scores"] == {"performance": None}
    field = await server_module.get_field_data(credentials=CREDS, url=URL)
    assert field["page"] is None and "no real-user data" in field["note"]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"url": ""}, "url is required"),
        ({"url": "example.com"}, "full http"),
        ({"url": "ftp://example.com/"}, "full http"),
        ({"url": "https://user:pw@example.com/"}, "username or password"),
        ({"url": "https://example.com/" + "a" * 3000}, "limit is 2048"),
        ({"url": URL, "strategy": "tablet"}, "strategy must be"),
        ({"url": URL, "categories": ["pwa"]}, "category must be"),
        ({"url": URL, "locale": "e n"}, "locale must be"),
    ],
)
async def test_bad_arguments_are_refused_without_a_request(psi, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.run_pagespeed(credentials=CREDS, **kwargs)
    assert not psi.calls


async def test_a_site_wide_fallback_is_flagged_not_passed_off_as_the_page(psi):
    psi.state["data"] = {
        **BODY,
        "loadingExperience": {**BODY["loadingExperience"], "origin_fallback": True},
    }
    result = await server_module.get_field_data(credentials=CREDS, url=URL)
    assert result["page"]["is_site_wide_fallback"] is True
    assert result["site"]["is_site_wide_fallback"] is False


async def test_a_page_lighthouse_could_not_load_is_an_error_not_an_empty_result(psi):
    runtime = {"code": "FAILED_DOCUMENT_REQUEST", "message": f"Could not load {KEY} page"}
    psi.state["data"] = {"id": URL, "lighthouseResult": {"runtimeError": runtime}}
    for call in (
        server_module.run_pagespeed,
        server_module.get_failed_audits,
        server_module.get_field_data,
    ):
        with pytest.raises(ValueError, match="could not test that page") as err:
            await call(credentials=CREDS, url=URL)
        assert KEY not in str(err.value)


# --- get_failed_audits ------------------------------------------------------


async def test_failed_audits_are_chosen_ranked_and_trimmed(psi):
    result = await server_module.get_failed_audits(credentials=CREDS, url=URL)
    ids = [a["id"] for a in result["audits"]]
    # biggest saving first; passing, informative and other-category audits are left out
    assert ids == ["render-blocking-resources", "unused-css-rules"]
    assert result["total_failed"] == 2
    first = result["audits"][0]
    assert first["score"] == 40 and first["savings_ms"] == 300 and first["savings_bytes"] is None
    assert len(first["description"]) == 300


async def test_max_audits_caps_the_list_but_not_the_count(psi):
    result = await server_module.get_failed_audits(credentials=CREDS, url=URL, max_audits=1)
    assert len(result["audits"]) == 1 and result["total_failed"] == 2


@pytest.mark.parametrize("bad", [0, -1, 51])
async def test_a_direct_call_with_a_bad_count_is_refused(psi, bad):
    with pytest.raises(ValueError, match="max_audits must be"):
        await server_module.get_failed_audits(credentials=CREDS, url=URL, max_audits=bad)
    assert not psi.calls


# --- errors -----------------------------------------------------------------


async def test_a_missing_key_is_a_clear_error(psi):
    with pytest.raises(ValueError, match="X-Pagespeed-Api-Key"):
        await server_module.run_pagespeed(credentials={}, url=URL)
    assert not psi.calls


async def test_a_quota_error_says_what_to_do(psi):
    psi.state.update(status=429, body={"error": {"message": "Quota exceeded"}})
    with pytest.raises(ValueError, match="answered 429.*quota is used up"):
        await server_module.run_pagespeed(credentials=CREDS, url=URL)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(psi):
    # Plain words around the key, so only an exact match can remove it.
    psi.state.update(status=400, body={"error": {"message": f"bad value {KEY} supplied"}})
    with pytest.raises(ValueError) as err:
        await server_module.run_pagespeed(credentials=CREDS, url=URL)
    assert KEY not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (httpx.ReadTimeout("slow"), "timed out"),
        (httpx.ConnectError("down"), "Could not reach"),
    ],
)
async def test_transport_failures_are_plain_errors(psi, raised, message):
    psi.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.run_pagespeed(credentials=CREDS, url=URL)


async def test_a_non_json_answer_is_a_plain_error(psi):
    psi.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.run_pagespeed(credentials=CREDS, url=URL)


# --- through the real server ------------------------------------------------


async def test_every_tool_is_read_only_and_says_it_is_slow():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {"run_pagespeed", "get_failed_audits", "get_field_data"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True
        assert "10 to 60 seconds" in tool.description


@pytest.fixture
def served(psi, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_google(psi, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("run_pagespeed", {"url": URL})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["scores"] == {"performance": 87}
    assert psi.calls[-1].headers["X-Goog-Api-Key"] == KEY


async def test_a_refusal_over_the_server_is_an_error_result(psi, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("run_pagespeed", {"url": "not a url"})
    assert result.is_error is True
    assert not psi.calls


async def test_no_headers_over_the_server_names_the_header(psi, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("run_pagespeed", {"url": URL})
    assert result.is_error is True
    assert "X-Pagespeed-Api-Key" in result.content[0].text
