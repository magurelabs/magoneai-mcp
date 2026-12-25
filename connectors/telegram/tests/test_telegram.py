"""No credentials and no network: the Bot API is an httpx.MockTransport.

What an agent depends on, pinned here:

* each tool calls the Bot API method it claims, with the arguments it was given;
* Telegram's own error text survives, and the bot token never does - it is in
  the request URL, so a transport error or an echo would otherwise carry it;
* a missing token names the header to send;
* reading updates never acknowledges them (no `offset`), so a read stays a read.
"""

import base64
import importlib
import json

import httpx
import pytest

server_module = importlib.import_module("connectors.telegram.server")
client_module = importlib.import_module("connectors.telegram._client")

TOKEN = "123456789:AAFakeTokenForTestsOnly_abcdefghijklmno"  # noqa: S105 - fake
CREDS = {"telegram_bot_token": TOKEN}

MESSAGE = {
    "message_id": 7,
    "date": 1765000000,
    "chat": {"id": 42, "type": "private", "first_name": "Sam"},
    "from": {"id": 99, "is_bot": True, "first_name": "Bot", "username": "test_bot"},
    "text": "hello",
}


class Vendor:
    """Records each request and answers from a per-method table."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[str, httpx.Response] = {}

    def answer(self, method: str, result=None, *, status: int = 200, body=None) -> None:
        payload = body if body is not None else {"ok": True, "result": result}
        self.answers[method] = httpx.Response(status, json=payload)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        method = request.url.path.rsplit("/", 1)[-1]
        return self.answers.get(
            method,
            httpx.Response(404, json={"ok": False, "error_code": 404, "description": "Not Found"}),
        )

    def last(self) -> httpx.Request:
        return self.requests[-1]

    def last_json(self) -> dict:
        return json.loads(self.last().content)

    def methods(self) -> list[str]:
        return [r.url.path.rsplit("/", 1)[-1] for r in self.requests]


@pytest.fixture
def vendor(monkeypatch):
    fake = Vendor()
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", client)
    return fake


# -- credentials and errors --------------------------------------------------


async def test_a_missing_token_names_the_header():
    with pytest.raises(ValueError, match="X-Telegram-Bot-Token"):
        await server_module.telegram_get_me(credentials={})


async def test_the_token_goes_in_the_path_of_the_official_api(vendor):
    vendor.answer("getMe", {"id": 1, "is_bot": True, "first_name": "Bot", "username": "b"})
    result = await server_module.telegram_get_me(credentials=CREDS)
    assert result == {"bot": {"id": 1, "is_bot": True, "first_name": "Bot", "username": "b"}}
    assert str(vendor.last().url) == f"https://api.telegram.org/bot{TOKEN}/getMe"


async def test_telegram_error_text_survives_and_the_token_does_not(vendor):
    vendor.answer(
        "sendMessage",
        status=400,
        body={
            "ok": False,
            "error_code": 400,
            "description": f"Bad Request: chat not found for {TOKEN}",
        },
    )
    result = await server_module.telegram_send_message(credentials=CREDS, chat_id="1", text="hi")
    assert result["error"].startswith("Telegram answered 400: Bad Request: chat not found")
    assert result["status"] == 400
    assert TOKEN not in result["error"]


async def test_a_rejected_token_says_where_to_check(vendor):
    vendor.answer(
        "getMe", status=401, body={"ok": False, "error_code": 401, "description": "Unauthorized"}
    )
    result = await server_module.telegram_get_me(credentials=CREDS)
    assert result["error"] == (
        "Telegram answered 401: Unauthorized. The bot token was rejected; check it with @BotFather."
    )


async def test_rate_limit_says_when_to_retry(vendor):
    vendor.answer(
        "sendMessage",
        status=429,
        body={
            "ok": False,
            "error_code": 429,
            "description": "Too Many Requests",
            "parameters": {"retry_after": 17},
        },
    )
    result = await server_module.telegram_send_message(credentials=CREDS, chat_id="1", text="hi")
    assert "Retry after 17 seconds" in result["error"]


async def test_a_transport_failure_never_carries_the_url(monkeypatch):
    def boom(request):
        raise httpx.ConnectError(f"cannot connect to {request.url}", request=request)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        client_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(boom), **kw),
    )
    result = await server_module.telegram_get_me(credentials=CREDS)
    assert result == {"error": "Could not reach Telegram (ConnectError). Try again."}


async def test_a_non_json_answer_is_an_error_without_the_token(vendor):
    vendor.answers["getMe"] = httpx.Response(502, text=f"<html>bad gateway {TOKEN}</html>")
    result = await server_module.telegram_get_me(credentials=CREDS)
    assert result["error"].startswith("Telegram answered 502")
    assert TOKEN not in result["error"]


# -- messages ----------------------------------------------------------------


async def test_send_message_sends_what_it_was_given(vendor):
    vendor.answer("sendMessage", MESSAGE)
    result = await server_module.telegram_send_message(
        credentials=CREDS, chat_id="42", text="hello", parse_mode="HTML", reply_to_message_id=3
    )
    assert vendor.last_json() == {
        "chat_id": "42",
        "text": "hello",
        "parse_mode": "HTML",
        "reply_parameters": {"message_id": 3},
    }
    assert result["message"]["message_id"] == 7
    assert result["message"]["chat"] == {"id": 42, "type": "private", "first_name": "Sam"}


async def test_edit_delete_forward_and_pin_call_their_methods(vendor):
    vendor.answer("editMessageText", {**MESSAGE, "text": "edited", "edit_date": 1765000100})
    vendor.answer("deleteMessage", True)
    vendor.answer(
        "forwardMessage", {**MESSAGE, "message_id": 8, "forward_origin": {"type": "user"}}
    )
    vendor.answer("pinChatMessage", True)

    edited = await server_module.telegram_edit_message(
        credentials=CREDS, chat_id="42", message_id=7, text="edited"
    )
    assert vendor.last_json() == {"chat_id": "42", "message_id": 7, "text": "edited"}
    assert edited["message"]["text"] == "edited"

    forwarded = await server_module.telegram_forward_message(
        credentials=CREDS, chat_id="43", from_chat_id="42", message_id=7
    )
    assert vendor.last_json() == {"chat_id": "43", "from_chat_id": "42", "message_id": 7}
    assert forwarded["message"]["forwarded"] is True

    pinned = await server_module.telegram_pin_message(credentials=CREDS, chat_id="42", message_id=7)
    assert vendor.last_json() == {"chat_id": "42", "message_id": 7, "disable_notification": True}
    assert pinned == {"pinned": True, "chat_id": "42", "message_id": 7}

    deleted = await server_module.telegram_delete_message(
        credentials=CREDS, chat_id="42", message_id=7
    )
    assert deleted == {"deleted": True, "chat_id": "42", "message_id": 7}
    assert vendor.methods() == [
        "editMessageText",
        "forwardMessage",
        "pinChatMessage",
        "deleteMessage",
    ]


async def test_create_poll_sends_options_as_input_poll_options(vendor):
    vendor.answer(
        "sendPoll",
        {
            **MESSAGE,
            "poll": {"id": "p1", "question": "Q?", "options": [{"text": "a"}, {"text": "b"}]},
        },
    )
    result = await server_module.telegram_create_poll(
        credentials=CREDS, chat_id="-100", question="Q?", options=["a", "b"]
    )
    sent = vendor.last_json()
    assert sent["options"] == [{"text": "a"}, {"text": "b"}]
    assert sent["is_anonymous"] is True and sent["allows_multiple_answers"] is False
    assert result["message"]["poll"] == {"id": "p1", "question": "Q?", "options": ["a", "b"]}


@pytest.mark.parametrize("options", [[], ["only one"], [str(i) for i in range(13)]])
async def test_create_poll_refuses_the_wrong_number_of_options(vendor, options):
    result = await server_module.telegram_create_poll(
        credentials=CREDS, chat_id="-100", question="Q?", options=options
    )
    assert "2 to 12 options" in result["error"]
    assert vendor.requests == []


async def test_create_poll_refuses_a_blank_option(vendor):
    result = await server_module.telegram_create_poll(
        credentials=CREDS, chat_id="-100", question="Q?", options=["a", " "]
    )
    assert "1 to 100 characters" in result["error"]
    assert vendor.requests == []


# -- files -------------------------------------------------------------------


async def test_send_file_by_link_lets_telegram_fetch_it(vendor):
    vendor.answer("sendDocument", {**MESSAGE, "document": {"file_name": "r.pdf"}})
    result = await server_module.telegram_send_file(
        credentials=CREDS, chat_id="42", file_url="https://example.com/r.pdf", caption="report"
    )
    assert vendor.last_json() == {
        "chat_id": "42",
        "caption": "report",
        "document": "https://example.com/r.pdf",
    }
    assert result["message"]["file_name"] == "r.pdf"


async def test_send_file_by_bytes_uploads_multipart(vendor):
    vendor.answer("sendPhoto", {**MESSAGE, "photo": [{"file_id": "x"}]})
    data = base64.b64encode(b"\x89PNG fake").decode()
    result = await server_module.telegram_send_file(
        credentials=CREDS, chat_id="42", file_base64=data, file_name="p.png", send_as="photo"
    )
    request = vendor.last()
    assert request.url.path.endswith("/sendPhoto")
    assert request.headers["content-type"].startswith("multipart/form-data")
    assert b'name="photo"; filename="p.png"' in request.content
    assert b"\x89PNG fake" in request.content
    assert result["message"]["media"] == ["photo"]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, "exactly one of file_url or file_base64"),
        ({"file_url": "https://x/a", "file_base64": "YQ==", "file_name": "a"}, "exactly one"),
        ({"file_url": "file:///etc/passwd"}, "http or https"),
        ({"file_base64": "YQ=="}, "file_name is required"),
        ({"file_base64": "not base64!!", "file_name": "a"}, "not valid base64"),
    ],
)
async def test_send_file_refuses_bad_input_before_calling_telegram(vendor, kwargs, expected):
    result = await server_module.telegram_send_file(credentials=CREDS, chat_id="42", **kwargs)
    assert expected in result["error"]
    assert vendor.requests == []


# -- chats and members -------------------------------------------------------


async def test_get_chat_adds_the_member_count_for_groups(vendor):
    vendor.answer(
        "getChat", {"id": -100, "type": "supergroup", "title": "Team", "description": "d"}
    )
    vendor.answer("getChatMemberCount", 12)
    result = await server_module.telegram_get_chat(credentials=CREDS, chat_id="-100")
    assert result == {
        "chat": {
            "id": -100,
            "type": "supergroup",
            "title": "Team",
            "description": "d",
            "member_count": 12,
        }
    }


async def test_get_chat_skips_the_member_count_for_a_private_chat(vendor):
    vendor.answer("getChat", {"id": 42, "type": "private", "first_name": "Sam"})
    await server_module.telegram_get_chat(credentials=CREDS, chat_id="42")
    assert vendor.methods() == ["getChat"]


async def test_get_chat_members_returns_admins_and_count(vendor):
    vendor.answer(
        "getChatAdministrators",
        [{"status": "creator", "user": {"id": 5, "is_bot": False, "first_name": "Owner"}}],
    )
    vendor.answer("getChatMemberCount", 30)
    result = await server_module.telegram_get_chat_members(credentials=CREDS, chat_id="-100")
    assert result["member_count"] == 30
    assert result["administrators"][0]["status"] == "creator"
    assert result["administrators"][0]["user"]["first_name"] == "Owner"


async def test_get_chat_member_looks_up_one_user(vendor):
    vendor.answer(
        "getChatMember", {"status": "member", "user": {"id": 5, "is_bot": False, "first_name": "A"}}
    )
    result = await server_module.telegram_get_chat_member(
        credentials=CREDS, chat_id="-100", user_id=5
    )
    assert vendor.last_json() == {"chat_id": "-100", "user_id": 5}
    assert result["status"] == "member"


# -- updates -----------------------------------------------------------------


async def test_get_updates_never_acknowledges(vendor):
    vendor.answer(
        "getUpdates",
        [
            {"update_id": 1, "message": MESSAGE},
            {"update_id": 2, "message": {**MESSAGE, "chat": {"id": 77, "type": "private"}}},
            {
                "update_id": 3,
                "my_chat_member": {
                    "chat": {"id": -100, "type": "group", "title": "G"},
                    "new_chat_member": {"status": "member"},
                },
            },
        ],
    )
    result = await server_module.telegram_get_updates(credentials=CREDS, limit=10)
    assert "offset" not in vendor.last_json()
    assert result["count"] == 3
    assert result["updates"][2] == {
        "update_id": 3,
        "type": "my_chat_member",
        "chat": {"id": -100, "type": "group", "title": "G"},
        "new_status": "member",
    }

    only = await server_module.telegram_get_updates(credentials=CREDS, chat_id="77")
    assert [u["update_id"] for u in only["updates"]] == [2]


async def test_get_updates_reads_the_whole_page_then_keeps_the_latest(vendor):
    """The chat filter runs over everything read, and `limit` keeps the newest.

    Asking for 2 updates must not read only the 2 oldest and filter those, or
    a chat whose messages came later reports none.
    """
    other = {"id": 1, "type": "private"}
    mine = {"id": 77, "type": "private"}
    vendor.answer(
        "getUpdates",
        [{"update_id": i, "message": {**MESSAGE, "chat": other}} for i in range(1, 6)]
        + [{"update_id": i, "message": {**MESSAGE, "chat": mine}} for i in range(6, 10)],
    )
    result = await server_module.telegram_get_updates(credentials=CREDS, limit=2, chat_id="77")
    assert vendor.last_json() == {"limit": 100, "timeout": 0}
    assert [u["update_id"] for u in result["updates"]] == [8, 9]

    latest = await server_module.telegram_get_updates(credentials=CREDS, limit=3)
    assert [u["update_id"] for u in latest["updates"]] == [7, 8, 9]


async def test_get_updates_explains_a_webhook_conflict(vendor):
    vendor.answer(
        "getUpdates",
        status=409,
        body={
            "ok": False,
            "error_code": 409,
            "description": "Conflict: can't use getUpdates method while webhook is active",
        },
    )
    result = await server_module.telegram_get_updates(credentials=CREDS)
    assert "deleteWebhook" in result["error"]


async def test_get_updates_explains_a_polling_conflict(vendor):
    vendor.answer(
        "getUpdates",
        status=409,
        body={
            "ok": False,
            "error_code": 409,
            "description": "Conflict: terminated by other getUpdates request",
        },
    )
    result = await server_module.telegram_get_updates(credentials=CREDS)
    assert "another program is polling this bot" in result["error"]


# -- registration ------------------------------------------------------------


async def test_the_tools_are_registered_with_described_properties():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert len(tools) == 12
    assert all(name.startswith("telegram_") for name in tools)
    for tool in tools.values():
        props = tool.input_schema.get("properties", {})
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values()), tool.name


async def test_reads_and_writes_are_annotated_and_grouped():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    reads = {n for n, t in tools.items() if t.annotations.read_only_hint}
    assert reads == {
        "telegram_get_me",
        "telegram_get_chat",
        "telegram_get_chat_members",
        "telegram_get_chat_member",
        "telegram_get_updates",
    }
    destructive = {n for n, t in tools.items() if t.annotations.destructive_hint}
    assert destructive == {"telegram_edit_message", "telegram_delete_message"}
    for name, tool in tools.items():
        group = tool.meta["io.magone/permission_group"]
        assert group == ("read_telegram" if name in reads else "write_telegram")
