"""The discord connector: read and send messages in Discord servers as a bot.

14 tools, 6 of them proposed read-only.

Everything goes through Discord's REST API (v10) with the caller's own bot
token, sent per call as the `X-Discord-Bot-Token` header. A bot sees only the
servers it was invited to and the channels its role can view. Reading message
text needs the Message Content intent, and listing members the Server Members
intent; both are switched on for the bot in the Discord Developer Portal.
Mentions never ping anyone unless a tool is asked to, and never @everyone.
"""

import base64
import binascii
import json
import re
from typing import Annotated, Any, Literal
from urllib.parse import quote

from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._client import (
    CREDENTIAL_HEADERS,
    call,
    slim_channel,
    slim_member,
    slim_message,
    slim_user,
    snowflake,
)

SERVER_NAME = "discord"
SERVER_VERSION = "0.1.0"

# Discord takes uploads of up to 10 MiB from a bot in a server without boosts.
# Base64 is a third larger, so 16 MiB of body covers that and no more.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_BODY_BYTES = 16 * 1024 * 1024

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Read and send Discord messages, files, reactions and threads as your own bot.",
    max_body_bytes=MAX_BODY_BYTES,
)

READ_GROUP = "read_discord"
WRITE_GROUP = "write_discord"

ChannelId = Annotated[
    str,
    Field(description="Channel id (a long number; in Discord, right-click the channel > Copy ID)."),
]
GuildId = Annotated[
    str,
    Field(description="Server id (a long number; right-click the server icon > Copy ID)."),
]
MessageId = Annotated[
    str, Field(description="Message id (a long number; right-click the message > Copy ID).")
]
UserId = Annotated[
    str, Field(description="User id (a long number; right-click the person > Copy ID).")
]
Content = Annotated[
    str, Field(description="Message text, 1 to 2000 characters.", min_length=1, max_length=2000)
]
AllowMentions = Annotated[
    bool,
    Field(
        description=(
            "Let @user mentions in the text notify those people. Off by default; "
            "@everyone, @here and role mentions never notify."
        )
    ),
]


def _allowed_mentions(allow_users: bool) -> dict[str, Any]:
    """Discord pings whatever the text mentions unless told otherwise."""
    return {"parse": ["users"] if allow_users else [], "replied_user": allow_users}


def _message_result(response: dict[str, Any]) -> dict[str, Any]:
    if "error" in response:
        return response
    return {"message": slim_message(response["result"])}


def _as_list(result: Any) -> list[Any]:
    return result if isinstance(result, list) else []


@server.tool(
    name="discord_get_me",
    description="Check the bot token and return the bot's own id and name.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def discord_get_me(credentials: dict) -> dict[str, Any]:
    """Return the bot behind the token."""
    response = await call(credentials, "GET", "users/@me")
    if "error" in response:
        return response
    return {"bot": slim_user(response["result"])}


@server.tool(
    name="discord_list_servers",
    description="List the Discord servers (guilds) the bot has been added to.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def discord_list_servers(credentials: dict) -> dict[str, Any]:
    """Every server the bot is in, up to 200."""
    response = await call(
        credentials, "GET", "users/@me/guilds", params={"limit": 200, "with_counts": "true"}
    )
    if "error" in response:
        return response
    servers = [
        {
            "id": g.get("id"),
            "name": g.get("name"),
            "member_count": g.get("approximate_member_count"),
        }
        for g in _as_list(response["result"])
        if isinstance(g, dict)
    ]
    return {"count": len(servers), "servers": servers}


@server.tool(
    name="discord_list_channels",
    description=(
        "List the channels and categories in a server, with each channel's category as parent_id."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def discord_list_channels(credentials: dict, guild_id: GuildId) -> dict[str, Any]:
    """Every channel in one server."""
    guild = snowflake(guild_id, "server")
    response = await call(credentials, "GET", f"guilds/{guild}/channels")
    if "error" in response:
        return response
    raw = sorted(
        (c for c in _as_list(response["result"]) if isinstance(c, dict)),
        key=lambda c: c.get("position") or 0,
    )
    channels = [slim_channel(c) for c in raw]
    return {"guild_id": guild, "count": len(channels), "channels": channels}


@server.tool(
    name="discord_read_messages",
    description=(
        "Read recent messages in a channel, newest first. Message text is empty "
        "for other people's messages unless the bot has the Message Content intent "
        "turned on in the Developer Portal."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def discord_read_messages(
    credentials: dict,
    channel_id: ChannelId,
    limit: Annotated[int, Field(description="How many messages, 1 to 100.", ge=1, le=100)] = 50,
    before_message_id: Annotated[
        str | None,
        Field(description="Only messages older than this message id, to page back in time."),
    ] = None,
    after_message_id: Annotated[
        str | None, Field(description="Only messages newer than this message id.")
    ] = None,
) -> dict[str, Any]:
    """One page of a channel's history."""
    channel = snowflake(channel_id, "channel")
    params: dict[str, Any] = {"limit": limit}
    if before_message_id:
        params["before"] = snowflake(before_message_id, "message")
    if after_message_id:
        params["after"] = snowflake(after_message_id, "message")
    response = await call(credentials, "GET", f"channels/{channel}/messages", params=params)
    if "error" in response:
        return response
    raw = [m for m in _as_list(response["result"]) if isinstance(m, dict)]
    messages = [slim_message(m) for m in raw]
    out: dict[str, Any] = {"channel_id": channel, "count": len(messages), "messages": messages}
    # Without the intent Discord still returns the messages, with the text blanked.
    # Only ordinary messages and replies (types 0 and 19) carry text; joins and the like do not.
    from_people = [
        slim
        for m, slim in zip(raw, messages, strict=True)
        if m.get("type", 0) in (0, 19) and not (m.get("author") or {}).get("bot")
    ]
    if from_people and all(
        not m["content"] and not m.get("attachments") and not m.get("embeds") for m in from_people
    ):
        out["note"] = (
            "Every message from a person came back without text. Turn on the Message "
            "Content intent for this bot in the Discord Developer Portal."
        )
    return out


@server.tool(
    name="discord_list_members",
    description=(
        "List the members of a server. Needs the Server Members intent turned on "
        "for the bot in the Developer Portal."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def discord_list_members(
    credentials: dict,
    guild_id: GuildId,
    limit: Annotated[int, Field(description="How many members, 1 to 1000.", ge=1, le=1000)] = 100,
    after_user_id: Annotated[
        str | None,
        Field(description="Continue after this user id, to read the next page."),
    ] = None,
) -> dict[str, Any]:
    """One page of members, in user id order."""
    guild = snowflake(guild_id, "server")
    params: dict[str, Any] = {"limit": limit}
    if after_user_id:
        params["after"] = snowflake(after_user_id, "user")
    response = await call(credentials, "GET", f"guilds/{guild}/members", params=params)
    if "error" in response:
        if response.get("status") == 403:
            response["error"] += (
                " Listing members also needs the Server Members intent turned on for the bot."
            )
        return response
    members = [slim_member(m) for m in _as_list(response["result"]) if isinstance(m, dict)]
    out: dict[str, Any] = {"guild_id": guild, "count": len(members), "members": members}
    if len(members) == limit and members[-1] and members[-1].get("user"):
        out["next_after_user_id"] = members[-1]["user"].get("id")
    return out


@server.tool(
    name="discord_get_member",
    description="Get one member of a server: name, nickname, roles and when they joined.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def discord_get_member(
    credentials: dict, guild_id: GuildId, user_id: UserId
) -> dict[str, Any]:
    """One member."""
    guild = snowflake(guild_id, "server")
    user = snowflake(user_id, "user")
    response = await call(credentials, "GET", f"guilds/{guild}/members/{user}")
    if "error" in response:
        return response
    return {"guild_id": guild, "member": slim_member(response["result"])}


@server.tool(
    name="discord_send_message",
    description="Send a text message to a channel, optionally as a reply to another message.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_send_message(
    credentials: dict,
    channel_id: ChannelId,
    content: Content,
    reply_to_message_id: Annotated[
        str | None, Field(description="Reply to this message in the same channel.")
    ] = None,
    allow_mentions: AllowMentions = False,
) -> dict[str, Any]:
    """Send one message."""
    channel = snowflake(channel_id, "channel")
    body: dict[str, Any] = {
        "content": content,
        "allowed_mentions": _allowed_mentions(allow_mentions),
    }
    if reply_to_message_id:
        body["message_reference"] = {
            "message_id": snowflake(reply_to_message_id, "message"),
            "fail_if_not_exists": False,
        }
    return _message_result(
        await call(credentials, "POST", f"channels/{channel}/messages", json_body=body)
    )


@server.tool(
    name="discord_send_dm",
    description=(
        "Send a direct message to a person. Discord delivers it only if they share a "
        "server with the bot and allow direct messages from server members."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_send_dm(credentials: dict, user_id: UserId, content: Content) -> dict[str, Any]:
    """Open (or reuse) the DM channel with a person, then send one message."""
    user = snowflake(user_id, "user")
    opened = await call(credentials, "POST", "users/@me/channels", json_body={"recipient_id": user})
    if "error" in opened:
        return opened
    result = opened["result"]
    dm_id = result.get("id") if isinstance(result, dict) else None
    if not dm_id:
        return {"error": "Discord did not open a direct message channel with that user."}
    body = {"content": content, "allowed_mentions": _allowed_mentions(False)}
    return _message_result(
        await call(credentials, "POST", f"channels/{dm_id}/messages", json_body=body)
    )


@server.tool(
    name="discord_send_file",
    description="Upload a file to a channel, up to 10 MB, with an optional message.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_send_file(
    credentials: dict,
    channel_id: ChannelId,
    file_base64: Annotated[str, Field(description="The file's bytes, base64-encoded.")],
    file_name: Annotated[
        str,
        Field(description="File name shown in Discord, for example 'report.pdf'.", min_length=1),
    ],
    content: Annotated[
        str | None,
        Field(
            description="Message text sent with the file, up to 2000 characters.", max_length=2000
        ),
    ] = None,
) -> dict[str, Any]:
    """Upload one file."""
    channel = snowflake(channel_id, "channel")
    try:
        data = base64.b64decode(file_base64, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "file_base64 is not valid base64."}
    if not data:
        return {"error": "file_base64 decodes to an empty file."}
    if len(data) > MAX_UPLOAD_BYTES:
        return {"error": f"The file is {len(data)} bytes; Discord takes up to 10 MB from a bot."}
    payload = {
        "content": content or "",
        "allowed_mentions": _allowed_mentions(False),
        "attachments": [{"id": 0, "filename": file_name}],
    }
    return _message_result(
        await call(
            credentials,
            "POST",
            f"channels/{channel}/messages",
            form={"payload_json": json.dumps(payload)},
            files={"files[0]": (file_name, data)},
        )
    )


@server.tool(
    name="discord_add_reaction",
    description="React to a message with an emoji, as the bot.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_add_reaction(
    credentials: dict,
    channel_id: ChannelId,
    message_id: MessageId,
    emoji: Annotated[
        str,
        Field(
            description=("A Unicode emoji such as '👍', or a server's custom emoji as 'name:id'."),
            min_length=1,
        ),
    ],
) -> dict[str, Any]:
    """Add one reaction."""
    channel = snowflake(channel_id, "channel")
    message = snowflake(message_id, "message")
    # Discord shows custom emoji as <:name:id> (or <a:name:id>); the API takes name:id.
    name = re.sub(r"^<a?:([^:>]+):(\d+)>$", r"\1:\2", emoji.strip())
    if name in ("", ".", ".."):
        return {"error": "emoji must be a Unicode emoji or a custom one as 'name:id'."}
    path = f"channels/{channel}/messages/{message}/reactions/{quote(name, safe=':')}/@me"
    response = await call(credentials, "PUT", path)
    if "error" in response:
        return response
    return {"reacted": True, "channel_id": channel, "message_id": message, "emoji": emoji}


@server.tool(
    name="discord_create_thread",
    description=(
        "Start a public thread in a channel, either from an existing message or on its own."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_create_thread(
    credentials: dict,
    channel_id: ChannelId,
    name: Annotated[
        str, Field(description="Thread name, 1 to 100 characters.", min_length=1, max_length=100)
    ],
    message_id: Annotated[
        str | None,
        Field(description="Start the thread from this message. Omit for a thread on its own."),
    ] = None,
    archive_after_minutes: Annotated[
        Literal[60, 1440, 4320, 10080],
        Field(description="Hide the thread after this many minutes without activity."),
    ] = 1440,
) -> dict[str, Any]:
    """Start one public thread."""
    channel = snowflake(channel_id, "channel")
    body: dict[str, Any] = {"name": name, "auto_archive_duration": archive_after_minutes}
    if message_id:
        path = f"channels/{channel}/messages/{snowflake(message_id, 'message')}/threads"
    else:
        path = f"channels/{channel}/threads"
        body["type"] = 11  # public thread
    response = await call(credentials, "POST", path, json_body=body)
    if "error" in response:
        return response
    return {"thread": slim_channel(response["result"])}


@server.tool(
    name="discord_pin_message",
    description="Pin a message in its channel. The bot needs the Pin Messages permission.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_pin_message(
    credentials: dict, channel_id: ChannelId, message_id: MessageId
) -> dict[str, Any]:
    """Pin one message."""
    channel = snowflake(channel_id, "channel")
    message = snowflake(message_id, "message")
    response = await call(credentials, "PUT", f"channels/{channel}/messages/pins/{message}")
    if "error" in response:
        return response
    return {"pinned": True, "channel_id": channel, "message_id": message}


@server.tool(
    name="discord_edit_message",
    description="Replace the text of a message the bot sent earlier.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_edit_message(
    credentials: dict, channel_id: ChannelId, message_id: MessageId, content: Content
) -> dict[str, Any]:
    """Edit one of the bot's own messages."""
    channel = snowflake(channel_id, "channel")
    message = snowflake(message_id, "message")
    body = {"content": content, "allowed_mentions": _allowed_mentions(False)}
    return _message_result(
        await call(credentials, "PATCH", f"channels/{channel}/messages/{message}", json_body=body)
    )


@server.tool(
    name="discord_delete_message",
    description=(
        "Delete a message. A bot can delete its own messages, and other people's "
        "where its role has the Manage Messages permission."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def discord_delete_message(
    credentials: dict, channel_id: ChannelId, message_id: MessageId
) -> dict[str, Any]:
    """Delete one message."""
    channel = snowflake(channel_id, "channel")
    message = snowflake(message_id, "message")
    response = await call(credentials, "DELETE", f"channels/{channel}/messages/{message}")
    if "error" in response:
        return response
    return {"deleted": True, "channel_id": channel, "message_id": message}
