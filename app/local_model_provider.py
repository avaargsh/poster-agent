"""Reusable, local-only vLLM model calls for explicit operator workflows.

No request-selected endpoints, remote media, retries, fallback or publication.
Callers own admission/idempotency; these functions do not modify a design.
"""

from __future__ import annotations

import base64
import io
import json

import httpx
from PIL import Image

from .image_provider import (
    MAX_IMAGE_RESPONSE_BYTES,
    ImageProviderError,
    _decode_inline_image,
    _open_image,
)

EDIT_BASE = "http://127.0.0.1:8092"
VISION_BASE = "http://127.0.0.1:8093"
MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_TEXT_RESPONSE_BYTES = 65536


class ModelCallError(RuntimeError):
    """Invalid input or unusable local model response; do not auto-retry."""


def local_client() -> httpx.Client:
    return httpx.Client(
        trust_env=False, follow_redirects=False, timeout=httpx.Timeout(300, connect=5)
    )


def _request(client, method, url, *, limit=65536, expect_json=True, **kwargs):
    try:
        with client.stream(method, url, **kwargs) as response:
            if response.status_code != 200:
                raise ModelCallError(f"HTTP {response.status_code}")
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > limit:
                    raise ModelCallError("response exceeds limit")
                data.extend(chunk)
        if not expect_json:
            return None
        parsed = json.loads(data)
        if not isinstance(parsed, dict):
            raise ModelCallError("invalid JSON envelope")
        return parsed
    except (httpx.HTTPError, ValueError, RecursionError):
        raise ModelCallError("local model request failed") from None


def verify_model(client: httpx.Client, base: str, model: str) -> None:
    if base not in {EDIT_BASE, VISION_BASE, "http://127.0.0.1:8091"}:
        raise ModelCallError("unsupported model service")
    _validate_text(model, 256)
    _request(client, "GET", base + "/health", expect_json=False)
    listing = _request(client, "GET", base + "/v1/models")
    rows = listing.get("data")
    if (
        not isinstance(rows, list)
        or sum(isinstance(row, dict) and row.get("id") == model for row in rows) != 1
    ):
        raise ModelCallError("expected model not uniquely listed")


def _validate_text(text: str, maximum: int) -> None:
    if not isinstance(text, str) or not text.strip() or len(text) > maximum:
        raise ModelCallError("invalid model or prompt")


def _normalize_png(blob: bytes) -> bytes:
    if not isinstance(blob, bytes) or not 0 < len(blob) <= MAX_INPUT_BYTES:
        raise ModelCallError("input image exceeds limit or is empty")
    try:
        image = _open_image(blob)
    except ImageProviderError:
        raise ModelCallError("invalid input image") from None
    if image.width > 2048 or image.height > 2048:
        raise ModelCallError("input image dimensions exceed 2048")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    if buffer.tell() > MAX_INPUT_BYTES:
        raise ModelCallError("normalized input image exceeds limit")
    return buffer.getvalue()


def _decode_image_reply(reply: dict) -> Image.Image:
    items = reply.get("data")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise ModelCallError("invalid image envelope")
    try:
        return _open_image(_decode_inline_image(items[0].get("b64_json")))
    except ImageProviderError:
        raise ModelCallError("invalid inline image") from None


def edit_image(
    client: httpx.Client, model: str, source: bytes, prompt: str, *, size: str = "512x512"
) -> Image.Image:
    """Return a candidate image only; no automatic edit or mask guarantee."""
    _validate_text(model, 256)
    _validate_text(prompt, 2000)
    if size not in {"512x512", "1024x1024"}:
        raise ModelCallError("unsupported image output size")
    png = _normalize_png(source)
    reply = _request(
        client,
        "POST",
        EDIT_BASE + "/v1/images/edits",
        limit=MAX_IMAGE_RESPONSE_BYTES,
        data={
            "model": model,
            "prompt": prompt,
            "size": size,
            "n": "1",
            "response_format": "b64_json",
        },
        files={"image": ("source.png", png, "image/png")},
    )
    return _decode_image_reply(reply)


def inspect_image(
    client: httpx.Client,
    model: str,
    source: bytes,
    prompt: str,
    *,
    system_prompt: str | None = None,
    max_tokens: int = 512,
) -> str:
    """Return complete assistant text, not trusted observations or approval."""
    _validate_text(model, 256)
    _validate_text(prompt, 2000)
    if type(max_tokens) is not int or not 1 <= max_tokens <= 512:
        raise ModelCallError("invalid output token limit")
    encoded = base64.b64encode(_normalize_png(source)).decode("ascii")
    messages = []
    if system_prompt is not None:
        _validate_text(system_prompt, 4000)
        messages.append({"role": "system", "content": system_prompt})
    messages.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
            ],
        }
    )
    reply = _request(
        client,
        "POST",
        VISION_BASE + "/v1/chat/completions",
        limit=MAX_TEXT_RESPONSE_BYTES,
        json={
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "stream": False,
            "messages": messages,
        },
    )
    choices = reply.get("choices")
    if reply.get("model") != model or not isinstance(choices, list) or len(choices) != 1:
        raise ModelCallError("invalid vision response")
    choice = choices[0]
    message = choice.get("message") if isinstance(choice, dict) else None
    if (
        not isinstance(message, dict)
        or message.get("role") != "assistant"
        or not isinstance(message.get("content"), str)
        or not message["content"].strip()
        or choice.get("finish_reason") != "stop"
    ):
        raise ModelCallError("incomplete vision response")
    return message["content"]
