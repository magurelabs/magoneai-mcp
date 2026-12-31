"""No credentials and no network: Statuspage is an httpx.MockTransport.

The fixtures follow the shapes in Statuspage's own published OpenAPI description.
"""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.statuspage.server")
api_module = importlib.import_module("connectors.statuspage._api")

KEY = "spFakeApiKeyForTests0123456789abcdef0123456789abcdef"
CREDS = {"statuspage_api_key": KEY}
HEADERS = {"x-statuspage-api-key": KEY}
PAGE = "gytm4qzbx9t6"
COMP = "8k3hf9k3gk2p"
INC = "p31zjtct2jer"
SECRET = "do-not-return"

PAGE_ROW = {
    "id": PAGE,
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-02-01T00:00:00Z",
    "name": "Acme Status",
    "page_description": "d" * 400,
    "headline": "All good",
    "subdomain": "acme",
    "domain": "status.acme.test",
    "url": "https://status.acme.test",
    "time_zone": "UTC",
    "hidden_from_search": False,
    "notifications_from_email": "secret@acme.test",
    "ip_restrictions": "10.0.0.0/8",
    "twitter_username": "acme",
    "city": "Helsinki",
}
COMPONENT = {
    "id": COMP,
    "page_id": PAGE,
    "group_id": "grp1",
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-02T00:00:00Z",
    "group": False,
    "name": "API",
    "position": 1,
    "status": "operational",
    "showcase": True,
    "only_show_if_degraded": False,
    "automation_email": "component_abc@notifications.statuspage.io",
    "start_date": "2025-01-01",
}
INCIDENT = {
    "id": INC,
    "name": "Elevated errors",
    "status": "resolved",
    "impact": "minor",
    "impact_override": "none",
    "shortlink": "https://stspg.io/abc",
    "created_at": "2026-03-01T10:00:00Z",
    "updated_at": "2026-03-01T11:00:00Z",
    "monitoring_at": "2026-03-01T10:40:00Z",
    "resolved_at": "2026-03-01T11:00:00Z",
    "scheduled_for": None,
    "scheduled_until": None,
    "postmortem_body": "p" * 2000,
    "postmortem_published_at": False,
    "postmortem_ignored": False,
    "metadata": {"secret": SECRET},
    "incident_impacts": [
        {"id": "i1", "tenant_id": SECRET, "atlassian_organization_id": SECRET, "product_name": "x"}
    ],
    "components": [COMPONENT],
    "incident_updates": [
        {
            "id": "u2",
            "status": "resolved",
            "body": "Fixed. " + "b" * 2000,
            "created_at": "2026-03-01T11:00:00Z",
            "display_at": "2026-03-01T11:00:00Z",
            "updated_at": "2026-03-01T11:00:00Z",
            "custom_tweet": SECRET,
            "wants_twitter_update": True,
            "affected_components": [
                {
                    "code": COMP,
                    "name": "API",
                    "old_status": "degraded_performance",
                    "new_status": "operational",
                }
            ],
        },
        {
            "id": "u1",
            "status": "investigating",
            "body": "Looking.",
            "created_at": "2026-03-01T10:00:00Z",
        },
    ],
}
METRIC = {
    "id": "m1",
    "metrics_provider_id": "prov",
    "metric_identifier": SECRET,
    "name": "Latency",
    "display": True,
    "tooltip_description": "ms",
    "suffix": "ms",
    "decimal_places": 1,
    "y_axis_min": 0,
    "y_axis_max": 100,
    "y_axis_hidden": False,
    "most_recent_data_at": "2026-03-01T00:00:00Z",
    "last_fetched_at": "2026-03-01T00:00:00Z",
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-02T00:00:00Z",
}


@pytest.fixture
def sp(monkeypatch):
    """Answer Statuspage; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": "it broke"},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.statuspage.io" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"OAuth {KEY}"
        assert KEY not in str(request.url) and "api_key" not in str(request.url)
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        base = f"/v1/pages/{PAGE}"
        pages = {
            "/v1/pages": [PAGE_ROW],
            base: PAGE_ROW,
            f"{base}/components": [COMPONENT],
            f"{base}/components/{COMP}": COMPONENT,
            f"{base}/components/{COMP}/uptime": {
                "id": COMP,
                "name": "API",
                "range_start": "2026-01-01",
                "range_end": "2026-03-31",
                "uptime_percentage": 99.95,
                "major_outage": 12,
                "partial_outage": 30,
                "warnings": "",
                "related_events": [{"id": SECRET}],
            },
            f"{base}/component-groups": [
                {
                    "id": "grp1",
                    "page_id": PAGE,
                    "name": "Core",
                    "components": [COMP, 7],
                    "position": "1",
                }
            ],
            f"{base}/incidents": [INCIDENT],
            f"{base}/incidents/unresolved": [INCIDENT],
            f"{base}/incidents/scheduled": [INCIDENT],
            f"{base}/incidents/upcoming": [INCIDENT],
            f"{base}/incidents/active_maintenance": [INCIDENT],
            f"{base}/incidents/{INC}": INCIDENT,
            f"{base}/metrics": [METRIC],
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


# --- the key is a header, and the host is fixed -----------------------------------


async def test_the_key_goes_in_the_authorization_header_never_the_url(sp):
    await server_module.list_pages(credentials=CREDS)
    request = sp.calls[-1]
    assert request.url.host == "api.statuspage.io" and request.url.path == "/v1/pages"
    assert request.headers["Authorization"] == f"OAuth {KEY}" and not request.url.query


@pytest.mark.parametrize("creds", [None, {}, {"statuspage_api_key": "  "}])
async def test_a_missing_key_names_the_header(sp, creds):
    with pytest.raises(ValueError, match="X-Statuspage-Api-Key"):
        await server_module.list_pages(credentials=creds)
    assert not sp.calls


async def test_a_non_ascii_key_is_a_plain_error(sp):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_pages(credentials={"statuspage_api_key": "kéy"})
    assert not sp.calls


# --- ids and filters are checked before they reach a path or a query --------------

BAD_IDS = ["", "a b", "../x", f"{PAGE}/components", f"{PAGE}?x=1", "a" * 65, "a.b", None, 42]


@pytest.mark.parametrize("bad", BAD_IDS)
async def test_a_bad_id_is_refused_without_a_request(sp, bad):
    with pytest.raises(ValueError, match="page_id must be"):
        await server_module.get_page(credentials=CREDS, page_id=bad)
    with pytest.raises(ValueError, match="component_id must be"):
        await server_module.get_component(credentials=CREDS, page_id=PAGE, component_id=bad)
    with pytest.raises(ValueError, match="component_id must be"):
        await server_module.get_component_uptime(credentials=CREDS, page_id=PAGE, component_id=bad)
    with pytest.raises(ValueError, match="incident_id must be"):
        await server_module.get_incident(credentials=CREDS, page_id=PAGE, incident_id=bad)
    for call in (
        server_module.list_components,
        server_module.list_component_groups,
        server_module.list_incidents,
        server_module.list_unresolved_incidents,
        server_module.list_maintenances,
        server_module.list_metrics,
    ):
        with pytest.raises(ValueError, match="page_id must be"):
            await call(credentials=CREDS, page_id=bad)
    assert not sp.calls


async def test_an_id_is_stripped_not_sent_raw(sp):
    await server_module.get_page(credentials=CREDS, page_id=f" {PAGE}\n")
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}"


@pytest.mark.parametrize(("page", "per_page"), [(0, 1), (100_001, 1), (1, 0), (1, 101), (True, 1)])
async def test_paging_is_bounded_without_a_request(sp, page, per_page):
    for call in (
        server_module.list_components,
        server_module.list_component_groups,
        server_module.list_unresolved_incidents,
        server_module.list_maintenances,
        server_module.list_metrics,
    ):
        with pytest.raises(ValueError, match="must be"):
            await call(credentials=CREDS, page_id=PAGE, page=page, per_page=per_page)
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_incidents(
            credentials=CREDS, page_id=PAGE, page=page, limit=per_page
        )
    assert not sp.calls


@pytest.mark.parametrize(
    "bad", ["2026-13-01", "2026-02-30", "26-01-01", "2026/01/01", "x", "2026-01-01T00:00"]
)
async def test_a_bad_date_is_refused(sp, bad):
    with pytest.raises(ValueError, match="must be a date"):
        await server_module.get_component_uptime(
            credentials=CREDS, page_id=PAGE, component_id=COMP, start=bad
        )
    assert not sp.calls


async def test_a_backwards_range_is_refused(sp):
    with pytest.raises(ValueError, match="start must not be after end"):
        await server_module.get_component_uptime(
            credentials=CREDS, page_id=PAGE, component_id=COMP, start="2026-03-01", end="2026-01-01"
        )
    assert not sp.calls


async def test_a_bad_kind_and_a_long_query_are_refused(sp):
    with pytest.raises(ValueError, match="kind must be one of"):
        await server_module.list_maintenances(credentials=CREDS, page_id=PAGE, kind="past")
    with pytest.raises(ValueError, match="the limit is 200"):
        await server_module.list_incidents(credentials=CREDS, page_id=PAGE, query="q" * 201)
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_incidents(credentials=CREDS, page_id=PAGE, query="a\x00b")
    assert not sp.calls


# --- the tools: path, query and shape --------------------------------------------


async def test_list_pages_and_get_page_are_allowlists(sp):
    listed = await server_module.list_pages(credentials=CREDS)
    page = listed["pages"][0]
    assert page["id"] == PAGE and page["domain"] == "status.acme.test" and listed["count"] == 1
    assert page["page_description"].endswith("...") and len(page["page_description"]) == 303
    for hidden in ("notifications_from_email", "ip_restrictions", "twitter_username", "city"):
        assert hidden not in page
    one = await server_module.get_page(credentials=CREDS, page_id=PAGE)
    assert one["subdomain"] == "acme" and "ip_restrictions" not in one


async def test_list_components_pages_and_hides_the_automation_email(sp):
    result = await server_module.list_components(
        credentials=CREDS, page_id=PAGE, page=2, per_page=1
    )
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/components"
    assert _params(sp.calls[-1]) == {"page": "2", "per_page": "1"}
    row = result["components"][0]
    assert row["status"] == "operational" and row["group_id"] == "grp1"
    assert "automation_email" not in row and "notifications.statuspage.io" not in repr(result)
    assert result["has_more"] is True


async def test_get_component_path_and_shape(sp):
    row = await server_module.get_component(credentials=CREDS, page_id=PAGE, component_id=COMP)
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/components/{COMP}"
    assert row["name"] == "API" and "automation_email" not in row


async def test_get_component_uptime_skips_related_events_and_sends_the_range(sp):
    row = await server_module.get_component_uptime(
        credentials=CREDS, page_id=PAGE, component_id=COMP, start="2026-01-01", end="2026-03-31"
    )
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/components/{COMP}/uptime"
    assert _params(sp.calls[-1]) == {
        "start": "2026-01-01",
        "end": "2026-03-31",
        "skip_related_events": "true",
    }
    assert row["uptime_percentage"] == 99.95 and row["major_outage"] == 12
    assert "related_events" not in row and SECRET not in repr(row)


async def test_get_component_uptime_with_no_dates_sends_only_the_skip_flag(sp):
    await server_module.get_component_uptime(credentials=CREDS, page_id=PAGE, component_id=COMP)
    assert _params(sp.calls[-1]) == {"skip_related_events": "true"}


async def test_list_component_groups_keeps_only_string_member_ids(sp):
    result = await server_module.list_component_groups(credentials=CREDS, page_id=PAGE)
    group = result["groups"][0]
    assert group["name"] == "Core" and group["component_ids"] == [COMP]


async def test_list_incidents_sends_the_query_and_shapes_rows(sp):
    result = await server_module.list_incidents(
        credentials=CREDS, page_id=PAGE, query="errors", page=3, limit=10
    )
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/incidents"
    assert _params(sp.calls[-1]) == {"q": "errors", "page": "3", "limit": "10"}
    row = result["incidents"][0]
    assert row["name"] == "Elevated errors" and row["impact"] == "minor"
    assert row["components"] == [{"id": COMP, "status": "operational", "name": "API"}]
    assert row["latest_update"]["id"] == "u2" and row["latest_update"]["body"].endswith("...")
    assert "updates" not in row and "postmortem_body" not in row
    assert SECRET not in repr(result) and "incident_impacts" not in repr(result)


async def test_list_unresolved_incidents_path(sp):
    result = await server_module.list_unresolved_incidents(credentials=CREDS, page_id=PAGE)
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/incidents/unresolved"
    assert result["count"] == 1


@pytest.mark.parametrize(
    ("kind", "path"),
    [("scheduled", "scheduled"), ("upcoming", "upcoming"), ("active", "active_maintenance")],
)
async def test_list_maintenances_maps_the_kind_to_the_path(sp, kind, path):
    result = await server_module.list_maintenances(credentials=CREDS, page_id=PAGE, kind=kind)
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/incidents/{path}"
    assert result["maintenances"][0]["id"] == INC


async def test_get_incident_has_every_update_and_no_tenant_or_social_fields(sp):
    result = await server_module.get_incident(credentials=CREDS, page_id=PAGE, incident_id=INC)
    assert sp.calls[-1].url.path == f"/v1/pages/{PAGE}/incidents/{INC}"
    assert [u["id"] for u in result["updates"]] == ["u2", "u1"]
    first = result["updates"][0]
    assert first["affected_components"] == [
        {
            "code": COMP,
            "name": "API",
            "old_status": "degraded_performance",
            "new_status": "operational",
        }
    ]
    assert len(first["body"]) == 1003 and first["body"].endswith("...")
    assert len(result["postmortem_body"]) == 1003
    text = repr(result)
    for hidden in (
        SECRET,
        "custom_tweet",
        "wants_twitter",
        "incident_impacts",
        "tenant_id",
        "metadata",
    ):
        assert hidden not in text


async def test_list_metrics_is_an_allowlist(sp):
    result = await server_module.list_metrics(credentials=CREDS, page_id=PAGE)
    row = result["metrics"][0]
    assert row["name"] == "Latency" and row["suffix"] == "ms" and row["description"] == "ms"
    assert SECRET not in repr(result) and "metrics_provider_id" not in row


async def test_updates_are_bounded(sp):
    many = {
        **INCIDENT,
        "incident_updates": [{"id": f"u{i}", "status": "x", "body": "b"} for i in range(80)],
    }
    sp.state["data"] = many
    result = await server_module.get_incident(credentials=CREDS, page_id=PAGE, incident_id=INC)
    assert len(result["updates"]) == 50


# --- errors and odd answers --------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "current API key"), (403, "current API key"), (404, "page ids"), (429, "Rate limited")],
)
async def test_errors_carry_a_hint(sp, status, hint):
    sp.state["status"] = status
    with pytest.raises(ValueError, match=f"Statuspage answered {status}") as caught:
        await server_module.list_pages(credentials=CREDS)
    assert hint in str(caught.value) and "it broke" in str(caught.value)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(sp):
    sp.state["status"] = 400
    sp.state["body"] = {"error": f"bad key ({KEY}) sorry"}
    with pytest.raises(ValueError, match="answered 400") as caught:
        await server_module.list_pages(credentials=CREDS)
    assert KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("x"), "timed out"), (httpx.ConnectError("x"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(sp, raised, message):
    sp.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_pages(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(sp):
    sp.state["text"] = "<html>nope</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_pages(credentials=CREDS)


async def test_a_scalar_answer_is_a_plain_error(sp):
    sp.state["data"] = 5
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_pages(credentials=CREDS)


async def test_a_redirect_is_not_followed(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "evil.example.com":
            raise AssertionError("a redirect was followed")
        return httpx.Response(302, headers={"location": "https://evil.example.com/x"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(ValueError, match="redirected"):
        await server_module.list_pages(credentials=CREDS)


async def test_odd_shapes_do_not_crash(sp):
    sp.state["data"] = {"unexpected": 1}
    assert (await server_module.list_pages(credentials=CREDS))["pages"] == []
    assert (await server_module.list_components(credentials=CREDS, page_id=PAGE))[
        "components"
    ] == []
    assert (await server_module.list_incidents(credentials=CREDS, page_id=PAGE))["incidents"] == []
    sp.state["data"] = [1, None, {"id": "i", "components": "x", "incident_updates": "y"}]
    row = (await server_module.list_incidents(credentials=CREDS, page_id=PAGE))["incidents"][0]
    assert row["components"] == [] and row["latest_update"] is None


# --- over the real server ----------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_pages",
        "get_page",
        "list_components",
        "get_component",
        "get_component_uptime",
        "list_component_groups",
        "list_incidents",
        "list_unresolved_incidents",
        "list_maintenances",
        "get_incident",
        "list_metrics",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.fixture
def served(sp, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_statuspage(sp, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_incidents", {"page_id": PAGE, "limit": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["incidents"][0]["id"] == INC


async def test_a_refusal_over_the_server_is_an_error_result(sp, served):
    async with Client(server_module.server.mcp) as client:
        bad_id = await client.call_tool("get_page", {"page_id": "../x"})
        bad_kind = await client.call_tool("list_maintenances", {"page_id": PAGE, "kind": "past"})
    assert bad_id.is_error is True and bad_kind.is_error is True
    assert not sp.calls


async def test_no_headers_over_the_server_names_the_header(sp, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_pages", {})
    assert result.is_error is True
    assert "X-Statuspage-Api-Key" in result.content[0].text


@pytest.mark.parametrize("name", ["unresolved", "scheduled", "upcoming", "active_maintenance"])
async def test_an_id_that_names_a_collection_is_an_error_not_an_empty_record(sp, name):
    # These pass the id check and hit the list endpoint, which answers with a list.
    sp.state["data"] = [INCIDENT]
    with pytest.raises(ValueError, match="no incident for that id"):
        await server_module.get_incident(credentials=CREDS, page_id=PAGE, incident_id=name)


@pytest.mark.parametrize("data", [{}, {"error": "nope"}, {"id": "x", "error": "nope"}, [], 5])
async def test_a_single_record_call_never_returns_an_all_null_record(sp, data):
    sp.state["data"] = data
    if data == 5:
        with pytest.raises(ValueError, match="unexpected response"):
            await server_module.get_page(credentials=CREDS, page_id=PAGE)
        return
    for call, kwargs in (
        (server_module.get_page, {}),
        (server_module.get_component, {"component_id": COMP}),
        (server_module.get_component_uptime, {"component_id": COMP}),
        (server_module.get_incident, {"incident_id": INC}),
    ):
        with pytest.raises(ValueError, match="Statuspage returned no"):
            await call(credentials=CREDS, page_id=PAGE, **kwargs)


async def test_list_metrics_accepts_a_lone_object_as_well_as_a_list(sp):
    sp.state["data"] = METRIC
    result = await server_module.list_metrics(credentials=CREDS, page_id=PAGE)
    assert result["count"] == 1 and result["metrics"][0]["name"] == "Latency"


async def test_the_newest_update_is_chosen_by_time_not_by_position(sp):
    older_first = {**INCIDENT, "incident_updates": list(reversed(INCIDENT["incident_updates"]))}
    sp.state["data"] = [older_first]
    row = (await server_module.list_incidents(credentials=CREDS, page_id=PAGE))["incidents"][0]
    assert row["latest_update"]["id"] == "u2"


async def test_get_incident_says_when_updates_were_cut(sp):
    many = {**INCIDENT, "incident_updates": [{"id": f"u{i}", "body": "b"} for i in range(80)]}
    sp.state["data"] = many
    result = await server_module.get_incident(credentials=CREDS, page_id=PAGE, incident_id=INC)
    assert len(result["updates"]) == 50 and result["updates_truncated"] is True
    sp.state["data"] = INCIDENT
    result = await server_module.get_incident(credentials=CREDS, page_id=PAGE, incident_id=INC)
    assert result["updates_truncated"] is False


async def test_user_typed_fields_are_cut(sp):
    sp.state["data"] = [
        {**PAGE_ROW, "subdomain": "s" * 5000, "domain": "d" * 5000, "url": "u" * 5000}
    ]
    page = (await server_module.list_pages(credentials=CREDS))["pages"][0]
    assert all(len(page[k]) == 303 for k in ("subdomain", "domain", "url"))
    sp.state["data"] = [{**METRIC, "suffix": "x" * 5000}]
    metric = (await server_module.list_metrics(credentials=CREDS, page_id=PAGE))["metrics"][0]
    assert len(metric["suffix"]) == 303
    sp.state["data"] = {"id": COMP, "name": "API", "warnings": "w" * 5000}
    uptime = await server_module.get_component_uptime(
        credentials=CREDS, page_id=PAGE, component_id=COMP
    )
    assert len(uptime["warnings"]) == 303
