"""No credentials and no network: OpenFEC is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.openfec.server")
api_module = importlib.import_module("connectors.openfec._api")

KEY = "xxxFakeOpenFecKeyForTests0123456789abcdef"
CREDS = {"openfec_api_key": KEY}
HEADERS = {"x-openfec-api-key": KEY}

CANDIDATE = {
    "candidate_id": "S2MA00170",
    "name": "WARREN, ELIZABETH",
    "party": "DEM",
    "party_full": "DEMOCRATIC PARTY",
    "office": "S",
    "office_full": "Senate",
    "state": "MA",
    "district": "00",
    "incumbent_challenge_full": "Incumbent",
    "candidate_status": "C",
    "cycles": [2024, 2026],
    "election_years": [2030],
    "address_street_1": "24 LINNAEAN ST.",
    "address_city": "CAMBRIDGE",
    "address_zip": "02138",
    "candidate_first_name": "ELIZABETH",
    "principal_committees": [
        {"committee_id": "C00500843", "name": "WARREN FOR SENATE", "treasurer_name": "X, Y"}
    ],
}
COMMITTEE = {
    "committee_id": "C00401224",
    "name": "ACTBLUE",
    "committee_type": "V",
    "committee_type_full": "Hybrid PAC",
    "designation": "U",
    "state": "MA",
    "cycles": [2026],
    "candidate_ids": ["S2MA00170"],
    "treasurer_name": "GILMER, GEORGE",
    "treasurer_phone": "6175177600",
    "custodian_name_full": "GILMER, GEORGE",
    "custodian_phone": "6175177600",
    "email": "TREASURER@ACTBLUE.COM",
    "street_1": "PO BOX 962017",
    "designated_agent_name": "AGENT",
    "website": "HTTPS://SECURE.ACTBLUE.COM/",
}


def page(rows, count=None, pages=1, number=1, per_page=20):
    return {
        "api_version": "1.0",
        "pagination": {
            "count": len(rows) if count is None else count,
            "page": number,
            "pages": pages,
            "per_page": per_page,
            "is_count_exact": True,
        },
        "results": rows,
    }


@pytest.fixture
def fec(monkeypatch):
    """Answer OpenFEC; record what was asked. `state` switches behaviour."""
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"message": "boom"}},
        "headers": {},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.open.fec.gov" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["X-Api-Key"] == KEY
        assert request.headers["Accept"] == "application/json"
        assert "api_key" not in request.url.params
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"], headers=state["headers"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        if state["data"] is not None:
            return httpx.Response(200, json=state["data"])
        return httpx.Response(200, json=page([CANDIDATE]))

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _params(call: httpx.Request) -> dict:
    return dict(call.url.params)


async def test_the_key_is_a_header_and_never_in_the_url(fec):
    await server_module.search_candidates(credentials=CREDS)
    assert KEY not in str(fec.calls[-1].url)


@pytest.mark.parametrize("creds", [None, {}, {"openfec_api_key": " "}])
async def test_a_missing_key_names_the_header(fec, creds):
    with pytest.raises(ValueError, match="X-Openfec-Api-Key"):
        await server_module.search_candidates(credentials=creds)
    assert not fec.calls


@pytest.mark.parametrize("key", ["kéy", "a b", "a\x00b"])
async def test_an_unsafe_key_is_a_plain_error(fec, key):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.search_candidates(credentials={"openfec_api_key": key})
    assert not fec.calls


@pytest.mark.parametrize(
    "bad",
    ["", "x", "S2MA0017", "S2MA001700", "../S2MA00170", "S2MA00170/x", "X2MA00170", "S2MA0017?"],
)
async def test_a_bad_candidate_id_is_refused_without_a_request(fec, bad):
    with pytest.raises(ValueError, match="candidate_id must be"):
        await server_module.get_candidate(credentials=CREDS, candidate_id=bad)
    assert not fec.calls


@pytest.mark.parametrize(
    "bad", ["", "C0040122", "C004012245", "D00401224", "C00401224/x", "../C00401224"]
)
async def test_a_bad_committee_id_is_refused_without_a_request(fec, bad):
    with pytest.raises(ValueError, match="committee_id must be"):
        await server_module.get_committee(credentials=CREDS, committee_id=bad)
    assert not fec.calls


async def test_ids_are_uppercased_and_trimmed_before_use(fec):
    fec.state["data"] = page([COMMITTEE])
    await server_module.get_committee(credentials=CREDS, committee_id=" c00401224 ")
    assert fec.calls[-1].url.path == "/v1/committee/C00401224/"
    fec.state["data"] = page([CANDIDATE])
    await server_module.get_candidate(credentials=CREDS, candidate_id="s2ma00170\n")
    assert fec.calls[-1].url.path == "/v1/candidate/S2MA00170/"


@pytest.mark.parametrize(
    "kw",
    [
        {"page": 0},
        {"page": 10001},
        {"page": True},
        {"per_page": 0},
        {"per_page": 101},
        {"per_page": True},
    ],
)
async def test_paging_is_bounded(fec, kw):
    with pytest.raises(ValueError, match="(page|per_page) must be"):
        await server_module.search_candidates(credentials=CREDS, **kw)
    assert not fec.calls


async def test_the_paging_edges_are_accepted(fec):
    await server_module.search_candidates(credentials=CREDS, page=10000, per_page=100)
    assert _params(fec.calls[-1])["page"] == "10000"
    assert _params(fec.calls[-1])["per_page"] == "100"


@pytest.mark.parametrize("cycle", [2025, 1978, 2102, 0, True, -2024])
async def test_a_cycle_must_be_an_even_year_in_range(fec, cycle):
    with pytest.raises(ValueError, match="cycle must be"):
        await server_module.search_candidates(credentials=CREDS, cycle=cycle)
    assert not fec.calls


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"state": "Mass"}, "state must"),
        ({"state": "M1"}, "state must"),
        ({"party": "DE"}, "party must"),
        ({"party": "DEMO"}, "party must"),
        ({"district": "7"}, "district must"),
        ({"district": "007"}, "district must"),
        ({"office": "X"}, "office must"),
        ({"office": "HS"}, "office must"),
        ({"candidate_status": "Z"}, "candidate_status must"),
        ({"incumbent_challenge": "X"}, "incumbent_challenge must"),
        ({"name": "x" * 101}, "name is 101 characters"),
        ({"name": "a\x00b"}, "control characters"),
        ({"election_year": 1900}, "election_year must"),
    ],
)
async def test_bad_filters_are_refused_without_a_request(fec, kw, message):
    with pytest.raises(ValueError, match=message):
        await server_module.search_candidates(credentials=CREDS, **kw)
    assert not fec.calls


async def test_candidate_search_sends_the_right_query(fec):
    await server_module.search_candidates(
        credentials=CREDS,
        name=" warren ",
        office="s",
        state="ma",
        district="00",
        party="dem",
        election_year=2030,
        cycle=2026,
        candidate_status="C",
        incumbent_challenge="I",
        has_raised_funds=True,
        page=2,
        per_page=5,
    )
    call = fec.calls[-1]
    assert call.url.path == "/v1/candidates/search/"
    assert _params(call) == {
        "q": "warren",
        "office": "S",
        "state": "MA",
        "district": "00",
        "party": "DEM",
        "election_year": "2030",
        "cycle": "2026",
        "candidate_status": "C",
        "incumbent_challenge": "I",
        "has_raised_funds": "true",
        "page": "2",
        "per_page": "5",
    }


async def test_a_false_flag_is_sent_as_false_not_dropped(fec):
    await server_module.search_candidates(credentials=CREDS, has_raised_funds=False)
    assert _params(fec.calls[-1])["has_raised_funds"] == "false"


async def test_a_candidate_has_no_home_address_and_keeps_its_committees(fec):
    got = await server_module.search_candidates(credentials=CREDS)
    row = got["results"][0]
    assert row["candidate_id"] == "S2MA00170" and row["cycles"] == [2024, 2026]
    assert not {"address_street_1", "address_city", "address_zip", "candidate_first_name"} & set(
        row
    )
    assert row["principal_committees"] == [
        {
            "committee_id": "C00500843",
            "name": "WARREN FOR SENATE",
            "designation_full": None,
            "committee_type_full": None,
        }
    ]


async def test_get_candidate_returns_one_record(fec):
    got = await server_module.get_candidate(credentials=CREDS, candidate_id="S2MA00170")
    assert got["name"] == "WARREN, ELIZABETH" and "address_street_1" not in got
    assert _params(fec.calls[-1]) == {"per_page": "1"}


async def test_an_unknown_candidate_or_committee_is_a_plain_error(fec):
    fec.state["data"] = page([])
    with pytest.raises(ValueError, match="no candidate"):
        await server_module.get_candidate(credentials=CREDS, candidate_id="S2MA00170")
    with pytest.raises(ValueError, match="no committee"):
        await server_module.get_committee(credentials=CREDS, committee_id="C00401224")


async def test_a_committee_has_no_people_or_contact_details(fec):
    fec.state["data"] = page([COMMITTEE])
    got = await server_module.get_committee(credentials=CREDS, committee_id="C00401224")
    assert got["name"] == "ACTBLUE" and got["candidate_ids"] == ["S2MA00170"]
    leaked = {
        "treasurer_name",
        "treasurer_phone",
        "custodian_name_full",
        "custodian_phone",
        "email",
        "street_1",
        "designated_agent_name",
        "website",
    }
    assert not leaked & set(got)


async def test_committee_search_sends_filters_and_validates(fec):
    fec.state["data"] = page([COMMITTEE])
    await server_module.search_committees(
        credentials=CREDS,
        name="actblue",
        committee_type="v",
        designation="u",
        organization_type="c",
        state="ma",
        party="dem",
        cycle=2026,
        candidate_id="s2ma00170",
        filing_frequency="m",
    )
    call = fec.calls[-1]
    assert call.url.path == "/v1/committees/"
    assert _params(call) == {
        "q": "actblue",
        "committee_type": "V",
        "designation": "U",
        "organization_type": "C",
        "state": "MA",
        "party": "DEM",
        "cycle": "2026",
        "candidate_id": "S2MA00170",
        "filing_frequency": "M",
        "page": "1",
        "per_page": "20",
    }


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"designation": "Z"}, "designation must"),
        ({"filing_frequency": "ZZ"}, "filing_frequency must"),
        ({"committee_type": "VV"}, "committee_type must"),
        ({"candidate_id": "bad"}, "candidate_id must"),
    ],
)
async def test_bad_committee_filters_are_refused(fec, kw, message):
    with pytest.raises(ValueError, match=message):
        await server_module.search_committees(credentials=CREDS, **kw)
    assert not fec.calls


async def test_a_treasurer_name_cannot_be_searched(fec):
    with pytest.raises(TypeError):
        await server_module.search_committees(credentials=CREDS, treasurer_name="x")


async def test_candidate_and_committee_totals_are_allowlisted(fec):
    totals = {
        "candidate_id": "S2MA00170",
        "cycle": 2024,
        "receipts": 9039537.78,
        "disbursements": 7914065.93,
        "last_beginning_image_number": "1",
        "secret": "no",
    }
    fec.state["data"] = page([totals])
    got = await server_module.get_candidate_totals(
        credentials=CREDS, candidate_id="S2MA00170", cycle=2024, election_full=False
    )
    assert fec.calls[-1].url.path == "/v1/candidate/S2MA00170/totals/"
    assert _params(fec.calls[-1])["election_full"] == "false"
    assert got["results"][0]["receipts"] == 9039537.78
    assert (
        "secret" not in got["results"][0] and "last_beginning_image_number" not in got["results"][0]
    )
    ctot = {
        "committee_id": "C00401224",
        "committee_name": "ACTBLUE",
        "receipts": 1.5,
        "treasurer_name": "GILMER, GEORGE",
        "secret": "no",
    }
    fec.state["data"] = page([ctot])
    got = await server_module.get_committee_totals(
        credentials=CREDS, committee_id="C00401224", cycle=2026
    )
    assert fec.calls[-1].url.path == "/v1/committee/C00401224/totals/"
    assert got["results"][0]["committee_name"] == "ACTBLUE"
    assert "treasurer_name" not in got["results"][0] and "secret" not in got["results"][0]


async def test_candidate_committees_path_and_filters(fec):
    fec.state["data"] = page([COMMITTEE])
    got = await server_module.list_candidate_committees(
        credentials=CREDS, candidate_id="S2MA00170", cycle=2026, designation="p"
    )
    assert fec.calls[-1].url.path == "/v1/candidate/S2MA00170/committees/"
    assert _params(fec.calls[-1])["designation"] == "P"
    assert "treasurer_name" not in got["results"][0]


async def test_reports_are_summary_only(fec):
    report = {
        "committee_id": "C00401224",
        "report_type": "30G",
        "report_year": 2026,
        "total_receipts_period": 266073152.28,
        "cash_on_hand_end_period": 79269821.08,
        "html_url": "https://docquery.fec.gov/x",
        "amendment_chain": [1, 2],
        "treasurer_name": "no",
        "candidate_contribution": 1,
    }
    fec.state["data"] = page([report])
    got = await server_module.list_committee_reports(
        credentials=CREDS, committee_id="C00401224", cycle=2026, year=2026, is_amended=False
    )
    row = got["results"][0]
    assert fec.calls[-1].url.path == "/v1/committee/C00401224/reports/"
    assert _params(fec.calls[-1])["is_amended"] == "false"
    assert row["total_receipts_period"] == 266073152.28
    assert not {"amendment_chain", "treasurer_name", "candidate_contribution"} & set(row)


async def test_filings_query_and_allowlist(fec):
    filing = {
        "committee_id": "C00401224",
        "form_type": "F3X",
        "total_receipts": 5.0,
        "treasurer_name": "no",
        "bank_depository_name": "no",
        "sub_id": "1",
    }
    fec.state["data"] = page([filing])
    got = await server_module.list_filings(
        credentials=CREDS,
        committee_id="c00401224",
        candidate_id="s2ma00170",
        cycle=2026,
        form_type="f3x",
        report_type="q1",
        report_year=2026,
        min_receipt_date="2026-01-01",
        max_receipt_date="2026-12-31",
        most_recent=True,
        filer_type="E-FILE",
    )
    assert _params(fec.calls[-1]) == {
        "committee_id": "C00401224",
        "candidate_id": "S2MA00170",
        "cycle": "2026",
        "form_type": "F3X",
        "report_type": "Q1",
        "report_year": "2026",
        "min_receipt_date": "2026-01-01",
        "max_receipt_date": "2026-12-31",
        "most_recent": "true",
        "filer_type": "e-file",
        "page": "1",
        "per_page": "20",
    }
    row = got["results"][0]
    assert row["total_receipts"] == 5.0
    assert not {"treasurer_name", "bank_depository_name", "sub_id"} & set(row)


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"min_receipt_date": "2026/01/01"}, "min_receipt_date must"),
        ({"max_receipt_date": "01-01-2026"}, "max_receipt_date must"),
        ({"form_type": "F3X-LONG"}, "form_type must"),
        ({"report_type": "q 1"}, "report_type must"),
        ({"filer_type": "fax"}, "filer_type must"),
        ({"committee_id": "x"}, "committee_id must"),
        ({"report_year": 1900}, "report_year must"),
    ],
)
async def test_bad_filing_filters_are_refused(fec, kw, message):
    with pytest.raises(ValueError, match=message):
        await server_module.list_filings(credentials=CREDS, **kw)
    assert not fec.calls


async def test_election_candidates_need_a_cycle_and_a_known_office(fec):
    fec.state["data"] = page(
        [{"candidate_id": "S2MA00170", "candidate_name": "WARREN", "total_receipts": 1.0, "x": 1}]
    )
    got = await server_module.list_election_candidates(
        credentials=CREDS, cycle=2024, office="SENATE", state="ma", election_full=True
    )
    assert fec.calls[-1].url.path == "/v1/elections/"
    assert _params(fec.calls[-1]) == {
        "cycle": "2024",
        "office": "senate",
        "state": "MA",
        "election_full": "true",
        "page": "1",
        "per_page": "20",
    }
    assert "x" not in got["results"][0]
    for kw, message in [
        ({"office": "mayor"}, "office must"),
        ({"office": ""}, "office must"),
        ({"cycle": 2025}, "cycle must"),
    ]:
        args = {"cycle": 2024, "office": "house", **kw}
        with pytest.raises(ValueError, match=message):
            await server_module.list_election_candidates(credentials=CREDS, **args)


async def test_election_dates_query(fec):
    fec.state["data"] = page(
        [
            {
                "election_date": "2024-11-05",
                "election_state": "MA",
                "election_notes": "n" * 1000,
                "x": 1,
            }
        ]
    )
    got = await server_module.list_election_dates(
        credentials=CREDS,
        election_year=2024,
        state="ma",
        office_sought="s",
        min_election_date="2024-01-01",
        max_election_date="2024-12-31",
    )
    assert fec.calls[-1].url.path == "/v1/election-dates/"
    assert _params(fec.calls[-1])["election_state"] == "MA"
    assert _params(fec.calls[-1])["office_sought"] == "S"
    row = got["results"][0]
    assert "x" not in row and len(row["election_notes"]) < 1000


async def test_listing_reports_paging_and_has_more(fec):
    fec.state["data"] = page([CANDIDATE], count=127, pages=127, number=3, per_page=1)
    got = await server_module.search_candidates(credentials=CREDS, page=3, per_page=1)
    assert (got["total"], got["page"], got["pages"], got["per_page"]) == (127, 3, 127, 1)
    assert got["has_more"] is True and got["count"] == 1
    fec.state["data"] = page([CANDIDATE], count=1, pages=1, number=1)
    assert (await server_module.search_candidates(credentials=CREDS))["has_more"] is False


async def test_free_text_and_long_lists_are_cut(fec):
    row = {**CANDIDATE, "name": "N" * 2000, "cycles": list(range(2000, 2100, 2))}
    fec.state["data"] = page([row])
    got = (await server_module.search_candidates(credentials=CREDS))["results"][0]
    assert len(got["name"]) < 450 and got["name"].endswith("...")
    assert len(got["cycles"]) == 30


async def test_an_error_never_echoes_the_key_and_hints(fec):
    fec.state.update(
        status=403, body={"error": {"code": "API_KEY_INVALID", "message": f"bad {KEY}"}}
    )
    with pytest.raises(ValueError, match="403") as err:
        await server_module.search_candidates(credentials=CREDS)
    assert KEY not in str(err.value) and "X-Openfec-Api-Key" in str(err.value)


async def test_a_rate_limit_names_the_remedy(fec):
    fec.state.update(status=429, body={"error": {"code": "OVER_RATE_LIMIT", "message": "slow"}})
    with pytest.raises(ValueError, match="429.*Rate limited.*DEMO_KEY"):
        await server_module.search_candidates(credentials=CREDS)


async def test_a_redirect_is_reported_not_followed(fec):
    fec.state.update(
        status=302,
        body={"next": "https://example.invalid/steal"},
        headers={"Location": "https://example.invalid/x"},
    )
    with pytest.raises(ValueError, match="redirected"):
        await server_module.search_candidates(credentials=CREDS)
    assert len(fec.calls) == 1


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c")])
async def test_a_transport_failure_is_a_plain_error(fec, exc):
    fec.state["raise_"] = exc
    with pytest.raises(ValueError, match="(timed out|Could not reach)"):
        await server_module.search_candidates(credentials=CREDS)


async def test_bad_shapes_are_plain_errors(fec):
    fec.state["text"] = "<html>nope</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.search_candidates(credentials=CREDS)
    fec.state.update(text=None, data=["not", "an", "object"])
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.search_candidates(credentials=CREDS)
    fec.state["data"] = {"results": "nope", "pagination": "nope"}
    got = await server_module.search_candidates(credentials=CREDS)
    assert got["results"] == [] and got["has_more"] is False


EXPECTED = {
    "search_candidates",
    "get_candidate",
    "get_candidate_totals",
    "list_candidate_committees",
    "search_committees",
    "get_committee",
    "list_committee_reports",
    "get_committee_totals",
    "list_filings",
    "list_election_candidates",
    "list_election_dates",
}


async def test_every_tool_is_read_only_and_there_are_eleven():
    async with Client(server_module.server.mcp) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == EXPECTED and len(tools) == 11
    for tool in tools:
        a = tool.annotations
        assert a.read_only_hint is True and a.destructive_hint is False
        assert a.idempotent_hint is True and a.open_world_hint is True
    assert not any(
        "schedule" in t.name or "donor" in t.name or "contribution" in t.name for t in tools
    )


async def test_a_call_over_the_server_reaches_openfec(fec, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("search_candidates", {"name": "warren"})
    assert result.is_error is False, result.content[0].text
    assert _params(fec.calls[-1])["q"] == "warren"


async def test_no_headers_over_the_server_names_the_header(fec, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("search_candidates", {})
    assert result.is_error is True and "X-Openfec-Api-Key" in result.content[0].text
    assert not fec.calls


TOOL_CALLS = [
    ("search_candidates", {}, "/v1/candidates/search/"),
    ("get_candidate", {"candidate_id": "S2MA00170"}, "/v1/candidate/S2MA00170/"),
    ("get_candidate_totals", {"candidate_id": "S2MA00170"}, "/v1/candidate/S2MA00170/totals/"),
    (
        "list_candidate_committees",
        {"candidate_id": "S2MA00170"},
        "/v1/candidate/S2MA00170/committees/",
    ),
    ("search_committees", {}, "/v1/committees/"),
    ("get_committee", {"committee_id": "C00401224"}, "/v1/committee/C00401224/"),
    ("list_committee_reports", {"committee_id": "C00401224"}, "/v1/committee/C00401224/reports/"),
    ("get_committee_totals", {"committee_id": "C00401224"}, "/v1/committee/C00401224/totals/"),
    ("list_filings", {}, "/v1/filings/"),
    ("list_election_candidates", {"cycle": 2024, "office": "senate"}, "/v1/elections/"),
    ("list_election_dates", {}, "/v1/election-dates/"),
]


@pytest.mark.parametrize(("name", "kw", "path"), TOOL_CALLS)
async def test_each_tool_asks_its_own_endpoint(fec, name, kw, path):
    await getattr(server_module, name)(credentials=CREDS, **kw)
    assert fec.calls[-1].url.path == path


async def test_the_office_is_exactly_house_senate_or_president(fec):
    for office in ("house", "senate", "president"):
        await server_module.list_election_candidates(credentials=CREDS, cycle=2024, office=office)
        assert _params(fec.calls[-1])["office"] == office
    with pytest.raises(ValueError, match="office must be"):
        await server_module.list_election_candidates(
            credentials=CREDS, cycle=2024, office="presidential"
        )


async def test_report_and_filing_links_and_identifiers_survive(fec):
    row = {
        "committee_id": "C00401224",
        "html_url": "https://docquery.fec.gov/h",
        "pdf_url": "https://docquery.fec.gov/p",
        "csv_url": "https://docquery.fec.gov/c",
        "file_number": 1,
        "fec_file_id": "FEC-1",
    }
    fec.state["data"] = page([row])
    got = (await server_module.list_committee_reports(credentials=CREDS, committee_id="C00401224"))[
        "results"
    ][0]
    assert (
        got["html_url"].endswith("/h")
        and got["pdf_url"].endswith("/p")
        and got["fec_file_id"] == "FEC-1"
    )
    got = (await server_module.list_filings(credentials=CREDS))["results"][0]
    assert got["csv_url"].endswith("/c") and got["file_number"] == 1


async def test_an_approximate_count_pages_until_a_short_page(fec):
    rows = [CANDIDATE, CANDIDATE]
    body_ = page(rows, count=99999, pages=500, number=1, per_page=2)
    body_["pagination"]["is_count_exact"] = False
    fec.state["data"] = body_
    got = await server_module.search_candidates(credentials=CREDS, per_page=2)
    assert got["total_is_exact"] is False and got["has_more"] is True
    body_ = page([CANDIDATE], count=99999, pages=500, number=500, per_page=2)
    body_["pagination"]["is_count_exact"] = False
    fec.state["data"] = body_
    assert (await server_module.search_candidates(credentials=CREDS, per_page=2))[
        "has_more"
    ] is False


async def test_an_exact_count_pages_by_page_number(fec):
    fec.state["data"] = page([CANDIDATE], count=3, pages=3, number=1, per_page=1)
    got = await server_module.search_candidates(credentials=CREDS, per_page=1)
    assert got["total_is_exact"] is True and got["has_more"] is True


@pytest.mark.parametrize(
    "bad", ["2026-02-30", "2026-13-01", "２０２６-01-01", "2026-1-1", "20260101"]
)
async def test_an_impossible_or_non_ascii_date_is_refused(fec, bad):
    with pytest.raises(ValueError, match="min_receipt_date must be a real date"):
        await server_module.list_filings(credentials=CREDS, min_receipt_date=bad)
    assert not fec.calls


async def test_the_principal_committee_list_is_capped_and_cut_to_four_fields(fec):
    row = {
        **CANDIDATE,
        "principal_committees": [
            {
                "committee_id": f"C{i:08d}",
                "name": "n",
                "designation_full": "d",
                "committee_type_full": "t",
                "treasurer_name": "no",
                "designated_agent_name": "no",
            }
            for i in range(300)
        ],
    }
    fec.state["data"] = page([row])
    got = (await server_module.search_candidates(credentials=CREDS))["results"][0][
        "principal_committees"
    ]
    assert len(got) == 30 and set(got[0]) == {
        "committee_id",
        "name",
        "designation_full",
        "committee_type_full",
    }


async def test_a_404_and_a_filing_frequency_the_api_may_know_are_handled(fec):
    await server_module.search_committees(credentials=CREDS, filing_frequency="n")
    assert _params(fec.calls[-1])["filing_frequency"] == "N"
    fec.state.update(status=404, body={"error": {"message": "nope"}})
    with pytest.raises(ValueError, match="404.*Check the id"):
        await server_module.get_candidate(credentials=CREDS, candidate_id="S2MA00170")


async def test_get_candidate_does_not_promise_committees():
    async with Client(server_module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert "principal committees" not in tools["get_candidate"].description
    assert "list_candidate_committees" in tools["get_candidate"].description
