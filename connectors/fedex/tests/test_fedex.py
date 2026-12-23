"""No credentials and no network: FedEx is an httpx.MockTransport."""

# Tokens and keys here are fixture strings, not secrets.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.fedex.server")
api_module = importlib.import_module("connectors.fedex._api")

CLIENT_ID = "l7fakeclientid0123456789abcdef"
SECRET = "fake-client-secret-0123456789abcdef0123"
TOKEN = "fake.bearer.token-0123456789"
CREDS = {
    "fedex_client_id": CLIENT_ID,
    "fedex_client_secret": SECRET,
    "fedex_environment": "sandbox",
    "fedex_account_number": "123456789",
}
HEADERS = {
    "x-fedex-client-id": CLIENT_ID,
    "x-fedex-client-secret": SECRET,
    "x-fedex-environment": "sandbox",
    "x-fedex-account-number": "123456789",
}
TN = "123456789012"

TRACK = {
    "output": {
        "completeTrackResults": [
            {
                "trackingNumber": TN,
                "trackResults": [
                    {
                        "trackingNumberInfo": {"trackingNumber": TN, "carrierCode": "FDXE"},
                        "latestStatusDetail": {
                            "code": "IT",
                            "statusByLocale": "In transit",
                            "scanLocation": {
                                "city": "MEMPHIS",
                                "stateOrProvinceCode": "TN",
                                "countryCode": "US",
                                "streetLines": ["1 SECRET STREET"],
                            },
                            "delayDetail": {"status": "ON_TIME"},
                        },
                        "serviceDetail": {"description": "FedEx Express Saver"},
                        "dateAndTimes": [
                            {"type": "SHIP", "dateTime": "2026-01-02T00:00:00-06:00"},
                            {"type": "ESTIMATED_DELIVERY", "dateTime": "2026-01-05T00:00:00-06:00"},
                        ],
                        "estimatedDeliveryTimeWindow": {
                            "window": {
                                "begins": "2026-01-05T08:00:00",
                                "ends": "2026-01-05T20:00:00",
                            }
                        },
                        "originLocation": {
                            "locationContactAndAddress": {
                                "address": {
                                    "city": "DALLAS",
                                    "stateOrProvinceCode": "TX",
                                    "countryCode": "US",
                                    "streetLines": ["9 PRIVATE RD"],
                                }
                            }
                        },
                        "recipientInformation": {
                            "address": {
                                "city": "AUSTIN",
                                "stateOrProvinceCode": "TX",
                                "countryCode": "US",
                            }
                        },
                        "informationNotes": [{"description": "Note one"}],
                        "scanEvents": [
                            {
                                "date": f"2026-01-0{i}T10:00:00-06:00",
                                "eventDescription": f"Event {i}",
                                "eventType": "AR",
                                "exceptionDescription": "",
                                "scanLocation": {
                                    "city": "MEMPHIS",
                                    "stateOrProvinceCode": "TN",
                                    "countryCode": "US",
                                },
                            }
                            for i in range(1, 10)
                        ],
                    },
                    {"error": {"code": "TRACKING.TRACKINGNUMBER.NOTFOUND", "message": "Not found"}},
                ],
            }
        ]
    }
}
RATES = {
    "output": {
        "quoteDate": "2026-01-02",
        "alerts": [{"message": "A warning"}],
        "rateReplyDetails": [
            {
                "serviceType": "FEDEX_GROUND",
                "serviceName": "FedEx Ground",
                "packagingType": "YOUR_PACKAGING",
                "commit": {
                    "dateDetail": {"dayFormat": "2026-01-07T23:59:00", "dayOfWeek": "WED"},
                    "transitDays": {"description": "5 days"},
                },
                "ratedShipmentDetails": [
                    {
                        "rateType": "LIST",
                        "totalNetCharge": 21.5,
                        "totalBaseCharge": 20.0,
                        "shipmentRateDetail": {"currency": "USD"},
                    }
                ],
            }
        ],
    }
}
ADDRESSES = {
    "output": {
        "resolvedAddresses": [
            {
                "streetLinesToken": ["7372 PARKRIDGE BLVD"],
                "city": "IRVING",
                "stateOrProvinceCode": "TX",
                "postalCode": "75063-8659",
                "countryCode": "US",
                "classification": "BUSINESS",
                "normalizedStatusNameDPV": True,
                "postOfficeBox": False,
                "resolutionMethodName": "USPS_VALIDATE",
                "customerMessages": [
                    {"code": "INVALID.SUITE.NUMBER"},
                    {"message": "Suite is missing"},
                ],
                "attributes": {"Resolved": "true", "Matched": "true", "nested": {"x": 1}},
            }
        ],
        "alerts": [{"code": "A1", "message": "Address was changed"}],
    }
}
ADDRESS = {
    "street_lines": ["7372 Parkridge Blvd"],
    "city": "Irving",
    "postal_code": "75063",
    "country": "us",
    "state": "tx",
}


@pytest.fixture
def fedex(monkeypatch):
    """Answer FedEx; record every request.

    `state`: `token_status` fails the token call, `status` fails the API call,
    `body` is the failure body, `raise_` makes the transport raise.
    """
    calls: list[httpx.Request] = []
    state = {
        "token_status": None,
        "status": None,
        "body": {"errors": [{"code": "X", "message": "boom"}]},
        "raise_": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host in ("apis-sandbox.fedex.com", "apis.fedex.com")
        if request.url.path == "/oauth/token":
            if state["token_status"]:
                return httpx.Response(state["token_status"], json=state["body"])
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3600})
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        pages = {
            "/track/v1/trackingnumbers": TRACK,
            "/rate/v1/rates/quotes": RATES,
            "/address/v1/addresses/resolve": ADDRESSES,
        }
        return httpx.Response(200, json=pages[request.url.path])

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _body(call: httpx.Request) -> dict:
    return json.loads(call.content)


# --- the token exchange and the host ---------------------------------------


async def test_each_call_exchanges_the_keys_then_uses_the_token_once(fedex):
    await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])
    token_call, api_call = fedex.calls
    form = parse_qs(token_call.content.decode())
    assert form["grant_type"] == ["client_credentials"]
    assert form["client_id"] == [CLIENT_ID] and form["client_secret"] == [SECRET]
    assert token_call.url.host == "apis-sandbox.fedex.com"
    assert CLIENT_ID not in str(api_call.url) and SECRET not in api_call.content.decode()


@pytest.mark.parametrize(
    ("env", "host"),
    [
        ("sandbox", "apis-sandbox.fedex.com"),
        ("production", "apis.fedex.com"),
        (None, "apis.fedex.com"),
        (" SANDBOX ", "apis-sandbox.fedex.com"),
    ],
)
async def test_the_environment_picks_one_of_two_fixed_hosts(fedex, env, host):
    creds = {**CREDS, "fedex_environment": env}
    await server_module.track_shipment(credentials=creds, tracking_numbers=[TN])
    assert {c.url.host for c in fedex.calls} == {host}


@pytest.mark.parametrize("env", ["https://evil.example", "apis.fedex.com", "test", "prod"])
async def test_a_header_cannot_choose_any_other_host(fedex, env):
    with pytest.raises(ValueError, match="must be 'production' or 'sandbox'"):
        await server_module.track_shipment(
            credentials={**CREDS, "fedex_environment": env}, tracking_numbers=[TN]
        )
    assert not fedex.calls


@pytest.mark.parametrize(
    "creds",
    [
        None,
        {},
        {"fedex_client_id": CLIENT_ID},
        {"fedex_client_secret": SECRET},
        {"fedex_client_id": " ", "fedex_client_secret": SECRET},
    ],
)
async def test_missing_keys_name_the_headers(fedex, creds):
    with pytest.raises(ValueError, match="X-Fedex-Client-Id"):
        await server_module.track_shipment(credentials=creds, tracking_numbers=[TN])
    assert not fedex.calls


# --- track_shipment ---------------------------------------------------------


async def test_track_shapes_a_result_without_street_addresses(fedex):
    result = await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])
    assert _body(fedex.calls[-1]) == {
        "includeDetailedScans": False,
        "trackingInfo": [{"trackingNumberInfo": {"trackingNumber": TN}}],
    }
    good, bad = result["shipments"][0]["results"]
    assert good["status"] == "In transit" and good["status_code"] == "IT"
    assert good["status_location"] == {"city": "MEMPHIS", "state": "TN", "country": "US"}
    assert good["origin"] == {"city": "DALLAS", "state": "TX", "country": "US"}
    assert good["destination"]["city"] == "AUSTIN"
    assert good["dates"]["SHIP"].startswith("2026-01-02")
    assert good["estimated_delivery_window"]["ends"] == "2026-01-05T20:00:00"
    assert good["delay"] == "ON_TIME" and good["notes"] == ["Note one"]
    assert "scan_events" not in good
    assert "NOTFOUND" in bad["error"]
    assert "SECRET STREET" not in json.dumps(result) and "PRIVATE RD" not in json.dumps(result)


async def test_scans_are_opt_in_and_capped(monkeypatch, fedex):
    monkeypatch.setattr(server_module, "MAX_SCANS", 4)
    result = await server_module.track_shipment(
        credentials=CREDS, tracking_numbers=[TN], include_scans=True
    )
    assert _body(fedex.calls[-1])["includeDetailedScans"] is True
    good = result["shipments"][0]["results"][0]
    assert len(good["scan_events"]) == 4 and good["scan_events_truncated"] is True
    assert good["scan_events"][0]["event"] == "Event 1"


@pytest.mark.parametrize(
    "numbers", [[], ["x"], ["has space 123"], ["../etc"], [TN, ""], [TN] * 31, ["a" * 41]]
)
async def test_bad_tracking_numbers_are_refused_before_any_request(fedex, numbers):
    with pytest.raises(ValueError, match="tracking number|at least one|At most"):
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=numbers)
    assert not fedex.calls


# --- validate_address -------------------------------------------------------


async def test_validate_address_builds_and_reads_back(fedex):
    result = await server_module.validate_address(credentials=CREDS, addresses=[ADDRESS])
    sent = _body(fedex.calls[-1])["addressesToValidate"][0]
    assert sent["address"] == {
        "streetLines": ["7372 Parkridge Blvd"],
        "city": "Irving",
        "postalCode": "75063",
        "countryCode": "US",
        "stateOrProvinceCode": "TX",
    }
    row = result["results"][0]
    assert row["deliverable"] is True and row["classification"] == "BUSINESS"
    assert row["attributes"] == {"Resolved": "true", "Matched": "true"}
    assert row["messages"] == ["INVALID.SUITE.NUMBER", "Suite is missing"]
    # The corrected ZIP+4 is the main thing validation returns.
    assert row["postal_code"] == "75063-8659"
    assert result["alerts"] == ["Address was changed"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"street_lines": []}, "street lines"),
        ({"street_lines": ["a", "b", "c", "d"]}, "street lines"),
        ({"street_lines": [" "]}, "required"),
        ({"city": ""}, "required"),
        ({"postal_code": "bad/code"}, "postal code"),
        ({"country": "USA"}, "country"),
        ({"state": "Texas"}, "state"),
        ({"city": "x" * 101}, "too long"),
        ({"city": "a\nb"}, "too long"),
    ],
)
async def test_bad_addresses_are_refused(fedex, change, message):
    with pytest.raises(ValueError, match=message):
        await server_module.validate_address(credentials=CREDS, addresses=[{**ADDRESS, **change}])
    assert not fedex.calls


async def test_address_counts_are_enforced_in_code(fedex):
    with pytest.raises(ValueError, match="at least one"):
        await server_module.validate_address(credentials=CREDS, addresses=[])
    with pytest.raises(ValueError, match="At most"):
        await server_module.validate_address(credentials=CREDS, addresses=[ADDRESS] * 21)
    assert not fedex.calls


# --- get_rate_quotes --------------------------------------------------------

RATE_ARGS = {
    "origin_postal_code": "75063",
    "origin_country": "us",
    "destination_postal_code": "38116",
    "destination_country": "US",
    "weight": 5.5,
    "packaging_type": "FEDEX_BOX",
}


async def test_rates_send_the_account_and_read_the_quote(fedex):
    result = await server_module.get_rate_quotes(credentials=CREDS, **RATE_ARGS)
    body = _body(fedex.calls[-1])
    assert body["accountNumber"] == {"value": "123456789"}
    requested = body["requestedShipment"]
    assert requested["pickupType"] == "DROPOFF_AT_FEDEX_LOCATION"
    assert requested["rateRequestType"] == ["LIST"]
    assert requested["shipper"]["address"] == {"postalCode": "75063", "countryCode": "US"}
    assert requested["recipient"]["address"]["residential"] is False
    assert requested["packagingType"] == "FEDEX_BOX"
    assert requested["requestedPackageLineItems"] == [{"weight": {"units": "LB", "value": 5.5}}]
    quote = result["quotes"][0]
    assert quote["service_type"] == "FEDEX_GROUND" and quote["total_net_charge"] == 21.5
    assert quote["currency"] == "USD" and quote["delivery_day"] == "WED"
    assert result["alerts"] == ["A warning"]


async def test_rates_pass_every_option(fedex):
    await server_module.get_rate_quotes(
        credentials=CREDS,
        **{**RATE_ARGS, "packaging_type": "your_packaging"},
        weight_units="KG",
        length=10,
        width=8,
        height=6,
        dimension_units="CM",
        origin_state="tx",
        destination_state="TN",
        residential=True,
        pickup_type="use_scheduled_pickup",
        service_type="fedex_ground",
        ship_date_stamp="2026-02-03",
        rate_type="ACCOUNT",
    )
    requested = _body(fedex.calls[-1])["requestedShipment"]
    assert requested["requestedPackageLineItems"][0] == {
        "weight": {"units": "KG", "value": 5.5},
        "dimensions": {"length": 10, "width": 8, "height": 6, "units": "CM"},
    }
    assert requested["serviceType"] == "FEDEX_GROUND"
    assert requested["packagingType"] == "YOUR_PACKAGING"
    assert (
        requested["pickupType"] == "USE_SCHEDULED_PICKUP"
        and requested["shipDateStamp"] == "2026-02-03"
    )
    assert requested["shipper"]["address"]["stateOrProvinceCode"] == "TX"
    assert requested["recipient"]["address"]["residential"] is True
    assert requested["rateRequestType"] == ["ACCOUNT"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"weight": 0}, "weight"),
        ({"weight": -1}, "weight"),
        ({"weight": 2001}, "weight"),
        ({"weight_units": "OZ"}, "weight_units"),
        ({"dimension_units": "FT"}, "dimension_units"),
        ({"rate_type": "ALL"}, "rate_type"),
        ({"length": 5}, "together"),
        ({"packaging_type": "YOUR_PACKAGING"}, "YOUR_PACKAGING"),
        ({"length": 5, "width": 5, "height": 0}, "height"),
        ({"length": 501, "width": 5, "height": 5}, "length"),
        ({"origin_country": "USA"}, "origin_country"),
        ({"destination_postal_code": "x/y"}, "destination_postal_code"),
        ({"origin_state": "Texas"}, "origin_state"),
        ({"pickup_type": "lowercase with spaces"}, "pickup_type"),
        ({"ship_date_stamp": "tomorrow"}, "ship_date"),
        ({"ship_date_stamp": "2026-02-30"}, "real date"),
    ],
)
async def test_bad_rate_arguments_are_refused(fedex, change, message):
    with pytest.raises(ValueError, match=message):
        await server_module.get_rate_quotes(credentials=CREDS, **{**RATE_ARGS, **change})
    assert not fedex.calls


@pytest.mark.parametrize("number", [None, "", "abc", "1234", "1234567890"])
async def test_rates_need_a_real_account_number(fedex, number):
    creds = {**CREDS, "fedex_account_number": number}
    with pytest.raises(ValueError, match="X-Fedex-Account-Number"):
        await server_module.get_rate_quotes(credentials=creds, **RATE_ARGS)


async def test_tracking_does_not_need_an_account_number(fedex):
    creds = {k: v for k, v in CREDS.items() if k != "fedex_account_number"}
    await server_module.track_shipment(credentials=creds, tracking_numbers=[TN])


# --- errors -----------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_refused_keys_point_at_the_environment(fedex, status):
    fedex.state["token_status"] = status
    fedex.state["body"] = {"errors": [{"code": "NOT.AUTHORIZED.ERROR", "message": "bad client"}]}
    with pytest.raises(ValueError, match="X-Fedex-Environment|sandbox") as caught:
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])
    assert "NOT.AUTHORIZED.ERROR" in str(caught.value)
    assert len(fedex.calls) == 1


async def test_secrets_are_removed_from_any_error(fedex):
    fedex.state["status"] = 400
    fedex.state["body"] = {
        "errors": [{"code": "E", "message": f"{CLIENT_ID} {SECRET} {TOKEN} bad"}]
    }
    with pytest.raises(ValueError) as caught:
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])
    text = str(caught.value)
    assert "400" in text
    assert CLIENT_ID not in text and SECRET not in text and TOKEN not in text
    fedex.state["token_status"] = 401
    fedex.state["body"] = {"error_description": f"nope {SECRET}"}
    with pytest.raises(ValueError) as caught:
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize(
    "body", [{"errors": []}, {"errors": ["junk"]}, {"other": 1}, ["list"], "text"]
)
async def test_errors_of_any_shape_reach_the_caller(fedex, body):
    fedex.state["status"] = 500
    fedex.state["body"] = body
    with pytest.raises(ValueError, match="500"):
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])


@pytest.mark.parametrize(
    ("exc", "text"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_network_failures_are_readable(fedex, exc, text):
    fedex.state["raise_"] = exc
    with pytest.raises(ValueError, match=text):
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])


# --- over the real server ---------------------------------------------------


async def test_every_tool_is_read_only_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {"track_shipment", "validate_address", "get_rate_quotes"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


@pytest.fixture
def served(fedex, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_fedex(fedex, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("track_shipment", {"tracking_numbers": [TN]})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["count"] == 1


async def test_a_refusal_over_the_server_is_an_error_result(fedex, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("track_shipment", {"tracking_numbers": ["bad number"]})
    assert result.is_error is True and not fedex.calls


async def test_no_headers_over_the_server_names_the_header(fedex, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("track_shipment", {"tracking_numbers": [TN]})
    assert result.is_error is True and "X-Fedex-Client-Id" in result.content[0].text
    assert "redacted" not in result.content[0].text.lower()


# --- picking the rate asked for ----------------------------------------------


def _two_rates(first: str, second: str) -> dict:
    return {
        "output": {
            "rateReplyDetails": [
                {
                    "serviceType": "FEDEX_GROUND",
                    "ratedShipmentDetails": [
                        {
                            "rateType": first,
                            "totalNetCharge": 10.0,
                            "shipmentRateDetail": {"currency": "USD"},
                        },
                        {
                            "rateType": second,
                            "totalNetCharge": 20.0,
                            "shipmentRateDetail": {"currency": "USD"},
                        },
                    ],
                }
            ]
        }
    }


def _serve(monkeypatch, reply: dict, token: str = TOKEN) -> None:
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": token})
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )


@pytest.mark.parametrize("order", [("ACCOUNT", "LIST"), ("LIST", "ACCOUNT")])
@pytest.mark.parametrize("asked", ["LIST", "ACCOUNT"])
async def test_the_rate_asked_for_is_chosen_by_name_not_position(monkeypatch, order, asked):
    _serve(monkeypatch, _two_rates(*order))
    result = await server_module.get_rate_quotes(credentials=CREDS, **RATE_ARGS, rate_type=asked)
    quote = result["quotes"][0]
    assert quote["rate_type"] == asked
    assert quote["total_net_charge"] == (10.0 if order[0] == asked else 20.0)
    assert {r["rate_type"] for r in quote["all_rates"]} == {"ACCOUNT", "LIST"}


async def test_an_empty_bearer_token_is_an_error_not_a_blank_header(monkeypatch):
    _serve(monkeypatch, {}, token="  ")
    with pytest.raises(ValueError, match="no access token"):
        await server_module.track_shipment(credentials=CREDS, tracking_numbers=[TN])
