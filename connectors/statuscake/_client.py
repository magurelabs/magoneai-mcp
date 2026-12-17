"""StatusCake API client: one request helper, form encoding and the result shapes.

The API key travels as a bearer token in the `Authorization` header. Requests
that create or change something are form-encoded, not JSON, and list fields
repeat their name with brackets (`tags[]=a&tags[]=b`); `form_fields` builds
that. Errors come back as `{"error": "..."}` with StatusCake's message and the
reason for each rejected field.
"""

import os
import re
from typing import Any
from urllib.parse import urlencode

import httpx

from magone_mcp_core.redact import upstream_error

DEFAULT_API_BASE = "https://api.statuscake.com/v1"
REQUEST_TIMEOUT_SECONDS = 30.0

KEY_HEADER = "X-StatusCake-Api-Key"
CREDENTIAL_HEADERS = [KEY_HEADER]

USER_AGENT = "magoneai-statuscake/0.1.0 (+https://github.com/magurelabs/magoneai-mcp)"

_CHECK_ID = re.compile(r"^\d{1,20}$")


def api_base() -> str:
    """The API base URL; overridable for a test."""
    return os.getenv("STATUSCAKE_API_BASE", DEFAULT_API_BASE).rstrip("/")


def api_key(credentials: dict[str, str]) -> str:
    """The caller's API key. A ValueError's message reaches the caller."""
    key = (credentials.get("statuscake_api_key") or "").strip()
    if not key:
        raise ValueError(f"No StatusCake API key. Send it as the {KEY_HEADER} header.")
    return key


def parse_check_id(value: str) -> str:
    """A check id (a number), checked before it goes in a URL."""
    text = (value or "").strip()
    if not _CHECK_ID.match(text):
        raise ValueError(
            f"{value!r} is not a StatusCake check id (a number); "
            "get one from statuscake_list_uptime_checks."
        )
    return text


def form_fields(fields: dict[str, Any]) -> list[tuple[str, str]]:
    """Form pairs: None dropped, booleans as true/false, lists as repeated `name[]`."""
    pairs: list[tuple[str, str]] = []
    for name, value in fields.items():
        if value is None:
            continue
        if isinstance(value, list):
            # An empty list (`name[]=`) clears the field on an update.
            pairs.extend((f"{name}[]", str(v)) for v in value or [""])
        elif isinstance(value, bool):
            pairs.append((name, "true" if value else "false"))
        else:
            pairs.append((name, str(value)))
    return pairs


def _error(response: httpx.Response) -> dict[str, Any]:
    status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        message = upstream_error(str(body.get("message") or "no message")).rstrip(".")
        fields = body.get("errors") if isinstance(body.get("errors"), dict) else {}
        reasons = [
            f"{field}: {', '.join(str(r) for r in why) if isinstance(why, list) else why}"
            for field, why in fields.items()
        ][:5]
    else:
        message = upstream_error(response.text, limit=300).rstrip(".") if response.text else ""
        reasons = []
    text = (
        f"StatusCake answered {status}: {message}." if message else f"StatusCake answered {status}."
    )
    if reasons:
        text += " " + "; ".join(upstream_error(r).rstrip(".") for r in reasons) + "."
    if status in (401, 403):
        text += " The API key was rejected; check it under Account > API Keys in StatusCake."
    elif status == 429:
        text += " Too many requests (StatusCake allows about 5 a second); wait a moment and retry."
    return {"error": text, "status": status}


async def call(
    credentials: dict[str, str],
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    form: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """One request. Returns `{"result": ...}` (None for an empty answer) or `{"error": ...}`."""
    headers = {"Authorization": f"Bearer {api_key(credentials)}", "User-Agent": USER_AGENT}
    if form is not None:
        # Encoded here: httpx takes only a mapping as form data, and a list field
        # is the same name repeated.
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.request(
                method,
                f"{api_base()}/{path.lstrip('/')}",
                headers=headers,
                params=clean or None,
                content=urlencode(form) if form is not None else None,
            )
    except httpx.HTTPError as exc:
        return {"error": f"Could not reach StatusCake ({type(exc).__name__}). Try again."}

    if response.status_code >= 400:
        return _error(response)
    if not response.content:
        return {"result": None}
    try:
        return {"result": response.json()}
    except ValueError:
        return {
            "error": f"StatusCake answered {response.status_code} with a body that is not JSON."
        }


def data_of(result: Any) -> Any:
    """The `data` member of a StatusCake answer, or None."""
    return result.get("data") if isinstance(result, dict) else None


def data_list(result: Any) -> list[dict[str, Any]]:
    """The `data` list of a StatusCake answer; anything else reads as empty."""
    data = data_of(result)
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def next_before(result: Any) -> int | None:
    """The `before` timestamp of the next (older) page, from `links.next`."""
    links = result.get("links") if isinstance(result, dict) else None
    link = links.get("next") if isinstance(links, dict) else None
    match = re.search(r"[?&]before=(\d+)", link) if isinstance(link, str) else None
    return int(match.group(1)) if match else None


# -- result shapes ------------------------------------------------------------

UPTIME_SUMMARY = (
    "id",
    "name",
    "website_url",
    "test_type",
    "status",
    "paused",
    "check_rate",
    "uptime",
    "tags",
)
UPTIME_DETAIL = UPTIME_SUMMARY + (
    "last_tested_at",
    "next_location",
    "contact_groups",
    "confirmation",
    "trigger_rate",
    "timeout",
    "follow_redirects",
    "find_string",
    "do_not_find",
    "host",
    "port",
    "processing",
)


def pick(item: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: item[k] for k in keys if item.get(k) is not None and item.get(k) != ""}
