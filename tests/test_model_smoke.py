"""Model smoke tests use synthetic local responses; never require GPU."""

import base64
import io
import json

import httpx
import pytest
from PIL import Image

from scripts.model_smoke import SmokeError, check_service


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.parametrize("service,port", [("generate", 8091), ("edit", 8092), ("vision", 8093)])
def test_explicit_inference_contract(service, port):
    def handler(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.port == port
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        if service == "edit":
            assert request.url.path == "/v1/images/edits"
            assert "multipart/form-data" in request.headers["content-type"]
            assert b"image" in request.content
        elif service == "generate":
            assert request.url.path == "/v1/images/generations"
            assert json.loads(request.content)["response_format"] == "b64_json"
        else:
            assert request.url.path == "/v1/chat/completions"
            body = json.loads(request.content)
            assert body["messages"][0]["content"][1]["image_url"]["url"].startswith(
                "data:image/png;base64,"
            )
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
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png()).decode()}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = check_service(client, service, "test-model", infer=True)
    assert result["status"] == "INFERENCE_RESPONSE_VALIDATED"


def test_default_probe_does_not_infer():
    def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": [{"id": "test-model"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert check_service(client, "generate", "test-model")["status"] == "READY"


def test_model_mismatch_blocks_inference():
    def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": [{"id": "wrong"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SmokeError):
            check_service(client, "generate", "test-model", infer=True)


def test_rejects_url_only_image():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(200, json={"data": [{"url": "http://127.0.0.1/private"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SmokeError):
            check_service(client, "edit", "test-model", infer=True)
