"""The microsoft-todo connector: read and manage Microsoft To Do lists and tasks.

7 tools, 3 of them proposed read-only. Each one acts as the caller on their own
Microsoft account through Microsoft Graph (`/me/todo/...`).

## Credentials

Four headers, per call, the same ones the other Microsoft connectors take:

- `X-Microsoft-Refresh-Token`: a refresh token for the user, issued with the
  `Tasks.ReadWrite` and `offline_access` delegated permissions
  (`Tasks.Read` is enough for the read tools).
- `X-Microsoft-Client-Id` and `X-Microsoft-Client-Secret`: the app registration
  the token was issued to.
- `X-Microsoft-Tenant-Id`: optional; `common` when omitted.

Each call exchanges the refresh token for a short-lived access token. Nothing is
stored.

## Lists

A tool that takes `list_id` also accepts `default`, the user's Tasks list, so an
agent does not have to look the id up first.
"""

from datetime import datetime
from typing import Annotated, Any

import structlog
from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._graph import (
    GraphNotFoundError,
    access_token,
    cursor_params,
    graph_request,
    next_cursor,
    path_segment,
)

SERVER_NAME = "microsoft-todo"
SERVER_VERSION = "0.1.0"

logger = structlog.get_logger(f"mcp.{SERVER_NAME}")

IMPORTANCE = ("low", "normal", "high")
STATUSES = ("notStarted", "inProgress", "completed", "waitingOnOthers", "deferred")
MAX_PAGE = 100
# How many pages of task lists to read when looking for the default list or listing them all.
MAX_LIST_PAGES = 10

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Read and manage Microsoft To Do lists and tasks.",
)

ListId = Annotated[
    str,
    Field(description="The task list id from list_task_lists, or 'default' for the Tasks list."),
]
TaskId = Annotated[str, Field(description="The task id from list_tasks.")]


async def _all_lists(credentials: dict, token: str) -> list[dict[str, Any]]:
    """Every task list, following Graph's pages up to a bound."""
    lists: list[dict[str, Any]] = []
    params: dict[str, str] = {}
    for _ in range(MAX_LIST_PAGES):
        data = await graph_request(
            credentials, "GET", "/me/todo/lists", params=params or None, token=token
        )
        lists.extend(data.get("value", []))
        cursor = next_cursor(data)
        if not cursor:
            break
        params = cursor_params(cursor)
    return lists


async def _open_list(credentials: dict, list_id: str) -> tuple[str, str]:
    """`(/me/todo/lists/<id>, access token)`, resolving the alias 'default'.

    The token is exchanged once here and reused by the calls the tool makes next.
    """
    list_id = (list_id or "").strip()
    if not list_id:
        raise ValueError("list_id is required. Use list_task_lists to find one, or 'default'.")
    token = await access_token(credentials)
    if list_id.lower() == "default":
        for item in await _all_lists(credentials, token):
            if item.get("wellknownListName") == "defaultList":
                list_id = item["id"]
                break
        else:
            raise ValueError("No default Tasks list was found. Use list_task_lists and pick one.")
    return f"/me/todo/lists/{path_segment(list_id, 'list_id')}", token


def _due(value: str | None, timezone: str) -> dict[str, str]:
    """Graph's dueDateTime from a date or datetime the caller wrote.

    To Do treats a due date as a whole day and shows the UTC date of what it is
    sent. A date-only value in a zone ahead of UTC, sent as that zone's
    midnight, lands on the previous UTC day and the task shows a day early. So a
    date-only value is always sent as midnight UTC, whatever `timezone` says;
    `timezone` applies only when the caller gives a time.
    """
    text = (value or "").strip()
    hint = "due_date must be a date like 2026-08-21 or a datetime like 2026-08-21T09:00:00."
    if len(text) == 10:  # a date only
        timezone = "UTC"
        text += "T00:00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(hint) from exc
    if parsed.tzinfo is not None:
        raise ValueError(hint + " Leave out the UTC offset and pass `timezone` instead.")
    return {"dateTime": parsed.isoformat(), "timeZone": timezone}


def _shape_task(task: dict[str, Any]) -> dict[str, Any]:
    body = task.get("body") or {}
    due = task.get("dueDateTime") or {}
    return {
        "id": task.get("id"),
        "title": task.get("title"),
        "status": task.get("status"),
        "importance": task.get("importance"),
        "notes": body.get("content") or "",
        "due": due.get("dateTime"),
        "due_timezone": due.get("timeZone"),
        "completed_at": (task.get("completedDateTime") or {}).get("dateTime"),
        "created_at": task.get("createdDateTime"),
        "modified_at": task.get("lastModifiedDateTime"),
        "categories": task.get("categories") or [],
    }


@server.tool(
    name="list_task_lists",
    description="List the user's Microsoft To Do task lists, with each list's id and name.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="read_tasks",
    required_scopes=["Tasks.Read"],
)
async def list_task_lists(credentials: dict) -> dict[str, Any]:
    """Return every task list the user can see."""
    token = await access_token(credentials)
    lists = [
        {
            "id": item.get("id"),
            "name": item.get("displayName"),
            "is_default": item.get("wellknownListName") == "defaultList",
            "is_shared": bool(item.get("isShared")),
        }
        for item in await _all_lists(credentials, token)
    ]
    return {"lists": lists, "count": len(lists)}


@server.tool(
    name="list_tasks",
    description=(
        "List the tasks in one Microsoft To Do list. By default only open tasks are returned. "
        "When `next_cursor` is in the result there are more tasks: call again with that value "
        "as `cursor`, and the same `list_id`, `status` and `limit`."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="read_tasks",
    required_scopes=["Tasks.Read"],
)
async def list_tasks(
    credentials: dict,
    list_id: ListId,
    status: Annotated[
        str, Field(description="'open' (not completed), 'completed' or 'all'.")
    ] = "open",
    limit: Annotated[
        int, Field(description="How many tasks to return, 1 to 100.", ge=1, le=MAX_PAGE)
    ] = 50,
    cursor: Annotated[
        str | None,
        Field(description="The next_cursor from the previous call, to read the next page."),
    ] = None,
) -> dict[str, Any]:
    """Return the tasks in a list."""
    if status not in ("open", "completed", "all"):
        raise ValueError("status must be 'open', 'completed' or 'all'.")
    path, token = await _open_list(credentials, list_id)
    params: dict[str, Any] = {"$top": limit, **cursor_params(cursor)}
    if status == "open":
        params["$filter"] = "status ne 'completed'"
    elif status == "completed":
        params["$filter"] = "status eq 'completed'"
    data = await graph_request(credentials, "GET", f"{path}/tasks", params=params, token=token)
    tasks = [_shape_task(t) for t in data.get("value", [])]
    result: dict[str, Any] = {"tasks": tasks, "count": len(tasks)}
    if cursor_out := next_cursor(data):
        result["next_cursor"] = cursor_out
    return result


@server.tool(
    name="get_task",
    description="Get one Microsoft To Do task with its notes, due date, status and importance.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="read_tasks",
    required_scopes=["Tasks.Read"],
)
async def get_task(credentials: dict, list_id: ListId, task_id: TaskId) -> dict[str, Any]:
    """Return one task."""
    path, token = await _open_list(credentials, list_id)
    try:
        task = await graph_request(
            credentials, "GET", f"{path}/tasks/{path_segment(task_id, 'task_id')}", token=token
        )
    except GraphNotFoundError as exc:
        return {"error": str(exc)}
    return _shape_task(task)


@server.tool(
    name="create_task",
    description=(
        "Create a task in a Microsoft To Do list and return it. Give `due_date` as a date "
        "(2026-08-21), which is that calendar day whatever the time zone, or a datetime, which is "
        "read in `timezone`."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="write_tasks",
    required_scopes=["Tasks.ReadWrite"],
)
async def create_task(
    credentials: dict,
    list_id: ListId,
    title: Annotated[str, Field(description="The task's title.")],
    notes: Annotated[str | None, Field(description="Notes shown under the title.")] = None,
    importance: Annotated[str, Field(description="'low', 'normal' or 'high'.")] = "normal",
    due_date: Annotated[
        str | None,
        Field(description="Due date like 2026-08-21, or a datetime like 2026-08-21T09:00:00."),
    ] = None,
    timezone: Annotated[
        str,
        Field(
            description=(
                "Time zone for a due_date that has a time, such as 'UTC' or 'Asia/Dubai'. "
                "A date-only due_date ignores it."
            )
        ),
    ] = "UTC",
) -> dict[str, Any]:
    """Create one task."""
    if not (title or "").strip():
        raise ValueError("title is required.")
    if importance not in IMPORTANCE:
        raise ValueError("importance must be 'low', 'normal' or 'high'.")
    payload: dict[str, Any] = {"title": title.strip(), "importance": importance}
    if notes:
        payload["body"] = {"content": notes, "contentType": "text"}
    if due_date:
        payload["dueDateTime"] = _due(due_date, timezone)
    path, token = await _open_list(credentials, list_id)
    task = await graph_request(credentials, "POST", f"{path}/tasks", json_data=payload, token=token)
    return _shape_task(task)


@server.tool(
    name="update_task",
    description=(
        "Change a Microsoft To Do task. Only the fields you pass are changed. "
        "Pass due_date as an empty string to clear the due date."
    ),
    # Reviewed: it overwrites the title, notes, status or due date it is given, and
    # can clear the due date, so it is destructive by the repository's definition.
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="write_tasks",
    required_scopes=["Tasks.ReadWrite"],
)
async def update_task(
    credentials: dict,
    list_id: ListId,
    task_id: TaskId,
    title: Annotated[str | None, Field(description="New title.")] = None,
    notes: Annotated[str | None, Field(description="New notes, replacing the old ones.")] = None,
    importance: Annotated[str | None, Field(description="'low', 'normal' or 'high'.")] = None,
    status: Annotated[
        str | None,
        Field(description="One of: " + ", ".join(STATUSES) + "."),
    ] = None,
    due_date: Annotated[
        str | None,
        Field(description="New due date (2026-08-21 or 2026-08-21T09:00:00), or '' to clear it."),
    ] = None,
    timezone: Annotated[
        str,
        Field(
            description=(
                "Time zone for a due_date that has a time, such as 'UTC' or 'Asia/Dubai'. "
                "A date-only due_date ignores it."
            )
        ),
    ] = "UTC",
) -> dict[str, Any]:
    """Update the fields that were given."""
    payload: dict[str, Any] = {}
    if title is not None:
        if not title.strip():
            raise ValueError("title cannot be empty.")
        payload["title"] = title.strip()
    if notes is not None:
        payload["body"] = {"content": notes, "contentType": "text"}
    if importance is not None:
        if importance not in IMPORTANCE:
            raise ValueError("importance must be 'low', 'normal' or 'high'.")
        payload["importance"] = importance
    if status is not None:
        if status not in STATUSES:
            raise ValueError("status must be one of: " + ", ".join(STATUSES) + ".")
        payload["status"] = status
    if due_date is not None:
        payload["dueDateTime"] = _due(due_date, timezone) if due_date else None
    if not payload:
        raise ValueError("Nothing to update: pass at least one field to change.")
    path, token = await _open_list(credentials, list_id)
    try:
        task = await graph_request(
            credentials,
            "PATCH",
            f"{path}/tasks/{path_segment(task_id, 'task_id')}",
            json_data=payload,
            token=token,
        )
    except GraphNotFoundError as exc:
        return {"error": str(exc)}
    return _shape_task(task)


@server.tool(
    name="complete_task",
    description="Mark a Microsoft To Do task as completed.",
    # Reviewed: it overwrites the task's status, as mark_emails does for a message.
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="write_tasks",
    required_scopes=["Tasks.ReadWrite"],
)
async def complete_task(credentials: dict, list_id: ListId, task_id: TaskId) -> dict[str, Any]:
    """Set the task's status to completed."""
    path, token = await _open_list(credentials, list_id)
    try:
        task = await graph_request(
            credentials,
            "PATCH",
            f"{path}/tasks/{path_segment(task_id, 'task_id')}",
            json_data={"status": "completed"},
            token=token,
        )
    except GraphNotFoundError as exc:
        return {"error": str(exc)}
    return _shape_task(task)


@server.tool(
    name="delete_task",
    description="Permanently delete a Microsoft To Do task. This cannot be undone.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    credential_headers=[
        "X-Microsoft-Refresh-Token",
        "X-Microsoft-Client-Id",
        "X-Microsoft-Client-Secret",
        "X-Microsoft-Tenant-Id",
    ],
    permission_group="delete_tasks",
    required_scopes=["Tasks.ReadWrite"],
)
async def delete_task(credentials: dict, list_id: ListId, task_id: TaskId) -> dict[str, Any]:
    """Delete one task."""
    path, token = await _open_list(credentials, list_id)
    try:
        await graph_request(
            credentials, "DELETE", f"{path}/tasks/{path_segment(task_id, 'task_id')}", token=token
        )
    except GraphNotFoundError as exc:
        return {"error": str(exc)}
    return {"deleted": True, "task_id": task_id}
