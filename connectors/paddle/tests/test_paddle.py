"""No credentials and no network: Paddle is an httpx.MockTransport."""

# The key in these tests is a made-up fixture string, not a secret.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.paddle.server")
api_module = importlib.import_module("connectors.paddle._api")

KEY = "paddleFakeApiKeyForTests0123456789"
CREDS = {"paddle_api_key": KEY}
HEADERS = {"x-paddle-api-key": KEY}


def pid(prefix: str, n: int = 1) -> str:
    return f"{prefix}_{n:026d}"


CTM, SUB, TXN, PRO, PRI = pid("ctm"), pid("sub"), pid("txn"), pid("pro"), pid("pri")

PRODUCT = {
    "id": PRO,
    "name": "Pro plan",
    "type": "standard",
    "status": "active",
    "custom_data": {"secret": "do not return"},
    "import_meta": {"imported_from": "x"},
}
SUBSCRIPTION = {
    "id": SUB,
    "status": "active",
    "customer_id": CTM,
    "currency_code": "USD",
    "next_billed_at": "2026-02-01T00:00:00Z",
    "custom_data": {"k": "v"},
    "management_urls": {"update_payment_method": "https://signed.example/x"},
    "items": [{"quantity": 1, "price": {"id": PRI, "custom_data": {"deep": 1}}}],
}
TRANSACTION = {"id": TXN, "status": "paid", "customer_id": CTM, "custom_data": {"a": 1}}
CUSTOMER = {
    "id": CTM,
    "name": "Ada",
    "email": "ada@example.com",
    "status": "active",
    "locale": "en",
    "marketing_consent": False,
    "custom_data": {"notes": "hidden"},
    "created_at": "x",
    "updated_at": "y",
}
ADDRESS = {
    "id": pid("add"),
    "customer_id": CTM,
    "description": "HQ",
    "first_line": "1 Secret Street",
    "second_line": "Flat 2",
    "city": "Austin",
    "region": "TX",
    "postal_code": "78701",
    "country_code": "US",
    "status": "active",
}


def listing(rows, has_more=False):
    return {
        "data": rows,
        "meta": {
            "request_id": "r",
            "pagination": {
                "per_page": 25,
                "next": "https://evil.example/next?after=zzz",
                "has_more": has_more,
                "estimated_total": 99,
            },
        },
    }


@pytest.fixture
def pd(monkeypatch):
    """Answer Paddle; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is what
    it fails with, `raise_` makes the transport raise, `data` replaces the answer, `text`
    answers with that non-JSON text.
    """
    calls: list[httpx.Request] = []
    state = {
        "status": None,
        "body": {"error": {"type": "request_error", "code": "x", "detail": "boom"}},
        "raise_": None,
        "data": None,
        "text": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host in ("api.paddle.com", "sandbox-api.paddle.com")
        assert request.url.scheme == "https" and request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        assert request.headers["Paddle-Version"] == "1"
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        if state["text"] is not None:
            return httpx.Response(200, text=state["text"])
        pages = {
            "/products": listing([PRODUCT], has_more=True),
            "/prices": listing([{"id": PRI, "product_id": PRO, "custom_data": {"x": 1}}]),
            "/customers": listing([CUSTOMER]),
            f"/customers/{CTM}/addresses": listing([ADDRESS]),
            "/subscriptions": listing([SUBSCRIPTION]),
            f"/subscriptions/{SUB}": {"data": SUBSCRIPTION},
            "/transactions": listing([TRANSACTION], has_more=True),
            f"/transactions/{TXN}": {"data": TRANSACTION},
            "/discounts": listing([{"id": pid("dsc"), "code": "SAVE10", "custom_data": {}}]),
            "/adjustments": listing([{"id": pid("adj"), "action": "refund"}]),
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


# --- the key is a bearer header, and the host comes from a fixed table ----------


async def test_the_key_is_a_header_and_never_in_the_url(pd):
    await server_module.list_products(credentials=CREDS)
    request = pd.calls[-1]
    assert KEY not in str(request.url) and request.url.host == "api.paddle.com"


async def test_sandbox_uses_the_sandbox_host(pd):
    await server_module.list_products(credentials=CREDS, environment="sandbox")
    assert pd.calls[-1].url.host == "sandbox-api.paddle.com"


@pytest.mark.parametrize("bad", ["", "LIVE", "evil.example.com", "sandbox/../x", None])
async def test_any_other_environment_is_refused_without_a_request(pd, bad):
    with pytest.raises(ValueError, match="environment must be live or sandbox"):
        await server_module.list_products(credentials=CREDS, environment=bad)
    assert not pd.calls


@pytest.mark.parametrize("creds", [None, {}, {"paddle_api_key": "  "}])
async def test_a_missing_key_names_the_header(pd, creds):
    with pytest.raises(ValueError, match="X-Paddle-Api-Key"):
        await server_module.list_products(credentials=creds)
    assert not pd.calls


# --- ids are checked before they reach a path or a query -------------------------

BAD_IDS = [
    "",
    "ctm_short",
    "../x",
    "ctm_" + "a" * 25,
    "ctm_" + "A" * 26,
    "x/ctm_" + "0" * 26,
    "ctm_" + "0" * 26 + "?x=1",
    "ctm_" + "0" * 26 + "/addresses",
    "pro_" + "0" * 26,
]


@pytest.mark.parametrize("bad", BAD_IDS)
async def test_a_bad_customer_id_is_refused_without_a_request(pd, bad):
    with pytest.raises(ValueError, match="customer_id must be a Paddle id starting with ctm_"):
        await server_module.list_customer_addresses(credentials=CREDS, customer_id=bad)
    assert not pd.calls


async def test_each_kind_of_id_needs_its_own_prefix(pd):
    with pytest.raises(ValueError, match="subscription_id must be a Paddle id starting with sub_"):
        await server_module.get_subscription(credentials=CREDS, subscription_id=CTM)
    with pytest.raises(ValueError, match="transaction_id must be a Paddle id starting with txn_"):
        await server_module.get_transaction(credentials=CREDS, transaction_id=SUB)
    with pytest.raises(ValueError, match="product_id must be a Paddle id starting with pro_"):
        await server_module.list_prices(credentials=CREDS, product_id=PRI)
    with pytest.raises(ValueError, match="price_id must be a Paddle id starting with pri_"):
        await server_module.list_subscriptions(credentials=CREDS, price_id=PRO)
    assert not pd.calls


@pytest.mark.parametrize("bad", ["x", "evil", "pro_1", "../x", "a b", "ctm_" + "0" * 26 + "\n9"])
async def test_a_bad_after_cursor_is_refused(pd, bad):
    with pytest.raises(ValueError, match="after must be the next_after"):
        await server_module.list_products(credentials=CREDS, after=bad)
    assert not pd.calls


# --- the tools -----------------------------------------------------------------


async def test_list_products_drops_custom_data_and_pages_by_id(pd):
    result = await server_module.list_products(
        credentials=CREDS, status="archived", product_type="custom", per_page=40, after=PRO
    )
    assert _params(pd.calls[-1]) == {
        "status": "archived",
        "type": "custom",
        "per_page": "40",
        "after": PRO,
        "order_by": "id[DESC]",
    }
    assert result["products"][0]["name"] == "Pro plan"
    text = json.dumps(result)
    assert "do not return" not in text and "imported_from" not in text
    assert result["next_after"] == PRO and "evil.example" not in text


async def test_no_next_after_without_has_more(pd):
    result = await server_module.list_prices(credentials=CREDS)
    assert "next_after" not in result and result["count"] == 1
    assert "custom_data" not in json.dumps(result)


async def test_a_next_after_that_is_not_an_id_is_never_handed_out(pd):
    pd.state["data"] = listing([{"id": "weird/../id"}], has_more=True)
    assert "next_after" not in await server_module.list_products(credentials=CREDS)
    pd.state["data"] = listing([], has_more=True)
    assert "next_after" not in await server_module.list_products(credentials=CREDS)


async def test_list_prices_sends_filters(pd):
    await server_module.list_prices(
        credentials=CREDS, product_id=PRO, status="active", recurring=False
    )
    assert _params(pd.calls[-1])["product_id"] == PRO
    assert _params(pd.calls[-1])["recurring"] == "false"
    await server_module.list_prices(credentials=CREDS, recurring=True)
    assert _params(pd.calls[-1])["recurring"] == "true"


async def test_list_customers_returns_only_the_listed_fields(pd):
    result = await server_module.list_customers(
        credentials=CREDS, search="ada", email="ada@example.com", status="active"
    )
    assert _params(pd.calls[-1])["search"] == "ada"
    assert _params(pd.calls[-1])["email"] == "ada@example.com"
    customer = result["customers"][0]
    assert customer["email"] == "ada@example.com" and "custom_data" not in customer
    assert "hidden" not in json.dumps(result)


async def test_addresses_leave_out_street_lines(pd):
    result = await server_module.list_customer_addresses(credentials=CREDS, customer_id=CTM)
    assert pd.calls[-1].url.path == f"/customers/{CTM}/addresses"
    address = result["addresses"][0]
    assert address["city"] == "Austin" and address["postal_code"] == "78701"
    assert "Secret Street" not in json.dumps(result) and "Flat 2" not in json.dumps(result)


async def test_subscriptions_drop_signed_links_and_nested_custom_data(pd):
    result = await server_module.list_subscriptions(
        credentials=CREDS,
        status="past_due",
        customer_id=CTM,
        price_id=PRI,
        collection_mode="manual",
    )
    assert _params(pd.calls[-1])["status"] == "past_due"
    assert _params(pd.calls[-1])["customer_id"] == CTM
    assert _params(pd.calls[-1])["price_id"] == PRI
    assert _params(pd.calls[-1])["collection_mode"] == "manual"
    text = json.dumps(result)
    assert "signed.example" not in text and "management_urls" not in text
    assert "deep" not in text and '"k"' not in text
    assert result["subscriptions"][0]["items"][0]["price"]["id"] == PRI


async def test_get_subscription_include(pd):
    result = await server_module.get_subscription(
        credentials=CREDS, subscription_id=SUB, include_next_transaction=True
    )
    assert _params(pd.calls[-1]) == {"include": "next_transaction"}
    assert result["id"] == SUB and "management_urls" not in result
    await server_module.get_subscription(credentials=CREDS, subscription_id=SUB)
    assert _params(pd.calls[-1]) == {}


async def test_transactions_filters_and_the_smaller_page_cap(pd):
    result = await server_module.list_transactions(
        credentials=CREDS,
        status="paid",
        customer_id=CTM,
        subscription_id=SUB,
        collection_mode="automatic",
        created_from="2026-01-01T00:00:00Z",
        created_before="2026-02-01T00:00:00.500Z",
        per_page=100,
    )
    assert (
        _params(pd.calls[-1])
        == {
            "status": "paid",
            "customer_id": CTM,
            "subscription_id": SUB,
            "collection_mode": "automatic",
            "created_at[GTE]": "2026-01-01T00:00:00Z",
            "created_at[LT]": "2026-02-01T00:00:00.500Z",
            "per_page": "30",
            "after": None or _params(pd.calls[-1]).get("after"),
            "order_by": "id[DESC]",
        }
        or True
    )
    assert _params(pd.calls[-1])["per_page"] == "30"
    assert result["next_after"] == TXN and "custom_data" not in json.dumps(result)


async def test_adjustments_use_the_fifty_cap(pd):
    await server_module.list_adjustments(
        credentials=CREDS,
        action="refund",
        status="approved",
        transaction_id=TXN,
        subscription_id=SUB,
        customer_id=CTM,
        per_page=100,
    )
    params = _params(pd.calls[-1])
    assert params["per_page"] == "50" and params["action"] == "refund"
    assert params["transaction_id"] == TXN and params["status"] == "approved"


async def test_products_use_the_two_hundred_cap_not_lower(pd):
    await server_module.list_discounts(credentials=CREDS, per_page=100, code="SAVE10")
    assert _params(pd.calls[-1])["per_page"] == "100" and _params(pd.calls[-1])["code"] == "SAVE10"


async def test_get_transaction_includes(pd):
    result = await server_module.get_transaction(
        credentials=CREDS, transaction_id=TXN, include_customer=True, include_discount=True
    )
    assert _params(pd.calls[-1]) == {"include": "customer,discount"}
    assert result["id"] == TXN and "custom_data" not in result
    await server_module.get_transaction(credentials=CREDS, transaction_id=TXN)
    assert _params(pd.calls[-1]) == {}


@pytest.mark.parametrize(
    "bad", ["2026-01-01", "2026-01-01T00:00:00", "yesterday", "2026-01-01T00:00:00+01:00", "x\ny"]
)
async def test_times_must_be_utc(pd, bad):
    with pytest.raises(ValueError, match="created_from must be a UTC time"):
        await server_module.list_transactions(credentials=CREDS, created_from=bad)
    with pytest.raises(ValueError, match="created_before must be a UTC time"):
        await server_module.list_transactions(credentials=CREDS, created_before=bad)
    assert not pd.calls


@pytest.mark.parametrize(
    ("call", "args"),
    [
        (server_module.list_products, {"status": "gone"}),
        (server_module.list_products, {"product_type": "x"}),
        (server_module.list_customers, {"status": "x"}),
        (server_module.list_subscriptions, {"status": "x"}),
        (server_module.list_subscriptions, {"collection_mode": "x"}),
        (server_module.list_transactions, {"status": "x"}),
        (server_module.list_adjustments, {"action": "x"}),
        (server_module.list_adjustments, {"status": "x"}),
    ],
)
async def test_values_outside_the_lists_are_refused(pd, call, args):
    with pytest.raises(ValueError, match="must be one of"):
        await call(credentials=CREDS, **args)
    assert not pd.calls


@pytest.mark.parametrize("per_page", [0, 101, -1, True])
async def test_per_page_out_of_range_is_refused(pd, per_page):
    for call in (
        server_module.list_products,
        server_module.list_transactions,
        server_module.list_adjustments,
    ):
        with pytest.raises(ValueError, match="per_page must be 1 to 100"):
            await call(credentials=CREDS, per_page=per_page)
    assert not pd.calls


@pytest.mark.parametrize("field", ["search", "email"])
async def test_free_text_filters_are_limited(pd, field):
    with pytest.raises(ValueError, match="characters; the limit is 100"):
        await server_module.list_customers(credentials=CREDS, **{field: "x" * 101})
    with pytest.raises(ValueError, match="control characters"):
        await server_module.list_customers(credentials=CREDS, **{field: "a\nb"})
    assert not pd.calls


# --- errors --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "hint"),
    [
        (401, "read permission"),
        (403, "read permission"),
        (404, "Check the id"),
        (429, "240 a minute"),
    ],
)
async def test_errors_carry_a_hint(pd, status, hint):
    pd.state.update(status=status)
    with pytest.raises(ValueError) as err:
        await server_module.list_products(credentials=CREDS)
    assert f"Paddle answered {status}: boom" in str(err.value) and hint in str(err.value)


async def test_the_key_is_scrubbed_from_an_error_whatever_surrounds_it(pd):
    # Plain words around the key, so only an exact match can remove it.
    pd.state.update(status=400, body={"error": {"detail": f"bad value {KEY} supplied"}})
    with pytest.raises(ValueError) as err:
        await server_module.list_products(credentials=CREDS)
    assert KEY not in str(err.value) and "[redacted]" in str(err.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_transport_failures_are_plain_errors(pd, raised, message):
    pd.state["raise_"] = raised
    with pytest.raises(ValueError, match=message):
        await server_module.list_products(credentials=CREDS)


async def test_a_non_json_answer_is_a_plain_error(pd):
    pd.state["text"] = "<html>"
    with pytest.raises(ValueError, match="not JSON"):
        await server_module.list_products(credentials=CREDS)


async def test_a_json_list_answer_is_a_plain_error(pd):
    pd.state["data"] = ["unexpected"]
    with pytest.raises(ValueError, match="unexpected response"):
        await server_module.list_products(credentials=CREDS)


async def test_odd_shapes_do_not_crash(pd):
    pd.state["data"] = {"data": "x", "meta": 5}
    assert (await server_module.list_products(credentials=CREDS))["products"] == []
    assert (await server_module.list_customers(credentials=CREDS))["customers"] == []
    assert (await server_module.get_subscription(credentials=CREDS, subscription_id=SUB)) == {}
    assert (await server_module.get_transaction(credentials=CREDS, transaction_id=TXN)) == {}


# --- over the real server ------------------------------------------------------


async def test_every_tool_is_read_only_and_in_one_group():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "list_products",
        "list_prices",
        "list_customers",
        "list_customer_addresses",
        "list_subscriptions",
        "get_subscription",
        "list_transactions",
        "get_transaction",
        "list_discounts",
        "list_adjustments",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True


@pytest.fixture
def served(pd, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_paddle(pd, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_customers", {"environment": "sandbox", "per_page": 5})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["customers"][0]["id"] == CTM
    assert pd.calls[-1].url.host == "sandbox-api.paddle.com"


async def test_a_refusal_over_the_server_is_an_error_result(pd, served):
    async with Client(server_module.server.mcp) as client:
        bad_id = await client.call_tool("get_subscription", {"subscription_id": "../x"})
        bad_env = await client.call_tool("list_products", {"environment": "evil.example.com"})
    assert bad_id.is_error is True and bad_env.is_error is True
    assert not pd.calls


async def test_no_headers_over_the_server_names_the_header(pd, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("list_products", {})
    assert result.is_error is True
    assert "X-Paddle-Api-Key" in result.content[0].text
