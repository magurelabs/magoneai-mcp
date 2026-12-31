"""No credentials and no network: Pingdom is an httpx.MockTransport."""

# The token in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.pingdom.server")
api_module = importlib.import_module("connectors.pingdom._api")

TOKEN = "pingdomFakeTokenForTests0123456789abcdef"
CREDS = {"pingdom_api_token": TOKEN}
HEADERS = {"x-pingdom-api-token": TOKEN}
SECRET = "do-not-return"

CHECK = {
    "id": 100,
    "name": "Homepage",
    "hostname": "example.com",
    "type": "http",
    "status": "up",
    "resolution": 1,
    "created": 1500000000,
    "lasttesttime": 1700000100,
    "lasterrortime": 1699990000,
    "lastresponsetime": 355,
    "lastdownstart": 1699990000,
    "lastdownend": 1699990300,
    "ipv6": False,
    "tags": [{"name": "web", "type": "u", "count": 3}],
    "contactids": [1, 2],
}
DETAIL = {
    **CHECK,
    "type": {
        "http": {
            "url": f"/health?key={SECRET}",
            "encryption": True,
            "port": 443,
            "username": SECRET,
            "password": SECRET,
            "requestheaders": {"Authorization": SECRET},
            "postdata": SECRET,
            "shouldcontain": SECRET,
        }
    },
    "probe_filters": ["region: EU"],
    "sendnotificationwhendown": 6,
    "notifyagainevery": 5,
    "notifywhenbackup": True,
    "responsetime_threshold": 30000,
    "custom_message": SECRET,
    "integrationids": [74356, 74358],
    "userids": [9],
    "teams": [{"id": 1, "name": SECRET}],
}


@pytest.fixture
def pd(monkeypatch):
    """Answer Pingdom; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what it
    fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"statuscode": 400, "errormessage": "it broke"}},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "api.pingdom.com" and request.url.scheme == "https"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/api/3.1/checks": {
                "checks": [CHECK],
                "counts": {"total": 9, "limited": 9, "filtered": 1, "x": 1},
            },
            "/api/3.1/checks/100": {"check": DETAIL},
            "/api/3.1/results/100": {
                "results": [
                    {
                        "probeid": 12,
                        "time": 1700000100,
                        "status": "up",
                        "responsetime": 355,
                        "statusdesc": "OK",
                        "statusdesclong": "OK",
                        "analysis": 5,
                    }
                ],
                "activeprobes": [12, 13],
            },
            "/api/3.1/summary.average/100": {
                "summary": {
                    "responsetime": {"from": 0, "to": 1700000000, "avgresponse": 458},
                    "status": {"totalup": 900, "totaldown": 10, "totalunknown": 1},
                }
            },
            "/api/3.1/summary.performance/100": {
                "summary": {
                    "hours": [
                        {
                            "starttime": 1700000000,
                            "avgresponse": 468,
                            "uptime": 3600,
                            "downtime": 0,
                            "unmonitored": 0,
                        }
                    ]
                }
            },
            "/api/3.1/summary.outage/100": {
                "summary": {
                    "states": [{"status": "down", "timefrom": 1, "timeto": 2}],
                }
            },
            "/api/3.1/summary.hoursofday/100": {"hoursofday": [{"hour": 1, "avgresponse": 299}]},
            "/api/3.1/analysis/100": {
                "analysis": [{"id": 28739021, "timefirsttest": 1, "timeconfirmtest": 2}]
            },
            "/api/3.1/probes": {
                "probes": [
                    {
                        "id": 1,
                        "name": "Stockholm",
                        "country": "Sweden",
                        "countryiso": "SE",
                        "city": "Stockholm",
                        "active": True,
                        "hostname": "s1.pingdom.com",
                        "ip": "198.51.100.1",
                        "ipv6": "2001:db8::1",
                        "region": "EU",
                    }
                ]
            },
            "/api/3.1/credits": {
                "credits": {
                    "checklimit": 18,
                    "availablechecks": 5,
                    "useddefault": 6,
                    "usedtransaction": 7,
                    "availablesms": 20,
                    "availablesmstests": 7,
                    "availablerumsites": 1,
                    "usedrumsites": 0,
                    "autofillsms": True,
                    "autofillsms_amount": 100,
                    "max_sms_overage": 5,
                }
            },
            "/api/3.1/maintenance": {
                "maintenance": [
                    {
                        "id": 1,
                        "description": "DB upgrade",
                        "from": 10,
                        "to": 20,
                        "recurrencetype": "week",
                        "repeatevery": 1,
                        "effectiveto": 30,
                        "checks": {"uptime": [100, 101], "tms": [7]},
                    }
                ]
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


async def test_the_token_is_a_header_and_never_in_the_url(pd):
    await server_module.list_checks(credentials=CREDS)
    request = pd.calls[-1]
    assert TOKEN not in str(request.url) and request.url.host == "api.pingdom.com"
    assert request.url.path == "/api/3.1/checks"


@pytest.mark.parametrize("creds", [None, {}, {"pingdom_api_token": "  "}])
async def test_a_missing_token_names_the_header(pd, creds):
    with pytest.raises(ValueError, match="X-Pingdom-Api-Token"):
        await server_module.list_checks(credentials=creds)
    assert not pd.calls


async def test_a_non_ascii_token_is_a_plain_error(pd):
    with pytest.raises(ValueError, match="plain ASCII"):
        await server_module.list_checks(credentials={"pingdom_api_token": "tökën"})
    assert not pd.calls


# --- ids and filters are checked before they reach a path or a query ------------

BAD_IDS = [
    "",
    "0",
    "000",
    "abc",
    "../x",
    "1/results",
    "1?x=1",
    "-1",
    "1.5",
    "1" * 19,
    "4 2",
    None,
    True,
]


@pytest.mark.parametrize("bad", BAD_IDS)
async def test_a_bad_check_id_is_refused_without_a_request(pd, bad):
    calls = (
        server_module.get_check,
        server_module.get_check_results,
        server_module.get_check_summary,
        server_module.get_check_performance,
        server_module.get_check_outages,
        server_module.get_check_hours_of_day,
        server_module.list_check_analyses,
    )
    for call in calls:
        with pytest.raises(ValueError, match="check_id must be a number"):
            await call(credentials=CREDS, check=bad)
    assert not pd.calls


async def test_an_id_with_spaces_or_a_newline_is_stripped_not_sent_raw(pd):
    await server_module.get_check(credentials=CREDS, check=" 100 ")
    assert pd.calls[-1].url.path == "/api/3.1/checks/100"
    await server_module.get_check(credentials=CREDS, check="100\n")
    assert pd.calls[-1].url.path == "/api/3.1/checks/100"


@pytest.mark.parametrize("bad", ["1;2", "a", "1,,2", "1 2 x", ",".join(["1"] * 51), "1\n2;3"])
async def test_bad_probe_lists_are_refused(pd, bad):
    with pytest.raises(ValueError, match="probes must be"):
        await server_module.get_check_results(credentials=CREDS, check=100, probes=bad)
    assert not pd.calls


async def test_probe_ids_are_sent_without_spaces(pd):
    await server_module.get_check_results(credentials=CREDS, check=100, probes="1, 2,3")
    assert _params(pd.calls[-1])["probes"] == "1,2,3"


@pytest.mark.parametrize("bad", ["x", "up,x", "UP", "up;down"])
async def test_bad_result_statuses_are_refused(pd, bad):
    with pytest.raises(ValueError, match="status must be a comma-separated list of"):
        await server_module.get_check_results(credentials=CREDS, check=100, status=bad)
    assert not pd.calls


async def test_a_result_status_list_is_sent(pd):
    await server_module.get_check_results(credentials=CREDS, check=100, status="down, up")
    assert _params(pd.calls[-1])["status"] == "down,up"


@pytest.mark.parametrize("bad", ["a;b", "a,b,", "x" * 61, "a b&c=d", ",".join(["t"] * 21)])
async def test_bad_tag_filters_are_refused(pd, bad):
    with pytest.raises(ValueError, match="tags must be"):
        await server_module.list_checks(credentials=CREDS, tag=bad)
    assert not pd.calls


async def test_a_tag_filter_is_sent(pd):
    await server_module.list_checks(credentials=CREDS, tag="web,eu")
    assert _params(pd.calls[-1])["tags"] == "web,eu"


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (1, -1), (1, 100_001), (True, 0)])
async def test_paging_is_bounded_and_refused_without_a_request(pd, limit, offset):
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_checks(credentials=CREDS, limit=limit, offset=offset)
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_maintenance_windows(credentials=CREDS, limit=limit, offset=offset)
    with pytest.raises(ValueError, match="must be"):
        await server_module.list_check_analyses(
            credentials=CREDS, check=100, limit=limit, offset=offset
        )
    assert not pd.calls


async def test_result_paging_has_its_own_offset_bound(pd):
    with pytest.raises(ValueError, match="offset must be 0 to 43200"):
        await server_module.get_check_results(credentials=CREDS, check=100, offset=43201)
    with pytest.raises(ValueError, match="limit must be 1 to 100"):
        await server_module.get_check_results(credentials=CREDS, check=100, limit=101)
    assert not pd.calls
    await server_module.get_check_results(credentials=CREDS, check=100, limit=100, offset=43200)
    assert _params(pd.calls[-1]) == {"limit": "100", "offset": "43200"}


@pytest.mark.parametrize("value", [-1, 4_102_444_801, True, 1.5, "1"])
async def test_times_must_be_unix_seconds(pd, value):
    with pytest.raises(ValueError, match="begin must be a Unix time"):
        await server_module.get_check_results(credentials=CREDS, check=100, begin=value)
    with pytest.raises(ValueError, match="end must be a Unix time"):
        await server_module.get_check_results(credentials=CREDS, check=100, end=value)
    assert not pd.calls


async def test_begin_after_end_is_refused_everywhere(pd):
    for call in (
        server_module.get_check_results,
        server_module.get_check_summary,
        server_module.get_check_performance,
        server_module.get_check_outages,
        server_module.get_check_hours_of_day,
        server_module.list_check_analyses,
    ):
        with pytest.raises(ValueError, match="begin must not be after end"):
            await call(credentials=CREDS, check=100, begin=200, end=100)
    assert not pd.calls
    await server_module.get_check_results(credentials=CREDS, check=100, begin=100, end=100)
    assert _params(pd.calls[-1])["from"] == "100" and _params(pd.calls[-1])["to"] == "100"


async def test_enums_are_refused_when_wrong(pd):
    with pytest.raises(ValueError, match="resolution must be one of"):
        await server_module.get_check_performance(credentials=CREDS, check=100, resolution="year")
    with pytest.raises(ValueError, match="order must be one of"):
        await server_module.get_check_performance(credentials=CREDS, check=100, order="up")
    with pytest.raises(ValueError, match="order must be one of"):
        await server_module.get_check_outages(credentials=CREDS, check=100, order="up")
    with pytest.raises(ValueError, match="order_by must be one of"):
        await server_module.list_maintenance_windows(credentials=CREDS, order_by="id")
    with pytest.raises(ValueError, match="order must be one of"):
        await server_module.list_maintenance_windows(credentials=CREDS, order="up")
    assert not pd.calls


# --- the tools: path, query and shape -------------------------------------------


async def test_list_checks_sends_paging_and_shapes_rows(pd):
    result = await server_module.list_checks(credentials=CREDS, limit=10, offset=20)
    assert _params(pd.calls[-1]) == {"limit": "10", "offset": "20", "include_tags": "true"}
    row = result["checks"][0]
    assert row["id"] == 100 and row["name"] == "Homepage" and row["type"] == "http"
    assert row["tags"] == [{"name": "web", "type": "u", "count": 3}]
    assert "contactids" not in row
    assert result["total"] == 9 and result["filtered"] == 1 and "x" not in result
    assert result["has_more"] is False and result["count"] == 1


async def test_list_checks_says_when_the_page_is_full(pd):
    result = await server_module.list_checks(credentials=CREDS, limit=1)
    assert result["has_more"] is True


async def test_free_text_is_cut_and_tags_are_bounded(pd):
    big = {**CHECK, "name": "n" * 400, "tags": [{"name": f"t{i}", "type": "u"} for i in range(80)]}
    pd.state["data"] = {"checks": [big]}
    row = (await server_module.list_checks(credentials=CREDS))["checks"][0]
    assert row["name"].endswith("...") and len(row["name"]) == 303
    assert len(row["tags"]) == 50


async def test_get_check_never_returns_the_target_url_or_credentials(pd):
    result = await server_module.get_check(credentials=CREDS, check=100)
    assert pd.calls[-1].url.path == "/api/3.1/checks/100"
    assert SECRET not in repr(result) and "/health" not in repr(result)
    assert result["id"] == 100 and result["type"] == "http"
    assert result["port"] == 443 and result["encryption"] is True
    assert result["probe_filters"] == ["region: EU"]
    assert result["integration_ids"] == [74356, 74358]
    assert result["sendnotificationwhendown"] == 6 and result["notifywhenbackup"] is True
    for hidden in ("username", "password", "requestheaders", "postdata", "custom_message", "teams"):
        assert hidden not in result


async def test_get_check_with_a_string_type_still_works(pd):
    pd.state["data"] = {"check": {**CHECK, "type": "tcp"}}
    result = await server_module.get_check(credentials=CREDS, check=100)
    assert result["type"] == "tcp" and result["port"] is None


async def test_get_check_with_no_check_in_the_answer_is_a_plain_error(pd):
    pd.state["data"] = {"check": "nope"}
    with pytest.raises(ValueError, match="no check for that id"):
        await server_module.get_check(credentials=CREDS, check=100)


async def test_get_check_results_sends_the_window_and_filters(pd):
    result = await server_module.get_check_results(
        credentials=CREDS,
        check=100,
        begin=1700000000,
        end=1700003600,
        probes="12",
        status="down",
        limit=5,
        offset=10,
    )
    assert pd.calls[-1].url.path == "/api/3.1/results/100"
    assert _params(pd.calls[-1]) == {
        "from": "1700000000",
        "to": "1700003600",
        "probes": "12",
        "status": "down",
        "limit": "5",
        "offset": "10",
    }
    row = result["results"][0]
    assert row == {
        "probe_id": 12,
        "time": 1700000100,
        "status": "up",
        "response_time_ms": 355,
        "status_description": "OK",
        "status_description_long": "OK",
    }
    assert result["active_probe_ids"] == [12, 13] and result["has_more"] is False


async def test_result_has_more_is_true_when_the_limit_is_filled(pd):
    result = await server_module.get_check_results(credentials=CREDS, check=100, limit=1)
    assert result["has_more"] is True


async def test_get_check_summary_path_query_and_shape(pd):
    result = await server_module.get_check_summary(
        credentials=CREDS, check=100, begin=0, end=1700000000, probes="1,2"
    )
    assert pd.calls[-1].url.path == "/api/3.1/summary.average/100"
    assert _params(pd.calls[-1]) == {
        "from": "0",
        "to": "1700000000",
        "probes": "1,2",
        "includeuptime": "true",
    }
    assert result == {
        "from": 0,
        "to": 1700000000,
        "average_response_ms": 458,
        "uptime_seconds": 900,
        "downtime_seconds": 10,
        "unknown_seconds": 1,
    }


async def test_a_summary_split_by_group_is_not_mistaken_for_a_number(pd):
    pd.state["data"] = {"summary": {"responsetime": {"avgresponse": [{"probeid": 1}]}}}
    result = await server_module.get_check_summary(credentials=CREDS, check=100)
    assert result["average_response_ms"] is None


async def test_the_summary_can_leave_out_uptime(pd):
    await server_module.get_check_summary(credentials=CREDS, check=100, include_uptime=False)
    assert _params(pd.calls[-1])["includeuptime"] == "false"


async def test_get_check_performance_path_query_and_shape(pd):
    result = await server_module.get_check_performance(
        credentials=CREDS, check=100, begin=1, end=2, resolution="day", order="desc"
    )
    assert pd.calls[-1].url.path == "/api/3.1/summary.performance/100"
    assert _params(pd.calls[-1]) == {
        "from": "1",
        "to": "2",
        "resolution": "day",
        "includeuptime": "true",
        "order": "desc",
    }
    assert result["resolution"] == "day" and result["count"] == 1
    assert result["intervals"][0] == {
        "start_time": 1700000000,
        "average_response_ms": 468,
        "uptime_seconds": 3600,
        "downtime_seconds": 0,
        "unmonitored_seconds": 0,
    }


async def test_performance_defaults_and_the_interval_cap(pd):
    many = [{"starttime": i} for i in range(300)]
    pd.state["data"] = {"summary": {"days": many}}
    result = await server_module.get_check_performance(credentials=CREDS, check=100)
    assert _params(pd.calls[-1])["resolution"] == "hour" and _params(pd.calls[-1])["order"] == "asc"
    assert result["count"] == 200 and result["total_intervals"] == 300


async def test_get_check_outages_path_query_and_shape(pd):
    result = await server_module.get_check_outages(
        credentials=CREDS, check=100, begin=1, end=9, order="desc"
    )
    assert pd.calls[-1].url.path == "/api/3.1/summary.outage/100"
    assert _params(pd.calls[-1]) == {"from": "1", "to": "9", "order": "desc"}
    assert result["states"] == [{"status": "down", "from": 1, "to": 2}]
    assert result["total_states"] == 1


async def test_outages_are_capped_and_the_total_is_kept(pd):
    pd.state["data"] = {"summary": {"states": [{"status": "up"}] * 450}}
    result = await server_module.get_check_outages(credentials=CREDS, check=100)
    assert result["count"] == 200 and result["total_states"] == 450


async def test_get_check_hours_of_day_path_query_and_shape(pd):
    result = await server_module.get_check_hours_of_day(
        credentials=CREDS, check=100, begin=1, end=2, probes="3"
    )
    assert pd.calls[-1].url.path == "/api/3.1/summary.hoursofday/100"
    assert _params(pd.calls[-1]) == {"from": "1", "to": "2", "probes": "3"}
    assert result["hours"] == [{"hour": 1, "average_response_ms": 299}]


async def test_list_check_analyses_path_query_and_shape(pd):
    result = await server_module.list_check_analyses(
        credentials=CREDS, check=100, begin=1, end=2, limit=5, offset=1
    )
    assert pd.calls[-1].url.path == "/api/3.1/analysis/100"
    assert _params(pd.calls[-1]) == {"limit": "5", "offset": "1", "from": "1", "to": "2"}
    assert result["analyses"] == [
        {"id": 28739021, "first_test_time": 1, "confirmed_time": 2},
    ]
    assert result["has_more"] is False


async def test_list_probes_is_active_only_unless_asked(pd):
    result = await server_module.list_probes(credentials=CREDS)
    assert pd.calls[-1].url.path == "/api/3.1/probes"
    assert _params(pd.calls[-1]) == {"onlyactive": "true"}
    assert result["probes"][0]["hostname"] == "s1.pingdom.com" and "region" not in repr(result)
    await server_module.list_probes(credentials=CREDS, include_inactive=True)
    assert _params(pd.calls[-1]) == {"onlyactive": "false"}


async def test_get_credits_is_an_allowlist(pd):
    result = await server_module.get_credits(credentials=CREDS)
    assert pd.calls[-1].url.path == "/api/3.1/credits"
    assert result["checklimit"] == 18 and result["availablesms"] == 20
    assert "autofillsms" not in result and "max_sms_overage" not in result


async def test_list_maintenance_windows_path_query_and_shape(pd):
    result = await server_module.list_maintenance_windows(
        credentials=CREDS, order_by="from", order="desc", limit=5, offset=2
    )
    assert pd.calls[-1].url.path == "/api/3.1/maintenance"
    assert _params(pd.calls[-1]) == {
        "limit": "5",
        "offset": "2",
        "orderby": "from",
        "order": "desc",
    }
    row = result["windows"][0]
    assert row["description"] == "DB upgrade" and row["recurrence_type"] == "week"
    assert row["uptime_check_ids"] == [100, 101] and row["transaction_check_ids"] == [7]
    assert result["has_more"] is False


async def test_maintenance_order_is_sent_only_with_an_order_by(pd):
    await server_module.list_maintenance_windows(credentials=CREDS)
    assert "order" not in _params(pd.calls[-1]) and "orderby" not in _params(pd.calls[-1])


# --- errors and odd answers ------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "Read access"), (403, "Read access"), (404, "Check the id"), (429, "Rate limited")],
)
async def test_errors_carry_a_hint(pd, status, hint):
    pd.state["status"] = status
    with pytest.raises(ValueError, match=f"Pingdom answered {status}") as caught:
        await server_module.list_checks(credentials=CREDS)
    assert hint in str(caught.value) and "it broke" in str(caught.value)


async def test_the_token_is_scrubbed_from_an_error_whatever_surrounds_it(pd):
    pd.state["status"] = 400
    pd.state["body"] = {"error": {"errormessage": f"bad token ({TOKEN}) sorry"}}
    with pytest.raises(ValueError, match="Pingdom answered 400") as caught:
        await server_module.list_checks(credentials=CREDS)
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (httpx.ReadTimeout("x"), "timed out"),
        (httpx.ConnectError("x"), "Could not reach Pingdom"),
    ],
)
async def test_transport_failures_are_plain_errors(pd, raised, message):
    pd.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_checks(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(pd):
    pd.state["text"] = "<html>nope</html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_checks(credentials=CREDS)


async def test_a_json_list_answer_is_a_plain_error(pd):
    pd.state["data"] = [1, 2]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_checks(credentials=CREDS)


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
        await server_module.list_checks(credentials=CREDS)


async def test_odd_shapes_do_not_crash(pd):
    pd.state["data"] = {
        "checks": "x",
        "check": None,
        "results": 3,
        "summary": [],
        "probes": None,
        "credits": 5,
        "maintenance": {"a": 1},
        "hoursofday": "x",
        "analysis": None,
        "activeprobes": "x",
        "counts": 3,
    }
    assert (await server_module.list_checks(credentials=CREDS))["checks"] == []
    assert (await server_module.get_check_results(credentials=CREDS, check=1))["results"] == []
    assert (await server_module.get_check_summary(credentials=CREDS, check=1))["from"] is None
    assert (await server_module.get_check_performance(credentials=CREDS, check=1))[
        "intervals"
    ] == []
    assert (await server_module.get_check_outages(credentials=CREDS, check=1))["states"] == []
    assert (await server_module.get_check_hours_of_day(credentials=CREDS, check=1))["hours"] == []
    assert (await server_module.list_check_analyses(credentials=CREDS, check=1))["analyses"] == []
    assert (await server_module.list_probes(credentials=CREDS))["probes"] == []
    assert (await server_module.get_credits(credentials=CREDS))["checklimit"] is None
    assert (await server_module.list_maintenance_windows(credentials=CREDS))["windows"] == []


# --- over the real server ---------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_checks",
        "get_check",
        "get_check_results",
        "get_check_summary",
        "get_check_performance",
        "get_check_outages",
        "get_check_hours_of_day",
        "list_check_analyses",
        "list_probes",
        "get_credits",
        "list_maintenance_windows",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.fixture
def served(pd, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_pingdom(pd, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_checks", {"limit": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["checks"][0]["id"] == 100
    assert _params(pd.calls[-1])["limit"] == "5"


async def test_a_refusal_over_the_server_is_an_error_result(pd, served):
    async with Client(server_module.server.mcp) as client:
        bad_window = await client.call_tool(
            "get_check_results", {"check": 100, "begin": 5, "end": 1}
        )
        bad_id = await client.call_tool("get_check", {"check": 0})
    assert bad_window.is_error is True and bad_id.is_error is True
    assert not pd.calls


async def test_no_headers_over_the_server_names_the_header(pd, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_checks", {})
    assert result.is_error is True
    assert "X-Pingdom-Api-Token" in result.content[0].text


async def test_a_null_order_by_is_accepted(pd):
    await server_module.list_maintenance_windows(credentials=CREDS, order_by=None)
    assert "orderby" not in dict(pd.calls[-1].url.params)


async def test_a_long_tag_name_is_cut_and_a_dict_of_covered_checks_does_not_crash(pd):
    pd.state["data"] = {
        "maintenance": [{"id": 1, "checks": {"uptime": {"a": 1}, "tms": [True, 5]}}]
    }
    row = (await server_module.list_maintenance_windows(credentials=CREDS))["windows"][0]
    assert row["uptime_check_ids"] == [] and row["transaction_check_ids"] == [5]
    pd.state["data"] = {"checks": [{"id": 1, "name": "n", "tags": [{"name": "t" * 5000}]}]}
    tag = (await server_module.list_checks(credentials=CREDS))["checks"][0]["tags"][0]
    assert len(tag["name"]) == 303
