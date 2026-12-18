"""A Microsoft Graph stand-in at the httpx transport, shared by these tests.

Every tool call goes through a real MCP client and the connector's own Graph
helpers; only the network is replaced. Token endpoints answer with a fixed
token, and every Graph request is recorded and answered by a per-test router.
"""

import importlib
import json
from collections.abc import Callable

import httpx

module = importlib.import_module("connectors.outlook_email.server")

HEADERS = {
    "x-microsoft-refresh-token": "rt-1",
    "x-microsoft-client-id": "cid-1",
    "x-microsoft-client-secret": "cs-1",
    "x-microsoft-tenant-id": "tenant-1",
    "x-allowed-mailboxes": "shared@example.com",
}

Router = Callable[[httpx.Request], httpx.Response]


def install(
    monkeypatch,
    router: Router,
    headers: dict[str, str] | None = None,
    user_scope: str | None = None,
    token_requests: list[httpx.Request] | None = None,
):
    """Answer Graph with `router`; return the list of Graph requests seen.

    `user_scope` is the `scope` the refresh-token response grants (absent when
    None); `token_requests`, when given, collects every token request."""
    graph: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            if token_requests is not None:
                token_requests.append(request)
            app_only = b"client_credentials" in request.content
            answer = {"access_token": "app-token" if app_only else "user-token", "expires_in": 3600}
            if user_scope is not None and not app_only:
                answer["scope"] = user_scope
            return httpx.Response(200, json=answer)
        graph.append(request)
        return router(request)

    real = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    module._app_only_token_cache.clear()
    monkeypatch.setattr(httpx, "AsyncClient", patched)
    sent = dict(HEADERS if headers is None else headers)
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(sent))
    return graph


def body_of(request: httpx.Request) -> dict:
    return json.loads(request.content) if request.content else {}


def payload(result) -> dict:
    return json.loads(result.content[0].text)
