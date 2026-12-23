"""No credentials and no network: the Apify API is an httpx.MockTransport.

What an agent depends on, pinned here:

* the token is a bearer header, never part of a URL;
* ids stay one path segment, and 'username/name' becomes Apify's 'username~name';
* a run is capped by default, and the caps it is given reach Apify;
* Apify's reason survives, with a hint where the fix is in Apify Console;
* dataset pages are cut to a size a model can read, with a way to read on.
"""

import importlib
import json

import httpx
import pytest

server_module = importlib.import_module("connectors.apify.server")
client_module = importlib.import_module("connectors.apify._client")

TOKEN = "apify_api_FakeTokenForTests0123456789abcdef"  # noqa: S105 - a fake
CREDS = {"apify_token": TOKEN}

RUN = {
    "id": "Run0000000000001",
    "actId": "Act0000000000001",
    "status": "SUCCEEDED",
    "statusMessage": "Finished! Total 1 requests: 1 succeeded, 0 failed.",
    "startedAt": "2026-01-01T00:00:00.000Z",
    "finishedAt": "2026-01-01T00:00:03.000Z",
    "usageTotalUsd": 0.000213,
    "defaultDatasetId": "Data000000000001",
    "options": {"memoryMbytes": 1024},
}


class Apify:
    """Records requests and answers from a (method, path) table."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[tuple[str, str], httpx.Response] = {}

    def route(self, method: str, path: str, body=None, status: int = 200, text=None) -> None:
        if text is not None:
            response = httpx.Response(status, text=text, headers={"content-type": "text/plain"})
        else:
            response = httpx.Response(status, json=body)
        self.answers[(method, path)] = response

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.raw_path.decode().split("?")[0].removeprefix("/v2/")
        return self.answers.get(
            (request.method, path),
            httpx.Response(
                404, json={"error": {"type": "record-not-found", "message": "Not found."}}
            ),
        )

    def last(self) -> httpx.Request:
        return self.requests[-1]


@pytest.fixture
def apify(monkeypatch):
    fake = Apify()
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", client)
    return fake


# -- credentials and errors ----------------------------------------------------


async def test_a_missing_token_names_the_header():
    with pytest.raises(ValueError, match="X-Apify-Token"):
        await server_module.apify_get_account(credentials={})


async def test_the_token_is_a_bearer_header_and_never_in_a_url(apify):
    apify.route("GET", "users/me", {"data": {"username": "someone", "plan": {"id": "FREE"}}})
    apify.route(
        "GET",
        "users/me/limits",
        {"data": {"current": {"monthlyUsageUsd": 0.5}, "limits": {"maxMonthlyUsageUsd": 5}}},
    )
    result = await server_module.apify_get_account(credentials=CREDS)
    assert result == {
        "username": "someone",
        "plan": "FREE",
        "monthly_usage_usd": 0.5,
        "monthly_limit_usd": 5,
    }
    for request in apify.requests:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in str(request.url)
        assert request.headers["user-agent"].startswith("magoneai-apify/")


async def test_a_rejected_token_says_where_to_find_it(apify):
    apify.route(
        "GET",
        "users/me",
        {"error": {"type": "user-or-token-not-found", "message": "Token is not valid"}},
        status=401,
    )
    result = await server_module.apify_get_account(credentials=CREDS)
    assert result["status"] == 401
    assert result["error"].startswith("Apify answered 401: Token is not valid.")
    assert "API & Integrations" in result["error"]


@pytest.mark.parametrize(("status", "hint"), [(402, "Billing"), (429, "wait a moment")])
async def test_usage_and_rate_limits_carry_a_hint(apify, status, hint):
    apify.route("GET", "users/me", {"error": {"message": "Stopped."}}, status=status)
    result = await server_module.apify_get_account(credentials=CREDS)
    assert hint in result["error"]


async def test_an_actor_needing_approval_passes_apifys_reason_through(apify):
    apify.route(
        "POST",
        "actors/apify~web-scraper/runs",
        {"error": {"message": "This Actor requires full access to your account."}},
        status=403,
    )
    result = await server_module.apify_run_actor(credentials=CREDS, actor="apify/web-scraper")
    assert "requires full access" in result["error"]


async def test_a_token_echoed_in_an_error_is_masked(apify):
    apify.route("GET", "users/me", {"error": {"message": f"bad token={TOKEN}"}}, status=400)
    result = await server_module.apify_get_account(credentials=CREDS)
    assert TOKEN not in result["error"]


async def test_a_transport_failure_names_only_the_exception_class(apify):
    def boom(request):
        raise httpx.ConnectError(f"down {TOKEN}")

    apify.handler = boom
    result = await server_module.apify_get_account(credentials=CREDS)
    assert result == {"error": "Could not reach Apify (ConnectError). Try again."}


# -- ids -------------------------------------------------------------------------


async def test_a_store_name_becomes_apifys_tilde_form(apify):
    apify.route("GET", "actors/apify~web-scraper", {"data": {"name": "web-scraper"}})
    await server_module.apify_get_actor(credentials=CREDS, actor="apify/web-scraper")
    assert apify.requests[0].url.raw_path.decode() == "/v2/actors/apify~web-scraper"


@pytest.mark.parametrize("bad", ["", "../users/me", "a/b/c", "x?y=1", "a b", "~x"])
async def test_an_impossible_id_is_refused_before_any_request(apify, bad):
    with pytest.raises(ValueError, match="not an Apify run id"):
        await server_module.apify_get_run(credentials=CREDS, run_id=bad)
    assert apify.requests == []


# -- reading ---------------------------------------------------------------------


async def test_store_search_is_shaped_and_slim(apify):
    apify.route(
        "GET",
        "store",
        {
            "data": {
                "items": [
                    {
                        "username": "apify",
                        "name": "web-scraper",
                        "title": "Web Scraper",
                        "description": "d" * 400,
                        "stats": {"totalRuns": 10, "totalUsers": 2},
                        "currentPricingInfo": {"pricingModel": "FREE", "huge": "x" * 9999},
                        "url": "https://apify.com/apify/web-scraper",
                    }
                ]
            }
        },
    )
    result = await server_module.apify_search_store(credentials=CREDS, search="web", limit=5)
    assert apify.last().url.params["search"] == "web" and apify.last().url.params["limit"] == "5"
    actor = result["actors"][0]
    assert actor["actor"] == "apify/web-scraper" and actor["pricing_model"] == "FREE"
    assert len(actor["description"]) == 300 and "huge" not in json.dumps(result)


async def test_get_actor_lists_its_input_fields(apify):
    apify.route(
        "GET",
        "actors/apify~web-scraper",
        {
            "data": {
                "id": "Act1",
                "username": "apify",
                "name": "web-scraper",
                "title": "Web Scraper",
                "actorPermissionLevel": "FULL_PERMISSIONS",
                "description": "d" * 500,
                "pricingInfos": [{"pricingModel": "FREE"}, {"pricingModel": "PAY_PER_EVENT"}],
                "defaultRunOptions": {"memoryMbytes": 4096, "timeoutSecs": 3600},
            }
        },
    )
    schema = {
        "required": ["startUrls"],
        "properties": {
            "startUrls": {"type": "array", "title": "Start URLs", "description": "<b>URLs</b>"},
            "mode": {"type": "string", "enum": ["fast", "full"], "default": "fast"},
            "pageFunction": {"type": "string", "prefill": "x" * 500},
        },
    }
    apify.route(
        "GET",
        "actors/apify~web-scraper/builds/default",
        {"data": {"actorDefinition": {"input": schema}}},
    )
    result = await server_module.apify_get_actor(credentials=CREDS, actor="apify/web-scraper")
    assert result["permission_level"] == "FULL_PERMISSIONS"
    assert result["pricing_model"] == "PAY_PER_EVENT" and len(result["description"]) == 300
    assert result["default_memory_mb"] == 4096
    assert result["input_fields"] == [
        {
            "name": "startUrls",
            "type": "array",
            "required": True,
            "title": "Start URLs",
            "description": "URLs",
        },
        {
            "name": "mode",
            "type": "string",
            "required": False,
            "example": "fast",
            "allowed": ["fast", "full"],
        },
        {"name": "pageFunction", "type": "string", "required": False},
    ]


async def test_get_actor_reads_an_older_build_schema_and_survives_a_missing_one(apify):
    apify.route("GET", "actors/a~b", {"data": {"username": "a", "name": "b"}})
    apify.route(
        "GET",
        "actors/a~b/builds/default",
        {"data": {"inputSchema": json.dumps({"properties": {"q": {"type": "string"}}})}},
    )
    result = await server_module.apify_get_actor(credentials=CREDS, actor="a/b")
    assert result["input_fields"] == [{"name": "q", "type": "string", "required": False}]
    apify.route("GET", "actors/a~b/builds/default", {"error": {"message": "no build"}}, status=404)
    result = await server_module.apify_get_actor(credentials=CREDS, actor="a/b")
    assert result == {"actor": "a/b"}


async def test_runs_are_listed_newest_first_with_a_next_page(apify):
    apify.route("GET", "actors/apify~web-scraper/runs", {"data": {"items": [RUN, RUN]}})
    result = await server_module.apify_list_runs(
        credentials=CREDS, actor="apify/web-scraper", status="SUCCEEDED", limit=2, offset=4
    )
    params = apify.last().url.params
    assert (params["desc"], params["status"], params["limit"], params["offset"]) == (
        "true",
        "SUCCEEDED",
        "2",
        "4",
    )
    assert result["next_offset"] == 6
    assert result["runs"][0] == {
        "id": "Run0000000000001",
        "actor_id": "Act0000000000001",
        "status": "SUCCEEDED",
        "status_message": "Finished! Total 1 requests: 1 succeeded, 0 failed.",
        "started_at": "2026-01-01T00:00:00.000Z",
        "finished_at": "2026-01-01T00:00:03.000Z",
        "usage_usd": 0.0002,
        "dataset_id": "Data000000000001",
    }


async def test_all_runs_and_no_status_filter_by_default(apify):
    apify.route("GET", "actor-runs", {"data": {"items": [RUN]}})
    result = await server_module.apify_list_runs(credentials=CREDS)
    assert "status" not in apify.last().url.params and "next_offset" not in result


async def test_get_run_waits_only_when_asked(apify):
    apify.route("GET", "actor-runs/Run0000000000001", {"data": RUN})
    await server_module.apify_get_run(credentials=CREDS, run_id="Run0000000000001")
    assert "waitForFinish" not in apify.last().url.params
    await server_module.apify_get_run(credentials=CREDS, run_id="Run0000000000001", wait_seconds=30)
    assert apify.last().url.params["waitForFinish"] == "30"


async def test_dataset_items_page_and_fields(apify):
    apify.route("GET", "datasets/Data000000000001/items", [{"title": "A"}, {"title": "B"}])
    result = await server_module.apify_get_dataset_items(
        credentials=CREDS, dataset_id="Data000000000001", limit=2, fields=["title", "url"]
    )
    params = apify.last().url.params
    assert (params["skipHidden"], params["format"], params["fields"]) == (
        "true",
        "json",
        "title,url",
    )
    assert "clean" not in params and "skipEmpty" not in params
    assert result["items"] == [{"title": "A"}, {"title": "B"}] and result["next_offset"] == 2


async def test_a_short_page_is_the_last_one(apify):
    apify.route("GET", "datasets/Data000000000001/items", [{"title": "A"}])
    result = await server_module.apify_get_dataset_items(
        credentials=CREDS, dataset_id="Data000000000001", limit=5
    )
    assert result["count"] == 1 and "next_offset" not in result


async def test_a_huge_dataset_page_is_cut_with_a_way_to_read_on(apify):
    big = [{"text": "x" * 60_000}, {"text": "y" * 60_000}, {"text": "z"}]
    apify.route("GET", "datasets/Data000000000001/items", big)
    result = await server_module.apify_get_dataset_items(
        credentials=CREDS, dataset_id="Data000000000001", offset=10
    )
    assert result["count"] == 1 and result["next_offset"] == 11
    assert "fewer fields" in result["note"]


async def test_a_log_with_huge_lines_is_capped(apify):
    apify.route("GET", "logs/Run0000000000001", text="a" * 50_000 + "\nlast line")
    result = await server_module.apify_get_run_log(credentials=CREDS, run_id="Run0000000000001")
    assert len(result["log"]) == server_module.MAX_LOG_CHARS
    assert result["log"].endswith("\nlast line")


async def test_the_log_tail_is_returned(apify):
    apify.route("GET", "logs/Run0000000000001", text="one\ntwo\nthree\nfour")
    result = await server_module.apify_get_run_log(
        credentials=CREDS, run_id="Run0000000000001", last_lines=2
    )
    assert result == {"run_id": "Run0000000000001", "log": "three\nfour"}


# -- running -------------------------------------------------------------------


async def test_a_run_is_capped_by_default_and_sends_its_input(apify):
    apify.route("POST", "actors/apify~web-scraper/runs", {"data": RUN}, status=201)
    result = await server_module.apify_run_actor(
        credentials=CREDS, actor="apify/web-scraper", run_input={"startUrls": [{"url": "u"}]}
    )
    params = apify.last().url.params
    assert (params["timeout"], params["waitForFinish"]) == ("300", "60")
    assert not {"memory", "maxItems", "maxTotalChargeUsd"} & set(params)
    assert json.loads(apify.last().content) == {"startUrls": [{"url": "u"}]}
    assert result["run"]["status"] == "SUCCEEDED" and "note" not in result


async def test_the_caps_given_reach_apify(apify):
    apify.route("POST", "actors/apify~web-scraper/runs", {"data": {**RUN, "status": "RUNNING"}})
    result = await server_module.apify_run_actor(
        credentials=CREDS,
        actor="apify/web-scraper",
        wait_seconds=0,
        timeout_seconds=60,
        memory_mb=512,
        max_items=10,
        max_charge_usd=0.5,
    )
    params = apify.last().url.params
    assert "waitForFinish" not in params
    assert (
        params["timeout"],
        params["memory"],
        params["maxItems"],
        params["maxTotalChargeUsd"],
    ) == (
        "60",
        "512",
        "10",
        "0.5",
    )
    assert json.loads(apify.last().content) == {}
    assert "Still running" in result["note"]


@pytest.mark.parametrize(
    ("status", "note"), [("ABORTED", None), ("SUCCEEDED", "already finished (SUCCEEDED)")]
)
async def test_abort_says_when_nothing_was_stopped(apify, status, note):
    apify.route("POST", "actor-runs/Run0000000000001/abort", {"data": {**RUN, "status": status}})
    result = await server_module.apify_abort_run(credentials=CREDS, run_id="Run0000000000001")
    assert result["run"]["status"] == status
    assert (note in result["note"]) if note else "note" not in result


# -- registration --------------------------------------------------------------


async def test_the_tools_are_registered_with_described_properties():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert len(tools) == 9
    assert all(name.startswith("apify_") for name in tools)
    for tool in tools.values():
        props = tool.input_schema.get("properties", {})
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values()), tool.name


async def test_reads_and_runs_are_annotated_and_grouped():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    runs = {"apify_run_actor", "apify_abort_run"}
    assert {n for n, t in tools.items() if not t.annotations.read_only_hint} == runs
    assert {n for n, t in tools.items() if t.annotations.destructive_hint} == {"apify_abort_run"}
    for name, tool in tools.items():
        group = tool.meta["io.magone/permission_group"]
        assert group == ("run_apify" if name in runs else "read_apify")
