"""The apify connector: find and run Apify Actors, and read what they produced.

9 tools, 7 of them proposed read-only.

Everything goes through the Apify API (v2) with the caller's own API token,
sent per call as the `X-Apify-Token` header. Running an Actor spends the
account's Apify credit, so `apify_run_actor` caps each run's time by default
and takes optional caps on results and charges. Results and logs are
third-party web content; the log is marked untrusted, while dataset items
are structured data returned as they are.
"""

import json
from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._client import (
    CREDENTIAL_HEADERS,
    call,
    clip,
    data_of,
    input_fields,
    pricing_model,
    resource_id,
    slim_run,
    slim_store_actor,
)

SERVER_NAME = "apify"
SERVER_VERSION = "0.1.0"

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Find and run Apify Actors (web scrapers and automations) and read their results.",
)

READ_GROUP = "read_apify"
RUN_GROUP = "run_apify"

# Dataset items can be whole web pages; a result this size is already a lot
# for a model to read.
MAX_ITEMS_CHARS = 100_000

ActorRef = Annotated[
    str, Field(description="Actor as 'username/name' (for example apify/web-scraper) or its id.")
]
RunId = Annotated[str, Field(description="Run id, from apify_run_actor or apify_list_runs.")]
Offset = Annotated[int, Field(description="Skip this many results, to read the next page.", ge=0)]
RunStatus = Literal[
    "ANY",
    "READY",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "TIMING-OUT",
    "TIMED-OUT",
    "ABORTING",
    "ABORTED",
]
# A run in one of these has not finished yet.
UNFINISHED = ("READY", "RUNNING", "TIMING-OUT", "ABORTING")
# The tail of a log is what explains a run; this is plenty of it.
MAX_LOG_CHARS = 20_000


def _items(result: Any) -> list[Any]:
    data = data_of(result)
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def _run_result(response: dict[str, Any]) -> dict[str, Any]:
    if "error" in response:
        return response
    run = slim_run(data_of(response["result"]))
    out: dict[str, Any] = {"run": run}
    if run and run.get("status") in UNFINISHED:
        out["note"] = "Still running. Check it again with apify_get_run, waiting up to 60 s."
    return out


# -- reading -------------------------------------------------------------------


@server.tool(
    name="apify_get_account",
    description="Check the token and show the account's plan and this month's credit use.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def apify_get_account(credentials: dict) -> dict[str, Any]:
    """The account behind the token and its monthly usage."""
    me = await call(credentials, "GET", "users/me")
    if "error" in me:
        return me
    limits = await call(credentials, "GET", "users/me/limits")
    user = data_of(me["result"]) or {}
    plan = user.get("plan") if isinstance(user.get("plan"), dict) else {}
    out: dict[str, Any] = {"username": user.get("username"), "plan": plan.get("id")}
    usage = data_of(limits.get("result")) if "error" not in limits else None
    if isinstance(usage, dict):
        out["monthly_usage_usd"] = (usage.get("current") or {}).get("monthlyUsageUsd")
        out["monthly_limit_usd"] = (usage.get("limits") or {}).get("maxMonthlyUsageUsd")
    return out


@server.tool(
    name="apify_search_store",
    description=(
        "Search the Apify Store for Actors (ready-made scrapers and automations), "
        "for example 'google maps' or 'instagram posts'."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def apify_search_store(
    credentials: dict,
    search: Annotated[str, Field(description="What the Actor should do.", min_length=1)],
    limit: Annotated[int, Field(description="How many Actors, 1 to 50.", ge=1, le=50)] = 10,
    offset: Offset = 0,
) -> dict[str, Any]:
    """One page of store results."""
    response = await call(
        credentials, "GET", "store", params={"search": search, "limit": limit, "offset": offset}
    )
    if "error" in response:
        return response
    actors = [slim_store_actor(a) for a in _items(response["result"]) if isinstance(a, dict)]
    return {"count": len(actors), "actors": actors}


@server.tool(
    name="apify_get_actor",
    description=(
        "Get an Actor's description, defaults and input fields, to know what to "
        "pass to apify_run_actor. An Actor with FULL_PERMISSIONS runs only after "
        "the account owner approves it in Apify Console."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def apify_get_actor(credentials: dict, actor: ActorRef) -> dict[str, Any]:
    """One Actor and its input fields."""
    actor_id = resource_id(actor, "Actor")
    response = await call(credentials, "GET", f"actors/{actor_id}")
    if "error" in response:
        return response
    info = data_of(response["result"]) or {}
    options = (
        info.get("defaultRunOptions") if isinstance(info.get("defaultRunOptions"), dict) else {}
    )
    out: dict[str, Any] = {
        "actor": f"{info.get('username')}/{info.get('name')}",
        "id": info.get("id"),
        "title": info.get("title"),
        "description": clip(info.get("description"), 300),
        "default_memory_mb": options.get("memoryMbytes"),
        "default_timeout_seconds": options.get("timeoutSecs"),
        # FULL_PERMISSIONS Actors run only after the owner approves them in Console.
        "permission_level": info.get("actorPermissionLevel"),
        "pricing_model": pricing_model(info.get("pricingInfos")),
    }
    build = await call(credentials, "GET", f"actors/{actor_id}/builds/default")
    definition = data_of(build.get("result")) if "error" not in build else None
    if isinstance(definition, dict):
        schema = (definition.get("actorDefinition") or {}).get("input")
        if schema is None and isinstance(definition.get("inputSchema"), str):
            try:
                schema = json.loads(definition["inputSchema"])
            except ValueError:
                schema = None
        out["input_fields"] = input_fields(schema)
    return {k: v for k, v in out.items() if v is not None}


@server.tool(
    name="apify_list_runs",
    description="List recent Actor runs on the account, newest first, optionally for one Actor.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def apify_list_runs(
    credentials: dict,
    actor: Annotated[str | None, Field(description="Only runs of this Actor.")] = None,
    status: Annotated[RunStatus, Field(description="Only runs in this state.")] = "ANY",
    limit: Annotated[int, Field(description="How many runs, 1 to 100.", ge=1, le=100)] = 20,
    offset: Offset = 0,
) -> dict[str, Any]:
    """One page of runs."""
    path = f"actors/{resource_id(actor, 'Actor')}/runs" if actor else "actor-runs"
    params = {
        "desc": "true",
        "status": None if status == "ANY" else status,
        "limit": limit,
        "offset": offset,
    }
    response = await call(credentials, "GET", path, params=params)
    if "error" in response:
        return response
    runs = [slim_run(r) for r in _items(response["result"]) if isinstance(r, dict)]
    out: dict[str, Any] = {"count": len(runs), "runs": runs}
    if len(runs) == limit:
        out["next_offset"] = offset + limit
    return out


@server.tool(
    name="apify_get_run",
    description=(
        "Get a run's status, credit used and dataset id, optionally waiting up to "
        "60 s for it to finish."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def apify_get_run(
    credentials: dict,
    run_id: RunId,
    wait_seconds: Annotated[
        int, Field(description="Wait up to this long for the run to finish, 0 to 60.", ge=0, le=60)
    ] = 0,
) -> dict[str, Any]:
    """One run."""
    run = resource_id(run_id, "run")
    params = {"waitForFinish": wait_seconds or None}
    return _run_result(
        await call(credentials, "GET", f"actor-runs/{run}", params=params, wait=bool(wait_seconds))
    )


@server.tool(
    name="apify_get_dataset_items",
    description=(
        "Read the results a run produced (its dataset), a page at a time. The "
        "content comes from the web pages the Actor visited."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def apify_get_dataset_items(
    credentials: dict,
    dataset_id: Annotated[str, Field(description="Dataset id, from a run's dataset_id.")],
    limit: Annotated[int, Field(description="How many items, 1 to 100.", ge=1, le=100)] = 20,
    offset: Offset = 0,
    fields: Annotated[
        list[str] | None, Field(description="Only these fields of each item.", max_length=50)
    ] = None,
) -> dict[str, Any]:
    """One page of a dataset's items, cut to a size a model can read."""
    dataset = resource_id(dataset_id, "dataset")
    params = {
        # Not `clean`: it also drops empty items, which breaks offset paging.
        "skipHidden": "true",
        "format": "json",
        "limit": limit,
        "offset": offset,
        "fields": ",".join(fields) if fields else None,
    }
    response = await call(credentials, "GET", f"datasets/{dataset}/items", params=params)
    if "error" in response:
        return response
    raw = response["result"] if isinstance(response["result"], list) else []
    items, size = [], 0
    for item in raw:
        size += len(json.dumps(item, default=str))
        if items and size > MAX_ITEMS_CHARS:
            break
        items.append(item)
    out: dict[str, Any] = {"dataset_id": dataset_id, "count": len(items), "items": items}
    if len(items) < len(raw):
        out["note"] = (
            f"Only the first {len(items)} items fit; read on from next_offset, or ask for "
            "fewer fields."
        )
    if len(items) < len(raw) or len(raw) == limit:
        out["next_offset"] = offset + len(items)
    return out


@server.tool(
    name="apify_get_run_log",
    description="Read the last lines of a run's log, to see why it failed or what it is doing.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    untrusted_fields=("log",),
)
async def apify_get_run_log(
    credentials: dict,
    run_id: RunId,
    last_lines: Annotated[int, Field(description="How many lines, 1 to 500.", ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """The tail of a run's log."""
    run = resource_id(run_id, "run")
    response = await call(credentials, "GET", f"logs/{run}")
    if "error" in response:
        return response
    text = response["result"] if isinstance(response["result"], str) else ""
    tail = "\n".join(text.splitlines()[-last_lines:])
    return {"run_id": run_id, "log": tail[-MAX_LOG_CHARS:]}


# -- running -------------------------------------------------------------------


@server.tool(
    name="apify_run_actor",
    description=(
        "Start an Actor with the given input. This spends the account's Apify credit "
        "(see pricing_model in apify_get_actor; cap it with max_items or max_charge_usd). "
        "Waits up to wait_seconds for it to finish, "
        "and stops the run after timeout_seconds."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=RUN_GROUP,
)
async def apify_run_actor(
    credentials: dict,
    actor: ActorRef,
    run_input: Annotated[
        dict[str, Any] | None,
        Field(description="The Actor's input, as described by apify_get_actor's input_fields."),
    ] = None,
    wait_seconds: Annotated[
        int, Field(description="Wait up to this long for the run to finish, 0 to 60.", ge=0, le=60)
    ] = 60,
    timeout_seconds: Annotated[
        int,
        Field(
            description="Stop the run after this long, 10 to 3600 seconds. Defaults to 300.",
            ge=10,
            le=3600,
        ),
    ] = 300,
    memory_mb: Annotated[
        Literal[128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768] | None,
        Field(description="Memory for the run; more is faster and costs more."),
    ] = None,
    max_items: Annotated[
        int | None,
        Field(description="For Actors that charge per result: stop after this many.", ge=1),
    ] = None,
    max_charge_usd: Annotated[
        float | None,
        Field(description="Stop the run before its cost passes this many US dollars.", gt=0),
    ] = None,
) -> dict[str, Any]:
    """Start one run."""
    actor_id = resource_id(actor, "Actor")
    params = {
        "waitForFinish": wait_seconds or None,
        "timeout": timeout_seconds,
        "memory": memory_mb,
        "maxItems": max_items,
        "maxTotalChargeUsd": max_charge_usd,
    }
    response = await call(
        credentials,
        "POST",
        f"actors/{actor_id}/runs",
        params=params,
        json_body=run_input or {},
        wait=bool(wait_seconds),
    )
    return _run_result(response)


@server.tool(
    name="apify_abort_run",
    description="Stop a running Actor run. It cannot be resumed; results so far are kept.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=RUN_GROUP,
)
async def apify_abort_run(credentials: dict, run_id: RunId) -> dict[str, Any]:
    """Abort one run."""
    run = resource_id(run_id, "run")
    out = _run_result(await call(credentials, "POST", f"actor-runs/{run}/abort"))
    status = (out.get("run") or {}).get("status")
    if status and status not in ("ABORTING", "ABORTED"):
        # Apify answers an abort of a finished run with the run, unchanged.
        out["note"] = f"The run had already finished ({status}); nothing was stopped."
    return out
