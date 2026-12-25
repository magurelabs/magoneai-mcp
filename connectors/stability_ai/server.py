"""The stability-ai connector: generate, upscale and edit images with Stability AI.

3 tools, 0 of them proposed read-only. Each one sends the caller's own
Stability API key to the Stability AI REST API (`/v2beta/stable-image/...`)
and returns the resulting image to the caller.

## What comes back

A connector has no storage of its own, so the image comes back the standard MCP
way, as in the `image_generation` connector:

- an MCP `image` content block (`data` is base64, `mimeType` is the image type),
  which any MCP client can render or save; and
- structured output with the metadata only: `filename`, `content_type`,
  `size_bytes`, `seed`, `finish_reason`. The bytes never travel in the JSON.

## Credentials

One header, per call: `X-Stability-Api-Key`, read as
`credentials["stability_api_key"]`. Create a key at
https://platform.stability.ai/account/keys. Every call spends the caller's
Stability credits.

## Input images

`remove_background` and `upscale_image` take an image as base64 text
(`image_base64`), because a connector cannot assume the host shares a file
system with it. A `data:` URI prefix and MIME line wrapping are accepted.
"""

import base64
import binascii
import re
from typing import Annotated, Any

import httpx
import structlog
from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer
from magone_mcp_core.redact import upstream_error

SERVER_NAME = "stability-ai"
SERVER_VERSION = "0.1.0"

logger = structlog.get_logger(f"mcp.{SERVER_NAME}")

API_BASE = "https://api.stability.ai"

# Stability limits the whole request body to 10 MiB, and the base64 text decodes
# to fewer bytes than the multipart request that carries them, so the decoded
# image is capped a little under that (decimal 10 MB leaves room for the form).
MAX_INPUT_IMAGE_BYTES = 10_000_000
# Stability's documented limit for a prompt or a negative prompt.
MAX_PROMPT_CHARS = 10_000
# A generated image is a few MB; this only stops a runaway response from being
# base64-encoded into the result.
MAX_OUTPUT_IMAGE_BYTES = 30 * 1024 * 1024

MIME_BY_FORMAT = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}
_DATA_URI = re.compile(r"^data:[^;,]*;base64,", re.IGNORECASE)

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description="Generate, upscale and edit images with Stability AI.",
)


def _api_key(credentials: dict | None) -> str:
    key = ((credentials or {}).get("stability_api_key") or "").strip()
    if not key:
        # A ValueError's message reaches the caller, scrubbed and capped.
        raise ValueError(
            "No Stability API key. Send it as the X-Stability-Api-Key header "
            "(create one at https://platform.stability.ai/account/keys)."
        )
    return key


def _decode_image(value: str | None) -> bytes:
    """The bytes of a base64 image argument, or a ValueError the caller can act on."""
    text = _DATA_URI.sub("", (value or "").strip())
    text = "".join(text.split())  # drop MIME-style line wrapping
    if not text:
        raise ValueError("image_base64 is required: the image as base64 text.")
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("image_base64 is not valid base64.") from exc
    if len(data) > MAX_INPUT_IMAGE_BYTES:
        raise ValueError(
            f"The input image is {len(data):,} bytes; Stability accepts at most "
            f"{MAX_INPUT_IMAGE_BYTES // 1_000_000} MB."
        )
    return data


def _clean_prompt(prompt: str | None) -> str:
    cleaned = (prompt or "").strip()
    if not cleaned:
        raise ValueError("prompt is required.")
    if len(cleaned) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"prompt is {len(cleaned):,} characters; the limit is {MAX_PROMPT_CHARS:,}."
        )
    return cleaned


def _extension(output_format: str) -> str:
    return "jpg" if output_format == "jpeg" else output_format


async def _post_image(
    credentials: dict | None,
    path: str,
    fields: dict[str, str],
    image: bytes | None,
    output_format: str,
    filename_stem: str,
) -> dict[str, Any]:
    """POST a multipart request and turn Stability's JSON answer into a tool result."""
    headers = {
        "Authorization": f"Bearer {_api_key(credentials)}",
        # JSON, so the seed and finish reason arrive with the image.
        "Accept": "application/json",
    }
    # Stability requires multipart even when there is no file; an empty part
    # satisfies it.
    files: dict[str, Any] = {"image": ("image", image)} if image is not None else {"none": ""}
    try:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=120.0) as client:
            response = await client.post(path, headers=headers, data=fields, files=files)
    except httpx.TimeoutException as exc:
        raise ValueError("Stability AI timed out. Try again.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not reach Stability AI. Try again.") from exc

    if response.is_error:
        # A refusal: `isError` is set and the model reads the reason.
        # upstream_error scrubs anything credential-shaped from the body.
        return {
            "error": (
                f"Stability AI answered {response.status_code}: {upstream_error(response.text)}"
            )
        }

    try:
        body = response.json()
        image_bytes = base64.b64decode(body["image"], validate=True)
    except (ValueError, KeyError, TypeError, binascii.Error):
        return {"error": "Stability AI answered 200 but the response held no image."}
    if len(image_bytes) > MAX_OUTPUT_IMAGE_BYTES:
        return {"error": f"The image ({len(image_bytes):,} bytes) exceeds the safe size limit."}

    content_type = MIME_BY_FORMAT.get(output_format, "image/png")
    result: dict[str, Any] = {
        "filename": f"{filename_stem}.{_extension(output_format)}",
        "content_type": content_type,
        "size_bytes": len(image_bytes),
        "seed": body.get("seed"),
        "finish_reason": body.get("finish_reason"),
        "_mcp_content": {
            "type": "image",
            "data": base64.b64encode(image_bytes).decode("ascii"),
            "mimeType": content_type,
        },
    }
    if body.get("finish_reason") == "CONTENT_FILTERED":
        result["warning"] = "Stability's content filter blurred this image."
    return result


def _slug(text: str, fallback: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", (text or fallback).lower())
    slug = re.sub(r"[\s_-]+", "-", slug).strip("-")
    return slug[:60] or fallback


_ASPECT_RATIOS = ("21:9", "16:9", "3:2", "5:4", "1:1", "4:5", "2:3", "9:16", "9:21")
_STYLES = (
    "enhance",
    "anime",
    "photographic",
    "digital-art",
    "comic-book",
    "fantasy-art",
    "line-art",
    "analog-film",
    "neon-punk",
    "isometric",
    "low-poly",
    "origami",
    "modeling-compound",
    "cinematic",
    "3d-model",
    "pixel-art",
    "tile-texture",
)


@server.tool(
    name="generate_image",
    description=(
        "Generate an image from a text description with Stability AI. `model` 'ultra' is "
        "the highest quality and 'core' is faster and cheaper. Returns the image as an MCP "
        "image content block, with its metadata (filename, content_type, size_bytes, seed, "
        "finish_reason) as structured output. Spends the caller's Stability credits."
    ),
    # Reviewed: nothing is stored on the account, but every call spends the
    # caller's paid credits. Marked as a write so MCP_READ_ONLY=1 refuses it,
    # which is the safe side of a wrong hint. Open world because the result
    # depends on an external model.
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
    credential_headers=["X-Stability-Api-Key"],
    permission_group="generate_images",
)
async def generate_image(
    credentials: dict,
    prompt: Annotated[
        str,
        Field(
            description=(
                "What to draw, up to 10,000 characters, "
                "e.g. 'a watercolor painting of a lighthouse at sunset'."
            )
        ),
    ],
    model: Annotated[
        str,
        Field(description="'ultra' for the highest quality, or 'core' for faster and cheaper."),
    ] = "core",
    negative_prompt: Annotated[
        str | None, Field(description="What the image must not contain.")
    ] = None,
    aspect_ratio: Annotated[
        str,
        Field(description="One of: " + ", ".join(_ASPECT_RATIOS) + "."),
    ] = "1:1",
    style_preset: Annotated[
        str | None,
        Field(description="Optional style. One of: " + ", ".join(_STYLES) + "."),
    ] = None,
    seed: Annotated[
        int | None,
        Field(
            description="Seed for repeatable results, 0 to 4294967294. Omit for random.",
            ge=0,
            le=4294967294,
        ),
    ] = None,
    output_format: Annotated[
        str, Field(description="Image format: 'png', 'jpeg' or 'webp'.")
    ] = "png",
) -> dict[str, Any]:
    """Generate one image."""
    if model not in ("ultra", "core"):
        raise ValueError("model must be 'ultra' or 'core'.")
    if aspect_ratio not in _ASPECT_RATIOS:
        raise ValueError(f"aspect_ratio must be one of: {', '.join(_ASPECT_RATIOS)}.")
    if style_preset is not None and style_preset not in _STYLES:
        raise ValueError(f"style_preset must be one of: {', '.join(_STYLES)}.")
    if output_format not in MIME_BY_FORMAT:
        raise ValueError("output_format must be 'png', 'jpeg' or 'webp'.")
    cleaned = _clean_prompt(prompt)

    fields: dict[str, str] = {
        "prompt": cleaned,
        "aspect_ratio": aspect_ratio,
        "output_format": output_format,
    }
    if negative_prompt:
        if len(negative_prompt) > MAX_PROMPT_CHARS:
            raise ValueError(
                f"negative_prompt is too long; the limit is {MAX_PROMPT_CHARS:,} characters."
            )
        fields["negative_prompt"] = negative_prompt
    if style_preset:
        fields["style_preset"] = style_preset
    if seed is not None:
        fields["seed"] = str(seed)
    return await _post_image(
        credentials,
        f"/v2beta/stable-image/generate/{model}",
        fields,
        None,
        output_format,
        _slug(cleaned, "image"),
    )


@server.tool(
    name="remove_background",
    description=(
        "Remove the background from an image with Stability AI, leaving the subject on a "
        "transparent background. Pass the image as base64 text: JPEG, PNG or WebP, up to 10 MB, "
        "at least 64 px on each side and at most 4,194,304 pixels in total. Returns a PNG or "
        "WebP image content block plus metadata. Spends the caller's Stability credits."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
    credential_headers=["X-Stability-Api-Key"],
    permission_group="edit_images",
)
async def remove_background(
    credentials: dict,
    image_base64: Annotated[
        str,
        Field(description="The image as base64 text (JPEG, PNG or WebP, max 10 MB)."),
    ],
    output_format: Annotated[
        str, Field(description="Image format: 'png' or 'webp'. Both keep transparency.")
    ] = "png",
) -> dict[str, Any]:
    """Cut the subject out of an image."""
    if output_format not in ("png", "webp"):
        raise ValueError("output_format must be 'png' or 'webp'.")
    image = _decode_image(image_base64)
    return await _post_image(
        credentials,
        "/v2beta/stable-image/edit/remove-background",
        {"output_format": output_format},
        image,
        output_format,
        "background-removed",
    )


@server.tool(
    name="upscale_image",
    description=(
        "Upscale an image with Stability AI's fast upscaler, which enlarges it about 4x in "
        "roughly a second. Pass the image as base64 text: JPEG, PNG or WebP, up to 10 MB, "
        "between 32 and 1,536 px on each side and at most 1,048,576 pixels in total. Returns the "
        "enlarged image as an image content block plus metadata. Spends the caller's Stability "
        "credits."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
    credential_headers=["X-Stability-Api-Key"],
    permission_group="edit_images",
)
async def upscale_image(
    credentials: dict,
    image_base64: Annotated[
        str,
        Field(description="The image as base64 text (JPEG, PNG or WebP, max 10 MB)."),
    ],
    output_format: Annotated[
        str, Field(description="Image format: 'png', 'jpeg' or 'webp'.")
    ] = "png",
) -> dict[str, Any]:
    """Enlarge an image."""
    if output_format not in MIME_BY_FORMAT:
        raise ValueError("output_format must be 'png', 'jpeg' or 'webp'.")
    image = _decode_image(image_base64)
    return await _post_image(
        credentials,
        "/v2beta/stable-image/upscale/fast",
        {"output_format": output_format},
        image,
        output_format,
        "upscaled",
    )
