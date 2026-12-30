"""No credentials and no network: Scaleway is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.scaleway.server")
api_module = importlib.import_module("connectors.scaleway._api")

KEY = "11111111-2222-3333-4444-555555555555"
CREDS = {"scaleway_secret_key": KEY}
HEADERS = {"x-scaleway-secret-key": KEY}
ID = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"
ORG = "7ba7b810-9dad-11d1-80b4-00c04fd430c9"
SECRET = "do-not-return"

SERVER = {
    "id": ID,
    "name": "web-1",
    "project": ORG,
    "state": "running",
    "commercial_type": "DEV1-S",
    "arch": "x86_64",
    "zone": "fr-par-1",
    "admin_password_encrypted_value": SECRET,
    "admin_password_encryption_ssh_key_id": SECRET,
    "tags": ["t" * 400] + [f"k{i}" for i in range(80)],
    "image": {"id": ID, "name": "ubuntu", "extra": SECRET},
    "public_ips": [{"id": ID, "address": "203.0.113.5", "family": "inet", "gateway": SECRET}],
    "ipv6": {"address": "2001:db8::1", "gateway": "2001:db8::", "netmask": "64"},
    "security_group": {"id": ID, "name": "sg", "extra": SECRET},
    "volumes": {
        "0": {
            "id": ID,
            "name": "root",
            "size": 10,
            "volume_type": "l_ssd",
            "boot": True,
            "export_uri": SECRET,
        }
    },
    "private_nics": [
        {"id": ID, "private_network_id": ID, "mac_address": SECRET, "state": "available"}
    ],
    "maintenances": [{"reason": "x"}],
    "filesystems": [{"x": SECRET}],
}


@pytest.fixture
def sc(monkeypatch):
    """Answer Scaleway; record what was asked. `state` switches behaviour."""
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"message": "boom"},
        "raise_": None,
        "data": None,
        "text": None,
        "headers": {"x-total-count": "90"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.scaleway.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["X-Auth-Token"] == KEY
        assert "authorization" not in request.headers
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        p = "/instance/v1/zones/fr-par-1"
        pages = {
            "/account/v3/projects": {
                "projects": [
                    {"id": ID, "name": "p", "organization_id": ORG, "qualification": SECRET}
                ],
                "total_count": 3,
            },
            f"{p}/servers": {"servers": [SERVER]},
            f"{p}/servers/{ID}": {"server": SERVER},
            f"{p}/volumes": {
                "volumes": [
                    {
                        "id": ID,
                        "name": "v",
                        "size": 5,
                        "volume_type": "b_ssd",
                        "export_uri": SECRET,
                        "server": {"id": ID, "name": "web-1"},
                    }
                ]
            },
            f"{p}/ips": {
                "ips": [
                    {
                        "id": ID,
                        "address": "203.0.113.5",
                        "type": "routed_ipv4",
                        "reverse": "r.example",
                        "ipam_id": SECRET,
                    }
                ]
            },
            f"{p}/security_groups": {
                "security_groups": [
                    {"id": ID, "name": "sg", "stateful": True, "servers": [{"id": 1}, {"id": 2}]}
                ]
            },
            f"{p}/security_groups/{ID}/rules": {
                "rules": [
                    {
                        "id": ID,
                        "protocol": "TCP",
                        "direction": "inbound",
                        "action": "accept",
                        "ip_range": "0.0.0.0/0",
                        "dest_port_from": 22,
                        "zone": "x",
                    }
                ]
            },
            "/k8s/v1/regions/fr-par/clusters": {
                "clusters": [
                    {
                        "id": ID,
                        "name": "k",
                        "status": "ready",
                        "version": "1.30",
                        "open_id_connect_config": SECRET,
                        "apiserver_cert_sans": [SECRET],
                    }
                ],
                "total_count": 1,
            },
            "/lb/v1/zones/fr-par-1/lbs": {
                "lbs": [
                    {
                        "id": ID,
                        "name": "lb",
                        "status": "ready",
                        "ip": [{"id": ID, "ip_address": "203.0.113.9"}],
                        "subscriber": SECRET,
                    }
                ],
                "total_count": 30,
            },
            "/rdb/v1/regions/fr-par/instances": {
                "instances": [
                    {
                        "id": ID,
                        "name": "db",
                        "engine": "PostgreSQL-15",
                        "endpoint": {"ip": "10.0.0.1", "port": 5432},
                        "settings": [{"name": SECRET}],
                        "read_replicas": [{}, {}],
                    }
                ],
                "total_count": 1,
            },
        }
        data = state["data"] if state["data"] is not None else pages[request.url.path]
        return httpx.Response(200, json=data, headers=state["headers"])

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _params(call: httpx.Request) -> dict:
    return dict(call.url.params)


# --- the key is a header, and the host is fixed ----------------------------------


async def test_the_key_is_a_header_and_never_in_the_url(sc):
    await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert KEY not in str(sc.calls[-1].url) and sc.calls[-1].url.host == "api.scaleway.com"


@pytest.mark.parametrize("creds", [None, {}, {"scaleway_secret_key": "  "}])
async def test_a_missing_key_names_the_header(sc, creds):
    with pytest.raises(ValueError, match="X-Scaleway-Secret-Key"):
        await server_module.list_servers(credentials=creds, zone_name="fr-par-1")
    assert not sc.calls


async def test_a_non_ascii_key_is_a_plain_error(sc):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_servers(
            credentials={"scaleway_secret_key": "kéy"}, zone_name="fr-par-1"
        )


# --- zone and region come from a fixed table --------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "fr-par",
        "FR-PAR-1",
        "fr-par-1/../x",
        "evil.example.com",
        "fr-par-1.evil.com",
        "fr-par-9",
        "fr-par-\n1",
    ],
)
async def test_a_zone_outside_the_table_is_refused_without_a_request(sc, bad):
    with pytest.raises(ValueError, match="zone must be one of"):
        await server_module.list_servers(credentials=CREDS, zone_name=bad)
    assert not sc.calls


@pytest.mark.parametrize("bad", ["", "fr-par-1", "FR-PAR", "../x", "evil.example.com", "us-east"])
async def test_a_region_outside_the_table_is_refused(sc, bad):
    with pytest.raises(ValueError, match="region must be one of"):
        await server_module.list_kubernetes_clusters(credentials=CREDS, region_name=bad)
    assert not sc.calls


@pytest.mark.parametrize("zone", list(api_module.ZONES))
async def test_every_documented_zone_is_accepted(sc, zone):
    sc.state["data"] = {"servers": []}
    await server_module.list_servers(credentials=CREDS, zone_name=zone)
    assert sc.calls[-1].url.path == f"/instance/v1/zones/{zone}/servers"


# --- ids and filters are checked before they reach a path or a query ---------------


@pytest.mark.parametrize(
    "bad", ["", "abc", "../x", ID + "/x", ID + "?x=1", ID[:-1], ID + "0", "g" * 36]
)
async def test_a_bad_server_id_is_refused_without_a_request(sc, bad):
    with pytest.raises(ValueError, match="server_id must be an id"):
        await server_module.get_server(credentials=CREDS, zone_name="fr-par-1", server_id=bad)
    assert not sc.calls


async def test_an_id_is_lowercased_and_stripped(sc):
    await server_module.get_server(
        credentials=CREDS, zone_name="fr-par-1", server_id=f" {ID.upper()} "
    )
    assert sc.calls[-1].url.path.endswith(f"/servers/{ID}")


async def test_a_bad_project_id_is_refused(sc):
    with pytest.raises(ValueError, match="project_id must be an id"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", project_id="x")
    assert not sc.calls


async def test_a_blank_project_id_is_ignored(sc):
    await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", project_id="  ")
    assert "project" not in _params(sc.calls[-1])


async def test_the_organization_id_is_required_and_checked(sc):
    with pytest.raises(ValueError, match="organization_id must be an id"):
        await server_module.list_projects(credentials=CREDS, organization_id="")
    assert not sc.calls


@pytest.mark.parametrize("bad", ["paused", "RUNNING"])
async def test_a_bad_state_is_refused(sc, bad):
    with pytest.raises(ValueError, match="state must be one of"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", state=bad)
    assert not sc.calls


async def test_bad_volume_type_order_and_status_are_refused(sc):
    with pytest.raises(ValueError, match="volume_type must be one of"):
        await server_module.list_volumes(credentials=CREDS, zone_name="fr-par-1", volume_type="x")
    with pytest.raises(ValueError, match="order must be one of"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", order="id")
    with pytest.raises(ValueError, match="status must be one of"):
        await server_module.list_kubernetes_clusters(
            credentials=CREDS, region_name="fr-par", status="exploding"
        )
    assert not sc.calls


@pytest.mark.parametrize(("page", "per"), [(0, 25), (10001, 25), (1, 0), (1, 101), (True, 25)])
async def test_paging_is_bounded(sc, page, per):
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_servers(
            credentials=CREDS, zone_name="fr-par-1", page=page, per_page=per
        )
    assert not sc.calls


async def test_the_paging_edges_are_accepted(sc):
    await server_module.list_servers(
        credentials=CREDS, zone_name="fr-par-1", page=10000, per_page=100
    )
    assert _params(sc.calls[-1])["page"] == "10000" and _params(sc.calls[-1])["per_page"] == "100"


async def test_a_control_character_in_a_name_is_refused(sc):
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", name="a\x00b")
    assert not sc.calls


# --- results are allowlisted -------------------------------------------------------


async def test_list_servers_returns_an_allowlist_and_no_secrets(sc):
    result = await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert SECRET not in repr(result) and "mac_address" not in repr(result)
    row = result["servers"][0]
    assert row["state"] == "running" and row["commercial_type"] == "DEV1-S"
    assert row["public_ips"][0]["address"] == "203.0.113.5"
    assert row["security_group"] == {"id": ID, "name": "sg"}
    assert row["volumes"]["0"]["size"] == 10 and row["maintenance_count"] == 1
    assert row["private_networks"] == [{"id": ID, "private_network_id": ID, "state": "available"}]


async def test_tags_are_bounded_and_clipped(sc):
    row = (await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1"))["servers"][0]
    assert len(row["tags"]) == 50 and row["tags"][0].endswith("...") and len(row["tags"][0]) == 303


async def test_filters_are_sent_as_query_parameters(sc):
    await server_module.list_servers(
        credentials=CREDS,
        zone_name="fr-par-1",
        project_id=ORG,
        name="web",
        state="stopped in place",
        order="creation_date_asc",
        page=2,
        per_page=10,
    )
    assert _params(sc.calls[-1]) == {
        "project": ORG,
        "name": "web",
        "state": "stopped in place",
        "order": "creation_date_asc",
        "page": "2",
        "per_page": "10",
    }


async def test_paging_uses_the_total_count_header(sc):
    result = await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", per_page=25)
    assert result["total"] == 90 and result["next_page"] == 2 and len(sc.calls) == 1
    sc.state["headers"] = {"x-total-count": "1"}
    last = await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert "next_page" not in last


async def test_without_a_total_a_full_page_hints_at_a_next_page(sc):
    sc.state["headers"] = {}
    sc.state["data"] = {"servers": [SERVER, SERVER]}
    full = await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", per_page=2)
    assert full["next_page"] == 2 and "total" not in full
    short = await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1", per_page=3)
    assert "next_page" not in short


async def test_get_server_returns_one_server(sc):
    result = await server_module.get_server(credentials=CREDS, zone_name="fr-par-1", server_id=ID)
    assert result["name"] == "web-1" and SECRET not in repr(result)


async def test_get_server_without_a_server_is_an_error(sc):
    sc.state["data"] = {"x": 1}
    with pytest.raises(ValueError, match="no server"):
        await server_module.get_server(credentials=CREDS, zone_name="fr-par-1", server_id=ID)


async def test_list_projects(sc):
    result = await server_module.list_projects(credentials=CREDS, organization_id=ORG)
    assert result["projects"][0]["name"] == "p" and SECRET not in repr(result)
    assert result["total"] == 3 and _params(sc.calls[-1])["organization_id"] == ORG
    assert _params(sc.calls[-1])["page_size"] == "25"


async def test_list_volumes_and_ips(sc):
    vols = await server_module.list_volumes(
        credentials=CREDS, zone_name="fr-par-1", volume_type="b_ssd"
    )
    assert vols["volumes"][0]["server"] == {"id": ID, "name": "web-1"} and SECRET not in repr(vols)
    assert _params(sc.calls[-1])["volume_type"] == "b_ssd"
    ips = await server_module.list_ips(credentials=CREDS, zone_name="fr-par-1")
    assert ips["ips"][0]["reverse"] == "r.example" and SECRET not in repr(ips)


async def test_security_groups_and_rules(sc):
    groups = await server_module.list_security_groups(credentials=CREDS, zone_name="fr-par-1")
    assert groups["security_groups"][0]["server_count"] == 2
    rules = await server_module.list_security_group_rules(
        credentials=CREDS, zone_name="fr-par-1", security_group_id=ID
    )
    assert rules["rules"][0]["ip_range"] == "0.0.0.0/0" and "zone" not in rules["rules"][0]


async def test_a_bad_security_group_id_is_refused(sc):
    with pytest.raises(ValueError, match="security_group_id must be an id"):
        await server_module.list_security_group_rules(
            credentials=CREDS, zone_name="fr-par-1", security_group_id="../x"
        )
    assert not sc.calls


async def test_kubernetes_clusters_leave_out_config(sc):
    result = await server_module.list_kubernetes_clusters(
        credentials=CREDS, region_name="fr-par", status="ready"
    )
    assert result["clusters"][0]["version"] == "1.30" and SECRET not in repr(result)
    assert _params(sc.calls[-1])["status"] == "ready" and result["total"] == 1


async def test_load_balancers(sc):
    result = await server_module.list_load_balancers(credentials=CREDS, zone_name="fr-par-1")
    assert result["load_balancers"][0]["ips"][0]["ip_address"] == "203.0.113.9"
    assert SECRET not in repr(result) and result["next_page"] == 2


async def test_database_instances_leave_out_settings(sc):
    result = await server_module.list_database_instances(credentials=CREDS, region_name="fr-par")
    row = result["instances"][0]
    assert row["engine"] == "PostgreSQL-15" and row["endpoints"][0]["port"] == 5432
    assert row["read_replica_count"] == 2 and SECRET not in repr(result)


# --- errors -----------------------------------------------------------------------


async def test_an_error_never_echoes_the_key(sc):
    sc.state["status"] = 403
    sc.state["body"] = {"message": f"denied for {KEY}"}
    with pytest.raises(ValueError) as caught:
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert KEY not in str(caught.value) and "403" in str(caught.value)
    assert "X-Scaleway-Secret-Key" in str(caught.value)


@pytest.mark.parametrize(("status", "hint"), [(404, "zone or region"), (429, "Rate limited")])
async def test_error_hints(sc, status, hint):
    sc.state["status"] = status
    with pytest.raises(ValueError, match=hint):
        await server_module.get_server(credentials=CREDS, zone_name="fr-par-1", server_id=ID)


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c")])
async def test_a_transport_failure_is_a_plain_error(sc, exc):
    sc.state["raise_"] = exc
    with pytest.raises(ValueError, match="Scaleway"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")


async def test_bad_shapes_are_plain_errors(sc):
    sc.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    sc.state["text"] = None
    sc.state["data"] = [1]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")


async def test_a_redirect_is_reported_not_followed_or_returned_as_data(sc):
    sc.state["status"] = 302
    sc.state["body"] = {"servers": [{"id": "x"}]}
    with pytest.raises(ValueError, match="redirected"):
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert len(sc.calls) == 1


# --- annotations and the real header path ------------------------------------------

EXPECTED = {
    "list_projects",
    "list_servers",
    "get_server",
    "list_volumes",
    "list_ips",
    "list_security_groups",
    "list_security_group_rules",
    "list_kubernetes_clusters",
    "list_load_balancers",
    "list_database_instances",
}


async def test_every_tool_is_read_only_and_there_are_ten():
    async with Client(server_module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED
    for tool in tools.values():
        a = tool.annotations
        assert a.read_only_hint is True and a.destructive_hint is False
        assert a.idempotent_hint is True and a.open_world_hint is False


@pytest.fixture
def served(sc, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_scaleway(sc, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_servers", {"zone_name": "fr-par-1"})
        bad = await client.call_tool("list_servers", {"zone_name": "evil.example.com"})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["servers"][0]["id"] == ID
    assert bad.is_error is True and len(sc.calls) == 1


async def test_no_headers_over_the_server_names_the_header(sc, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_servers", {"zone_name": "fr-par-1"})
    assert result.is_error is True and "X-Scaleway-Secret-Key" in result.content[0].text


# --- review fixes -------------------------------------------------------------------

ZONED = [
    ("get_server", {"server_id": ID}),
    ("list_volumes", {}),
    ("list_ips", {}),
    ("list_security_groups", {}),
    ("list_security_group_rules", {"security_group_id": ID}),
    ("list_load_balancers", {}),
    ("list_servers", {}),
]
REGIONAL = [("list_kubernetes_clusters", {}), ("list_database_instances", {})]


@pytest.mark.parametrize(("call", "extra"), ZONED)
async def test_every_zoned_tool_refuses_a_zone_outside_the_table(sc, call, extra):
    with pytest.raises(ValueError, match="zone must be one of"):
        await getattr(server_module, call)(credentials=CREDS, zone_name="evil.example.com", **extra)
    assert not sc.calls


@pytest.mark.parametrize(("call", "extra"), REGIONAL)
async def test_every_regional_tool_refuses_a_region_outside_the_table(sc, call, extra):
    with pytest.raises(ValueError, match="region must be one of"):
        await getattr(server_module, call)(
            credentials=CREDS, region_name="evil.example.com", **extra
        )
    assert not sc.calls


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
        await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert seen == ["api.scaleway.com"]


async def test_nested_objects_are_allowlisted(sc):
    sc.state["data"] = {
        "servers": [
            {
                **SERVER,
                "ipv6": {
                    "address": "2001:db8::1",
                    "gateway": "g",
                    "netmask": "64",
                    "extra": SECRET,
                },
                "public_ips": [
                    {"id": ID, "address": "1.2.3.4", "provisioning_mode": SECRET, "tags": [SECRET]}
                ],
            }
        ]
    }
    result = await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1")
    assert SECRET not in repr(result)

    sc.state["data"] = {
        "instances": [
            {
                "id": ID,
                "name": "db",
                "endpoints": [{"ip": "10.0.0.1", "port": 5432, "private_network": SECRET}],
                "volume": {"type": "bssd", "size": 10, "class": "bssd", "extra": SECRET},
            }
        ]
    }
    db = await server_module.list_database_instances(credentials=CREDS, region_name="fr-par")
    assert SECRET not in repr(db) and db["instances"][0]["volume"]["size"] == 10

    sc.state["data"] = {
        "lbs": [
            {
                "id": ID,
                "ip": [{"id": ID, "ip_address": "1.1.1.1", "x": SECRET}],
                "instances": [SECRET],
            }
        ]
    }
    lb = await server_module.list_load_balancers(credentials=CREDS, zone_name="fr-par-1")
    assert SECRET not in repr(lb)

    sc.state["data"] = {
        "clusters": [
            {
                "id": ID,
                "name": "k",
                "kubeconfig": SECRET,
                "apiserver_url": SECRET,
                "cluster_url": SECRET,
            }
        ]
    }
    k8s = await server_module.list_kubernetes_clusters(credentials=CREDS, region_name="fr-par")
    assert SECRET not in repr(k8s)

    sc.state["data"] = {
        "security_groups": [{"id": ID, "name": "g", "servers": [{"id": SECRET, "name": SECRET}]}]
    }
    sg = await server_module.list_security_groups(credentials=CREDS, zone_name="fr-par-1")
    assert SECRET not in repr(sg) and sg["security_groups"][0]["server_count"] == 1


async def test_lists_inside_a_record_are_bounded(sc):
    many = {
        **SERVER,
        "public_ips": [{"id": ID, "address": str(i)} for i in range(80)],
        "volumes": {str(i): {"id": ID, "size": 1} for i in range(80)},
        "private_nics": [{"id": ID} for _ in range(80)],
    }
    sc.state["data"] = {"servers": [many]}
    row = (await server_module.list_servers(credentials=CREDS, zone_name="fr-par-1"))["servers"][0]
    assert len(row["public_ips"]) == 50 and len(row["volumes"]) == 50
    assert len(row["private_networks"]) == 50


async def test_next_page_is_exact_at_the_total(sc):
    sc.state["headers"] = {"x-total-count": "50"}
    sc.state["data"] = {"servers": [SERVER]}
    end = await server_module.list_servers(
        credentials=CREDS, zone_name="fr-par-1", per_page=25, page=2
    )
    assert "next_page" not in end
    sc.state["headers"] = {"x-total-count": "51"}
    more = await server_module.list_servers(
        credentials=CREDS, zone_name="fr-par-1", per_page=25, page=2
    )
    assert more["next_page"] == 3


async def test_the_ip_name_filter_is_documented_as_matching_the_address():
    async with Client(server_module.server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert "address" in tools["list_ips"].description
    assert "tag order" not in tools["list_servers"].description
