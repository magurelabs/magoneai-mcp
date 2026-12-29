"""No credentials and no network: openFDA is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.openfda.server")
api_module = importlib.import_module("connectors.openfda._api")

KEY = "xxxFakeOpenFdaKeyForTests0123456789abcdef"
CREDS = {"openfda_api_key": KEY}
HEADERS = {"x-openfda-api-key": KEY}

TOOL_PATHS = {
    "search_drug_labels": "/drug/label.json",
    "search_drug_ndc": "/drug/ndc.json",
    "search_drug_approvals": "/drug/drugsfda.json",
    "search_drug_shortages": "/drug/shortages.json",
    "search_drug_recalls": "/drug/enforcement.json",
    "search_food_recalls": "/food/enforcement.json",
    "search_device_recalls": "/device/enforcement.json",
    "search_device_510k": "/device/510k.json",
    "search_device_pma": "/device/pma.json",
    "search_device_classifications": "/device/classification.json",
}

RECALL = {
    "recall_number": "D-321-2016",
    "event_id": "72241",
    "status": "Terminated",
    "classification": "Class II",
    "recalling_firm": "Kalman Health & Wellness, Inc.",
    "city": "Peoria",
    "state": "IL",
    "country": "United States",
    "product_type": "Drugs",
    "product_description": "Progesterone 100 mg/mL",
    "reason_for_recall": "Lack of Assurance of Sterility",
    "report_date": "20151125",
    "address_1": "4625 N University St",
    "postal_code": "61614-5828",
    "additional_info_contact": "Mr. Someone 555-0100",
    "openfda": {"brand_name": ["x"]},
}


def body(rows, total=None, skip=0, limit=10):
    return {
        "meta": {
            "disclaimer": "d",
            "last_updated": "2026-12-16",
            "results": {
                "skip": skip,
                "limit": limit,
                "total": len(rows) if total is None else total,
            },
        },
        "results": rows,
    }


@pytest.fixture
def fda(monkeypatch):
    """Answer openFDA; record what was asked. `state` switches behaviour."""
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"code": "X", "message": "boom"}},
        "headers": {},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.fda.gov" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Accept"] == "application/json"
        assert "api_key" not in request.url.params
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"], headers=state["headers"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        if state["data"] is not None:
            return httpx.Response(200, json=state["data"])
        return httpx.Response(200, json=body([RECALL]))

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _params(call: httpx.Request) -> dict:
    return dict(call.url.params)


async def test_a_key_is_optional_and_not_sent_when_absent(fda):
    for creds in (None, {}, {"openfda_api_key": "  "}):
        await server_module.search_drug_recalls(credentials=creds)
        assert "X-Api-Key" not in fda.calls[-1].headers


async def test_a_key_is_sent_as_a_header_and_never_in_the_url(fda):
    await server_module.search_drug_recalls(credentials=CREDS)
    assert fda.calls[-1].headers["X-Api-Key"] == KEY
    assert KEY not in str(fda.calls[-1].url)


@pytest.mark.parametrize("key", ["kéy", "a b", "a\x00b"])
async def test_an_unsafe_key_is_a_plain_error(fda, key):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.search_drug_recalls(credentials={"openfda_api_key": key})
    assert not fda.calls


@pytest.mark.parametrize("name", sorted(TOOL_PATHS))
async def test_each_tool_asks_its_own_dataset(fda, name):
    await getattr(server_module, name)(
        credentials=CREDS, search='a:"b"', sort="x:asc", limit=5, skip=10
    )
    call = fda.calls[-1]
    assert call.url.path == TOOL_PATHS[name]
    assert _params(call) == {"search": 'a:"b"', "sort": "x:asc", "limit": "5", "skip": "10"}


async def test_the_defaults_are_a_page_of_ten_from_the_start(fda):
    await server_module.search_drug_recalls(credentials=CREDS)
    assert _params(fda.calls[-1]) == {"limit": "10", "skip": "0"}


@pytest.mark.parametrize(
    "kw",
    [{"limit": 0}, {"limit": 101}, {"limit": True}, {"skip": -1}, {"skip": 25001}, {"skip": True}],
)
async def test_limit_and_skip_are_bounded(fda, kw):
    with pytest.raises(ValueError, match="(limit|skip) must be"):
        await server_module.search_drug_labels(credentials=CREDS, **kw)
    assert not fda.calls


async def test_the_bounds_are_accepted(fda):
    await server_module.search_drug_recalls(credentials=CREDS, limit=100, skip=25000)
    assert _params(fda.calls[-1])["skip"] == "25000"


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"search": "x" * 301}, "search is 301 characters"),
        ({"search": "a\nb"}, "control characters"),
        ({"search": "a\x00b"}, "control characters"),
        ({"sort": "report_date"}, "sort must"),
        ({"sort": "report_date:up"}, "sort must"),
        ({"sort": "a b:asc"}, "sort must"),
        ({"sort": "a:asc&limit=1000"}, "sort must"),
    ],
)
async def test_bad_search_and_sort_are_refused_without_a_request(fda, kw, message):
    with pytest.raises(ValueError, match=message):
        await server_module.search_drug_labels(credentials=CREDS, **kw)
    assert not fda.calls


async def test_a_search_cannot_smuggle_a_second_parameter(fda):
    await server_module.search_drug_labels(credentials=CREDS, search="a&limit=1000&api_key=zz")
    assert _params(fda.calls[-1])["search"] == "a&limit=1000&api_key=zz"
    assert _params(fda.calls[-1])["limit"] == "5" and "api_key" not in _params(fda.calls[-1])


async def test_a_search_with_no_matches_is_an_empty_page(fda):
    fda.state.update(
        status=404, body={"error": {"code": "NOT_FOUND", "message": "No matches found!"}}
    )
    got = await server_module.search_drug_labels(credentials=CREDS, search="zzz")
    assert got["results"] == [] and got["total"] == 0 and got["has_more"] is False
    assert got["note"] == "No matches found!"


async def test_another_404_is_still_an_error(fda):
    fda.state.update(status=404, body={"error": {"code": "SOMETHING_ELSE", "message": "gone"}})
    with pytest.raises(ValueError, match="404"):
        await server_module.search_drug_labels(credentials=CREDS)
    fda.state.update(status=404, body="plain")
    with pytest.raises(ValueError, match="404"):
        await server_module.search_drug_labels(credentials=CREDS)


async def test_paging_points_at_the_next_skip(fda):
    fda.state["data"] = body([RECALL], total=57, skip=10)
    got = await server_module.search_drug_recalls(credentials=CREDS, limit=1, skip=10)
    assert got["total"] == 57 and got["skip"] == 10 and got["has_more"] is True
    assert got["next_skip"] == 11 and got["last_updated"] == "2026-12-16"
    fda.state["data"] = body([RECALL], total=11, skip=10)
    last = await server_module.search_drug_recalls(credentials=CREDS, limit=1, skip=10)
    assert last["has_more"] is False and last["next_skip"] is None


async def test_paging_past_the_openfda_limit_says_so(fda):
    fda.state["data"] = body([RECALL], total=90000, skip=25000)
    got = await server_module.search_drug_recalls(credentials=CREDS, limit=1, skip=25000)
    assert got["has_more"] is False and got["next_skip"] is None and "25,000" in got["note"]


async def test_the_disclaimer_travels_with_every_page(fda):
    got = await server_module.search_drug_recalls(credentials=CREDS)
    assert "not validated" in got["disclaimer"]


async def test_recalls_keep_the_firm_and_drop_addresses_and_contacts(fda):
    got = (await server_module.search_drug_recalls(credentials=CREDS))["results"][0]
    assert got["recalling_firm"] == "Kalman Health & Wellness, Inc." and got["city"] == "Peoria"
    assert not {"address_1", "postal_code", "additional_info_contact", "openfda"} & set(got)


async def test_a_510k_has_no_contact_person_or_street(fda):
    row = {
        "k_number": "K1",
        "device_name": "d",
        "applicant": "A",
        "contact": "JEANNE PIERSON",
        "address_1": "2350 S. Pullman Ave.",
        "zip_code": "92705",
        "city": "Santa Ana",
        "state": "CA",
    }
    fda.state["data"] = body([row])
    got = (await server_module.search_device_510k(credentials=CREDS))["results"][0]
    assert got["k_number"] == "K1" and got["city"] == "Santa Ana"
    assert not {"contact", "address_1", "zip_code"} & set(got)


async def test_pma_and_classification_are_allowlisted(fda):
    fda.state["data"] = body(
        [
            {
                "pma_number": "P1",
                "applicant": "A",
                "street_1": "no",
                "zip": "no",
                "ao_statement": "s" * 1000,
            }
        ]
    )
    pma = (await server_module.search_device_pma(credentials=CREDS))["results"][0]
    assert pma["pma_number"] == "P1" and not {"street_1", "zip"} & set(pma)
    assert pma["ao_statement"].endswith("...") and len(pma["ao_statement"]) < 450
    fda.state["data"] = body(
        [{"product_code": "MIJ", "device_class": "1", "openfda": {"a": 1}, "extra": 1}]
    )
    cls = (await server_module.search_device_classifications(credentials=CREDS))["results"][0]
    assert cls["product_code"] == "MIJ" and not {"openfda", "extra"} & set(cls)


async def test_a_label_keeps_a_few_cut_paragraphs_and_the_names(fda):
    row = {
        "set_id": "s",
        "id": "i",
        "effective_time": "20241107",
        "version": "2",
        "openfda": {"brand_name": ["TYLENOL"], "generic_name": ["ACETAMINOPHEN"], "upc": ["1"]},
        "indications_and_usage": ["p" * 3000],
        "warnings": ["w1", "w2", "w3", "w4", "w5"],
        "package_label_principal_display_panel": ["no"],
        "spl_product_data_elements": ["no"],
    }
    fda.state["data"] = body([row])
    got = (await server_module.search_drug_labels(credentials=CREDS))["results"][0]
    assert got["brand_name"] == ["TYLENOL"] and got["set_id"] == "s"
    assert (
        got["indications_and_usage"][0].endswith("...")
        and len(got["indications_and_usage"][0]) < 1300
    )
    assert got["warnings"] == ["w1", "w2", "w3"]
    assert got["boxed_warning"] is None
    assert not {"upc", "package_label_principal_display_panel", "spl_product_data_elements"} & set(
        got
    )


async def test_ndc_lists_are_capped_and_mapped(fda):
    row = {
        "product_ndc": "1-2",
        "brand_name": "B",
        "labeler_name": "L",
        "extra": 1,
        "active_ingredients": [{"name": f"n{i}", "strength": "1", "x": 1} for i in range(30)],
        "packaging": [
            {"package_ndc": f"{i}", "description": "d", "sample": False, "x": 1} for i in range(30)
        ],
    }
    fda.state["data"] = body([row])
    got = (await server_module.search_drug_ndc(credentials=CREDS))["results"][0]
    assert (
        "extra" not in got and len(got["active_ingredients"]) == 10 and len(got["packaging"]) == 10
    )
    assert set(got["active_ingredients"][0]) == {"name", "strength"}
    assert "x" not in got["packaging"][0]


async def test_an_approval_caps_its_products_and_submissions(fda):
    row = {
        "application_number": "NDA1",
        "sponsor_name": "S",
        "openfda": {"brand_name": ["LIPITOR"]},
        "products": [
            {
                "product_number": str(i),
                "brand_name": "B",
                "te_code": "no",
                "active_ingredients": [{"name": "a", "strength": "1"}],
            }
            for i in range(30)
        ],
        "submissions": [
            {"submission_type": "ORIG", "submission_status": "AP", "application_docs": ["no"]}
            for _ in range(30)
        ],
    }
    fda.state["data"] = body([row])
    got = (await server_module.search_drug_approvals(credentials=CREDS))["results"][0]
    assert (
        got["brand_name"] == ["LIPITOR"]
        and len(got["products"]) == 10
        and len(got["submissions"]) == 10
    )
    assert "te_code" not in got["products"][0] and "application_docs" not in got["submissions"][0]


async def test_a_malformed_row_does_not_crash(fda):
    fda.state["data"] = body(
        [{"products": "x", "submissions": 3, "openfda": "x"}, "junk", {"packaging": "x"}]
    )
    assert (await server_module.search_drug_approvals(credentials=CREDS))["count"] == 2
    assert (await server_module.search_drug_ndc(credentials=CREDS))["count"] == 2


async def test_shortages_are_allowlisted(fda):
    fda.state["data"] = body(
        [{"generic_name": "Water", "status": "Current", "contact_info": "888", "package_ndc": "1"}]
    )
    got = (await server_module.search_drug_shortages(credentials=CREDS))["results"][0]
    assert got["generic_name"] == "Water" and "contact_info" not in got


async def test_count_records_groups_by_a_field(fda):
    fda.state["data"] = {
        "meta": {"last_updated": "2026-12-16"},
        "results": [{"term": "Class II", "count": 14743, "x": 1}],
    }
    got = await server_module.count_records(
        credentials=CREDS,
        dataset="drug_recalls",
        field="classification.exact",
        search='state:"IL"',
        limit=5,
    )
    call = fda.calls[-1]
    assert call.url.path == "/drug/enforcement.json"
    assert _params(call) == {"count": "classification.exact", "search": 'state:"IL"', "limit": "5"}
    assert got["results"] == [{"term": "Class II", "count": 14743}] and got["count"] == 1


async def test_counting_a_field_that_does_not_exist_is_empty_with_a_note(fda):
    fda.state.update(
        status=404, body={"error": {"code": "NOT_FOUND", "message": "Nothing to count"}}
    )
    got = await server_module.count_records(credentials=CREDS, dataset="drug_ndc", field="nope")
    assert got["results"] == [] and got["note"] == "Nothing to count"


@pytest.mark.parametrize("field", ["", "a b", "a&b=1", "a/b", "x" * 81, "a\nb", "a;b"])
async def test_a_bad_count_field_is_refused(fda, field):
    with pytest.raises(ValueError, match="field must be"):
        await server_module.count_records(credentials=CREDS, dataset="drug_ndc", field=field)
    assert not fda.calls


async def test_an_unknown_dataset_is_refused_even_when_called_directly(fda):
    with pytest.raises(ValueError, match="dataset must be one of"):
        await server_module.count_records(credentials=CREDS, dataset="drug_event", field="a")
    assert not fda.calls


async def test_a_bad_count_limit_is_refused(fda):
    with pytest.raises(ValueError, match="limit must be"):
        await server_module.count_records(credentials=CREDS, dataset="drug_ndc", field="a", limit=0)


async def test_an_error_never_echoes_the_key_and_hints(fda):
    fda.state.update(
        status=403, body={"error": {"code": "API_KEY_INVALID", "message": f"bad {KEY}"}}
    )
    with pytest.raises(ValueError, match="403") as err:
        await server_module.search_drug_labels(credentials=CREDS)
    assert KEY not in str(err.value) and "X-Openfda-Api-Key" in str(err.value)


async def test_an_unparsable_search_is_a_plain_error_with_a_hint(fda):
    fda.state.update(
        status=500,
        body={"error": {"code": "SERVER_ERROR", "message": "Check your request and try again"}},
    )
    with pytest.raises(ValueError, match="500.*search syntax"):
        await server_module.search_drug_labels(credentials=CREDS, search="a:(")


async def test_a_rate_limit_names_the_remedy(fda):
    fda.state.update(status=429, body={"error": {"code": "OVER_RATE_LIMIT", "message": "slow"}})
    with pytest.raises(ValueError, match="429.*X-Openfda-Api-Key"):
        await server_module.search_drug_labels(credentials=CREDS)


async def test_a_redirect_is_reported_not_followed(fda):
    fda.state.update(status=302, body={"x": 1}, headers={"Location": "https://example.invalid/x"})
    with pytest.raises(ValueError, match="redirected"):
        await server_module.search_drug_labels(credentials=CREDS)
    assert len(fda.calls) == 1


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c")])
async def test_a_transport_failure_is_a_plain_error(fda, exc):
    fda.state["raise_"] = exc
    with pytest.raises(ValueError, match="(timed out|Could not reach)"):
        await server_module.search_drug_labels(credentials=CREDS)


async def test_bad_shapes_are_plain_errors(fda):
    fda.state["text"] = "<html>nope</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.search_drug_labels(credentials=CREDS)
    fda.state.update(text=None, data=["a"])
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.search_drug_labels(credentials=CREDS)
    fda.state["data"] = {"results": "nope", "meta": "nope"}
    got = await server_module.search_drug_labels(credentials=CREDS)
    assert got["results"] == [] and got["total"] is None


EXPECTED = set(TOOL_PATHS) | {"count_records"}


async def test_every_tool_is_read_only_and_there_are_eleven():
    async with Client(server_module.server.mcp) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == EXPECTED and len(tools) == 11
    for tool in tools:
        a = tool.annotations
        assert a.read_only_hint is True and a.destructive_hint is False
        assert a.idempotent_hint is True and a.open_world_hint is True
    assert not any("event" in t.name or "adverse" in t.name for t in tools)


@pytest.fixture
def served(fda, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_openfda_with_the_key(fda, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("search_drug_recalls", {"limit": 3})
    assert result.is_error is False, result.content[0].text
    assert fda.calls[-1].headers["X-Api-Key"] == KEY and _params(fda.calls[-1])["limit"] == "3"


async def test_no_headers_over_the_server_still_works_without_a_key(fda, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("search_drug_recalls", {})
    assert result.is_error is False, result.content[0].text
    assert "X-Api-Key" not in fda.calls[-1].headers


@pytest.mark.parametrize(
    "field",
    [
        "contact",
        "contact.exact",
        "address_1.exact",
        "contact_info.exact",
        "address_2",
        "zip_code",
        "postal_code.exact",
        "additional_info_contact",
        "street_1",
        "zip",
        "openfda.contact.exact",
    ],
)
async def test_a_contact_or_address_field_cannot_be_counted(fda, field):
    with pytest.raises(ValueError, match="count cannot use the field"):
        await server_module.count_records(credentials=CREDS, dataset="device_510k", field=field)
    assert not fda.calls


@pytest.mark.parametrize(
    "search",
    [
        'contact:"KAHAN"',
        "address_1:main",
        "contact.exact:x",
        "state:IL AND zip_code:61614",
        "state:IL AND ( contact_info : 888 )",
        "+contact:x",
        "recalling_firm:x OR address_2:y",
    ],
)
async def test_a_hidden_field_cannot_be_searched_or_sorted(fda, search):
    with pytest.raises(ValueError, match="search cannot use the field"):
        await server_module.search_device_510k(credentials=CREDS, search=search)
    assert not fda.calls


async def test_a_hidden_field_cannot_be_sorted_on(fda):
    with pytest.raises(ValueError, match="sort cannot use the field"):
        await server_module.search_device_510k(credentials=CREDS, sort="contact:asc")
    assert not fda.calls


async def test_a_quoted_value_that_looks_like_a_hidden_field_is_fine(fda):
    await server_module.search_drug_recalls(
        credentials=CREDS, search='reason_for_recall:"see contact: x and address_1: y"'
    )
    assert len(fda.calls) == 1


async def test_a_backslash_escape_is_refused(fda):
    with pytest.raises(ValueError, match="backslashes"):
        await server_module.search_device_510k(credentials=CREDS, search=r"con\tact:x")
    assert not fda.calls


async def test_a_date_count_reads_time_and_obeys_the_limit(fda):
    fda.state["data"] = {
        "meta": {"last_updated": "x"},
        "results": [{"time": f"2020010{i}", "count": i} for i in range(1, 9)],
    }
    got = await server_module.count_records(
        credentials=CREDS, dataset="device_510k", field="decision_date", limit=3
    )
    assert got["results"] == [{"term": f"2020010{i}", "count": i} for i in (1, 2, 3)]
    assert got["count"] == 3 and got["total_terms"] == 8 and got["truncated"] is True


async def test_a_normal_count_is_not_marked_truncated(fda):
    fda.state["data"] = {"meta": {}, "results": [{"term": "Class I", "count": 2}]}
    got = await server_module.count_records(
        credentials=CREDS, dataset="drug_recalls", field="classification.exact"
    )
    assert got["truncated"] is False and got["total_terms"] == 1


@pytest.mark.parametrize("limit", [0, 26, 100, True])
async def test_labels_have_a_smaller_page_limit(fda, limit):
    with pytest.raises(ValueError, match="limit must be"):
        await server_module.search_drug_labels(credentials=CREDS, limit=limit)
    assert not fda.calls


async def test_labels_default_to_five_and_accept_twenty_five(fda):
    await server_module.search_drug_labels(credentials=CREDS)
    assert _params(fda.calls[-1])["limit"] == "5"
    await server_module.search_drug_labels(credentials=CREDS, limit=25)
    assert _params(fda.calls[-1])["limit"] == "25"


async def test_a_skip_past_the_end_says_so(fda):
    fda.state.update(
        status=404, body={"error": {"code": "NOT_FOUND", "message": "No matches found!"}}
    )
    got = await server_module.search_drug_recalls(credentials=CREDS, skip=500)
    assert got["results"] == [] and "past the last record" in got["note"]
    first = await server_module.search_drug_recalls(credentials=CREDS)
    assert "past the last record" not in first["note"]


async def test_the_identifying_fields_survive_in_every_recall_and_ndc_row(fda):
    fda.state["data"] = body([RECALL])
    row = (await server_module.search_drug_recalls(credentials=CREDS))["results"][0]
    assert row["recall_number"] == "D-321-2016" and row["event_id"] == "72241"
    fda.state["data"] = body([{"product_ndc": "1-2", "brand_name": "B"}])
    assert (await server_module.search_drug_ndc(credentials=CREDS))["results"][0][
        "product_ndc"
    ] == "1-2"
