"""The telegram connector: send and manage messages as a Telegram bot.

12 tools, 5 of them proposed read-only.

Everything goes through the official Bot API with the caller's own bot token,
sent per call as the `X-Telegram-Bot-Token` header. A bot sees only what
Telegram shows a bot: chats it was added to, and private chats with people
who pressed Start. It cannot read history from before it joined or list every
member of a group: `telegram_get_updates` returns what the bot has received
recently, and `telegram_get_chat_members` the administrators and member count.
"""

import base64
import binascii
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._client import CREDENTIAL_HEADERS, call, slim_chat, slim_message, slim_user

SERVER_NAME = "telegram"
SERVER_VERSION = "0.1.0"

# A base64 file is a third larger than the file. The Bot API accepts uploads of
# up to 50 MB; 30 MiB of body covers about 22 MB of file and keeps one request
# from pinning much memory. MCP_MAX_BODY_BYTES overrides it.
MAX_BODY_BYTES = 30 * 1024 * 1024

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Send and manage Telegram messages, files and polls as your own bot.",
    max_body_bytes=MAX_BODY_BYTES,
)

READ_GROUP = "read_telegram"
WRITE_GROUP = "write_telegram"

ChatId = Annotated[
    str,
    Field(
        description=(
            "Target chat: its numeric id (for example '123456789' for a person, "
            "'-1001234567890' for a group or channel) or '@channelusername'."
        ),
        min_length=1,
    ),
]
MessageId = Annotated[int, Field(description="Id of the message in that chat.", ge=1)]
ParseMode = Annotated[
    Literal["plain", "HTML", "MarkdownV2"],
    Field(
        description=(
            "How Telegram formats the text: 'plain' (no formatting), 'HTML' or 'MarkdownV2'."
        )
    ),
]


def _parse_mode(value: str) -> str | None:
    """Telegram takes no parse_mode at all for plain text."""
    return None if value == "plain" else value


def _message_result(response: dict[str, Any]) -> dict[str, Any]:
    if "error" in response:
        return response
    return {"message": slim_message(response["result"])}


@server.tool(
    name="telegram_get_me",
    description="Check the bot token and return the bot's own id, name and username.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def telegram_get_me(credentials: dict) -> dict[str, Any]:
    """Return the bot behind the token."""
    response = await call(credentials, "getMe")
    if "error" in response:
        return response
    return {"bot": slim_user(response["result"])}


@server.tool(
    name="telegram_send_message",
    description=(
        "Send a text message to a chat. The bot can message a person only after "
        "that person has pressed Start on the bot."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_send_message(
    credentials: dict,
    chat_id: ChatId,
    text: Annotated[
        str, Field(description="Message text, 1 to 4096 characters.", min_length=1, max_length=4096)
    ],
    parse_mode: ParseMode = "plain",
    reply_to_message_id: Annotated[
        int | None, Field(description="Reply to this message in the same chat.", ge=1)
    ] = None,
    disable_notification: Annotated[
        bool, Field(description="Deliver silently, without a notification sound.")
    ] = False,
) -> dict[str, Any]:
    """Send one text message."""
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": _parse_mode(parse_mode),
        "disable_notification": disable_notification or None,
    }
    if reply_to_message_id:
        payload["reply_parameters"] = {"message_id": reply_to_message_id}
    return _message_result(await call(credentials, "sendMessage", payload=payload))


@server.tool(
    name="telegram_edit_message",
    description="Replace the text of a message the bot sent earlier.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_edit_message(
    credentials: dict,
    chat_id: ChatId,
    message_id: MessageId,
    text: Annotated[
        str, Field(description="New text, 1 to 4096 characters.", min_length=1, max_length=4096)
    ],
    parse_mode: ParseMode = "plain",
) -> dict[str, Any]:
    """Edit the text of one of the bot's own messages."""
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": _parse_mode(parse_mode),
    }
    return _message_result(await call(credentials, "editMessageText", payload=payload))


@server.tool(
    name="telegram_delete_message",
    description=(
        "Delete a message. A bot can delete its own messages, and other people's "
        "in a group where it is an admin allowed to delete messages."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_delete_message(
    credentials: dict, chat_id: ChatId, message_id: MessageId
) -> dict[str, Any]:
    """Delete one message."""
    response = await call(
        credentials, "deleteMessage", payload={"chat_id": chat_id, "message_id": message_id}
    )
    if "error" in response:
        return response
    return {"deleted": bool(response["result"]), "chat_id": chat_id, "message_id": message_id}


@server.tool(
    name="telegram_forward_message",
    description="Forward a message from one chat to another.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_forward_message(
    credentials: dict,
    chat_id: Annotated[
        str,
        Field(
            description="Chat to forward the message to (numeric id or '@channelusername').",
            min_length=1,
        ),
    ],
    from_chat_id: Annotated[
        str,
        Field(
            description="Chat the message is in now (numeric id or '@channelusername').",
            min_length=1,
        ),
    ],
    message_id: MessageId,
    disable_notification: Annotated[
        bool, Field(description="Deliver silently, without a notification sound.")
    ] = False,
) -> dict[str, Any]:
    """Forward one message."""
    payload = {
        "chat_id": chat_id,
        "from_chat_id": from_chat_id,
        "message_id": message_id,
        "disable_notification": disable_notification or None,
    }
    return _message_result(await call(credentials, "forwardMessage", payload=payload))


@server.tool(
    name="telegram_pin_message",
    description=(
        "Pin a message in a chat. In a group or channel the bot must be an admin "
        "allowed to pin messages."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_pin_message(
    credentials: dict,
    chat_id: ChatId,
    message_id: MessageId,
    disable_notification: Annotated[
        bool, Field(description="Pin without notifying the chat's members.")
    ] = True,
) -> dict[str, Any]:
    """Pin one message."""
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "disable_notification": disable_notification,
    }
    response = await call(credentials, "pinChatMessage", payload=payload)
    if "error" in response:
        return response
    return {"pinned": bool(response["result"]), "chat_id": chat_id, "message_id": message_id}


@server.tool(
    name="telegram_send_file",
    description=(
        "Send a file to a chat, as a document or as a photo. Give either a public "
        "http(s) link that Telegram downloads itself, or the file's bytes in base64 "
        "with a file name."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_send_file(
    credentials: dict,
    chat_id: ChatId,
    file_url: Annotated[
        str | None,
        Field(
            description=(
                "Public http(s) link to the file. Telegram fetches it, up to 20 MB "
                "for a document and 5 MB for a photo."
            )
        ),
    ] = None,
    file_base64: Annotated[
        str | None,
        Field(description="The file's bytes, base64-encoded. Use instead of file_url."),
    ] = None,
    file_name: Annotated[
        str | None,
        Field(
            description=(
                "File name shown in the chat, for example 'report.pdf'. Required with file_base64."
            )
        ),
    ] = None,
    send_as: Annotated[
        Literal["document", "photo"],
        Field(description="'document' keeps the file as it is; 'photo' shows an image inline."),
    ] = "document",
    caption: Annotated[
        str | None,
        Field(description="Caption under the file, up to 1024 characters.", max_length=1024),
    ] = None,
    parse_mode: ParseMode = "plain",
) -> dict[str, Any]:
    """Send one file by link or by bytes."""
    if bool(file_url) == bool(file_base64):
        return {"error": "Give exactly one of file_url or file_base64."}

    method, field = ("sendPhoto", "photo") if send_as == "photo" else ("sendDocument", "document")
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "caption": caption,
        "parse_mode": _parse_mode(parse_mode),
    }

    if file_url:
        # Telegram downloads the link from its own servers; nothing here fetches it.
        if urlparse(file_url).scheme not in ("http", "https"):
            return {"error": "file_url must be an http or https link."}
        payload[field] = file_url
        return _message_result(await call(credentials, method, payload=payload))

    if not file_name:
        return {"error": "file_name is required with file_base64."}
    try:
        content = base64.b64decode(file_base64, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "file_base64 is not valid base64."}
    if not content:
        return {"error": "file_base64 decodes to an empty file."}
    return _message_result(
        await call(credentials, method, payload=payload, files={field: (file_name, content)})
    )


@server.tool(
    name="telegram_create_poll",
    description="Send a poll to a chat: a group, a channel or a private chat.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
)
async def telegram_create_poll(
    credentials: dict,
    chat_id: ChatId,
    question: Annotated[
        str, Field(description="Poll question, 1 to 300 characters.", min_length=1, max_length=300)
    ],
    options: Annotated[
        list[str],
        Field(description="Answer options, 2 to 12, each 1 to 100 characters."),
    ],
    is_anonymous: Annotated[bool, Field(description="Hide who voted for what.")] = True,
    allows_multiple_answers: Annotated[
        bool, Field(description="Let a voter pick more than one option.")
    ] = False,
) -> dict[str, Any]:
    """Send one poll."""
    if not 2 <= len(options) <= 12:
        return {"error": f"A poll needs 2 to 12 options; got {len(options)}."}
    if any(not option.strip() or len(option) > 100 for option in options):
        return {"error": "Every option must be 1 to 100 characters."}
    payload = {
        "chat_id": chat_id,
        "question": question,
        "options": [{"text": option} for option in options],
        "is_anonymous": is_anonymous,
        "allows_multiple_answers": allows_multiple_answers,
    }
    return _message_result(await call(credentials, "sendPoll", payload=payload))


@server.tool(
    name="telegram_get_chat",
    description="Get a chat's details: type, title, username, description and member count.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def telegram_get_chat(credentials: dict, chat_id: ChatId) -> dict[str, Any]:
    """Return one chat's details."""
    response = await call(credentials, "getChat", payload={"chat_id": chat_id})
    if "error" in response:
        return response
    chat = response["result"] or {}
    out = slim_chat(chat) or {}
    for key in ("description", "bio", "invite_link", "is_forum"):
        if chat.get(key) is not None:
            out[key] = chat[key]
    pinned = chat.get("pinned_message")
    if pinned:
        out["pinned_message"] = slim_message(pinned)
    if chat.get("type") in ("group", "supergroup", "channel"):
        count = await call(credentials, "getChatMemberCount", payload={"chat_id": chat_id})
        if "result" in count:
            out["member_count"] = count["result"]
    return {"chat": out}


@server.tool(
    name="telegram_get_chat_members",
    description=(
        "List a group's or channel's administrators and its total member count. "
        "Telegram does not let a bot list every member; use "
        "telegram_get_chat_member to look up one person by user id."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def telegram_get_chat_members(credentials: dict, chat_id: ChatId) -> dict[str, Any]:
    """Return the administrators and the member count."""
    admins = await call(credentials, "getChatAdministrators", payload={"chat_id": chat_id})
    if "error" in admins:
        return admins
    count = await call(credentials, "getChatMemberCount", payload={"chat_id": chat_id})
    if "error" in count:
        return count
    return {
        "chat_id": chat_id,
        "member_count": count["result"],
        "administrators": [
            {
                "user": slim_user(member.get("user")),
                "status": member.get("status"),
                "custom_title": member.get("custom_title"),
            }
            for member in admins["result"] or []
        ],
    }


@server.tool(
    name="telegram_get_chat_member",
    description=(
        "Get one person's membership in a chat: their status (creator, administrator, "
        "member, left, kicked) and profile."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def telegram_get_chat_member(
    credentials: dict,
    chat_id: ChatId,
    user_id: Annotated[int, Field(description="Telegram user id of the person.", ge=1)],
) -> dict[str, Any]:
    """Return one member."""
    response = await call(
        credentials, "getChatMember", payload={"chat_id": chat_id, "user_id": user_id}
    )
    if "error" in response:
        return response
    member = response["result"] or {}
    return {
        "chat_id": chat_id,
        "user": slim_user(member.get("user")),
        "status": member.get("status"),
    }


@server.tool(
    name="telegram_get_updates",
    description=(
        "List messages and events the bot has received (Telegram keeps them for 24 "
        "hours), oldest first. This is the closest a bot gets to chat history. It reads "
        "only the oldest 100 waiting updates, so on a busy bot the newest may be "
        "missing. It fails while the bot has a webhook set. A call also ends any long "
        "poll another program has open on this bot, which can interrupt a live bot, so "
        "use it only on a bot that nothing else polls."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
)
async def telegram_get_updates(
    credentials: dict,
    limit: Annotated[
        int,
        Field(
            description="How many updates to return, 1 to 100; the latest of those read.",
            ge=1,
            le=100,
        ),
    ] = 50,
    chat_id: Annotated[
        str | None,
        Field(description="Only updates from this chat (numeric id). Omit for every chat."),
    ] = None,
) -> dict[str, Any]:
    """Return recent updates without acknowledging them.

    No `offset` is sent: an offset, negative ones included, tells Telegram to
    forget every earlier update, which would make a read destroy data another
    reader needs. So the oldest 100 waiting updates are read, the chat filter
    is applied to all of them, and the latest `limit` are returned.
    """
    response = await call(credentials, "getUpdates", payload={"limit": 100, "timeout": 0})
    if "error" in response:
        if response.get("status") == 409:
            response["error"] += (
                " Either the bot has a webhook (remove it with deleteWebhook) or another "
                "program is polling this bot; updates can be read here only when neither is so."
            )
        return response
    updates = []
    for update in response["result"] or []:
        kind = next((k for k in update if k != "update_id"), "unknown")
        item: dict[str, Any] = {"update_id": update.get("update_id"), "type": kind}
        body = update.get(kind)
        if isinstance(body, dict) and "message_id" in body:
            item["message"] = slim_message(body)
        elif kind == "my_chat_member" and isinstance(body, dict):
            item["chat"] = slim_chat(body.get("chat"))
            item["new_status"] = (body.get("new_chat_member") or {}).get("status")
        updates.append(item)
    if chat_id:
        updates = [
            u
            for u in updates
            if str(((u.get("message") or {}).get("chat") or u.get("chat") or {}).get("id"))
            == str(chat_id)
        ]
    updates = updates[-limit:]
    return {"count": len(updates), "updates": updates}
