"""No credentials and no network: Companies House is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import base64
import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.companies_house.server")
api_module = importlib.import_module("connectors.companies_house._api")

KEY = "chFakeApiKeyForTests0123456789abcdef"
BASIC = base64.b64encode(f"{KEY}:".encode()).decode()
CREDS = {"companies_house_api_key": KEY}
HEADERS = {"x-companies-house-api-key": KEY}
NUM = "00000006"

ADDRESS = {"address_line_1": "1 Secret Street", "postal_code": "AB1 2CD", "locality": "Leeds"}
PROFILE = {
    "company_name": "ACME LTD",
    "company_number": NUM,
    "company_status": "active",
    "type": "ltd",
    "sic_codes": ["62020"],
    "registered_office_address": ADDRESS,
    "service_address": {"address_line_1": "do-not-return"},
    "previous_company_names": [{"name": "OLD LTD", "effective_from": "2001-01-01"}],
    "corporate_annotation": [{"type": "t", "description": "d" * 400}],
    "accounts": {
        "next_due": "2027-01-01",
        "overdue": False,
        "last_accounts": {"made_up_to": "2025-12-31", "type": "full"},
    },
    "confirmation_statement": {"next_due": "2027-02-01", "last_made_up_to": "2026-02-01"},
    "links": {"self": "/company/00000006"},
}
OFFICER = {
    "name": "SMITH, Ada",
    "officer_role": "director",
    "appointed_on": "2020-01-01",
    "nationality": "British",
    "occupation": "Engineer",
    "country_of_residence": "England",
    "address": {"address_line_1": "do-not-return"},
    "date_of_birth": {"month": 3, "year": 1980},
    "contact_details": {"contact_name": "do-not-return"},
    "identification": {"x": "do-not-return"},
    "links": {
        "self": "/company/00000006/appointments/APPT_ID-1",
        "officer": {"appointments": "/officers/OFFICER_ID-1/appointments"},
    },
}


def paged(items, **extra):
    return {"items": items, "items_per_page": 35, "start_index": 0, "total_results": 90, **extra}


@pytest.fixture
def ch(monkeypatch):
    """Answer Companies House; record what was asked. `state` switches behaviour."""
    calls: list[httpx.Request] = []
    state = {"status": None, "body": {"error": "boom"}, "raise_": None, "data": None, "text": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.company-information.service.gov.uk"
        assert request.url.scheme == "https" and request.method == "GET"
        assert request.headers["Authorization"] == f"Basic {BASIC}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/search/companies": paged(
                [
                    {
                        "title": "ACME LTD",
                        "company_number": NUM,
                        "company_status": "active",
                        "address_snippet": "Leeds",
                        "address": ADDRESS,
                        "kind": "x",
                    }
                ]
            ),
            "/search/officers": paged(
                [
                    {
                        "title": "SMITH, Ada",
                        "appointment_count": 3,
                        "description": "Total number of appointments 3 - Born October 1952",
                        "description_identifiers": ["appointment-count", "born-on"],
                        "date_of_birth": {"year": 1980},
                        "address": ADDRESS,
                        "links": {"self": "/officers/OFFICER_ID-1/appointments"},
                    }
                ]
            ),
            f"/company/{NUM}": PROFILE,
            f"/company/{NUM}/registered-office-address": ADDRESS,
            f"/company/{NUM}/officers": paged([OFFICER], active_count=2, resigned_count=1),
            "/officers/OFFICER_ID-1/appointments": paged(
                [
                    {
                        "appointed_to": {
                            "company_number": NUM,
                            "company_name": "ACME LTD",
                            "company_status": "active",
                        },
                        "officer_role": "director",
                        "name": "SMITH, Ada",
                        "address": ADDRESS,
                        "date_of_birth": {"year": 1980},
                    }
                ],
                name="SMITH, Ada",
                is_corporate_officer=False,
                date_of_birth={"year": 1980},
            ),
            f"/company/{NUM}/filing-history": {
                "items": [
                    {
                        "transaction_id": "TX_1",
                        "category": "accounts",
                        "type": "AA",
                        "date": "2026-01-01",
                        "description": "accounts",
                        "pages": 9,
                        "links": {"document_metadata": "https://evil.example/x"},
                    }
                ],
                "total_count": 40,
                "start_index": 0,
                "items_per_page": 25,
            },
            f"/company/{NUM}/charges": {
                "items": [
                    {
                        "id": "CH1",
                        "status": "outstanding",
                        "charge_number": 1,
                        "persons_entitled": [{"name": "A BANK"}],
                        "classification": [{"type": "nature-of-charge", "description": "x"}],
                        "particulars": [{"type": "short-particulars", "description": "all"}],
                        "links": {"self": "/x"},
                    }
                ],
                "total_count": 1,
                "satisfied_count": 0,
                "part_satisfied_count": 0,
            },
            f"/company/{NUM}/insolvency": {
                "status": ["in-administration"],
                "cases": [
                    {
                        "type": "administration-order",
                        "number": "1",
                        "dates": [{"type": "x", "date": "2026-01-01"}],
                        "notes": ["n"],
                        "practitioners": [
                            {
                                "name": "P ONE",
                                "role": "practitioner",
                                "appointed_on": "2026-01-02",
                                "address": {"address_line_1": "do-not-return"},
                            }
                        ],
                    }
                ],
            },
            f"/company/{NUM}/persons-with-significant-control": paged(
                [
                    {
                        "kind": "individual-person-with-significant-control",
                        "name": "Ada Smith",
                        "natures_of_control": ["ownership-of-shares-75-to-100-percent"],
                        "nationality": "British",
                        "date_of_birth": {"year": 1980},
                        "address": ADDRESS,
                        "notified_on": "2020-01-01",
                    },
                    {
                        "kind": "corporate-entity-person-with-significant-control",
                        "name": "PARENT LTD",
                        "natures_of_control": [],
                        "address": ADDRESS,
                        "identification": {
                            "registration_number": "123",
                            "place_registered": "UK",
                            "secret": "do-not-return",
                        },
                    },
                ],
                active_count=2,
            ),
        }
        data = state["data"] if state["data"] is not None else pages[request.url.path]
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


# --- the key is Basic auth, never in the URL -------------------------------------


async def test_the_key_is_basic_auth_and_never_in_the_url(ch):
    await server_module.search_companies(credentials=CREDS, q="acme")
    assert KEY not in str(ch.calls[-1].url) and BASIC not in str(ch.calls[-1].url)


@pytest.mark.parametrize(
    "creds", [None, {}, {"companies_house_api_key": " "}, {"companies_house_api_key": "a:b"}]
)
async def test_a_missing_or_unusable_key_names_the_header(ch, creds):
    with pytest.raises(ValueError, match="X-Companies-House-Api-Key"):
        await server_module.search_companies(credentials=creds, q="acme")
    assert not ch.calls


async def test_a_non_ascii_key_is_a_plain_error(ch):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.search_companies(credentials={"companies_house_api_key": "kéy"}, q="a")


# --- ids are checked before they reach a path ------------------------------------


@pytest.mark.parametrize(
    "bad", ["", "1234567", "123456789", "../x", "0000000/", "0000 006", "00000006\x00"]
)
async def test_a_bad_company_number_is_refused_without_a_request(ch, bad):
    with pytest.raises(ValueError, match="company_number must be"):
        await server_module.get_company(credentials=CREDS, company_number=bad)
    assert not ch.calls


async def test_company_numbers_are_uppercased_and_stripped(ch):
    ch.state["data"] = PROFILE
    await server_module.get_company(credentials=CREDS, company_number=" sc123456 ")
    assert ch.calls[-1].url.path == "/company/SC123456"


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "a?x=1", "a b", "x" * 101])
async def test_a_bad_officer_id_is_refused(ch, bad):
    with pytest.raises(ValueError, match="officer_id must be"):
        await server_module.get_officer_appointments(credentials=CREDS, officer_id=bad)
    assert not ch.calls


# --- paging and filters ----------------------------------------------------------


@pytest.mark.parametrize(("per", "start"), [(0, 0), (101, 0), (10, -1), (10, 100001), (True, 0)])
async def test_paging_is_bounded(ch, per, start):
    with pytest.raises(ValueError, match="must be"):
        await server_module.search_companies(
            credentials=CREDS, q="a", items_per_page=per, start_index=start
        )
    assert not ch.calls


async def test_the_edges_are_accepted(ch):
    await server_module.search_companies(
        credentials=CREDS, q="a", items_per_page=100, start_index=100000
    )
    assert _params(ch.calls[-1])["items_per_page"] == "100"


@pytest.mark.parametrize("bad", ["", "  ", "x" * 201, "a\x00b"])
async def test_a_bad_query_is_refused(ch, bad):
    with pytest.raises(ValueError):
        await server_module.search_companies(credentials=CREDS, q=bad)
    assert not ch.calls


async def test_restrictions_are_checked_word_by_word(ch):
    with pytest.raises(ValueError, match="restrictions must be one of"):
        await server_module.search_companies(credentials=CREDS, q="a", restrictions="evil")
    await server_module.search_companies(
        credentials=CREDS, q="a", restrictions="active-companies legally-equivalent-company-name"
    )
    assert (
        _params(ch.calls[-1])["restrictions"] == "active-companies legally-equivalent-company-name"
    )


async def test_search_companies_returns_an_allowlist_and_next_index(ch):
    result = await server_module.search_companies(credentials=CREDS, q="acme", items_per_page=1)
    assert result["items"][0]["company_number"] == NUM and "kind" not in result["items"][0]
    assert "1 Secret Street" not in repr(result)
    assert result["total"] == 90 and result["next_start_index"] == 1 and len(ch.calls) == 1


async def test_the_last_page_has_no_next_index(ch):
    ch.state["data"] = {"items": [{"title": "x"}], "total_results": 1}
    result = await server_module.search_companies(credentials=CREDS, q="a")
    assert "next_start_index" not in result


async def test_search_officers_gives_an_id_and_no_personal_details(ch):
    result = await server_module.search_officers(credentials=CREDS, q="smith")
    assert result["items"][0]["officer_id"] == "OFFICER_ID-1"
    assert "1980" not in repr(result) and "Secret" not in repr(result)


async def test_search_officers_drops_the_description_that_states_a_birth_date(ch):
    result = await server_module.search_officers(credentials=CREDS, q="smith")
    row = result["items"][0]
    assert set(row) == {"title", "appointment_count", "officer_id"}
    assert "Born" not in repr(result) and "1952" not in repr(result)


# --- company profile -------------------------------------------------------------


async def test_get_company_is_an_allowlist(ch):
    result = await server_module.get_company(credentials=CREDS, company_number=NUM)
    assert result["company_name"] == "ACME LTD" and result["sic_codes"] == ["62020"]
    assert result["registered_office"]["postal_code"] == "AB1 2CD"
    assert "do-not-return" not in repr(result) and "links" not in result
    assert result["accounts"]["last_made_up_to"] == "2025-12-31"
    assert result["annotations"][0]["description"].endswith("...")
    assert result["previous_names"][0]["name"] == "OLD LTD"


async def test_registered_office_address(ch):
    result = await server_module.get_registered_office_address(
        credentials=CREDS, company_number=NUM
    )
    assert result["locality"] == "Leeds"


# --- officers: no addresses, no dates of birth -----------------------------------


async def test_list_officers_leaves_out_personal_details_and_gives_ids(ch):
    result = await server_module.list_officers(credentials=CREDS, company_number=NUM)
    row = result["items"][0]
    assert row["name"] == "SMITH, Ada" and row["occupation"] == "Engineer"
    assert row["appointment_id"] == "APPT_ID-1" and row["officer_id"] == "OFFICER_ID-1"
    text = repr(result)
    assert "do-not-return" not in text and "1980" not in text and "Secret" not in text
    assert result["active_count"] == 2 and result["resigned_count"] == 1


async def test_register_type_turns_on_register_view(ch):
    await server_module.list_officers(
        credentials=CREDS, company_number=NUM, register_type="directors", order_by="surname"
    )
    sent = _params(ch.calls[-1])
    assert sent["register_view"] == "true" and sent["register_type"] == "directors"
    assert sent["order_by"] == "surname"
    await server_module.list_officers(credentials=CREDS, company_number=NUM)
    assert "register_view" not in _params(ch.calls[-1])


@pytest.mark.parametrize(("name", "value"), [("register_type", "owners"), ("order_by", "age")])
async def test_bad_officer_options_are_refused(ch, name, value):
    with pytest.raises(ValueError, match=f"{name} must be one of"):
        await server_module.list_officers(credentials=CREDS, company_number=NUM, **{name: value})
    assert not ch.calls


async def test_officer_appointments_have_companies_and_no_birth_date(ch):
    result = await server_module.get_officer_appointments(
        credentials=CREDS, officer_id="OFFICER_ID-1", filter="active"
    )
    assert result["items"][0]["company"]["company_number"] == NUM
    assert result["name"] == "SMITH, Ada" and "1980" not in repr(result)
    assert _params(ch.calls[-1])["filter"] == "active"


async def test_a_bad_appointment_filter_is_refused(ch):
    with pytest.raises(ValueError, match="filter must be one of: active"):
        await server_module.get_officer_appointments(
            credentials=CREDS, officer_id="OFFICER_ID-1", filter="all"
        )


# --- filings, charges, insolvency, PSC -------------------------------------------


async def test_filing_history_drops_document_links(ch):
    result = await server_module.list_filing_history(
        credentials=CREDS, company_number=NUM, category="accounts, officers"
    )
    assert result["items"][0]["transaction_id"] == "TX_1" and "evil.example" not in repr(result)
    assert _params(ch.calls[-1])["category"] == "accounts,officers"
    assert result["total"] == 40 and result["next_start_index"] == 1


@pytest.mark.parametrize("bad", ["Accounts", "a b", "x" * 41, "a,,b", ",".join(["a"] * 16)])
async def test_a_bad_category_is_refused(ch, bad):
    with pytest.raises(ValueError, match="category must be"):
        await server_module.list_filing_history(credentials=CREDS, company_number=NUM, category=bad)
    assert not ch.calls


async def test_list_charges(ch):
    result = await server_module.list_charges(credentials=CREDS, company_number=NUM)
    row = result["items"][0]
    assert row["status"] == "outstanding" and row["persons_entitled"] == ["A BANK"]
    assert row["particulars"][0]["description"] == "all" and "links" not in row
    assert result["satisfied_count"] == 0


async def test_get_insolvency_leaves_out_practitioner_addresses(ch):
    result = await server_module.get_insolvency(credentials=CREDS, company_number=NUM)
    case = result["cases"][0]
    assert case["practitioners"][0]["name"] == "P ONE" and "do-not-return" not in repr(result)
    assert result["status"] == ["in-administration"] and case["dates"][0]["date"] == "2026-01-01"


async def test_psc_individuals_have_no_address_or_birth_date_but_entities_do_have_details(ch):
    result = await server_module.list_persons_with_significant_control(
        credentials=CREDS, company_number=NUM
    )
    person, entity = result["items"]
    assert person["name"] == "Ada Smith" and "1980" not in repr(person)
    assert "registered_office" not in person and "identification" not in person
    assert person["natures_of_control"] == ["ownership-of-shares-75-to-100-percent"]
    assert entity["identification"]["registration_number"] == "123"
    assert "secret" not in entity["identification"] and entity["registered_office"] is not None
    assert result["active_count"] == 2


# --- errors ----------------------------------------------------------------------


async def test_an_error_never_echoes_the_key_or_its_basic_form(ch):
    ch.state["status"] = 401
    ch.state["body"] = {"error": f"bad {KEY} and {BASIC}"}
    with pytest.raises(ValueError) as caught:
        await server_module.search_companies(credentials=CREDS, q="a")
    message = str(caught.value)
    assert KEY not in message and BASIC not in message
    assert "401" in message and "X-Companies-House-Api-Key" in message


@pytest.mark.parametrize(("status", "hint"), [(404, "Nothing was found"), (429, "600 requests")])
async def test_error_hints(ch, status, hint):
    ch.state["status"] = status
    with pytest.raises(ValueError, match=hint):
        await server_module.get_company(credentials=CREDS, company_number=NUM)


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c")])
async def test_a_transport_failure_is_a_plain_error(ch, exc):
    ch.state["raise_"] = exc
    with pytest.raises(ValueError, match="Companies House"):
        await server_module.search_companies(credentials=CREDS, q="a")


async def test_bad_shapes_are_plain_errors(ch):
    ch.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.search_companies(credentials=CREDS, q="a")
    ch.state["text"] = None
    ch.state["data"] = [1]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.get_company(credentials=CREDS, company_number=NUM)


async def test_a_redirect_is_not_followed(ch):
    ch.state["status"] = 302
    with pytest.raises(ValueError, match="302"):
        await server_module.get_company(credentials=CREDS, company_number=NUM)
    assert len(ch.calls) == 1


# --- annotations and the real header path ----------------------------------------

EXPECTED = {
    "search_companies",
    "search_officers",
    "get_company",
    "get_registered_office_address",
    "list_officers",
    "get_officer_appointments",
    "list_filing_history",
    "list_charges",
    "get_insolvency",
    "list_persons_with_significant_control",
}


async def test_every_tool_is_read_only_and_there_are_ten():
    async with Client(server_module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED
    for tool in tools.values():
        a = tool.annotations
        assert a.read_only_hint is True and a.destructive_hint is False
        assert a.idempotent_hint is True and a.open_world_hint is True


@pytest.fixture
def served(ch, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_companies_house(ch, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_company", {"company_number": NUM})
        bad = await client.call_tool("get_company", {"company_number": "../x"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["company_name"] == "ACME LTD"
    assert bad.is_error is True and len(ch.calls) == 1


async def test_no_headers_over_the_server_names_the_header(ch, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("search_companies", {"q": "a"})
    assert result.is_error is True and "X-Companies-House-Api-Key" in result.content[0].text


# --- review fixes -------------------------------------------------------------------


async def test_a_charge_whose_lists_arrive_as_single_objects_is_still_read(ch):
    """Companies House's own services have sent one object where the swagger says an array."""
    ch.state["data"] = {
        "items": [
            {
                "id": "CH1",
                "classification": {"type": "nature-of-charge", "description": "mortgage"},
                "particulars": {"type": "short-particulars", "description": "all property"},
                "persons_entitled": {"name": "A BANK"},
            }
        ],
        "total_count": 1,
    }
    row = (await server_module.list_charges(credentials=CREDS, company_number=NUM))["items"][0]
    assert row["classification"] == [{"type": "nature-of-charge", "description": "mortgage"}]
    assert row["particulars"][0]["description"] == "all property"
    assert row["persons_entitled"] == ["A BANK"]


@pytest.mark.parametrize(
    "call",
    [
        "get_registered_office_address",
        "list_officers",
        "list_filing_history",
        "list_charges",
        "get_insolvency",
        "list_persons_with_significant_control",
    ],
)
async def test_every_company_tool_refuses_a_bad_company_number(ch, call):
    with pytest.raises(ValueError, match="company_number must be"):
        await getattr(server_module, call)(credentials=CREDS, company_number="../x")
    assert not ch.calls


async def test_ids_in_links_must_be_plain_ids(ch):
    bad = {
        **OFFICER,
        "links": {
            "self": "/company/x/appointments/../../etc",
            "officer": {"appointments": "/officers/a b/appointments"},
        },
    }
    ch.state["data"] = paged([bad])
    row = (await server_module.list_officers(credentials=CREDS, company_number=NUM))["items"][0]
    assert row["appointment_id"] is None and row["officer_id"] is None


async def test_charges_and_psc_send_their_paging(ch):
    await server_module.list_charges(
        credentials=CREDS, company_number=NUM, items_per_page=7, start_index=14
    )
    assert _params(ch.calls[-1]) == {"items_per_page": "7", "start_index": "14"}
    await server_module.list_persons_with_significant_control(
        credentials=CREDS, company_number=NUM, items_per_page=9, start_index=18
    )
    assert _params(ch.calls[-1]) == {"items_per_page": "9", "start_index": "18"}


async def test_next_start_index_is_exact(ch):
    ch.state["data"] = {"items": [{"title": "a"}, {"title": "b"}], "total_results": 4}
    mid = await server_module.search_companies(credentials=CREDS, q="a", start_index=0)
    assert mid["next_start_index"] == 2
    ch.state["data"] = {"items": [{"title": "a"}, {"title": "b"}], "total_results": 2}
    end = await server_module.search_companies(credentials=CREDS, q="a", start_index=0)
    assert "next_start_index" not in end


async def test_lists_inside_a_record_are_bounded(ch):
    many = {
        **PROFILE,
        "sic_codes": [str(i) for i in range(80)],
        "previous_company_names": [{"name": str(i)} for i in range(80)],
    }
    ch.state["data"] = many
    result = await server_module.get_company(credentials=CREDS, company_number=NUM)
    assert len(result["sic_codes"]) == 50 and len(result["previous_names"]) == 50


async def test_a_redirect_with_a_location_is_not_followed(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(ValueError, match="redirected"):
        await server_module.get_company(credentials=CREDS, company_number=NUM)
    assert seen == ["api.company-information.service.gov.uk"]
