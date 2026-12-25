"""No credentials and no network: Recruitee is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.recruitee.server")
api_module = importlib.import_module("connectors.recruitee._api")

TOKEN = "recruiteeFakeTokenForTests0123456789"
CREDS = {"recruitee_api_token": TOKEN}
HEADERS = {"x-recruitee-api-token": TOKEN}
CO = "3096"

OFFER = {
    "id": 77,
    "title": "Engineer",
    "slug": "engineer",
    "status": "published",
    "kind": "job",
    "department": "R&D",
    "department_id": 5,
    "candidates_count": 12,
    "qualified_candidates_count": 8,
    "disqualified_candidates_count": 3,
    "hired_candidates_count": 1,
    "created_at": "2026-01-01T00:00:00Z",
    "published_at": "2026-01-02T00:00:00Z",
    "closed_at": None,
    "careers_url": "https://acme.recruitee.com/o/engineer",
    "hiring_manager_id": 9,
    "pipeline_template": {
        "stages": [
            {"id": 1, "name": "Applied", "category": "applied", "placements_count": 5, "x": 1},
            {"id": 2, "name": "Interview", "category": "interview", "placements_count": 2},
        ]
    },
}
HIT = {
    "id": 501,
    "name": "Ada Lovelace",
    "emails": ["ada@example.com"],
    "phones": ["+100000"],
    "tags": ["python"],
    "source": "career_site",
    "rating": 4.5,
    "created_at": "2026-02-01T00:00:00Z",
    "last_activity_at": "2026-02-02T00:00:00Z",
    "admin_id": 9,
    "placements": [
        {
            "id": 1,
            "disqualified": False,
            "disqualify_reason": None,
            "offer": {"id": 77, "title": "Engineer", "status": "published"},
            "stage": {"id": 1, "name": "Applied"},
        }
    ],
}


@pytest.fixture
def rec(monkeypatch):
    """Answer Recruitee; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is
    what it fails with, `raise_` makes the transport raise, `data` replaces the
    answer, `text` answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {"status": None, "body": {"error": "boom"}, "raise_": None, "data": None, "text": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.recruitee.com" and request.url.scheme == "https"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        path = request.url.path.removeprefix(f"/c/{CO}")
        pages = {
            "/offers": {"offers": [OFFER]},
            "/offers/77": {"offer": OFFER},
            "/departments": {
                "departments": [
                    {
                        "id": 5,
                        "name": "R&D",
                        "offers_count": 2,
                        "status": "active",
                        "grouped_translations": {},
                    }
                ]
            },
            "/search/new/candidates": {"aggregations": None, "hits": [HIT], "total": 95},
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


async def test_the_token_is_a_header_and_never_in_the_url(rec):
    await server_module.list_offers(credentials=CREDS, company=CO)
    request = rec.calls[-1]
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(request.url)
    assert request.url.path == f"/c/{CO}/offers"


@pytest.mark.parametrize(
    "bad",
    ["", "abc", "12/../13", "3096/admin", "evil.example.com", "3096?x=1", "1" * 13, "-1"],
)
async def test_a_company_id_that_is_not_digits_is_refused_without_a_request(rec, bad):
    for call in (server_module.list_offers, server_module.list_departments):
        with pytest.raises(ValueError, match="company_id must be"):
            await call(credentials=CREDS, company=bad)
    assert not rec.calls


# --- the tools -----------------------------------------------------------------


async def test_list_offers_shapes_the_jobs(rec):
    result = await server_module.list_offers(credentials=CREDS, company=CO)
    assert result["count"] == 1
    job = result["offers"][0]
    assert job["title"] == "Engineer" and job["candidates_count"] == 12
    assert job["department"] == "R&D" and "hiring_manager_id" not in job
    assert "pipeline_template" not in job


async def test_get_offer_lists_stages_in_order(rec):
    result = await server_module.get_offer(credentials=CREDS, company=CO, offer_id="77")
    assert [s["name"] for s in result["stages"]] == ["Applied", "Interview"]
    assert result["stages"][0] == {
        "id": 1,
        "name": "Applied",
        "category": "applied",
        "candidates": 5,
    }
    assert result["slug"] == "engineer"


@pytest.mark.parametrize("bad", ["", "abc", "1/2", "../x", "7 7"])
async def test_a_bad_offer_id_is_refused(rec, bad):
    with pytest.raises(ValueError, match="offer_id must be a number"):
        await server_module.get_offer(credentials=CREDS, company=CO, offer_id=bad)
    assert not rec.calls


async def test_list_departments(rec):
    result = await server_module.list_departments(credentials=CREDS, company=CO)
    assert result["departments"] == [
        {"id": 5, "name": "R&D", "status": "active", "offers_count": 2}
    ]


# --- search_candidates ---------------------------------------------------------


async def test_search_builds_the_documented_filters(rec):
    await server_module.search_candidates(
        credentials=CREDS, company=CO, query=" Smith ", status="qualified", limit=10, page=3
    )
    params = _params(rec.calls[-1])
    assert json.loads(params["filters_json"]) == [
        {"field": "all", "query": "Smith"},
        {"field": "status", "in": ["qualified"]},
    ]
    assert params["limit"] == "10" and params["page"] == "3"
    assert params["sort_by"] == "created_at_desc"


async def test_search_with_no_filters_sends_none(rec):
    await server_module.search_candidates(credentials=CREDS, company=CO)
    assert "filters_json" not in _params(rec.calls[-1])


async def test_a_query_is_data_not_json(rec):
    # Quotes and brackets in the text must not break out of the filter.
    nasty = '"}],"x":[{"field":"status'
    await server_module.search_candidates(credentials=CREDS, company=CO, query=nasty)
    filters = json.loads(_params(rec.calls[-1])["filters_json"])
    assert filters == [{"field": "all", "query": nasty}]


async def test_contacts_are_left_out_unless_asked_for(rec):
    plain = await server_module.search_candidates(credentials=CREDS, company=CO)
    row = plain["candidates"][0]
    assert "emails" not in row and "phones" not in row
    assert row["name"] == "Ada Lovelace" and row["tags"] == ["python"]
    assert row["placements"] == [
        {
            "offer_id": 77,
            "offer_title": "Engineer",
            "stage": "Applied",
            "disqualified": False,
            "disqualify_reason": None,
        }
    ]
    assert "admin_id" not in row
    full = await server_module.search_candidates(
        credentials=CREDS, company=CO, include_contacts=True
    )
    assert full["candidates"][0]["emails"] == ["ada@example.com"]
    assert full["candidates"][0]["phones"] == ["+100000"]


async def test_paging_uses_the_total(rec):
    first = await server_module.search_candidates(credentials=CREDS, company=CO, limit=30, page=1)
    assert first["total"] == 95 and first["next_page"] == 2
    last = await server_module.search_candidates(credentials=CREDS, company=CO, limit=30, page=4)
    assert "next_page" not in last
    rec.state["data"] = {"hits": [], "total": 0}
    empty = await server_module.search_candidates(credentials=CREDS, company=CO)
    assert empty["candidates"] == [] and "next_page" not in empty


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"status": "hired"}, "status must be one of"),
        ({"sort_by": "name_asc"}, "sort_by must be one of"),
        ({"sort_by": "created_at"}, "sort_by must be one of"),
        ({"sort_by": "created_at_sideways"}, "sort_by must be one of"),
        ({"query": "x" * 201}, "limit is 200"),
        ({"limit": 0}, "limit must be"),
        ({"limit": 101}, "limit must be"),
        ({"limit": True}, "limit must be"),
        ({"page": 0}, "page must be"),
        ({"page": 10001}, "page must be"),
    ],
)
async def test_bad_search_arguments_are_refused_without_a_request(rec, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.search_candidates(credentials=CREDS, company=CO, **kwargs)
    assert not rec.calls


async def test_long_names_are_cut_short(rec):
    rec.state["data"] = {"hits": [{"id": 1, "name": "x" * 5000}], "total": 1}
    result = await server_module.search_candidates(credentials=CREDS, company=CO)
    name = result["candidates"][0]["name"]
    assert len(name) < 600 and name.endswith("...")


# --- errors --------------------------------------------------------------------


async def test_a_missing_token_is_a_clear_error(rec):
    with pytest.raises(ValueError, match="X-Recruitee-Api-Token"):
        await server_module.list_offers(credentials={}, company=CO)
    assert not rec.calls


@pytest.mark.parametrize(
    ("status", "hint"),
    [
        (401, "belongs to this company_id"),
        (403, "permission"),
        (404, "Check company_id"),
        (429, "1,000 a minute"),
    ],
)
async def test_errors_say_what_to_do(rec, status, hint):
    rec.state.update(status=status, body={"error": "nope"})
    with pytest.raises(ValueError, match=f"answered {status}.*{hint}"):
        await server_module.list_offers(credentials=CREDS, company=CO)


async def test_the_token_is_scrubbed_from_an_error_whatever_surrounds_it(rec):
    # Plain words around the token, so only an exact match can remove it.
    rec.state.update(status=400, body={"error": f"bad value {TOKEN} supplied"})
    with pytest.raises(ValueError) as err:
        await server_module.list_offers(credentials=CREDS, company=CO)
    assert TOKEN not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(rec, raised, message):
    rec.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_offers(credentials=CREDS, company=CO)


async def test_a_non_json_answer_is_a_plain_error(rec):
    rec.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_offers(credentials=CREDS, company=CO)


async def test_odd_shapes_do_not_crash(rec):
    rec.state["data"] = ["unexpected"]
    assert (await server_module.list_offers(credentials=CREDS, company=CO))["offers"] == []
    assert (await server_module.list_departments(credentials=CREDS, company=CO))["count"] == 0
    assert (await server_module.search_candidates(credentials=CREDS, company=CO))["count"] == 0
    assert (await server_module.get_offer(credentials=CREDS, company=CO, offer_id="1"))[
        "stages"
    ] == []


# --- over the real server ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {"list_offers", "get_offer", "list_departments", "search_candidates"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(rec, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_recruitee(rec, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_offers", {"company": CO})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["count"] == 1
    assert rec.calls[-1].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_a_refusal_over_the_server_is_an_error_result(rec, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_offers", {"company": "not-a-number"})
    assert result.is_error is True
    assert not rec.calls


async def test_no_headers_over_the_server_names_the_header(rec, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_offers", {"company": CO})
    assert result.is_error is True
    assert "X-Recruitee-Api-Token" in result.content[0].text
