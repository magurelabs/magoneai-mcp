"""YouTube Data API access for the YouTube connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own API key arrives as a header on every call and goes to Google
in the `X-Goog-Api-Key` header. Google also accepts it as a `?key=` URL
parameter, which is deliberately not used: an HTTP client logs the URL it
requests, and a key in it would reach the logs.
"""

import re
from datetime import datetime
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

API_BASE = "https://youtube.googleapis.com/youtube/v3"
TIMEOUT = 30.0
MAX_TOKEN_CHARS = 300

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_CHANNEL_ID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
_HANDLE = re.compile(r"^@?[A-Za-z0-9._-]{3,30}$")
_PLAYLIST_ID = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
_REGION = re.compile(r"^[A-Za-z]{2}$")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")

# What a quota-related refusal means, by the reason Google gives.
_REASON_HINTS = {
    "quotaExceeded": (
        "The key's daily YouTube quota is used up; it resets at midnight Pacific time. "
        "search costs 100 units a call, the other tools 1."
    ),
    "commentsDisabled": "The video's owner has turned comments off.",
    "videoNotFound": "No video has that id, or it is private.",
    "playlistNotFound": "No playlist has that id, or it is private.",
    "keyInvalid": "The API key is not valid. Check X-Youtube-Api-Key.",
    "accessNotConfigured": "The YouTube Data API v3 is not enabled for the key's project.",
}


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("youtube_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No YouTube API key. Send it as the X-Youtube-Api-Key header (create one under "
            "APIs & Services > Credentials, with the YouTube Data API v3 enabled)."
        )
    return key


def video_id(value: str | None) -> str:
    text = (value or "").strip()
    if not _VIDEO_ID.match(text):
        raise ValueError(f"{text[:40]!r} is not a YouTube video id (11 letters, digits, - or _).")
    return text


def channel_id(value: str | None) -> str:
    text = (value or "").strip()
    if not _CHANNEL_ID.match(text):
        raise ValueError(f"{text[:40]!r} is not a channel id (it starts with UC and is 24 long).")
    return text


def handle(value: str | None) -> str:
    text = (value or "").strip()
    if not _HANDLE.match(text):
        raise ValueError(f"{text[:40]!r} is not a channel handle like @name.")
    return text if text.startswith("@") else f"@{text}"


def playlist_id(value: str | None) -> str:
    text = (value or "").strip()
    if not _PLAYLIST_ID.match(text):
        raise ValueError(f"{text[:40]!r} is not a playlist id.")
    return text


def region_code(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _REGION.match(text):
        raise ValueError("region_code must be two letters, such as 'US'.")
    return text.upper()


def language_code(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _LANGUAGE.match(text):
        raise ValueError("relevance_language must be a language code such as 'en'.")
    return text


def timestamp(value: str | None, name: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _RFC3339.match(text):
        raise ValueError(f"{name} must be a time like 2026-01-31T00:00:00Z.")
    try:
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"{name} is not a real time. Use a form like 2026-01-31T00:00:00Z."
        ) from exc
    return text


def is_later(first: str, second: str) -> bool:
    """True when the time `first` is after `second`, whatever offsets they carry."""
    return datetime.fromisoformat(first) > datetime.fromisoformat(second)


def within(value: int, low: int, high: int, name: str) -> int:
    """A count the schema also bounds, checked here so a direct call is refused too."""
    if not low <= value <= high:
        raise ValueError(f"{name} must be {low} to {high}.")
    return value


def clean_token(token: str | None) -> str | None:
    """A page token from a previous call, or ValueError if it cannot be one.

    It travels only as a query value to Google, so it cannot steer a request
    elsewhere; the checks keep junk out.
    """
    if not token:
        return None
    if len(token) > MAX_TOKEN_CHARS or not token.isprintable() or token != token.strip():
        raise ValueError("page_token is not valid. Use the next_page_token from the last call.")
    return token


def count(value: Any) -> int | None:
    """YouTube sends counts as strings, and leaves one out when its owner hides it."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def thumbnail(snippet: dict[str, Any]) -> str | None:
    thumbs = snippet.get("thumbnails") or {}
    for size in ("medium", "high", "default"):
        if isinstance(thumbs.get(size), dict) and thumbs[size].get("url"):
            return str(thumbs[size]["url"])
    return None


def _reason(response: httpx.Response) -> tuple[str, str]:
    """(reason, message) from a Google error body of any shape."""
    try:
        body = response.json()
    except ValueError:
        return "", response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            errors = error.get("errors")
            reason = ""
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                reason = str(errors[0].get("reason") or "")
            return reason, str(error.get("message") or error.get("status") or response.text)
        if isinstance(error, str):
            return "", error
    return "", response.text


async def get(credentials: dict | None, resource: str, params: dict[str, Any]) -> dict[str, Any]:
    """One authenticated GET on a YouTube Data API collection."""
    key = api_key(credentials)
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
            response = await client.get(
                f"/{resource}", params=clean, headers={"X-Goog-Api-Key": key}
            )
    except httpx.TimeoutException as exc:
        raise ValueError("YouTube timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach YouTube. Try again.") from exc
    if response.is_error:
        reason, message = _reason(response)
        # upstream_error only recognises credential-shaped text; the caller's own key
        # is known exactly, so it is removed whatever the text around it looks like.
        text = upstream_error(message.replace(key, "[redacted]"))
        hint = _REASON_HINTS.get(reason, "")
        raise ValueError(f"YouTube answered {response.status_code}: {text}. {hint}".strip())
    try:
        body = response.json()
    except ValueError as exc:
        raise ValueError("YouTube returned a response that was not JSON.") from exc
    return body if isinstance(body, dict) else {}
