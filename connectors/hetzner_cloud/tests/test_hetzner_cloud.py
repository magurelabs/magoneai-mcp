"""No credentials and no network: Hetzner Cloud is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.hetzner_cloud.server")
api_module = importlib.import_module("connectors.hetzner_cloud._api")

TOKEN = "hetznerFakeTokenForTests0123456789abcdef"
CREDS = {"hetzner_cloud_token": TOKEN}
HEADERS = {"x-hetzner-cloud-token": TOKEN}

SERVER = {
    "id": 42,
    "name": "web-1",
    "status": "running",
    "created": "2026-01-01T00:00:00+00:00",
    "root_password": "do-not-return",
    "user_data": "#cloud-config secret",
    "server_type": {"name": "cx22", "cores": 2, "memory": 4, "disk": 40, "prices": [{"x": 1}]},
    "location": {"name": "fsn1", "city": "Falkenstein", "country": "DE", "latitude": 1.0},
    "image": {"id": 1, "name": "ubuntu-24.04", "type": "system", "description": "big"},
    "public_net": {
        "ipv4": {"ip": "203.0.113.5", "blocked": False, "dns_ptr": "p" * 400},
        "ipv6": {"ip": "2001:db8::/64", "blocked": False},
        "firewalls": [{"id": 7, "status": "applied"}],
        "floating_ips": [9],
    },
    "private_net": [{"network": 3, "ip": "10.0.0.2", "mac_address": "aa:bb"}],
    "volumes": [11],
    "load_balancers": [13],
    "protection": {"delete": False, "rebuild": False},
    "labels": {"env": "prod", "note": "n" * 400},
}
PAGE = {"page": 1, "per_page": 25, "next_page": 2, "last_page": 4, "total_entries": 90}
SECRET_TEXT = "do-not-return"


def listing(key, rows):
    return {key: rows, "meta": {"pagination": PAGE}}


@pytest.fixture
def hz(monkeypatch):
    """Answer Hetzner; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"code": "boom", "message": "it broke"}},
        "headers": {},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.hetzner.cloud" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"], headers=state["headers"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/v1/servers": listing("servers", [SERVER]),
            "/v1/servers/42": {"server": SERVER},
            "/v1/servers/42/metrics": {
                "metrics": {
                    "start": "2026-01-01T00:00:00Z",
                    "end": "2026-01-01T01:00:00Z",
                    "step": 60,
                    "time_series": {"cpu": {"values": [[i, "1.5"] for i in range(800)]}},
                }
            },
            "/v1/volumes": listing(
                "volumes",
                [{"id": 11, "name": "data", "size": 50, "status": "available", "server": 42}],
            ),
            "/v1/networks": listing(
                "networks",
                [{"id": 3, "name": "net", "ip_range": "10.0.0.0/16", "servers": [42]}],
            ),
            "/v1/firewalls": listing(
                "firewalls",
                [
                    {
                        "id": 7,
                        "name": "fw",
                        "rules": [
                            {
                                "direction": "in",
                                "protocol": "tcp",
                                "port": "22",
                                "source_ips": ["0.0.0.0/0"],
                                "description": "ssh",
                            }
                        ],
                        "applied_to": [{"type": "server", "server": {"id": 42}}],
                    }
                ],
            ),
            "/v1/load_balancers": listing(
                "load_balancers",
                [
                    {
                        "id": 13,
                        "name": "lb",
                        "algorithm": {"type": "round_robin"},
                        "public_net": {"enabled": True, "ipv4": {"ip": "203.0.113.9"}},
                        "services": [{"protocol": "http", "listen_port": 80, "http": {"x": 1}}],
                        "targets": [{"type": "server", "server": {"id": 42}}],
                    }
                ],
            ),
            "/v1/primary_ips": listing(
                "primary_ips",
                [
                    {
                        "id": 5,
                        "ip": "203.0.113.5",
                        "type": "ipv4",
                        "assignee_type": "server",
                        "assignee_id": 42,
                    }
                ],
            ),
            "/v1/server_types": listing(
                "server_types",
                [
                    {
                        "id": 1,
                        "name": "cx22",
                        "cores": 2,
                        "deprecation": None,
                        "prices": [
                            {
                                "location": "fsn1",
                                "price_hourly": {"net": "0.01", "gross": "0.012"},
                                "price_monthly": {"net": "4", "gross": "4.8"},
                            }
                        ],
                    }
                ],
            ),
            "/v1/pricing": {
                "pricing": {"currency": "EUR", "vat_rate": "19.00", "server_types": [{"big": 1}]}
            },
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


# --- the token is a bearer header, and the host is fixed ------------------------


async def test_the_token_is_a_header_and_never_in_the_url(hz):
    await server_module.list_servers(credentials=CREDS)
    request = hz.calls[-1]
    assert TOKEN not in str(request.url) and request.url.host == "api.hetzner.cloud"


@pytest.mark.parametrize("creds", [None, {}, {"hetzner_cloud_token": "  "}])
async def test_a_missing_token_names_the_header(hz, creds):
    with pytest.raises(ValueError, match="X-Hetzner-Cloud-Token"):
        await server_module.list_servers(credentials=creds)
    assert not hz.calls


async def test_a_non_ascii_token_is_a_plain_error(hz):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_servers(credentials={"hetzner_cloud_token": "tökën"})
    assert not hz.calls


# --- ids and filters are checked before they reach a path or a query ------------

BAD_IDS = ["", "abc", "../x", "1/metrics", "1?x=1", "-1", "1.5", "1" * 19, "4 2"]


@pytest.mark.parametrize("bad", BAD_IDS)
async def test_a_bad_server_id_is_refused_without_a_request(hz, bad):
    with pytest.raises(ValueError, match="server_id must be a number"):
        await server_module.get_server(credentials=CREDS, server_id=bad)
    assert not hz.calls


async def test_a_numeric_id_with_spaces_is_stripped_not_sent_raw(hz):
    await server_module.get_server(credentials=CREDS, server_id=" 42 ")
    assert hz.calls[-1].url.path == "/v1/servers/42"


async def test_a_newline_in_an_id_is_stripped_not_sent(hz):
    await server_module.get_server(credentials=CREDS, server_id="42\n")
    assert hz.calls[-1].url.path == "/v1/servers/42"


@pytest.mark.parametrize("bad", ["x=1;rm", "a" * 201, "env=\nprod", "env=$(x)", "{a}", "a&b=c"])
async def test_a_bad_label_selector_is_refused(hz, bad):
    with pytest.raises(ValueError, match="label_selector"):
        await server_module.list_servers(credentials=CREDS, label_selector=bad)
    assert not hz.calls


@pytest.mark.parametrize("good", ["env=prod", "env in (prod,staging)", "!legacy", "a!=b,c"])
async def test_a_real_label_selector_is_sent(hz, good):
    await server_module.list_servers(credentials=CREDS, label_selector=good)
    assert _params(hz.calls[-1])["label_selector"] == good


@pytest.mark.parametrize("bad", ["", "paused", "RUNNING"])
async def test_a_bad_status_is_refused_or_ignored_when_blank(hz, bad):
    if bad == "":
        await server_module.list_servers(credentials=CREDS, status=bad)
        assert "status" not in _params(hz.calls[-1])
        return
    with pytest.raises(ValueError, match="status must be one of"):
        await server_module.list_servers(credentials=CREDS, status=bad)
    assert not hz.calls


async def test_a_bad_sort_is_refused(hz):
    with pytest.raises(ValueError, match="sort must be one of"):
        await server_module.list_servers(credentials=CREDS, sort="name:sideways")
    assert not hz.calls


async def test_a_volume_status_the_server_list_accepts_is_refused_for_volumes(hz):
    with pytest.raises(ValueError, match="status must be one of: available, creating"):
        await server_module.list_volumes(credentials=CREDS, status="running")
    assert not hz.calls


@pytest.mark.parametrize(("page", "per_page"), [(0, 25), (1001, 25), (1, 0), (1, 51), (True, 25)])
async def test_paging_is_bounded_and_refused_without_a_request(hz, page, per_page):
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_servers(credentials=CREDS, page=page, per_page=per_page)
    assert not hz.calls


async def test_the_page_edges_are_accepted(hz):
    await server_module.list_servers(credentials=CREDS, page=1000, per_page=50)
    assert _params(hz.calls[-1]) == {"page": "1000", "per_page": "50"}


async def test_a_control_character_in_a_name_is_refused(hz):
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_servers(credentials=CREDS, name="a\x00b")
    assert not hz.calls


async def test_an_overlong_name_is_refused(hz):
    with pytest.raises(ValueError, match="the limit is 200"):
        await server_module.list_servers(credentials=CREDS, name="n" * 201)
    assert not hz.calls


# --- servers ---------------------------------------------------------------------


async def test_list_servers_returns_an_allowlist_and_no_secrets(hz):
    result = await server_module.list_servers(credentials=CREDS)
    text = repr(result)
    assert SECRET_TEXT not in text and "cloud-config" not in text
    assert "mac_address" not in text and "latitude" not in text
    row = result["servers"][0]
    assert row["id"] == 42 and row["status"] == "running"
    assert row["server_type"] == {
        "name": "cx22",
        "cores": 2,
        "memory": 4,
        "disk": 40,
        "cpu_type": None,
        "architecture": None,
        "storage_type": None,
    }
    assert row["location"]["name"] == "fsn1"
    assert row["firewall_ids"] == [7] and row["volume_ids"] == [11]


async def test_free_text_is_cut_and_labels_are_bounded(hz):
    big = {**SERVER, "labels": {f"k{i}": "v" for i in range(80)}}
    hz.state["data"] = listing("servers", [big])
    result = await server_module.list_servers(credentials=CREDS)
    assert len(result["servers"][0]["labels"]) == 50
    hz.state["data"] = None
    again = await server_module.list_servers(credentials=CREDS)
    row = again["servers"][0]
    assert row["labels"]["note"].endswith("...") and len(row["labels"]["note"]) == 303
    assert row["public_ipv4"]["dns_ptr"].endswith("...")


async def test_paging_numbers_come_back_and_no_url_is_followed(hz):
    result = await server_module.list_servers(credentials=CREDS, page=1, per_page=25)
    assert result["page"] == 1 and result["next_page"] == 2 and result["total_entries"] == 90
    assert len(hz.calls) == 1


async def test_the_last_page_has_no_next_page(hz):
    hz.state["data"] = {"servers": [], "meta": {"pagination": {**PAGE, "next_page": None}}}
    result = await server_module.list_servers(credentials=CREDS)
    assert "next_page" not in result and result["count"] == 0


async def test_filters_are_sent_as_query_parameters(hz):
    await server_module.list_servers(
        credentials=CREDS, name="web-1", status="running", label_selector="env=prod", sort="id:desc"
    )
    assert _params(hz.calls[-1]) == {
        "page": "1",
        "per_page": "25",
        "name": "web-1",
        "status": "running",
        "label_selector": "env=prod",
        "sort": "id:desc",
    }


async def test_get_server_returns_one_server(hz):
    result = await server_module.get_server(credentials=CREDS, server_id="42")
    assert result["name"] == "web-1" and SECRET_TEXT not in repr(result)


async def test_get_server_without_a_server_in_the_answer_is_an_error(hz):
    hz.state["data"] = {"error": "x"}
    with pytest.raises(ValueError, match="no server"):
        await server_module.get_server(credentials=CREDS, server_id="42")


# --- metrics ---------------------------------------------------------------------

START, END = "2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z"


async def test_metrics_are_cut_to_the_point_limit_and_say_so(hz):
    result = await server_module.get_server_metrics(
        credentials=CREDS, server_id="42", metric="cpu", start=START, end=END, step=60
    )
    assert len(result["series"]["cpu"]) == 500 and result["truncated"] is True
    assert _params(hz.calls[-1]) == {"type": "cpu", "start": START, "end": END, "step": "60"}


async def test_a_short_series_is_not_marked_truncated(hz):
    hz.state["data"] = {
        "metrics": {
            "start": START,
            "end": END,
            "step": 60,
            "time_series": {"cpu": {"values": [[1, "2"]]}},
        }
    }
    result = await server_module.get_server_metrics(
        credentials=CREDS, server_id="42", metric="cpu", start=START, end=END
    )
    assert result["truncated"] is False and "step" not in _params(hz.calls[-1])


async def test_too_many_series_are_cut_and_marked(hz):
    many = {f"s{i}": {"values": []} for i in range(20)}
    hz.state["data"] = {"metrics": {"time_series": many}}
    result = await server_module.get_server_metrics(
        credentials=CREDS, server_id="42", metric="disk", start=START, end=END
    )
    assert len(result["series"]) == 12 and result["truncated"] is True


@pytest.mark.parametrize(
    "bad", ["", "yesterday", "2026-01-01", "2026-01-01 00:00:00", "2026-01-01T00:00:00"]
)
async def test_a_bad_time_is_refused_without_a_request(hz, bad):
    with pytest.raises(ValueError, match="start must be"):
        await server_module.get_server_metrics(
            credentials=CREDS, server_id="42", metric="cpu", start=bad, end=END
        )
    assert not hz.calls


@pytest.mark.parametrize("good", ["2026-01-01T00:00:00Z", "2026-01-01T00:00:00.5+02:00"])
async def test_good_times_are_sent(hz, good):
    await server_module.get_server_metrics(
        credentials=CREDS, server_id="42", metric="cpu", start=good, end=END
    )
    assert _params(hz.calls[-1])["start"] == good


@pytest.mark.parametrize("step", [0, 86401, -5, True])
async def test_a_bad_step_is_refused(hz, step):
    with pytest.raises(ValueError, match="step must be"):
        await server_module.get_server_metrics(
            credentials=CREDS, server_id="42", metric="cpu", start=START, end=END, step=step
        )
    assert not hz.calls


async def test_a_bad_metric_is_refused_when_called_directly(hz):
    with pytest.raises(ValueError, match="metric must be"):
        await server_module.get_server_metrics(
            credentials=CREDS, server_id="42", metric="memory", start=START, end=END
        )
    assert not hz.calls


# --- the other lists -------------------------------------------------------------


async def test_list_volumes(hz):
    result = await server_module.list_volumes(credentials=CREDS, status="available")
    assert result["volumes"][0]["size"] == 50 and _params(hz.calls[-1])["status"] == "available"


async def test_list_networks(hz):
    result = await server_module.list_networks(credentials=CREDS)
    assert result["networks"][0]["server_ids"] == [42]


async def test_list_firewalls_keeps_the_rules(hz):
    result = await server_module.list_firewalls(credentials=CREDS)
    rule = result["firewalls"][0]["rules"][0]
    assert rule["port"] == "22" and rule["source_ips"] == ["0.0.0.0/0"]
    assert result["firewalls"][0]["applied_to"][0]["server_id"] == 42


async def test_list_load_balancers_drops_service_internals(hz):
    result = await server_module.list_load_balancers(credentials=CREDS)
    row = result["load_balancers"][0]
    assert row["algorithm"] == "round_robin" and row["public_ipv4"] == "203.0.113.9"
    assert row["services"] == [
        {"protocol": "http", "listen_port": 80, "destination_port": None, "proxyprotocol": None}
    ]


async def test_list_primary_ips(hz):
    result = await server_module.list_primary_ips(credentials=CREDS, ip="203.0.113.5")
    assert result["primary_ips"][0]["assignee_id"] == 42
    assert _params(hz.calls[-1])["ip"] == "203.0.113.5"


async def test_list_server_types_flattens_prices(hz):
    result = await server_module.list_server_types(credentials=CREDS)
    price = result["server_types"][0]["prices"][0]
    assert price["monthly_gross"] == "4.8" and price["hourly_net"] == "0.01"
    assert result["server_types"][0]["deprecated"] is False


async def test_get_pricing_leaves_out_the_per_type_tables(hz):
    result = await server_module.get_pricing(credentials=CREDS)
    assert result["currency"] == "EUR" and result["vat_rate"] == "19.00"
    assert "server_types" not in result


# --- errors ----------------------------------------------------------------------


async def test_an_upstream_error_never_echoes_the_token(hz):
    hz.state["status"] = 401
    hz.state["body"] = {"error": {"code": "unauthorized", "message": f"bad token {TOKEN} here"}}
    with pytest.raises(ValueError) as caught:
        await server_module.list_servers(credentials=CREDS)
    assert TOKEN not in str(caught.value) and "401" in str(caught.value)
    assert "X-Hetzner-Cloud-Token" in str(caught.value)


@pytest.mark.parametrize(("status", "hint"), [(404, "Check the id"), (410, "retired")])
async def test_error_hints(hz, status, hint):
    hz.state["status"] = status
    with pytest.raises(ValueError, match=hint):
        await server_module.get_server(credentials=CREDS, server_id="42")


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c")])
async def test_a_transport_failure_is_a_plain_error(hz, exc):
    hz.state["raise_"] = exc
    with pytest.raises(ValueError, match="Hetzner Cloud"):
        await server_module.list_servers(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(hz):
    hz.state["text"] = "<html>not json</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_servers(credentials=CREDS)


async def test_a_json_list_answer_is_a_plain_error(hz):
    hz.state["data"] = [1, 2]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_servers(credentials=CREDS)


# --- annotations and the real header path ----------------------------------------


EXPECTED_TOOLS = {
    "list_servers",
    "get_server",
    "get_server_metrics",
    "list_volumes",
    "list_networks",
    "list_firewalls",
    "list_load_balancers",
    "list_primary_ips",
    "list_server_types",
    "get_pricing",
}


async def test_every_tool_is_read_only_and_there_are_ten():
    async with Client(server_module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED_TOOLS
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(hz, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_hetzner(hz, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_servers", {"per_page": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["servers"][0]["id"] == 42
    assert hz.calls[-1].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_a_refusal_over_the_server_is_an_error_result(hz, served):
    async with Client(server_module.server.mcp) as client:
        bad_id = await client.call_tool("get_server", {"server_id": "../x"})
        bad_metric = await client.call_tool(
            "get_server_metrics",
            {"server_id": "42", "metric": "memory", "start": START, "end": END},
        )
    assert bad_id.is_error is True and bad_metric.is_error is True
    assert not hz.calls


async def test_no_headers_over_the_server_names_the_header(hz, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_servers", {})
    assert result.is_error is True
    assert "X-Hetzner-Cloud-Token" in result.content[0].text


# --- review fixes: nothing is shortened without saying so ----------------------------


async def test_a_long_firewall_rule_keeps_its_real_total(hz):
    rule = {
        "direction": "in",
        "protocol": "tcp",
        "port": "22",
        "source_ips": [f"10.0.{i // 250}.{i % 250}/32" for i in range(300)],
    }
    hz.state["data"] = listing("firewalls", [{"id": 7, "name": "fw", "rules": [rule]}])
    row = (await server_module.list_firewalls(credentials=CREDS))["firewalls"][0]
    assert len(row["rules"][0]["source_ips"]) == 200 and row["rules"][0]["source_ips_total"] == 300
    assert row["rules"][0]["destination_ips_total"] == 0 and row["rules_total"] == 1


async def test_a_firewall_rule_count_over_the_cap_is_reported(hz):
    rules = [{"direction": "in", "protocol": "tcp", "port": str(i)} for i in range(80)]
    hz.state["data"] = listing("firewalls", [{"id": 7, "name": "fw", "rules": rules}])
    row = (await server_module.list_firewalls(credentials=CREDS))["firewalls"][0]
    assert len(row["rules"]) == 50 and row["rules_total"] == 80


async def test_firewall_applied_to_shows_label_selector_matches(hz):
    applied = [
        {
            "type": "label_selector",
            "label_selector": {"selector": "env=prod"},
            "applied_to_resources": [{"type": "server", "server": {"id": 42}}],
        }
    ]
    hz.state["data"] = listing("firewalls", [{"id": 7, "name": "fw", "applied_to": applied}])
    row = (await server_module.list_firewalls(credentials=CREDS))["firewalls"][0]
    assert row["applied_to"][0]["matched_server_ids"] == [42]
    assert row["applied_to"][0]["label_selector"] == "env=prod"


async def test_primary_ips_refuse_a_sort_hetzner_does_not_allow(hz):
    with pytest.raises(ValueError, match="sort must be one of"):
        await server_module.list_primary_ips(credentials=CREDS, sort="name")
    assert not hz.calls
    await server_module.list_primary_ips(credentials=CREDS, sort="created:desc")
    assert _params(hz.calls[-1])["sort"] == "created:desc"


async def test_server_types_take_only_id_and_name_sorts(hz):
    with pytest.raises(ValueError, match="sort must be one of"):
        await server_module.list_server_types(credentials=CREDS, sort="created")
    await server_module.list_server_types(credentials=CREDS, sort="name:asc")
    assert _params(hz.calls[-1])["sort"] == "name:asc"


async def test_a_type_deprecated_in_one_location_is_marked_deprecated(hz):
    kind = {
        "id": 1,
        "name": "cx22",
        "deprecation": None,
        "locations": [
            {
                "name": "fsn1",
                "available": True,
                "recommended": False,
                "deprecation": {"unavailable_after": "2026-06-01T00:00:00Z", "announced": "x"},
            },
            {"name": "nbg1", "available": True, "recommended": True, "deprecation": None},
        ],
    }
    hz.state["data"] = listing("server_types", [kind])
    row = (await server_module.list_server_types(credentials=CREDS))["server_types"][0]
    assert row["deprecated"] is True
    assert row["locations"][0]["unavailable_after"] == "2026-06-01T00:00:00Z"
    assert row["locations"][1]["unavailable_after"] is None


async def test_a_type_with_no_location_deprecation_is_not_deprecated(hz):
    kind = {"id": 1, "name": "cx22", "locations": [{"name": "fsn1", "deprecation": None}]}
    hz.state["data"] = listing("server_types", [kind])
    row = (await server_module.list_server_types(credentials=CREDS))["server_types"][0]
    assert row["deprecated"] is False


async def test_a_primary_ip_location_is_read_from_location(hz):
    row = {"id": 5, "ip": "203.0.113.5", "location": {"name": "fsn1", "city": "Falkenstein"}}
    hz.state["data"] = listing("primary_ips", [row])
    result = await server_module.list_primary_ips(credentials=CREDS)
    assert result["primary_ips"][0]["location"]["name"] == "fsn1"


async def test_the_rate_limit_reset_is_a_readable_utc_time(hz):
    hz.state["status"] = 429
    hz.state["headers"] = {"RateLimit-Reset": "1790000000"}
    with pytest.raises(ValueError, match=r"resets at 2026-09-2\d \d\d:\d\d:\d\d UTC"):
        await server_module.list_servers(credentials=CREDS)
    hz.state["headers"] = {"RateLimit-Reset": "soon"}
    with pytest.raises(ValueError) as caught:
        await server_module.list_servers(credentials=CREDS)
    assert "resets" not in str(caught.value) and "Rate limited" in str(caught.value)


async def test_a_redirect_is_reported_not_followed_or_returned_as_data(hz):
    hz.state["status"] = 302
    hz.state["body"] = {"servers": [{"id": 1}]}
    with pytest.raises(ValueError, match="redirected"):
        await server_module.list_servers(credentials=CREDS)
    assert len(hz.calls) == 1
