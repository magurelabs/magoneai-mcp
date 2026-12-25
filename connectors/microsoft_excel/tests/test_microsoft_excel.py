# ruff: noqa: S105, S106
"""No credentials and no network: Microsoft sign-in and Graph are an httpx.MockTransport."""

import importlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.microsoft_excel.server")
api_module = importlib.import_module("connectors.microsoft_excel._api")

REFRESH = "0.AAAAfakeRefreshTokenForTests-0123456789"
SECRET = "fake~client~secret~for~tests~0123456789"
CLIENT = "11111111-2222-3333-4444-555555555555"
TENANT = "99999999-8888-7777-6666-555555555555"
ACCESS = "eyJfakeAccessTokenForTestsOnly0123456789"
CREDS = {
    "microsoft_refresh_token": REFRESH,
    "microsoft_client_id": CLIENT,
    "microsoft_client_secret": SECRET,
    "microsoft_tenant_id": TENANT,
}
HEADERS = {
    "x-microsoft-refresh-token": REFRESH,
    "x-microsoft-client-id": CLIENT,
    "x-microsoft-client-secret": SECRET,
    "x-microsoft-tenant-id": TENANT,
}
ITEM = "01ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DRIVE = "b!AbC-dEf_123"

SEARCH = {
    "value": [
        {
            "id": ITEM,
            "name": "Budget 2026.xlsx",
            "size": 2048,
            "lastModifiedDateTime": "2026-01-02T03:04:05Z",
            "webUrl": "https://contoso.sharepoint.com/b.xlsx",
            "parentReference": {"driveId": DRIVE, "path": "/drive/root:/Docs"},
            "file": {"mimeType": "x"},
        },
        {"id": "2", "name": "notes.docx", "file": {"mimeType": "y"}},
        {"id": "3", "name": "old.XLSX", "file": {}, "parentReference": {}},
        {"id": "4", "name": "folder.xlsx", "folder": {"childCount": 1}},
        "junk",
    ]
}
SHEETS = {
    "value": [
        {"id": "{A}", "name": "Q1 Sales", "position": 0, "visibility": "Visible", "x": 1},
        {"id": "{B}", "name": "Hidden", "position": 1, "visibility": "Hidden"},
    ]
}
USED = {"address": "Q1 Sales!A1:C3", "rowCount": 3, "columnCount": 3, "values": [["secret"]]}
RANGE = {
    "address": "Q1 Sales!B2:C3",
    "rowCount": 2,
    "columnCount": 2,
    "values": [["Name", "Total"], ["Ada", 42]],
    "formulas": [["Name", "Total"], ["Ada", "=SUM(A1:A2)"]],
}
TABLES = {
    "value": [{"id": "{T}", "name": "Sales", "showHeaders": True, "showTotals": False, "z": 1}]
}
COLUMNS = {"value": [{"name": "Region"}, {"name": "Amount"}]}
ROWS = {
    "value": [
        {"index": 0, "values": [["North", 10]]},
        {"index": 1, "values": [["South", "x" * 700]]},
        {"index": 2, "values": []},
    ]
}


@pytest.fixture
def graph(monkeypatch):
    """Answer sign-in and Graph; record what was asked.

    `state` switches behaviour: `token_status` makes sign-in fail, `status` makes
    Graph fail with `body`, `raise_` makes the transport raise, `data` replaces the
    Graph answer.
    """
    calls: list[httpx.Request] = []
    state = {
        "token_status": None,
        "token_body": {"error": "invalid_grant", "error_description": "expired"},
        "status": None,
        "body": {"error": {"code": "x", "message": "boom"}},
        "raise_": None,
        "data": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        if request.url.host == "login.microsoftonline.com":
            if state["token_status"]:
                return httpx.Response(state["token_status"], json=state["token_body"])
            return httpx.Response(200, json={"access_token": ACCESS})
        assert request.url.host == "graph.microsoft.com"
        assert request.headers["Authorization"] == f"Bearer {ACCESS}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["data"] is not None:
            return httpx.Response(200, json=state["data"])
        path = request.url.raw_path.decode().split("?")[0]
        if "/search(" in path:
            return httpx.Response(200, json=SEARCH)
        if path.endswith("/workbook/worksheets"):
            return httpx.Response(200, json=SHEETS)
        if "usedRange" in path:
            return httpx.Response(200, json=USED)
        if "/range(" in path:
            return httpx.Response(200, json=RANGE)
        if path.endswith("/columns"):
            return httpx.Response(200, json=COLUMNS)
        if path.endswith("/rows"):
            return httpx.Response(200, json=ROWS)
        if path.endswith("/tables"):
            return httpx.Response(200, json=TABLES)
        raise AssertionError(f"unexpected {path}")

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _graph_calls(graph):
    return [c for c in graph.calls if c.url.host == "graph.microsoft.com"]


def _path(call: httpx.Request) -> str:
    return call.url.raw_path.decode().split("?")[0]


# --- sign-in: fixed hosts, secrets only where they belong ---------------------


async def test_sign_in_goes_to_the_fixed_host_and_graph_gets_only_the_access_token(graph):
    await server_module.list_worksheets(credentials=CREDS, item_id=ITEM)
    token_call, graph_call = graph.calls[-2], graph.calls[-1]
    assert token_call.url.host == "login.microsoftonline.com"
    assert token_call.url.path == f"/{TENANT}/oauth2/v2.0/token"
    form = parse_qs(token_call.content.decode())
    assert form["refresh_token"] == [REFRESH] and form["client_secret"] == [SECRET]
    assert form["grant_type"] == ["refresh_token"]
    sent = str(graph_call.url) + json.dumps(dict(graph_call.headers))
    assert REFRESH not in sent and SECRET not in sent and CLIENT not in sent
    assert graph_call.url.host == "graph.microsoft.com"
    assert graph_call.url.path.startswith("/v1.0/me/drive/items/")


async def test_a_missing_tenant_means_common(graph):
    creds = {k: v for k, v in CREDS.items() if k != "microsoft_tenant_id"}
    await server_module.list_worksheets(credentials=creds, item_id=ITEM)
    assert graph.calls[0].url.path == "/common/oauth2/v2.0/token"


@pytest.mark.parametrize(
    ("drop", "text"),
    [
        ("microsoft_refresh_token", "X-Microsoft-Refresh-Token"),
        ("microsoft_client_id", "X-Microsoft-Client-Id"),
        ("microsoft_client_secret", "X-Microsoft-Client-Secret"),
    ],
)
async def test_a_missing_credential_names_its_header_and_sends_nothing(graph, drop, text):
    creds = {k: v for k, v in CREDS.items() if k != drop}
    with pytest.raises(ValueError, match=text):
        await server_module.list_worksheets(credentials=creds, item_id=ITEM)
    assert not graph.calls


@pytest.mark.parametrize(
    "tenant", ["a/b", "../x", "a b", "evil.com/x?y=1", "x#y", "-lead", "a\nb", "t" * 300]
)
async def test_a_tenant_that_is_not_a_tenant_is_refused_before_any_request(graph, tenant):
    with pytest.raises(ValueError, match="X-Microsoft-Tenant-Id"):
        await server_module.list_worksheets(
            credentials={**CREDS, "microsoft_tenant_id": tenant}, item_id=ITEM
        )
    assert not graph.calls


@pytest.mark.parametrize("tenant", ["common", "organizations", "contoso.onmicrosoft.com", TENANT])
async def test_real_tenant_forms_are_accepted(graph, tenant):
    await server_module.list_worksheets(
        credentials={**CREDS, "microsoft_tenant_id": tenant}, item_id=ITEM
    )
    assert graph.calls[0].url.path == f"/{tenant}/oauth2/v2.0/token"


async def test_a_refused_refresh_token_is_reported_without_the_secrets(graph):
    graph.state["token_status"] = 400
    graph.state["token_body"] = {
        "error": "invalid_grant",
        "error_description": f"Bad token {REFRESH} for {SECRET} and {CLIENT}",
    }
    with pytest.raises(ValueError, match="refused the refresh token") as caught:
        await server_module.list_worksheets(credentials=CREDS, item_id=ITEM)
    text = str(caught.value)
    assert REFRESH not in text and SECRET not in text and CLIENT not in text
    assert not _graph_calls(graph)


async def test_a_graph_error_never_echoes_a_secret(graph):
    graph.state["status"] = 400
    graph.state["body"] = {"error": {"message": f"bad {ACCESS} and {SECRET} here"}}
    with pytest.raises(ValueError) as caught:
        await server_module.list_worksheets(credentials=CREDS, item_id=ITEM)
    assert ACCESS not in str(caught.value) and SECRET not in str(caught.value)
    assert "[redacted]" in str(caught.value)


# --- find_workbooks ----------------------------------------------------------


async def test_find_workbooks_keeps_only_xlsx_files_and_returns_the_drive(graph):
    result = await server_module.find_workbooks(credentials=CREDS, query="budget")
    names = [w["name"] for w in result["workbooks"]]
    assert names == ["Budget 2026.xlsx", "old.XLSX"]
    first = result["workbooks"][0]
    assert first["item_id"] == ITEM and first["drive_id"] == DRIVE and first["size"] == 2048
    call = _graph_calls(graph)[-1]
    assert _path(call) == "/v1.0/me/drive/root/search(q='budget')"
    assert dict(call.url.params)["$top"] == "25"


async def test_the_search_text_cannot_leave_its_quotes(graph):
    await server_module.find_workbooks(credentials=CREDS, query="o'brien & co')/x")
    path = _path(_graph_calls(graph)[-1])
    assert path == "/v1.0/me/drive/root/search(q='o%27%27brien%20%26%20co%27%27%29%2Fx')"


@pytest.mark.parametrize("query", ["", "   ", "x" * 201, "a\nb", "a\x00b"])
async def test_a_bad_search_is_refused_without_a_request(graph, query):
    with pytest.raises(ValueError, match="query"):
        await server_module.find_workbooks(credentials=CREDS, query=query)
    assert not graph.calls


@pytest.mark.parametrize("n", [0, 51, True])
async def test_max_results_is_bounded(graph, n):
    with pytest.raises(ValueError, match="max_results"):
        await server_module.find_workbooks(credentials=CREDS, query="x", max_results=n)
    assert not graph.calls


# --- worksheets, ranges -------------------------------------------------------


async def test_list_worksheets_shapes_the_answer(graph):
    result = await server_module.list_worksheets(credentials=CREDS, item_id=ITEM)
    assert result["count"] == 2 and result["worksheets"][0]["name"] == "Q1 Sales"
    assert "x" not in result["worksheets"][0]
    assert _path(_graph_calls(graph)[-1]) == f"/v1.0/me/drive/items/{ITEM}/workbook/worksheets"


async def test_a_file_in_another_drive_is_addressed_through_that_drive(graph):
    await server_module.list_worksheets(credentials=CREDS, item_id=ITEM, drive_id=DRIVE)
    expected = f"/v1.0/drives/{DRIVE.replace('!', '%21')}/items/{ITEM}/workbook/worksheets"
    assert _path(_graph_calls(graph)[-1]) in (expected, expected.replace("%21", "!"))


async def test_used_range_returns_size_not_values(graph):
    result = await server_module.get_used_range(
        credentials=CREDS, item_id=ITEM, worksheet="Q1 Sales"
    )
    assert result == {"address": "Q1 Sales!A1:C3", "row_count": 3, "column_count": 3}
    call = _graph_calls(graph)[-1]
    assert _path(call).endswith("/worksheets/Q1%20Sales/usedRange(valuesOnly=true)")
    assert dict(call.url.params)["$select"] == "address,rowCount,columnCount"


async def test_read_range_returns_values_and_clips_long_text(graph):
    graph.state["data"] = {"address": "S!A1", "values": [["y" * 800, 5]]}
    result = await server_module.read_range(
        credentials=CREDS, item_id=ITEM, worksheet="S", address="a1:b1"
    )
    assert result["values"][0][0] == "y" * 500 + "..." and result["values"][0][1] == 5
    assert "formulas" not in result
    call = _graph_calls(graph)[-1]
    assert _path(call).endswith("/worksheets/S/range(address='A1:B1')")
    assert dict(call.url.params)["$select"] == "address,rowCount,columnCount,values"


async def test_formulas_only_when_asked(graph):
    result = await server_module.read_range(
        credentials=CREDS, item_id=ITEM, worksheet="S", address="B2:C3", include_formulas=True
    )
    assert result["formulas"][1][1] == "=SUM(A1:A2)" and result["values"][1] == ["Ada", 42]
    assert dict(_graph_calls(graph)[-1].url.params)["$select"].endswith(",formulas")


async def test_the_cell_cap_counts_cells_not_characters(graph):
    await server_module.read_range(
        credentials=CREDS, item_id=ITEM, worksheet="S", address="A1:E1000"
    )
    with pytest.raises(ValueError, match="5,001 cells"):
        await server_module.read_range(
            credentials=CREDS, item_id=ITEM, worksheet="S", address="A1:A5001"
        )
    # Corner order does not matter.
    await server_module.read_range(
        credentials=CREDS, item_id=ITEM, worksheet="S", address="E1000:A1"
    )
    with pytest.raises(ValueError, match="cells"):
        await server_module.read_range(
            credentials=CREDS, item_id=ITEM, worksheet="S", address="A1:XFD1048576"
        )


@pytest.mark.parametrize(
    "address",
    [
        "",
        "A",
        "1",
        "A0",
        "A1:",
        ":B2",
        "A1:B2:C3",
        "A1')/../x",
        "A1 B2",
        "Sheet1!A1",
        "A1\nB2",
        "A-1",
    ],
)
async def test_a_bad_address_is_refused_without_a_request(graph, address):
    with pytest.raises(ValueError, match="address"):
        await server_module.read_range(
            credentials=CREDS, item_id=ITEM, worksheet="S", address=address
        )
    assert not graph.calls


# --- names and ids that go into a path ---------------------------------------


@pytest.mark.parametrize(
    "bad", ["", "a/b", "../x", "..", ".", "a?b", "a\\b", "a[1]", "a*b", "a:b", "a\nb"]
)
async def test_a_worksheet_name_cannot_add_a_path_segment_or_query(graph, bad):
    with pytest.raises(ValueError, match="worksheet"):
        await server_module.get_used_range(credentials=CREDS, item_id=ITEM, worksheet=bad)
    assert not graph.calls


async def test_a_worksheet_name_with_spaces_and_an_apostrophe_is_encoded(graph):
    await server_module.get_used_range(credentials=CREDS, item_id=ITEM, worksheet="Bob's Q1 {x}")
    assert "/worksheets/Bob%27s%20Q1%20%7Bx%7D/usedRange" in _path(_graph_calls(graph)[-1])


@pytest.mark.parametrize("bad", ["", "..", "a/b", "a.b", "a?b", "a#b", "a b", "a\nb", "x" * 201])
async def test_an_item_or_drive_id_cannot_add_a_path_segment(graph, bad):
    with pytest.raises(ValueError, match="item_id"):
        await server_module.list_worksheets(credentials=CREDS, item_id=bad)
    with pytest.raises(ValueError, match="drive_id"):
        await server_module.list_worksheets(
            credentials=CREDS, item_id=ITEM, drive_id=bad.strip() or ".."
        )
    assert not graph.calls


@pytest.mark.parametrize("bad", ["", "..", "a/b", "a?b", "a#b", "a b", "a\\b", "a*", "x" * 256])
async def test_a_table_name_cannot_add_a_path_segment(graph, bad):
    with pytest.raises(ValueError, match="table"):
        await server_module.get_table_rows(credentials=CREDS, item_id=ITEM, table=bad)
    assert not graph.calls


# --- tables -------------------------------------------------------------------


async def test_list_tables_for_a_workbook_and_for_one_sheet(graph):
    result = await server_module.list_tables(credentials=CREDS, item_id=ITEM)
    assert result["tables"][0] == {
        "id": "{T}",
        "name": "Sales",
        "shows_header": True,
        "shows_totals": False,
    }
    assert _path(_graph_calls(graph)[-1]).endswith("/workbook/tables")
    await server_module.list_tables(credentials=CREDS, item_id=ITEM, worksheet="Q1 Sales")
    assert _path(_graph_calls(graph)[-1]).endswith("/workbook/worksheets/Q1%20Sales/tables")


async def test_get_table_rows_returns_columns_rows_and_pages(graph):
    result = await server_module.get_table_rows(
        credentials=CREDS, item_id=ITEM, table="Sales", top=3, skip=10
    )
    assert result["columns"] == ["Region", "Amount"]
    assert result["rows"][0] == ["North", 10]
    assert result["rows"][1][1] == "x" * 500 + "..."
    assert result["rows"][2] == []
    assert result["count"] == 3 and result["next_skip"] == 13
    rows_call = _graph_calls(graph)[-1]
    assert _path(rows_call).endswith("/workbook/tables/Sales/rows")
    assert dict(rows_call.url.params) == {"$top": "3", "$skip": "10"}
    assert _path(_graph_calls(graph)[-2]).endswith("/workbook/tables/Sales/columns")


async def test_a_last_page_has_no_next_skip_and_no_skip_param(graph):
    result = await server_module.get_table_rows(credentials=CREDS, item_id=ITEM, table="Sales")
    assert "next_skip" not in result
    assert "$skip" not in dict(_graph_calls(graph)[-1].url.params)


@pytest.mark.parametrize("kwargs", [{"top": 0}, {"top": 201}, {"skip": -1}, {"skip": 1000001}])
async def test_paging_is_bounded(graph, kwargs):
    with pytest.raises(ValueError, match="top|skip"):
        await server_module.get_table_rows(credentials=CREDS, item_id=ITEM, table="Sales", **kwargs)
    assert not graph.calls


# --- errors -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (401, "Check the Microsoft credential headers"),
        (403, "Files.Read"),
        (404, "must be an .xlsx file"),
        (429, "too many requests"),
        (500, "Microsoft Graph answered 500"),
    ],
)
async def test_http_errors_say_what_to_do(graph, status, text):
    graph.state["status"] = status
    with pytest.raises(ValueError, match=text):
        await server_module.list_worksheets(credentials=CREDS, item_id=ITEM)


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (httpx.ReadTimeout("slow"), "timed out"),
        (httpx.ConnectError("down"), "Could not reach"),
    ],
)
async def test_network_failures_are_readable(graph, exc, text):
    graph.state["raise_"] = exc
    with pytest.raises(ValueError, match=text):
        await server_module.list_worksheets(credentials=CREDS, item_id=ITEM)


@pytest.mark.parametrize("data", [[], "x", {"value": "no"}, {"value": [1, None]}])
async def test_an_odd_response_gives_an_empty_answer_not_a_crash(graph, data):
    graph.state["data"] = data
    assert (await server_module.list_worksheets(credentials=CREDS, item_id=ITEM))["count"] == 0
    assert (await server_module.list_tables(credentials=CREDS, item_id=ITEM))["count"] == 0
    rows = await server_module.get_table_rows(credentials=CREDS, item_id=ITEM, table="T")
    assert rows["rows"] == [] and rows["columns"] == []


# --- the server itself --------------------------------------------------------


async def test_every_tool_is_read_only_and_says_cell_text_is_untrusted():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "find_workbooks",
        "list_worksheets",
        "get_used_range",
        "read_range",
        "list_tables",
        "get_table_rows",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True
    for name in ("read_range", "get_table_rows"):
        assert "untrusted text" in tools[name].description


@pytest.fixture
def served(graph, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_graph(graph, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_worksheets", {"item_id": ITEM})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["count"] == 2


async def test_a_refusal_over_the_server_is_an_error_result(graph, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_worksheets", {"item_id": "../x"})
    assert result.is_error is True
    assert not graph.calls


async def test_no_headers_over_the_server_is_an_error_naming_a_header(graph, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_worksheets", {"item_id": ITEM})
    assert result.is_error is True
    assert "X-Microsoft-" in result.content[0].text


# --- review fixes --------------------------------------------------------------


async def test_a_hash_in_a_sheet_name_is_legal_and_encoded(graph):
    await server_module.get_used_range(credentials=CREDS, item_id=ITEM, worksheet="Sales #1")
    assert "/worksheets/Sales%20%231/usedRange" in _path(_graph_calls(graph)[-1])


@pytest.mark.parametrize("name", ["Données", "مبيعات", "Tabelle_ä.1"])
async def test_a_table_name_may_be_in_any_language(graph, name):
    await server_module.get_table_rows(credentials=CREDS, item_id=ITEM, table=name)
    assert "/workbook/tables/" in _path(_graph_calls(graph)[-1])
    assert "/" not in _path(_graph_calls(graph)[-1]).split("/tables/")[1].split("/rows")[0]


async def test_get_table_rows_signs_in_once(graph):
    await server_module.get_table_rows(credentials=CREDS, item_id=ITEM, table="Sales")
    sign_ins = [c for c in graph.calls if c.url.host == "login.microsoftonline.com"]
    assert len(sign_ins) == 1 and len(_graph_calls(graph)) == 2


async def test_a_shared_workbook_is_returned_by_its_real_id_and_drive(graph):
    graph.state["data"] = {
        "value": [
            {
                "id": "STUB",
                "name": "Shared.xlsx",
                "remoteItem": {
                    "id": "REAL!1",
                    "file": {"mimeType": "x"},
                    "size": 99,
                    "webUrl": "https://other.example/s.xlsx",
                    "parentReference": {"driveId": "b!OtherDrive"},
                },
            },
            {"id": "STUB2", "name": "x.xlsx", "remoteItem": {"id": "R2", "folder": {}}},
        ]
    }
    result = await server_module.find_workbooks(credentials=CREDS, query="shared")
    assert result["workbooks"] == [
        {
            "item_id": "REAL!1",
            "drive_id": "b!OtherDrive",
            "name": "Shared.xlsx",
            "size": 99,
            "last_modified": None,
            "web_url": "https://other.example/s.xlsx",
        }
    ]
    assert "remoteItem" in dict(_graph_calls(graph)[-1].url.params)["$select"]


async def test_find_workbooks_pages_with_the_skiptoken_only(graph):
    graph.state["data"] = {
        "value": [],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/drive/root/search(q='a')"
        "?$top=25&$skiptoken=TOK%3D%3D1&evil=1",
    }
    first = await server_module.find_workbooks(credentials=CREDS, query="a")
    assert first["next_page_token"] == "TOK==1" and "nextLink" not in json.dumps(first)
    await server_module.find_workbooks(credentials=CREDS, query="a", page_token="TOK==1")
    params = dict(_graph_calls(graph)[-1].url.params)
    assert params["$skiptoken"] == "TOK==1" and "evil" not in params
    assert "$skiptoken" not in dict(_graph_calls(graph)[0].url.params)


@pytest.mark.parametrize("token", ["a\nb", "x" * 2001])
async def test_a_bad_page_token_is_refused_without_a_request(graph, token):
    with pytest.raises(ValueError, match="page_token"):
        await server_module.find_workbooks(credentials=CREDS, query="a", page_token=token)
    assert not graph.calls


@pytest.mark.parametrize(
    ("address", "block", "cells"),
    [
        ("a1", "A1", 1),
        ("A1:A1", "A1:A1", 1),
        ("AA1:AB2", "AA1:AB2", 4),
        ("A1:AAA1", "A1:AAA1", 703),
        ("F40:B2", "F40:B2", 195),
        ("B2:F40", "B2:F40", 195),
    ],
)
def test_a_block_is_counted_by_its_cells_in_any_corner_order(address, block, cells):
    assert api_module.a1_address(address) == (block, cells)


def test_the_scope_covers_other_drives():
    assert "Files.Read.All" in server_module.__doc__
    assert server_module.SCOPE == ["https://graph.microsoft.com/Files.Read.All"]
