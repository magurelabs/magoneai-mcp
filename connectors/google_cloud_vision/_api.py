"""Google Cloud Vision access for the Vision connector.

Vendored per connector rather than shared from one place: this repository
publishes each connector as an independent package, and a connector must not
import a sibling.

The caller's own API key arrives as a header on every call and goes to Google
in the `X-Goog-Api-Key` header. Google also accepts it as a `?key=` URL
parameter, which is deliberately not used: an HTTP client logs the URL it
requests, and a key in it would reach the logs.
"""

import base64
import binascii
import re
from typing import Any

import httpx

from magone_mcp_core.redact import upstream_error

ANNOTATE_URL = "https://vision.googleapis.com/v1/images:annotate"
TIMEOUT = 60.0
# Vision limits a request to 20 MB; the base64 text is a third larger than the
# image it carries, so the decoded image is capped well under that.
MAX_IMAGE_BYTES = 10_000_000
MAX_URI_CHARS = 2048
_DATA_URI = re.compile(r"^data:[^;,]*;base64,", re.IGNORECASE)
_LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")


def api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("google_vision_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Google Cloud Vision API key. Send it as the X-Google-Vision-Api-Key header "
            "(create one under APIs & Services > Credentials, with the Cloud Vision API enabled)."
        )
    return key


def build_image(image_base64: str | None, image_uri: str | None) -> dict[str, Any]:
    """The `image` object of a Vision request, from exactly one of the two inputs."""
    has_b64 = bool((image_base64 or "").strip())
    has_uri = bool((image_uri or "").strip())
    if has_b64 == has_uri:
        raise ValueError("Give exactly one of image_base64 or image_uri.")
    if has_b64:
        text = _DATA_URI.sub("", (image_base64 or "").strip())
        text = "".join(text.split())  # drop MIME-style line wrapping
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("image_base64 is not valid base64.") from exc
        if not data:
            raise ValueError("image_base64 is empty.")
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError(
                f"The image is {len(data):,} bytes; the limit is {MAX_IMAGE_BYTES // 1_000_000} MB."
            )
        return {"content": text}
    uri = (image_uri or "").strip()
    if len(uri) > MAX_URI_CHARS or any(ch.isspace() or ord(ch) < 32 for ch in uri):
        raise ValueError("image_uri is not a valid URL.")
    # Google fetches the URL, not this server. Only the schemes Vision documents.
    if not uri.lower().startswith(("https://", "http://", "gs://")):
        raise ValueError("image_uri must start with https://, http:// or gs://.")
    return {"source": {"imageUri": uri}}


def language_context(language_hints: list[str] | None) -> dict[str, Any] | None:
    hints = [h.strip() for h in (language_hints or []) if (h or "").strip()]
    if len(hints) > 10:
        raise ValueError("At most 10 language_hints.")
    for hint in hints:
        if not _LANGUAGE.match(hint):
            raise ValueError(f"language_hints entry {hint!r} is not a language code like 'en'.")
    return {"languageHints": hints} if hints else None


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("status") or response.text)
        if isinstance(error, str):
            return error
    return response.text


def _safe(text: str, key: str) -> str:
    """Error text with the caller's own key removed, then the shared scrubber."""
    return upstream_error(text.replace(key, "[redacted]"))


async def annotate(
    credentials: dict | None,
    image: dict[str, Any],
    feature: str,
    *,
    max_results: int | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one Vision feature on one image and return Google's single response."""
    key = api_key(credentials)
    feature_spec: dict[str, Any] = {"type": feature}
    if max_results is not None:
        feature_spec["maxResults"] = max_results
    request: dict[str, Any] = {"image": image, "features": [feature_spec]}
    if context:
        request["imageContext"] = context
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                ANNOTATE_URL,
                headers={"X-Goog-Api-Key": key},
                json={"requests": [request]},
            )
    except httpx.TimeoutException as exc:
        raise ValueError("Google Cloud Vision timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Google Cloud Vision. Try again.") from exc
    if response.status_code == 429:
        raise ValueError("Google Cloud Vision is rate limiting this key. Try again shortly.")
    if response.is_error:
        hint = ""
        if response.status_code in (400, 403):
            hint = (
                " Check that the Cloud Vision API is enabled and billing is on for the "
                "key's project, and that the key is not restricted away from it."
            )
        raise ValueError(
            f"Google Cloud Vision answered {response.status_code}: "
            f"{_safe(_message(response), key)}.{hint}"
        )
    try:
        body = response.json()
        first = body["responses"][0]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError("Google Cloud Vision returned a response with no result.") from exc
    if not isinstance(first, dict):
        raise ValueError("Google Cloud Vision returned a response with no result.")
    error = first.get("error")
    if isinstance(error, dict) and (error.get("message") or error.get("code")):
        raise ValueError(
            "Google Cloud Vision could not analyse the image: "
            f"{_safe(str(error.get('message') or error.get('code')), key)}"
        )
    return first
