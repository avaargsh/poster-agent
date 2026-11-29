"""Local model adapter contracts without GPU or model download."""

import base64
import io
import json

import httpx
import pytest
from PIL import Image

from app.local_model_provider import ModelCallError, edit_image, inspect_image


def sample_png():
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), "red").save(buffer, format="PNG")
    return buffer.getvalue()


def test_edit_rejects_url_only_result():
    def handler(request):
        assert str(request.url) == "http://127.0.0.1:8092/v1/images/edits"
        assert request.headers["content-type"].startswith("multipart/form-data")
        return httpx.Response(200, json={"data": [{"url": "http://127.0.0.1/private"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ModelCallError):
            edit_image(client, "test-model", sample_png(), "Change the background")


def test_vision_uses_inline_image_and_requires_complete_response():
    def handler(request):
        assert str(request.url) == "http://127.0.0.1:8093/v1/chat/completions"
        body = json.loads(request.content)
        assert body["messages"][-1]["content"][1]["image_url"]["url"].startswith(
            "data:image/png;base64,"
        )
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": "red"},
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ModelCallError):
            inspect_image(client, "test-model", sample_png(), "Describe this image")


def test_invalid_image_is_rejected_before_network():
    def handler(request):
        pytest.fail("invalid input must not reach model")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ModelCallError):
            edit_image(client, "test-model", b"not an image", "Change the background")


def test_edit_returns_decoded_candidate():
    def handler(request):
        return httpx.Response(
            200, json={"data": [{"b64_json": base64.b64encode(sample_png()).decode("ascii")}]}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = edit_image(client, "test-model", sample_png(), "Improve lighting")
    assert result.size == (16, 16)
    assert result.getpixel((0, 0)) == (255, 0, 0)


def test_vision_returns_complete_assistant_text():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "A red square"},
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert inspect_image(client, "test-model", sample_png(), "Describe it") == "A red square"
