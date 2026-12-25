"""No credentials and no network: Discord's API is an httpx.MockTransport.

What an agent depends on, pinned here:

* each tool calls the endpoint it claims, with the bot token in the header;
* Discord's own error text survives, with a hint for the codes an agent can fix;
* no message pings @everyone, roles or people unless the caller asks;
* ids are checked before they go in a URL;
* reading text without the Message Content intent says so instead of looking empty.
"""

import base64
import importlib
import json

import httpx
import pytest

server_module = importlib.import_module("connectors.discord.server")
client_module = importlib.import_module("connectors.discord._client")

TOKEN = "MTAwMDAwMDAwMDAwMDAwMDAwMA.FakeTk.ForTestsOnly_abcdefghijklmnopqrstu"  # noqa: S105 - fake
CREDS = {"discord_bot_token": TOKEN}
GUILD = "100000000000000001"
CHANNEL = "100000000000000002"
MSG = "100000000000000003"
USER = "100000000000000004"

MESSAGE = {
    "id": MSG,
    "channel_id": CHANNEL,
    "author": {"id": "1", "username": "bot", "bot": True, "avatar": "x"},
    "content": "hello",
    "timestamp": "2026-12-17T07:00:00+00:00",
    "attachments": [],
    "embeds": [],
}


class Discord:
    """Records requests and answers from a (method, path) table."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[tuple[str, str], httpx.Response] = {}

    def route(self, method: str, path: str, body=None, status: int = 200) -> None:
        content = b"" if body is None else json.dumps(body).encode()
        self.answers[(method, path)] = httpx.Response(status, content=content)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v10/")
        return self.answers.get(
            (request.method, path),
            httpx.Response(404, json={"message": "Unknown Channel", "code": 10003}),
        )

    def last(self) -> httpx.Request:
        return self.requests[-1]

    def last_json(self) -> dict:
        return json.loads(self.last().content)


@pytest.fixture
def discord(monkeypatch):
    fake = Discord()
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", client)
    return fake


# -- credentials and errors --------------------------------------------------


async def test_a_missing_token_names_the_header():
    with pytest.raises(ValueError, match="X-Discord-Bot-Token"):
        await server_module.discord_get_me(credentials={})


async def test_the_token_goes_in_the_header_with_discords_user_agent(discord):
    discord.route("GET", "users/@me", {"id": "1", "username": "bot", "bot": True})
    result = await server_module.discord_get_me(credentials=CREDS)
    assert result == {"bot": {"id": "1", "username": "bot", "bot": True}}
    request = discord.last()
    assert request.headers["authorization"] == f"Bot {TOKEN}"
    assert request.headers["user-agent"].startswith("DiscordBot (https://")
    assert TOKEN not in str(request.url)


async def test_a_rejected_token_says_where_to_reset_it(discord):
    discord.route("GET", "users/@me", {"message": "401: Unauthorized", "code": 0}, status=401)
    result = await server_module.discord_get_me(credentials=CREDS)
    assert result["status"] == 401
    assert result["error"].startswith("Discord answered 401: Unauthorized.")
    assert "reset it in the Discord Developer Portal" in result["error"]
    assert TOKEN not in result["error"]


async def test_missing_permissions_and_access_carry_a_hint(discord):
    discord.route(
        "POST",
        f"channels/{CHANNEL}/messages",
        {"message": "Missing Permissions", "code": 50013},
        status=403,
    )
    result = await server_module.discord_send_message(
        credentials=CREDS, channel_id=CHANNEL, content="hi"
    )
    assert result["error"].startswith("Discord answered 403: Missing Permissions.")
    assert "lacks the permission" in result["error"]


async def test_field_errors_are_flattened(discord):
    discord.route(
        "POST",
        f"channels/{CHANNEL}/messages",
        {
            "message": "Invalid Form Body",
            "code": 50035,
            "errors": {"content": {"_errors": [{"code": "X", "message": "Must be shorter."}]}},
        },
        status=400,
    )
    result = await server_module.discord_send_message(
        credentials=CREDS, channel_id=CHANNEL, content="hi"
    )
    assert "content: Must be shorter" in result["error"]


async def test_rate_limits_say_when_to_retry(discord):
    discord.route(
        "GET",
        "users/@me",
        {"message": "You are being rate limited.", "retry_after": 1.5, "global": False},
        status=429,
    )
    result = await server_module.discord_get_me(credentials=CREDS)
    assert "Retry after 1.5 seconds" in result["error"]


async def test_a_transport_error_names_only_its_class(monkeypatch):
    real = httpx.AsyncClient

    def boom(request):
        raise httpx.ConnectError(f"cannot connect with {TOKEN}")

    monkeypatch.setattr(
        client_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(boom), **kw),
    )
    result = await server_module.discord_get_me(credentials=CREDS)
    assert result == {"error": "Could not reach Discord (ConnectError). Try again."}


async def test_a_body_that_is_not_json_is_reported(discord):
    discord.answers[("GET", "users/@me")] = httpx.Response(502, text="<html>Bad gateway</html>")
    result = await server_module.discord_get_me(credentials=CREDS)
    assert result["error"].startswith("Discord answered 502:")
    assert result["status"] == 502


@pytest.mark.parametrize("bad", ["", "abc", "123", "1e18", "../users/@me", "1" * 30])
async def test_ids_are_checked_before_they_reach_a_url(discord, bad):
    with pytest.raises(ValueError, match="Copy ID"):
        await server_module.discord_read_messages(credentials=CREDS, channel_id=bad)
    assert discord.requests == []


# -- reading -----------------------------------------------------------------


async def test_list_servers_returns_names_and_member_counts(discord):
    discord.route(
        "GET",
        "users/@me/guilds",
        [{"id": GUILD, "name": "Test", "approximate_member_count": 2, "icon": None}],
    )
    result = await server_module.discord_list_servers(credentials=CREDS)
    assert result == {"count": 1, "servers": [{"id": GUILD, "name": "Test", "member_count": 2}]}
    assert discord.last().url.params["with_counts"] == "true"


async def test_list_channels_is_in_display_order_with_readable_types(discord):
    discord.route(
        "GET",
        f"guilds/{GUILD}/channels",
        [
            {"id": "2", "name": "voice", "type": 2, "position": 1},
            {"id": "1", "name": "general", "type": 0, "position": 0, "topic": "chat"},
        ],
    )
    result = await server_module.discord_list_channels(credentials=CREDS, guild_id=GUILD)
    assert [c["name"] for c in result["channels"]] == ["general", "voice"]
    assert result["channels"][0] == {"id": "1", "name": "general", "type": "text", "topic": "chat"}
    assert result["channels"][1]["type"] == "voice"


async def test_read_messages_pages_and_slims(discord):
    discord.route(
        "GET",
        f"channels/{CHANNEL}/messages",
        [
            {
                **MESSAGE,
                "author": {"id": USER, "username": "sam"},
                "content": "hi there",
                "attachments": [{"filename": "a.txt", "url": "https://cdn/a.txt", "size": 3}],
                "message_reference": {"message_id": "100000000000000009"},
                "reactions": [{"emoji": {"name": "👍"}, "count": 2}],
            }
        ],
    )
    result = await server_module.discord_read_messages(
        credentials=CREDS, channel_id=CHANNEL, limit=10, before_message_id=MSG
    )
    params = discord.last().url.params
    assert params["limit"] == "10" and params["before"] == MSG and "after" not in params
    message = result["messages"][0]
    assert message["author"] == {"id": USER, "username": "sam"}
    assert message["attachments"][0]["filename"] == "a.txt"
    assert message["reply_to_message_id"] == "100000000000000009"
    assert message["reactions"] == [{"emoji": "👍", "count": 2}]
    assert "note" not in result


async def test_blank_text_from_people_points_at_the_message_content_intent(discord):
    discord.route(
        "GET",
        f"channels/{CHANNEL}/messages",
        [
            {**MESSAGE, "author": {"id": USER, "username": "sam"}, "content": ""},
            {**MESSAGE, "content": "the bot's own text is always visible"},
        ],
    )
    result = await server_module.discord_read_messages(credentials=CREDS, channel_id=CHANNEL)
    assert "Message Content intent" in result["note"]


async def test_system_messages_do_not_trigger_the_intent_note(discord):
    join = {**MESSAGE, "type": 7, "author": {"id": USER, "username": "sam"}, "content": ""}
    discord.route("GET", f"channels/{CHANNEL}/messages", [join])
    result = await server_module.discord_read_messages(credentials=CREDS, channel_id=CHANNEL)
    assert "note" not in result


async def test_list_members_gives_the_next_page_cursor(discord):
    members = [
        {"user": {"id": str(10**17 + i), "username": f"u{i}"}, "roles": [], "joined_at": "t"}
        for i in range(2)
    ]
    discord.route("GET", f"guilds/{GUILD}/members", members)
    result = await server_module.discord_list_members(credentials=CREDS, guild_id=GUILD, limit=2)
    assert result["count"] == 2
    assert result["next_after_user_id"] == str(10**17 + 1)


async def test_list_members_without_the_intent_says_so(discord):
    discord.route(
        "GET", f"guilds/{GUILD}/members", {"message": "Missing Access", "code": 50001}, status=403
    )
    result = await server_module.discord_list_members(credentials=CREDS, guild_id=GUILD)
    assert "Server Members intent" in result["error"]


async def test_get_member(discord):
    discord.route(
        "GET",
        f"guilds/{GUILD}/members/{USER}",
        {"user": {"id": USER, "username": "sam"}, "nick": "Sam", "roles": ["1"], "joined_at": "t"},
    )
    result = await server_module.discord_get_member(credentials=CREDS, guild_id=GUILD, user_id=USER)
    assert result["member"] == {
        "user": {"id": USER, "username": "sam"},
        "nick": "Sam",
        "joined_at": "t",
        "roles": ["1"],
    }


# -- writing -----------------------------------------------------------------


async def test_send_message_pings_nobody_by_default(discord):
    discord.route("POST", f"channels/{CHANNEL}/messages", MESSAGE)
    result = await server_module.discord_send_message(
        credentials=CREDS, channel_id=CHANNEL, content="@everyone hello"
    )
    assert result["message"]["id"] == MSG
    body = discord.last_json()
    assert body["allowed_mentions"] == {"parse": [], "replied_user": False}
    assert "message_reference" not in body


async def test_send_message_as_a_reply_that_may_mention_people(discord):
    discord.route("POST", f"channels/{CHANNEL}/messages", MESSAGE)
    await server_module.discord_send_message(
        credentials=CREDS,
        channel_id=CHANNEL,
        content="hi",
        reply_to_message_id=MSG,
        allow_mentions=True,
    )
    body = discord.last_json()
    assert body["message_reference"] == {"message_id": MSG, "fail_if_not_exists": False}
    assert body["allowed_mentions"] == {"parse": ["users"], "replied_user": True}


async def test_send_dm_opens_the_channel_then_sends(discord):
    discord.route("POST", "users/@me/channels", {"id": "100000000000000077", "type": 1})
    discord.route("POST", "channels/100000000000000077/messages", MESSAGE)
    result = await server_module.discord_send_dm(credentials=CREDS, user_id=USER, content="hi")
    assert result["message"]["id"] == MSG
    assert json.loads(discord.requests[0].content) == {"recipient_id": USER}
    assert discord.last_json()["allowed_mentions"]["parse"] == []


async def test_send_dm_that_discord_refuses_explains_why(discord):
    discord.route("POST", "users/@me/channels", {"id": "100000000000000077", "type": 1})
    discord.route(
        "POST",
        "channels/100000000000000077/messages",
        {"message": "Cannot send messages to this user", "code": 50007},
        status=403,
    )
    result = await server_module.discord_send_dm(credentials=CREDS, user_id=USER, content="hi")
    assert "share a server with the bot" in result["error"]


async def test_send_file_uploads_multipart(discord):
    discord.route("POST", f"channels/{CHANNEL}/messages", {**MESSAGE, "attachments": []})
    data = base64.b64encode(b"report body").decode()
    result = await server_module.discord_send_file(
        credentials=CREDS, channel_id=CHANNEL, file_base64=data, file_name="r.txt", content="here"
    )
    assert "message" in result
    request = discord.last()
    assert request.headers["content-type"].startswith("multipart/form-data")
    raw = request.content
    assert b'name="files[0]"; filename="r.txt"' in raw and b"report body" in raw
    assert b'"content": "here"' in raw and b'"parse": []' in raw


@pytest.mark.parametrize(
    ("value", "message"),
    [("not base64!!", "not valid base64"), ("", "empty file")],
)
async def test_send_file_rejects_bad_bytes(discord, value, message):
    result = await server_module.discord_send_file(
        credentials=CREDS, channel_id=CHANNEL, file_base64=value, file_name="a.txt"
    )
    assert message in result["error"]
    assert discord.requests == []


async def test_send_file_rejects_a_file_over_the_limit(discord, monkeypatch):
    monkeypatch.setattr(server_module, "MAX_UPLOAD_BYTES", 4)
    data = base64.b64encode(b"12345").decode()
    result = await server_module.discord_send_file(
        credentials=CREDS, channel_id=CHANNEL, file_base64=data, file_name="a.txt"
    )
    assert "up to 10 MB" in result["error"]
    assert discord.requests == []


@pytest.mark.parametrize(
    ("emoji", "encoded"),
    [("👍", "%F0%9F%91%8D"), ("party:100000000000000099", "party:100000000000000099")],
)
async def test_add_reaction_encodes_the_emoji(discord, emoji, encoded):
    # The mock matches the decoded path; the raw one must carry the encoding.
    path = f"channels/{CHANNEL}/messages/{MSG}/reactions/{emoji}/@me"
    discord.answers[("PUT", path)] = httpx.Response(204)
    result = await server_module.discord_add_reaction(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG, emoji=emoji
    )
    assert result["reacted"] is True
    assert discord.last().url.raw_path.decode().endswith(f"/reactions/{encoded}/@me")


async def test_a_pasted_custom_emoji_is_reduced_to_name_and_id(discord):
    path = f"channels/{CHANNEL}/messages/{MSG}/reactions/party:100000000000000099/@me"
    discord.answers[("PUT", path)] = httpx.Response(204)
    result = await server_module.discord_add_reaction(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG, emoji="<a:party:100000000000000099>"
    )
    assert result["reacted"] is True


@pytest.mark.parametrize("emoji", [".", "..", " "])
async def test_an_emoji_that_would_change_the_path_is_refused(discord, emoji):
    result = await server_module.discord_add_reaction(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG, emoji=emoji
    )
    assert "emoji must be" in result["error"]
    assert discord.requests == []


async def test_create_thread_from_a_message_or_on_its_own(discord):
    thread = {"id": "100000000000000088", "name": "t", "type": 11, "parent_id": CHANNEL}
    discord.route("POST", f"channels/{CHANNEL}/messages/{MSG}/threads", thread)
    discord.route("POST", f"channels/{CHANNEL}/threads", thread)

    result = await server_module.discord_create_thread(
        credentials=CREDS, channel_id=CHANNEL, name="t", message_id=MSG
    )
    assert result["thread"]["type"] == "public_thread"
    assert discord.last_json() == {"name": "t", "auto_archive_duration": 1440}

    await server_module.discord_create_thread(
        credentials=CREDS, channel_id=CHANNEL, name="t", archive_after_minutes=60
    )
    assert discord.last_json() == {"name": "t", "auto_archive_duration": 60, "type": 11}


async def test_pin_uses_the_current_pins_endpoint(discord):
    discord.answers[("PUT", f"channels/{CHANNEL}/messages/pins/{MSG}")] = httpx.Response(204)
    result = await server_module.discord_pin_message(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG
    )
    assert result == {"pinned": True, "channel_id": CHANNEL, "message_id": MSG}


async def test_edit_message_and_someone_elses(discord):
    discord.route("PATCH", f"channels/{CHANNEL}/messages/{MSG}", {**MESSAGE, "content": "new"})
    result = await server_module.discord_edit_message(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG, content="new"
    )
    assert result["message"]["content"] == "new"
    assert discord.last_json()["allowed_mentions"]["parse"] == []

    discord.route(
        "PATCH",
        f"channels/{CHANNEL}/messages/{MSG}",
        {"message": "Cannot edit a message authored by another user", "code": 50005},
        status=403,
    )
    result = await server_module.discord_edit_message(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG, content="new"
    )
    assert "only edit messages it sent itself" in result["error"]


async def test_delete_message(discord):
    discord.answers[("DELETE", f"channels/{CHANNEL}/messages/{MSG}")] = httpx.Response(204)
    result = await server_module.discord_delete_message(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG
    )
    assert result == {"deleted": True, "channel_id": CHANNEL, "message_id": MSG}


async def test_an_unknown_message_says_so(discord):
    discord.route(
        "DELETE",
        f"channels/{CHANNEL}/messages/{MSG}",
        {"message": "Unknown Message", "code": 10008},
        status=404,
    )
    result = await server_module.discord_delete_message(
        credentials=CREDS, channel_id=CHANNEL, message_id=MSG
    )
    assert "Unknown message: check the message id" in result["error"]


# -- registration ------------------------------------------------------------


async def test_the_tools_are_registered_with_described_properties():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert len(tools) == 14
    assert all(name.startswith("discord_") for name in tools)
    for tool in tools.values():
        props = tool.input_schema.get("properties", {})
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values()), tool.name


async def test_reads_and_writes_are_annotated_and_grouped():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    reads = {n for n, t in tools.items() if t.annotations.read_only_hint}
    assert reads == {
        "discord_get_me",
        "discord_list_servers",
        "discord_list_channels",
        "discord_read_messages",
        "discord_list_members",
        "discord_get_member",
    }
    destructive = {n for n, t in tools.items() if t.annotations.destructive_hint}
    assert destructive == {"discord_edit_message", "discord_delete_message"}
    for name, tool in tools.items():
        group = tool.meta["io.magone/permission_group"]
        assert group == ("read_discord" if name in reads else "write_discord")
