"""Secrets never reach a log line, on any logging path a connector process uses.

Measured before redaction was wired: a vendor error logged
`api_key=sk_live_...` through structlog, and the SDK's traceback for a failed
tool printed a bearer token and an OAuth access token in full. The patterns
existed in `redact.py` and nothing called them.

Run in a subprocess because logging configuration is process-global and the
point is the whole process's output, stdout and stderr together.
"""

import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SECRETS = [
    "sk_live_PLAINARGUMENT0123456789",
    "zoomsecret123456",
    "abcdefghij0123456789TOKEN",
    "ya29.SECRETACCESSTOKENVALUE",
    "hunter2pass",
    "123456789:AAFakeBotTokenForRedactionTest_0123456",
]

SCRIPT = textwrap.dedent(
    """
    import asyncio, logging, sys
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    from mcp import Client
    from mcp.types import ToolAnnotations
    from magone_mcp_core import ConnectorServer

    server = ConnectorServer(name="redaction-test", env={})

    READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False)

    @server.tool(name="boom", description="Fails.", annotations=READ)
    async def boom() -> dict:
        raise RuntimeError(
            "upstream said: Authorization: Bearer abcdefghij0123456789TOKEN "
            "access_token=ya29.SECRETACCESSTOKENVALUE"
        )

    server.logger.warning(
        "vendor_error",
        api_key="sk_live_PLAINARGUMENT0123456789",
        body="401 token=zoomsecret123456",
    )
    logging.getLogger("httpx").error("connect to postgres://admin:hunter2pass@db/x failed")
    # httpx's own request line; the Telegram Bot API puts the token in the path.
    import httpx
    logging.getLogger("httpx").info(
        'HTTP Request: %s %s "%s %d %s"',
        "POST",
        httpx.URL("https://api.telegram.org/bot123456789:AAFakeBotTokenForRedactionTest_0123456/getMe"),
        "HTTP/1.1",
        200,
        "OK",
    )
    try:
        raise ValueError("Bearer abcdefghij0123456789TOKEN rejected")
    except ValueError:
        logging.getLogger("mcp.server").exception("tool failed")

    async def main():
        async with Client(server.mcp) as client:
            await client.call_tool("boom", {})

    asyncio.run(main())
    print("DONE")
    """
)


def run_script() -> str:
    completed = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=60,
    )
    return completed.stdout + completed.stderr


def test_no_secret_reaches_any_log_line():
    output = run_script()

    assert "DONE" in output, output
    leaked = [s for s in SECRETS if s in output]
    assert not leaked, f"leaked {leaked}:\n{output}"


def test_the_logs_still_say_what_happened():
    """Redaction must remove the secret, not the event."""
    output = run_script()

    assert "vendor_error" in output
    assert "tool failed" in output
    assert "[redacted]" in output
    assert "/getMe" in output


def test_a_discord_bot_token_is_scrubbed():
    from magone_mcp_core.redact import scrub_text

    token = "MTAwMDAwMDAwMDAwMDAwMDAwMA.FakeTk.ForRedactionTestOnly_abcdefghij"
    for text in (f"Authorization: Bot {token}", f"token {token} rejected", token):
        assert token not in scrub_text(text), text
    # A Discord id, a message link and ordinary dotted text are left alone.
    for text in (
        "channel 100000000000000002",
        "https://discord.com/channels/1/2/3",
        "Version.Major.Minor",
    ):
        assert scrub_text(text) == text


def test_an_apify_token_is_scrubbed():
    from magone_mcp_core.redact import scrub_text

    token = "apify_api_FakeTokenForRedactionTest0123456"
    for text in (f"Authorization: Bearer {token}", f"token {token} rejected", token):
        assert token not in scrub_text(text), text
    # An Actor name and a run id are left alone.
    for text in ("apify/website-content-crawler", "run Run0000000000001 finished"):
        assert scrub_text(text) == text


def test_a_telegram_bot_token_is_scrubbed_wherever_it_appears():
    from magone_mcp_core.redact import scrub_text

    token = "123456789:AAFakeBotTokenForRedactionTest_0123456"
    for text in (
        f"https://api.telegram.org/bot{token}/sendMessage",
        f"token is {token}.",
        token,
    ):
        assert token not in scrub_text(text), text
        assert "123456789:" not in scrub_text(text), text
    # Ordinary numbers, times and ids are left alone.
    for text in ("chat 4242424242 at 12:30:45", "2026-12-17T10:00:00Z", "spaces/abc-mnop-xyz"):
        assert scrub_text(text) == text


def test_a_google_api_key_is_scrubbed_wherever_it_appears():
    from magone_mcp_core.redact import scrub_text

    key = "AIzaFakeKeyForRedactionTest_0123456789a"
    assert len(key) == 39
    for text in (
        f"https://vision.googleapis.com/v1/images:annotate?key={key}",
        f"the key is {key}.",
        key,
    ):
        assert key not in scrub_text(text), text
    # A key may end in "-" or "_", where a word boundary would not hold.
    for tail in ("-", "_"):
        odd = "AIza" + "a" * 34 + tail
        for text in (odd, f"key={odd}&x=1", f"the key is {odd}."):
            assert odd not in scrub_text(text), text
    # Ordinary text that merely starts with the letters is left alone.
    for text in ("AIza", "AIzaShort", "a paragraph about AIza and other things"):
        assert scrub_text(text) == text
