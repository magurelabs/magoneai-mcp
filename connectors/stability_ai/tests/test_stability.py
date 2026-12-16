"""No credentials and no network: Stability is an httpx.MockTransport."""

import base64
import importlib
import json

import httpx
import pytest

server_module = importlib.import_module("connectors.stability_ai.server")
generate_image = server_module.generate_image
remove_background = server_module.remove_background
upscale_image = server_module.upscale_image

KEY = {"stability_api_key": "sk-test-key-1234567890"}
PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"
PNG_B64 = base64.b64encode(PNG).decode()


@pytest.fixture
def vendor(monkeypatch):
    """Record every request; answer like Stability does with Accept: application/json."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        sent = request.headers.get("Authorization", "")
        if sent != "Bearer sk-test-key-1234567890":
            # Vendors often echo the credential that failed. It must not survive.
            return httpx.Response(403, json={"errors": [f"invalid credential {sent}"]})
        return httpx.Response(
            200,
            json={"image": PNG_B64, "seed": 42, "finish_reason": "SUCCESS"},
        )

    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(server_module.httpx, "AsyncClient", client)
    return seen


def _form(request: httpx.Request) -> str:
    return request.content.decode("latin-1")


async def test_generate_image_sends_the_prompt_to_the_chosen_model(vendor):
    result = await generate_image(
        credentials=KEY, prompt="a red fox", model="ultra", aspect_ratio="16:9", seed=7
    )
    request = vendor[0]
    assert request.url.path == "/v2beta/stable-image/generate/ultra"
    assert request.headers["Accept"] == "application/json"
    form = _form(request)
    assert "a red fox" in form and "16:9" in form
    assert result["seed"] == 42
    assert result["content_type"] == "image/png"
    assert result["size_bytes"] == len(PNG)
    assert result["filename"] == "a-red-fox.png"
    assert result["_mcp_content"]["type"] == "image"
    assert base64.b64decode(result["_mcp_content"]["data"]) == PNG


async def test_generate_image_defaults_to_core(vendor):
    await generate_image(credentials=KEY, prompt="a tree")
    assert vendor[0].url.path == "/v2beta/stable-image/generate/core"


async def test_the_image_bytes_are_not_in_the_metadata(vendor):
    result = await generate_image(credentials=KEY, prompt="a tree")
    metadata = {k: v for k, v in result.items() if k != "_mcp_content"}
    assert PNG_B64 not in json.dumps(metadata)


async def test_a_vendor_refusal_is_an_error_without_the_key(vendor):
    result = await generate_image(
        credentials={"stability_api_key": "sk-wrong-key-abcdef123456"}, prompt="a tree"
    )
    assert result["error"].startswith("Stability AI answered 403")
    assert "sk-wrong-key-abcdef123456" not in result["error"]


async def test_a_missing_key_says_which_header_to_send():
    with pytest.raises(ValueError, match="X-Stability-Api-Key"):
        await generate_image(credentials={}, prompt="a tree")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"prompt": "   "},
        {"prompt": "x", "model": "sd3"},
        {"prompt": "x", "aspect_ratio": "7:3"},
        {"prompt": "x", "style_preset": "nope"},
        {"prompt": "x", "output_format": "gif"},
    ],
)
async def test_bad_arguments_are_refused_before_any_request(vendor, kwargs):
    with pytest.raises(ValueError):
        await generate_image(credentials=KEY, **kwargs)
    assert vendor == []


async def test_content_filtered_images_carry_a_warning(monkeypatch):
    def handler(request):
        return httpx.Response(
            200, json={"image": PNG_B64, "seed": 1, "finish_reason": "CONTENT_FILTERED"}
        )

    real = httpx.AsyncClient
    monkeypatch.setattr(
        server_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    result = await generate_image(credentials=KEY, prompt="a tree")
    assert "blurred" in result["warning"]


async def test_a_200_without_an_image_is_reported(monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        server_module.httpx,
        "AsyncClient",
        lambda **kw: real(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})), **kw
        ),
    )
    result = await generate_image(credentials=KEY, prompt="a tree")
    assert "no image" in result["error"]


async def test_remove_background_uploads_the_decoded_image(vendor):
    result = await remove_background(credentials=KEY, image_base64=PNG_B64)
    request = vendor[0]
    assert request.url.path == "/v2beta/stable-image/edit/remove-background"
    assert PNG in request.content
    assert result["filename"] == "background-removed.png"


async def test_upscale_accepts_a_data_uri_and_wrapped_base64(vendor):
    wrapped = "data:image/png;base64," + PNG_B64[:10] + "\n" + PNG_B64[10:]
    result = await upscale_image(credentials=KEY, image_base64=wrapped, output_format="webp")
    assert vendor[0].url.path == "/v2beta/stable-image/upscale/fast"
    assert PNG in vendor[0].content
    assert result["content_type"] == "image/webp"


async def test_bad_or_oversized_images_are_refused_before_any_request(vendor, monkeypatch):
    with pytest.raises(ValueError, match="base64"):
        await upscale_image(credentials=KEY, image_base64="not base64 !!!")
    with pytest.raises(ValueError, match="required"):
        await remove_background(credentials=KEY, image_base64="")
    monkeypatch.setattr(server_module, "MAX_INPUT_IMAGE_BYTES", 4)
    with pytest.raises(ValueError, match="at most"):
        await upscale_image(credentials=KEY, image_base64=PNG_B64)
    assert vendor == []


async def test_remove_background_only_offers_formats_that_keep_transparency(vendor):
    with pytest.raises(ValueError, match="png"):
        await remove_background(credentials=KEY, image_base64=PNG_B64, output_format="jpeg")


async def test_the_tools_are_registered_with_described_properties():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {"generate_image", "remove_background", "upscale_image"}
    for tool in tools.values():
        props = tool.input_schema["properties"]
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values())
