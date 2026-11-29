"""Explicit operator smoke checks for local Compose model services.

Readiness is not inference, and a response is not a quality or provenance claim.
No cloud fallback, redirects, environment proxy, automatic retry or user media.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import time

import httpx
from PIL import Image

from app.image_provider import MAX_IMAGE_RESPONSE_BYTES
from app.local_model_provider import (
    ModelCallError,
    _decode_image_reply,
    _request,
    edit_image,
    inspect_image,
    verify_model,
)

SERVICES = {
    "generate": (8091, "OMNI_GENERATION_MODEL", "Qwen/Qwen-Image"),
    "edit": (8092, "OMNI_EDIT_MODEL", "Qwen/Qwen-Image-Edit-2511"),
    "vision": (8093, "VISION_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct"),
}


SmokeError = ModelCallError


def _sample_png():
    buffer = io.BytesIO()
    Image.new("RGB", (512, 512), "red").save(buffer, format="PNG")
    return buffer.getvalue()


def check_service(client, service, model, *, infer=False):
    port, _, _ = SERVICES[service]
    base = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    verify_model(client, base, model)
    result = {"service": service, "model": model, "status": "READY"}
    if infer:
        if service == "vision":
            inspect_image(
                client,
                model,
                _sample_png(),
                "Describe the dominant color of this image.",
                max_tokens=64,
            )
        else:
            if service == "edit":
                image = edit_image(client, model, _sample_png(), "Change the red square to blue.")
            else:
                payload = {
                    "model": model,
                    "prompt": "Create a simple blue gradient background, no text.",
                    "size": "512x512",
                    "n": 1,
                    "response_format": "b64_json",
                }
                reply = _request(
                    client,
                    "POST",
                    base + "/v1/images/generations",
                    limit=MAX_IMAGE_RESPONSE_BYTES,
                    json=payload,
                )
                image = _decode_image_reply(reply)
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
