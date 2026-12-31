"""No credentials and no network: UpCloud is an httpx.MockTransport.

The fixtures follow the shapes UpCloud's own SDK records from the live API.
"""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.upcloud.server")
api_module = importlib.import_module("connectors.upcloud._api")

TOKEN = "upcloudFakeTokenForTests0123456789abcdef"
CREDS = {"upcloud_api_token": TOKEN}
HEADERS = {"x-upcloud-api-token": TOKEN}
SECRET = "do-not-return"
UUID = "00a47181-df7b-42c2-a6cc-107c9603e1e8"
OTHER = "009a78e4-5595-4551-8ba2-88eb0daaad29"

SERVER_ROW = {
    "core_number": "1",
    "created": 1674045436,
    "host": 6862160515,
    "hostname": "web-1.example.com",
    "labels": {"label": [{"key": "env", "value": "prod"}, {"key": "note", "value": "n" * 400}]},
    "license": 0,
    "memory_amount": "1024",
    "plan": "custom",
    "plan_ipv4_bytes": "0",
    "plan_ipv6_bytes": "0",
    "server_group": None,
    "simple_backup": "no",
    "state": "started",
    "tags": {"tag": ["web", "eu"]},
    "title": "web-1",
    "uuid": UUID,
    "zone": "fi-hel2",
}
SERVER_DETAIL = {
    "boot_order": "disk",
    "core_number": "1",
    "created": 1674047846,
    "firewall": "off",
    "host": 6862160515,
    "hostname": "web-1.example.com",
    "ip_addresses": {
        "ip_address": [
            {"access": "utility", "address": "10.6.2.151", "family": "IPv4"},
            {"access": "public", "address": "94.237.105.105", "family": "IPv4"},
        ]
    },
    "labels": {"label": [{"key": "env", "value": "prod"}]},
    "license": 0,
    "memory_amount": "1024",
    "metadata": "no",
    "networking": {
        "interfaces": {
            "interface": [
                {
                    "bootable": "no",
                    "index": 2,
                    "ip_addresses": {
                        "ip_address": [
                            {
                                "address": "94.237.105.105",
                                "dhcp_provided": "yes",
                                "family": "IPv4",
                                "floating": "no",
                            }
                        ]
                    },
                    "mac": "7e:bc:e1:58:41:ac",
                    "network": "031457f4-0f8c-483c-96f2-eccede02909c",
                    "source_ip_filtering": "yes",
                    "type": "public",
                }
            ]
        }
    },
    "nic_model": "virtio",
    "plan": "custom",
    "plan_ipv4_bytes": "0",
    "plan_ipv6_bytes": "0",
    "password": SECRET,
    "remote_access_enabled": "yes",
    "remote_access_host": "vnc.example.com",
    "remote_access_password": SECRET,
    "remote_access_port": "5900",
    "remote_access_type": "vnc",
    "simple_backup": "no",
    "state": "started",
    "storage_devices": {
        "storage_device": [
            {
                "address": "virtio:0",
                "boot_disk": "1",
                "part_of_plan": "yes",
                "storage": "01c5d4f7-0000-4000-8000-000000000001",
                "storage_encrypted": "yes",
                "storage_size": 25,
                "storage_tier": "maxiops",
                "storage_title": "disk",
                "type": "disk",
            }
        ]
    },
    "tags": {"tag": []},
    "timezone": "UTC",
    "title": "web-1",
    "uuid": UUID,
    "video_model": "cirrus",
    "zone": "fi-hel2",
}
STORAGE = {
    "access": "private",
    "created": "2026-01-01T00:00:00Z",
    "encrypted": "yes",
    "labels": [{"key": "env", "value": "prod"}],
    "license": 0,
    "size": 25,
    "state": "online",
    "tier": "maxiops",
    "title": "disk",
    "type": "normal",
    "uuid": "01c5d4f7-0000-4000-8000-000000000001",
    "zone": "fi-hel2",
    "secret_field": SECRET,
}
NETWORKS = [
    {
        "ip_networks": {
            "ip_network": [
                {
                    "address": "80.69.172.0/22",
                    "dhcp": "yes",
                    "dhcp_default_route": "yes",
                    "dhcp_dns": ["94.237.127.9"],
                    "family": "IPv4",
                    "gateway": "80.69.172.1",
                }
            ]
        },
        "name": "Public 80.69.172.0/22",
        "type": "public",
        "uuid": "03000000-0000-4000-8001-000000000000",
        "zone": "fi-hel1",
    },
    {
        "ip_networks": {"ip_network": []},
        "name": "Private",
        "type": "private",
        "uuid": "03000000-0000-4000-8002-000000000000",
        "zone": "fi-hel2",
        "servers": {"server": [{"uuid": UUID, "title": "web-1"}]},
        "tags": ["a"],
    },
]
IPS = [
    {
        "access": "public",
        "address": "2a04:3545:1000:720:d845:c4ff:fe5c:4c78",
        "family": "IPv6",
        "mac": "da:45:c4:5c:4c:78",
        "ptr_record": "p.example.com",
        "server": UUID,
        "zone": "fi-hel2",
        "account_id": 42,
    },
    {
        "access": "public",
        "address": "94.237.1.1",
        "family": "IPv4",
        "server": OTHER,
        "zone": "de-fra1",
    },
]
LB = {
    "uuid": "0ae49807-cd0b-4d75-9c41-d8f319ef32ec",
    "name": "lb",
    "plan": "development",
    "zone": "fi-hel2",
    "operational_state": "running",
    "configured_status": "started",
    "dns_name": "lb-1.upcloudlb.com",
    "network_uuid": "03fe5652-def9-4391-9168-107ef5c6e4ae",
    "networks": [{"name": "public-IPv4", "type": "public", "family": "IPv4", "dns_name": "x"}],
    "nodes": [
        {
            "operational_state": "running",
            "networks": [{"ip_addresses": [{"address": "94.237.114.77", "listen": True}]}],
        }
    ],
    "frontends": [{"name": "fe", "port": 443, "tls_configs": [{"certificate": SECRET}]}],
    "backends": [{"name": "be", "members": [{"ip": "10.0.0.1"}]}],
    "resolvers": [{"name": SECRET}],
    "labels": [{"key": "env", "value": "prod"}],
    "created_at": "2025-06-19T10:12:27Z",
}
DATABASE = {
    "uuid": "09d5669b-7c31-4a2d-9148-62150053e70a",
    "name": "db-0",
    "title": "db-0",
    "type": "pg",
    "plan": "2x2xCPU-4GB-100GB",
    "zone": "fi-hel2",
    "state": "running",
    "powered": True,
    "node_count": 2,
    "create_time": "2025-09-11T07:37:00Z",
    "update_time": "2025-09-11T07:37:00Z",
    "termination_protection": False,
    "additional_disk_space_gib": 0,
    "maintenance": {"dow": "monday", "time": "12:00:00", "pending_updates": [SECRET]},
    "properties": {"public_access": True, "ip_filter": ["10.0.0.1/32"], "admin_password": SECRET},
    "service_uri": f"postgres://avnadmin:{SECRET}@host:1/db",
    "service_uri_params": {"password": SECRET},
    "users": [{"username": "avnadmin", "password": SECRET}],
    "labels": [{"key": "env", "value": "prod"}],
}


@pytest.fixture
def uc(monkeypatch):
    """Answer UpCloud; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"error_code": "BOOM", "error_message": "it broke"}},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.upcloud.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/1.3/account": {
                "account": {
                    "username": "acme",
                    "credits": 1234.5,
                    "trial_mode": 0,
                    "credits_breakdown": {"account_credits": {"paid_credits": 1}},
                    "resource_limits": {"cores": 100, "memory": 1024, "cdns": None, "weird": "x"},
                }
            },
            "/1.3/server": {"servers": {"server": [SERVER_ROW]}},
            f"/1.3/server/{UUID}": {"server": SERVER_DETAIL},
            f"/1.3/server/{UUID}/firewall_rule": {
                "firewall_rules": {
                    "firewall_rule": [
                        {
                            "action": "accept",
                            "comment": "c" * 400,
                            "direction": "in",
                            "family": "IPv4",
                            "position": "1",
                            "protocol": "tcp",
                            "destination_port_start": "22",
                            "destination_port_end": "22",
                            "source_address_start": "",
                            "extra": SECRET,
                        }
                    ]
                }
            },
            "/1.3/storage": {"storages": {"storage": [STORAGE]}},
            "/1.3/network": {"networks": {"network": NETWORKS}},
            "/1.3/ip_address": {"ip_addresses": {"ip_address": IPS}},
            "/1.3/load-balancer": [LB],
            "/1.3/database": [DATABASE],
            "/1.3/zone": {
                "zones": {
                    "zone": [{"description": "Helsinki #2", "id": "fi-hel2", "public": "yes"}]
                }
            },
            "/1.3/plan": {
                "plans": {
                    "plan": [
                        {
                            "core_number": 1,
                            "memory_amount": 1024,
                            "name": "1xCPU-1GB",
                            "public_traffic_out": 1024,
                            "storage_size": 25,
                            "storage_tier": "maxiops",
                            "hidden": SECRET,
                        }
                    ]
                }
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


async def test_the_token_is_a_header_and_never_in_the_url(uc):
    await server_module.list_servers(credentials=CREDS)
    request = uc.calls[-1]
    assert TOKEN not in str(request.url) and request.url.host == "api.upcloud.com"
    assert request.url.path == "/1.3/server"


@pytest.mark.parametrize("creds", [None, {}, {"upcloud_api_token": "  "}])
async def test_a_missing_token_names_the_header(uc, creds):
    with pytest.raises(ValueError, match="X-Upcloud-Api-Token"):
        await server_module.list_servers(credentials=creds)
    assert not uc.calls


async def test_a_non_ascii_token_is_a_plain_error(uc):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_servers(credentials={"upcloud_api_token": "tökën"})
    assert not uc.calls


# --- ids and filters are checked before they reach a path or a query ------------

BAD_UUIDS = [
    "",
    "abc",
    "../x",
    f"{UUID}/stop",
    f"{UUID}?x=1",
    UUID[:-1],
    UUID + "0",
    "zz" + UUID[2:],
    None,
    42,
]


@pytest.mark.parametrize("bad", BAD_UUIDS)
async def test_a_bad_server_uuid_is_refused_without_a_request(uc, bad):
    for call in (server_module.get_server, server_module.get_server_firewall_rules):
        with pytest.raises(ValueError, match="server_uuid must be a UUID"):
            await call(credentials=CREDS, server_uuid=bad)
    with pytest.raises(ValueError, match="server_uuid must be a UUID"):
        await server_module.list_ip_addresses(credentials=CREDS, server_uuid=bad or "x")
    assert not uc.calls


async def test_a_uuid_is_stripped_and_lowercased_not_sent_raw(uc):
    await server_module.get_server(credentials=CREDS, server_uuid=f" {UUID.upper()}\n")
    assert uc.calls[-1].url.path == f"/1.3/server/{UUID}"


@pytest.mark.parametrize("bad", ["a b", "x=", "=y", "a;b", "a" * 129, "env=\nprod", "{a}"])
async def test_a_bad_label_is_refused(uc, bad):
    with pytest.raises(ValueError, match="label must be"):
        await server_module.list_servers(credentials=CREDS, label=bad)
    with pytest.raises(ValueError, match="label must be"):
        await server_module.list_storages(credentials=CREDS, label=bad)
    assert not uc.calls


@pytest.mark.parametrize("good", ["env", "env=prod", "team=a b"])
async def test_a_real_label_is_sent(uc, good):
    await server_module.list_servers(credentials=CREDS, label=good)
    assert _params(uc.calls[-1])["label"] == good


@pytest.mark.parametrize("bad", ["a;b", "a,,b", "x" * 61, "a&b=c", ",".join(["t"] * 11)])
async def test_a_bad_tag_filter_is_refused(uc, bad):
    with pytest.raises(ValueError, match="tag must be"):
        await server_module.list_servers(credentials=CREDS, tag=bad)
    assert not uc.calls


async def test_tag_filters_for_any_and_all_are_sent(uc):
    await server_module.list_servers(credentials=CREDS, tag="web,db")
    assert _params(uc.calls[-1])["tag"] == "web,db"
    await server_module.list_servers(credentials=CREDS, tag="web:db")
    assert _params(uc.calls[-1])["tag"] == "web:db"


async def test_enums_are_refused_when_wrong(uc):
    with pytest.raises(ValueError, match="state must be one of"):
        await server_module.list_servers(credentials=CREDS, state="paused")
    with pytest.raises(ValueError, match="sort_by must be one of"):
        await server_module.list_servers(credentials=CREDS, sort_by="color")
    with pytest.raises(ValueError, match="order_by must be one of"):
        await server_module.list_servers(credentials=CREDS, sort_by="title", order_by="up")
    with pytest.raises(ValueError, match="sort_by must be one of"):
        await server_module.list_storages(credentials=CREDS, sort_by="cores")
    with pytest.raises(ValueError, match="network_type must be one of"):
        await server_module.list_networks(credentials=CREDS, network_type="dmz")
    assert not uc.calls


async def test_sort_and_order_are_sent_together_and_order_alone_is_dropped(uc):
    await server_module.list_servers(credentials=CREDS, sort_by="memory", order_by="desc")
    assert _params(uc.calls[-1])["sort_by"] == "memory"
    assert _params(uc.calls[-1])["order_by"] == "desc"
    await server_module.list_servers(credentials=CREDS, order_by="desc")
    assert "order_by" not in _params(uc.calls[-1])


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (1, -1), (1, 100_001), (True, 0)])
async def test_paging_is_bounded_and_refused_without_a_request(uc, limit, offset):
    for call in (
        server_module.list_servers,
        server_module.list_storages,
        server_module.list_networks,
        server_module.list_ip_addresses,
        server_module.list_databases,
    ):
        with pytest.raises(ValueError, match="must be"):
            await call(credentials=CREDS, limit=limit, offset=offset)
    assert not uc.calls


async def test_the_paging_edges_are_accepted(uc):
    await server_module.list_servers(credentials=CREDS, limit=100, offset=100_000)
    assert _params(uc.calls[-1]) == {"limit": "100", "offset": "100000"}


async def test_a_control_character_in_search_is_refused(uc):
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_servers(credentials=CREDS, search="a\x00b")
    with pytest.raises(ValueError, match="the limit is 200"):
        await server_module.list_storages(credentials=CREDS, search="s" * 201)
    assert not uc.calls


# --- the tools: path, query and shape -------------------------------------------


async def test_get_account_is_an_allowlist(uc):
    result = await server_module.get_account(credentials=CREDS)
    assert uc.calls[-1].url.path == "/1.3/account"
    assert result["username"] == "acme" and result["credits"] == 1234.5
    assert result["resource_limits"] == {"cores": 100, "memory": 1024, "cdns": None}
    assert "credits_breakdown" not in result


async def test_list_servers_sends_filters_and_shapes_rows(uc):
    result = await server_module.list_servers(
        credentials=CREDS,
        state="started",
        label="env=prod",
        tag="web",
        search="web",
        sort_by="title",
        order_by="asc",
        limit=10,
        offset=5,
    )
    assert _params(uc.calls[-1]) == {
        "limit": "10",
        "offset": "5",
        "state": "started",
        "label": "env=prod",
        "tag": "web",
        "search": "web",
        "sort_by": "title",
        "order_by": "asc",
    }
    row = result["servers"][0]
    assert row["uuid"] == UUID and row["title"] == "web-1" and row["zone"] == "fi-hel2"
    assert row["tags"] == ["web", "eu"] and row["labels"][0] == {"key": "env", "value": "prod"}
    assert row["labels"][1]["value"].endswith("...") and len(row["labels"][1]["value"]) == 303
    assert "host" not in row
    assert result["count"] == 1 and result["has_more"] is False


async def test_list_servers_says_when_the_page_is_full(uc):
    assert (await server_module.list_servers(credentials=CREDS, limit=1))["has_more"] is True


async def test_get_server_never_returns_a_password_or_remote_access_secret(uc):
    result = await server_module.get_server(credentials=CREDS, server_uuid=UUID)
    assert uc.calls[-1].url.path == f"/1.3/server/{UUID}"
    text = repr(result)
    assert SECRET not in text and "vnc.example.com" not in text and "5900" not in text
    assert "7e:bc" not in text
    assert result["remote_access_enabled"] == "yes"
    assert result["ip_addresses"][1] == {
        "address": "94.237.105.105",
        "access": "public",
        "family": "IPv4",
    }
    assert result["storage_devices"][0]["storage_size"] == 25
    assert result["storage_devices"][0]["title"] == "disk"
    assert result["interfaces"][0]["type"] == "public"
    assert result["interfaces"][0]["ip_addresses"][0]["address"] == "94.237.105.105"
    for hidden in ("password", "remote_access_password", "remote_access_host", "host"):
        assert hidden not in result


async def test_get_server_with_no_server_in_the_answer_is_a_plain_error(uc):
    uc.state["data"] = {"server": None}
    with pytest.raises(ValueError, match="no server for that uuid"):
        await server_module.get_server(credentials=CREDS, server_uuid=UUID)


async def test_get_server_firewall_rules_path_and_shape(uc):
    result = await server_module.get_server_firewall_rules(credentials=CREDS, server_uuid=UUID)
    assert uc.calls[-1].url.path == f"/1.3/server/{UUID}/firewall_rule"
    rule = result["rules"][0]
    assert rule["action"] == "accept" and rule["destination_port_start"] == "22"
    assert rule["comment"].endswith("...") and "extra" not in rule
    assert result["count"] == 1


async def test_list_storages_sends_filters_and_shapes_rows(uc):
    result = await server_module.list_storages(
        credentials=CREDS, label="env", search="disk", sort_by="size", order_by="desc", limit=5
    )
    assert uc.calls[-1].url.path == "/1.3/storage"
    assert _params(uc.calls[-1]) == {
        "limit": "5",
        "offset": "0",
        "label": "env",
        "search": "disk",
        "sort_by": "size",
        "order_by": "desc",
    }
    row = result["storages"][0]
    assert row["size"] == 25 and row["tier"] == "maxiops" and row["encrypted"] == "yes"
    assert row["labels"] == [{"key": "env", "value": "prod"}]
    assert "secret_field" not in row and SECRET not in repr(result)


async def test_list_networks_filters_and_pages_client_side(uc):
    everything = await server_module.list_networks(credentials=CREDS)
    assert uc.calls[-1].url.path == "/1.3/network" and _params(uc.calls[-1]) == {}
    assert everything["total"] == 2 and everything["count"] == 2
    private = await server_module.list_networks(credentials=CREDS, network_type="private")
    assert [n["name"] for n in private["networks"]] == ["Private"]
    assert private["networks"][0]["server_uuids"] == [UUID]
    zone = await server_module.list_networks(credentials=CREDS, zone="fi-hel1")
    assert [n["zone"] for n in zone["networks"]] == ["fi-hel1"]
    net = zone["networks"][0]["ip_networks"][0]
    assert net["gateway"] == "80.69.172.1" and "dhcp_dns" not in net
    page = await server_module.list_networks(credentials=CREDS, limit=1, offset=0)
    assert page["count"] == 1 and page["has_more"] is True and page["total"] == 2
    last = await server_module.list_networks(credentials=CREDS, limit=1, offset=1)
    assert last["has_more"] is False


async def test_list_ip_addresses_filters_and_hides_mac_and_account_id(uc):
    result = await server_module.list_ip_addresses(credentials=CREDS)
    assert uc.calls[-1].url.path == "/1.3/ip_address"
    assert result["total"] == 2 and "da:45" not in repr(result) and "account_id" not in repr(result)
    by_zone = await server_module.list_ip_addresses(credentials=CREDS, zone="de-fra1")
    assert [a["address"] for a in by_zone["ip_addresses"]] == ["94.237.1.1"]
    by_server = await server_module.list_ip_addresses(credentials=CREDS, server_uuid=UUID.upper())
    assert [a["family"] for a in by_server["ip_addresses"]] == ["IPv6"]
    page = await server_module.list_ip_addresses(credentials=CREDS, limit=1)
    assert page["has_more"] is True and page["count"] == 1


async def test_list_load_balancers_is_an_allowlist(uc):
    result = await server_module.list_load_balancers(credentials=CREDS)
    assert uc.calls[-1].url.path == "/1.3/load-balancer"
    row = result["load_balancers"][0]
    assert row["name"] == "lb" and row["operational_state"] == "running"
    assert row["frontend_names"] == ["fe"] and row["backend_names"] == ["be"]
    assert row["nodes"] == [{"operational_state": "running", "addresses": ["94.237.114.77"]}]
    assert SECRET not in repr(result) and "10.0.0.1" not in repr(result)
    assert "resolvers" not in row


async def test_list_databases_never_returns_a_uri_user_or_password(uc):
    result = await server_module.list_databases(credentials=CREDS, limit=10, offset=2)
    assert uc.calls[-1].url.path == "/1.3/database"
    assert _params(uc.calls[-1]) == {"limit": "10", "offset": "2"}
    text = repr(result)
    assert SECRET not in text and "avnadmin" not in text and "postgres://" not in text
    row = result["databases"][0]
    assert row["type"] == "pg" and row["node_count"] == 2 and row["public_access"] is True
    assert row["ip_filter"] == ["10.0.0.1/32"] and row["maintenance"] == {
        "dow": "monday",
        "time": "12:00:00",
    }
    for hidden in ("service_uri", "service_uri_params", "users", "properties"):
        assert hidden not in row


async def test_list_zones_and_plans(uc):
    zones = await server_module.list_zones(credentials=CREDS)
    assert uc.calls[-1].url.path == "/1.3/zone"
    assert zones["zones"] == [{"id": "fi-hel2", "description": "Helsinki #2", "public": "yes"}]
    plans = await server_module.list_plans(credentials=CREDS)
    assert uc.calls[-1].url.path == "/1.3/plan"
    assert plans["plans"][0]["name"] == "1xCPU-1GB" and "hidden" not in plans["plans"][0]


async def test_lists_are_bounded(uc):
    uc.state["data"] = {"servers": {"server": [SERVER_ROW] * 3}}
    many_labels = {
        **SERVER_ROW,
        "labels": {"label": [{"key": f"k{i}", "value": "v"} for i in range(80)]},
        "tags": {"tag": [f"t{i}" for i in range(80)]},
    }
    uc.state["data"] = {"servers": {"server": [many_labels]}}
    row = (await server_module.list_servers(credentials=CREDS))["servers"][0]
    assert len(row["labels"]) == 50 and len(row["tags"]) == 50


# --- errors and odd answers ------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "current API token"), (403, "current API token"), (404, "Check the id"), (429, "Rate")],
)
async def test_errors_carry_a_hint(uc, status, hint):
    uc.state["status"] = status
    with pytest.raises(ValueError, match=f"UpCloud answered {status}") as caught:
        await server_module.list_servers(credentials=CREDS)
    assert hint in str(caught.value) and "it broke" in str(caught.value)


async def test_a_problem_json_error_is_read(uc):
    uc.state["status"] = 401
    uc.state["body"] = {"title": "Unauthorized", "detail": "token expired"}
    with pytest.raises(ValueError, match="token expired"):
        await server_module.list_servers(credentials=CREDS)


async def test_the_token_is_scrubbed_from_an_error_whatever_surrounds_it(uc):
    uc.state["status"] = 400
    uc.state["body"] = {"error": {"error_message": f"bad token ({TOKEN}) sorry"}}
    with pytest.raises(ValueError, match="UpCloud answered 400") as caught:
        await server_module.list_servers(credentials=CREDS)
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (httpx.ReadTimeout("x"), "timed out"),
        (httpx.ConnectError("x"), "Could not reach UpCloud"),
    ],
)
async def test_transport_failures_are_plain_errors(uc, raised, message):
    uc.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_servers(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(uc):
    uc.state["text"] = "<html>nope</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_servers(credentials=CREDS)


async def test_a_scalar_answer_is_a_plain_error(uc):
    uc.state["data"] = 5
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_servers(credentials=CREDS)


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
        await server_module.list_servers(credentials=CREDS)


async def test_odd_shapes_do_not_crash(uc):
    uc.state["data"] = {
        "servers": "x",
        "server": 3,
        "storages": None,
        "networks": {"network": "x"},
        "ip_addresses": [1, 2],
        "firewall_rules": 5,
        "zones": [],
        "plans": {"plan": None},
        "account": 7,
    }
    assert (await server_module.list_servers(credentials=CREDS))["servers"] == []
    assert (await server_module.list_storages(credentials=CREDS))["storages"] == []
    assert (await server_module.list_networks(credentials=CREDS))["networks"] == []
    assert (await server_module.list_ip_addresses(credentials=CREDS))["ip_addresses"] == []
    assert (await server_module.get_server_firewall_rules(credentials=CREDS, server_uuid=UUID))[
        "rules"
    ] == []
    assert (await server_module.list_zones(credentials=CREDS))["zones"] == []
    assert (await server_module.list_plans(credentials=CREDS))["plans"] == []
    assert (await server_module.list_load_balancers(credentials=CREDS))["load_balancers"] == []
    assert (await server_module.list_databases(credentials=CREDS))["databases"] == []
    assert (await server_module.get_account(credentials=CREDS))["username"] is None


async def test_a_bare_list_answer_for_servers_is_read(uc):
    uc.state["data"] = [SERVER_ROW]
    assert (await server_module.list_servers(credentials=CREDS))["count"] == 1


# --- over the real server ---------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "get_account",
        "list_servers",
        "get_server",
        "get_server_firewall_rules",
        "list_storages",
        "list_networks",
        "list_ip_addresses",
        "list_load_balancers",
        "list_databases",
        "list_zones",
        "list_plans",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.fixture
def served(uc, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_upcloud(uc, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_servers", {"limit": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["servers"][0]["uuid"] == UUID
    assert _params(uc.calls[-1])["limit"] == "5"


async def test_a_refusal_over_the_server_is_an_error_result(uc, served):
    async with Client(server_module.server.mcp) as client:
        bad_uuid = await client.call_tool("get_server", {"server_uuid": "../x"})
        bad_state = await client.call_tool("list_servers", {"state": "gone"})
    assert bad_uuid.is_error is True and bad_state.is_error is True
    assert not uc.calls


async def test_no_headers_over_the_server_names_the_header(uc, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_servers", {})
    assert result.is_error is True
    assert "X-Upcloud-Api-Token" in result.content[0].text


async def test_load_balancers_are_paged_and_say_when_more_follow(uc):
    result = await server_module.list_load_balancers(credentials=CREDS, limit=1, offset=3)
    assert _params(uc.calls[-1]) == {"limit": "1", "offset": "3"}
    assert result["has_more"] is True
    with pytest.raises(ValueError, match="limit must be"):
        await server_module.list_load_balancers(credentials=CREDS, limit=0)


async def test_a_long_reverse_dns_name_is_cut(uc):
    uc.state["data"] = {"ip_addresses": {"ip_address": [{**IPS[0], "ptr_record": "p" * 5000}]}}
    row = (await server_module.list_ip_addresses(credentials=CREDS))["ip_addresses"][0]
    assert len(row["ptr_record"]) == 303
