"""Apify API (v2) client: one request helper, id checks and the result shapes.

The token travels in the `Authorization: Bearer` header, never in a URL, so
httpx's request log carries no secret. Errors come back as `{"error": ...}`
with Apify's own reason and a hint for the ones an agent can act on.
"""

import os
import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

DEFAULT_API_BASE = "https://api.apify.com/v2"
REQUEST_TIMEOUT_SECONDS = 30.0
# A call may wait for a run to finish on Apify's side (up to 60 s), so the
# read timeout leaves room for that wait.
WAIT_TIMEOUT_SECONDS = 90.0

TOKEN_HEADER = "X-Apify-Token"  # noqa: S105 - a header name
CREDENTIAL_HEADERS = [TOKEN_HEADER]

USER_AGENT = "magoneai-apify/0.1.0 (+https://github.com/magurelabs/magoneai-mcp)"

# Actor, run and dataset ids, and "username~name" for a named Actor or dataset.
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}(~[A-Za-z0-9][A-Za-z0-9._-]{0,99})?$")


def api_base() -> str:
    """The API base URL; overridable for a test."""
    return os.getenv("APIFY_API_BASE", DEFAULT_API_BASE).rstrip("/")


def api_token(credentials: dict[str, str]) -> str:
    """The caller's API token. A ValueError's message reaches the caller."""
    token = (credentials.get("apify_token") or "").strip()
    if not token:
        raise ValueError(f"No Apify API token. Send it as the {TOKEN_HEADER} header.")
    return token


def resource_id(value: str, what: str) -> str:
    """An Actor, run or dataset id, checked before it goes in a URL.

    Apify writes a named Actor as "username~name"; the "username/name" form the
    store shows is accepted too.
    """
    text = (value or "").strip().replace("/", "~", 1)
    if not _ID.match(text):
        raise ValueError(
            f"{value!r} is not an Apify {what} id. Use the id Apify returned, or "
            "'username/name' for an Actor."
        )
    return text


def _error(response: httpx.Response) -> dict[str, Any]:
    status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get("error") if isinstance(body, dict) else None
    if isinstance(detail, dict) and detail.get("message"):
        message = str(detail["message"])
    else:
        message = response.text or "no body"
    text = f"Apify answered {status}: {upstream_error(message, limit=300).rstrip('.')}."
    if status == 401:
        text += " Check the token under Settings > API & Integrations in Apify Console."
    elif status == 402:
        text += " The account has no usage left for this; see Billing in Apify Console."
    elif status == 429:
        text += " Too many requests; wait a moment and try again."
    return {"error": text, "status": status}


async def call(
    credentials: dict[str, str],
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    wait: bool = False,
) -> dict[str, Any]:
    """One request: `{"result": ...}` (the body, or text for a log) or `{"error": ...}`."""
    headers = {"Authorization": f"Bearer {api_token(credentials)}", "User-Agent": USER_AGENT}
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    timeout = WAIT_TIMEOUT_SECONDS if wait else REQUEST_TIMEOUT_SECONDS
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(
                method,
                f"{api_base()}/{path.lstrip('/')}",
                headers=headers,
                params=clean or None,
                json=json_body,
            )
    except httpx.HTTPError as exc:
        return {"error": f"Could not reach Apify ({type(exc).__name__}). Try again."}
    if response.status_code >= 400:
        return _error(response)
    if not response.content:
        return {"result": None}
    if "json" not in response.headers.get("content-type", ""):
        return {"result": response.text}
    try:
        return {"result": response.json()}
    except ValueError:
        return {"error": f"Apify answered {response.status_code} with a body that is not JSON."}


def data_of(result: Any) -> Any:
    """Apify wraps most answers in {"data": ...}."""
    return result.get("data") if isinstance(result, dict) else None


# -- result shapes ------------------------------------------------------------


def clip(text: Any, limit: int) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def pricing_model(pricing: Any) -> str | None:
    """The pricing model name, from one pricing record or a history of them (latest last)."""
    if isinstance(pricing, list):
        pricing = pricing[-1] if pricing else None
    return pricing.get("pricingModel") if isinstance(pricing, dict) else None


def slim_run(run: Any) -> dict[str, Any] | None:
    if not isinstance(run, dict):
        return None
    usage = run.get("usageTotalUsd")
    out = {
        "id": run.get("id"),
        "actor_id": run.get("actId"),
        "status": run.get("status"),
        "status_message": clip(run.get("statusMessage"), 300),
        "started_at": run.get("startedAt"),
        "finished_at": run.get("finishedAt"),
        "usage_usd": round(usage, 4) if isinstance(usage, int | float) else None,
        "dataset_id": run.get("defaultDatasetId"),
    }
    return {k: v for k, v in out.items() if v is not None}


def slim_store_actor(actor: Any) -> dict[str, Any] | None:
    if not isinstance(actor, dict):
        return None
    stats = actor.get("stats") if isinstance(actor.get("stats"), dict) else {}
    out = {
        "actor": f"{actor.get('username')}/{actor.get('name')}",
        "title": actor.get("title"),
        "description": clip(actor.get("description"), 300),
        "total_runs": stats.get("totalRuns"),
        "total_users": stats.get("totalUsers"),
        "pricing_model": pricing_model(actor.get("currentPricingInfo")),
        "url": actor.get("url"),
    }
    return {k: v for k, v in out.items() if v is not None}


def input_fields(schema: Any) -> list[dict[str, Any]]:
    """An Actor's input schema, cut to what a caller needs to fill it in."""
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return []
    required = set(schema.get("required") or [])
    fields = []
    for name, spec in schema["properties"].items():
        if not isinstance(spec, dict):
            continue
        example = spec.get("default", spec.get("prefill"))
        field = {
            "name": name,
            "type": spec.get("type"),
            "required": name in required,
            "title": spec.get("title"),
            "description": clip(re.sub(r"<[^>]+>", "", spec.get("description") or ""), 200),
            "example": example if len(repr(example)) <= 300 else None,
            "allowed": spec.get("enum"),
        }
        fields.append({k: v for k, v in field.items() if v is not None})
    return fields
