import asyncio
import base64
import io

import httpx
import pytest
from PIL import Image

from app import image_provider


def test_omni_background_accepts_inline_png_without_cloud_key(monkeypatch):
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    payload = {"data": [{"b64_json": base64.b64encode(buf.getvalue()).decode()}]}
    monkeypatch.setenv("POSTER_IMAGE_PROVIDER", "vllm_omni")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    def respond(request):
        assert str(request.url) == "http://127.0.0.1:8091/v1/images/generations"
        assert "authorization" not in request.headers
        return httpx.Response(200, json=payload)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        image_provider.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs),
    )
    result = asyncio.run(image_provider.generate_ai_background("red"))
    assert result.getpixel((0, 0)) == (255, 0, 0)


def test_omni_rejects_non_loopback_endpoint(monkeypatch):
    monkeypatch.setenv("POSTER_IMAGE_PROVIDER", "vllm_omni")
    monkeypatch.setenv(
        "POSTER_OMNI_IMAGE_ENDPOINT", "http://192.168.0.5:8091/v1/images/generations"
    )
    with pytest.raises(image_provider.ImageProviderError):
        asyncio.run(image_provider.generate_ai_background("red"))
