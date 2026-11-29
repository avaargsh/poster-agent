"""Masked repair execution contract with a simulated model."""

import base64
import hashlib
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.masked_repair import execute_masked_repair


def png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def inputs():
    source = png(Image.new("RGB", (512, 512), "red"))
    mask = Image.new("L", (512, 512), 0)
    mask.paste(255, (0, 0, 256, 512))
    return source, png(mask)


def test_masked_repair_binds_inputs_and_preserves_protected_pixels():
    source, mask = inputs()
    candidate = png(Image.new("RGB", (512, 512), "blue"))
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "model"}]})
        return httpx.Response(
            200, json={"data": [{"b64_json": base64.b64encode(candidate).decode()}]}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = execute_masked_repair(client, "model", source, mask, "Change background")
    assert paths == ["/health", "/v1/models", "/v1/images/edits"]
    assert result.image.getpixel((0, 0)) == (0, 0, 255)
    assert result.image.getpixel((511, 511)) == (255, 0, 0)
    assert result.source_sha256 == hashlib.sha256(source).hexdigest()
    assert result.mask_sha256 == hashlib.sha256(mask).hexdigest()
    assert result.editable_pixels == 256 * 512


def test_invalid_mask_blocks_all_model_requests():
    source, _ = inputs()

    def handler(request):
        pytest.fail("invalid mask must not reach the service")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError):
            execute_masked_repair(client, "model", source, b"invalid", "Change background")


def test_output_size_mismatch_blocks_model_requests():
    source, mask = inputs()

    def handler(request):
        pytest.fail("invalid geometry must not reach the service")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError):
            execute_masked_repair(
                client, "model", source, mask, "Change background", size="1024x1024"
            )


def test_model_candidate_wrong_geometry_is_rejected():
    source, mask = inputs()
    candidate = png(Image.new("RGB", (256, 256), "blue"))

    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "model"}]})
        return httpx.Response(
            200, json={"data": [{"b64_json": base64.b64encode(candidate).decode()}]}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError):
            execute_masked_repair(client, "model", source, mask, "Change background")
