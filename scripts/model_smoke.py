"""Explicit operator smoke checks for local Compose model services.

Readiness is not inference, and a response is not a quality or provenance claim.
No cloud fallback, redirects, environment proxy, automatic retry or user media.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import time

import httpx
from PIL import Image

from app.image_provider import (
    MAX_IMAGE_RESPONSE_BYTES,
    ImageProviderError,
    _decode_inline_image,
    _open_image,
)

SERVICES = {
    "generate": (8091, "OMNI_GENERATION_MODEL", "Qwen/Qwen-Image"),
    "edit": (8092, "OMNI_EDIT_MODEL", "Qwen/Qwen-Image-Edit-2511"),
    "vision": (8093, "VISION_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct"),
}


class SmokeError(RuntimeError):
    pass


def _request(client, method, url, *, limit=65536, expect_json=True, **kwargs):
    try:
        with client.stream(method, url, **kwargs) as response:
            if response.status_code != 200:
                raise SmokeError(f"HTTP {response.status_code}")
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > limit:
                    raise SmokeError("response exceeds limit")
                data.extend(chunk)
        if not expect_json:
            return None
        parsed = json.loads(data)
        if not isinstance(parsed, dict):
            raise SmokeError("invalid JSON envelope")
        return parsed
    except (httpx.HTTPError, ValueError, RecursionError) as exc:
        raise SmokeError("local service request failed") from exc


def _sample_png():
    buffer = io.BytesIO()
    Image.new("RGB", (512, 512), "red").save(buffer, format="PNG")
    return buffer.getvalue()


def check_service(client, service, model, *, infer=False):
    port, _, _ = SERVICES[service]
    base = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    _request(client, "GET", base + "/health", expect_json=False)
    listing = _request(client, "GET", base + "/v1/models")
    rows = listing.get("data")
    if (
        not isinstance(rows, list)
        or sum(isinstance(row, dict) and row.get("id") == model for row in rows) != 1
    ):
        raise SmokeError("expected model not uniquely listed")
    result = {"service": service, "model": model, "status": "READY"}
    if infer:
        if service == "vision":
            encoded = base64.b64encode(_sample_png()).decode("ascii")
            payload = {
                "model": model,
                "max_tokens": 64,
                "temperature": 0,
                "stream": False,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe the dominant color of this image."},
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/png;base64," + encoded},
                            },
                        ],
                    }
                ],
            }
            reply = _request(client, "POST", base + "/v1/chat/completions", json=payload)
            choices = reply.get("choices")
            if reply.get("model") != model or not isinstance(choices, list) or len(choices) != 1:
                raise SmokeError("invalid vision response")
            choice = choices[0]
            message = choice.get("message") if isinstance(choice, dict) else None
            if (
                not isinstance(message, dict)
                or message.get("role") != "assistant"
                or not isinstance(message.get("content"), str)
                or not message["content"].strip()
                or choice.get("finish_reason") != "stop"
            ):
                raise SmokeError("incomplete vision response")
        else:
            payload = {
                "model": model,
                "prompt": "Create a simple blue gradient background, no text.",
                "size": "512x512",
                "n": 1,
                "response_format": "b64_json",
            }
            if service == "edit":
                payload["prompt"] = "Change the red square to blue."
                reply = _request(
                    client,
                    "POST",
                    base + "/v1/images/edits",
                    limit=MAX_IMAGE_RESPONSE_BYTES,
                    data={k: str(v) for k, v in payload.items()},
                    files={"image": ("sample.png", _sample_png(), "image/png")},
                )
            else:
                reply = _request(
                    client,
                    "POST",
                    base + "/v1/images/generations",
                    limit=MAX_IMAGE_RESPONSE_BYTES,
                    json=payload,
                )
            items = reply.get("data")
            if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
                raise SmokeError("invalid image envelope")
            try:
                image = _open_image(_decode_inline_image(items[0].get("b64_json")))
            except ImageProviderError as exc:
                raise SmokeError("invalid inline image") from exc
            result["image_size"] = list(image.size)
        result["status"] = "INFERENCE_RESPONSE_VALIDATED"
    result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    result["quality_verified"] = False
    result["model_execution_attested"] = False
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("services", nargs="+", choices=list(SERVICES))
    parser.add_argument(
        "--infer", action="store_true", help="explicitly run one synthetic inference"
    )
    args = parser.parse_args()
    failed = False
    with httpx.Client(
        trust_env=False, follow_redirects=False, timeout=httpx.Timeout(300, connect=5)
    ) as client:
        for service in dict.fromkeys(args.services):
            _, env, default = SERVICES[service]
            model = os.getenv(env, default)
            try:
                result = check_service(client, service, model, infer=args.infer)
            except SmokeError as exc:
                failed = True
                result = {"service": service, "status": "FAILED", "reason": str(exc)}
            print(json.dumps(result, ensure_ascii=False), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
