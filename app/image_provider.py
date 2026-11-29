"""Qwen 图像生成功能：只生成背景，不生成价格或 Logo。"""

from __future__ import annotations

import base64
import binascii
import io
import json
import os
import warnings
from urllib.parse import urlparse

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_GENERATED_IMAGE_BYTES = 14 * 1024 * 1024
# Bound the HTTP body *before* JSON parsing allocates decoded Base64 strings.
# Base64 expansion plus 1 MiB for response metadata and other JSON fields.
MAX_IMAGE_RESPONSE_BYTES = 4 * ((MAX_GENERATED_IMAGE_BYTES + 2) // 3) + 1024 * 1024


class ImageProviderError(RuntimeError):
    pass


def _allowed_provider_url(url: str) -> bool:
    p = urlparse(url)
    host = p.hostname or ""
    return p.scheme == "https" and (host == "aliyuncs.com" or host.endswith(".aliyuncs.com"))


def make_prompt(style: str) -> str:
    return (
        "Square luxury ecommerce promotional visual BACKGROUND ONLY. "
        "No text, no numbers, no logos, no product, no typography, no people. "
        "Clear negative space and soft lighting, pleasant gradient, premium polished look. "
        "Avoid busy details. Visual mood: " + style
    )


# Adapted from linbei0/EcomGen (MIT), packages/providers/src/openai-compatible.ts:
# read image signatures rather than trusting response MIME metadata.
# See THIRD_PARTY_NOTICES.md for upstream source and license.
def _image_format(blob: bytes) -> str | None:
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if blob.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "WEBP"
    return None


def _decode_inline_image(encoded: object) -> bytes:
    # Bound Base64 length before allocating decoded bytes.
    if not isinstance(encoded, str) or not encoded:
        raise ImageProviderError("模型响应包含无效的 Base64 图片")
    if len(encoded) > 4 * ((MAX_GENERATED_IMAGE_BYTES + 2) // 3) + 4:
        raise ImageProviderError("模型返回图片过大")
    try:
        blob = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageProviderError("模型响应包含无效的 Base64 图片") from exc
    if len(blob) > MAX_GENERATED_IMAGE_BYTES:
        raise ImageProviderError("模型返回图片过大")
    return blob


def _open_image(blob: bytes) -> Image.Image:
    if len(blob) > MAX_GENERATED_IMAGE_BYTES:
        raise ImageProviderError("模型返回图片过大")
    if _image_format(blob) is None:
        raise ImageProviderError("模型返回的图片格式不受支持")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(blob)) as image:
                if image.format not in {"PNG", "JPEG", "WEBP"}:
                    raise ImageProviderError("模型返回的图片格式不受支持")
                width, height = image.size
                if width > 8192 or height > 8192 or width * height > 16_000_000:
                    raise ImageProviderError("模型返回图片像素或边长超限")
                image.load()
                return ImageOps.exif_transpose(image).convert("RGB")
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as exc:
        raise ImageProviderError("模型返回的图片无法安全解码") from exc


async def generate_ai_background(style: str) -> Image.Image:
    provider = os.getenv("POSTER_IMAGE_PROVIDER", "dashscope")
    if provider == "vllm_omni":
        endpoint = os.getenv(
            "POSTER_OMNI_IMAGE_ENDPOINT", "http://127.0.0.1:8091/v1/images/generations"
        )
        model = os.getenv("POSTER_OMNI_IMAGE_MODEL", "Qwen/Qwen-Image")
        try:
            parsed = urlparse(endpoint)
            valid = (
                parsed.scheme == "http"
                and parsed.hostname == "127.0.0.1"
                and parsed.port is not None
                and 1 <= parsed.port <= 65535
                and parsed.path == "/v1/images/generations"
                and not any((parsed.params, parsed.query, parsed.fragment))
                and parsed.username is None
                and parsed.password is None
            )
        except ValueError:
            valid = False
        if not valid or not model:
            raise ImageProviderError("Omni 仅支持显式配置的本机回环图像生成接口")
        headers = {"Content-Type": "application/json"}
    elif provider == "dashscope":
        key = os.getenv("DASHSCOPE_API_KEY", "")
        endpoint = os.getenv("QWEN_IMAGE_ENDPOINT", "")
        model = os.getenv("QWEN_IMAGE_MODEL", "qwen-image-3.0")
        if not key or not endpoint:
            raise ImageProviderError(
                "AI 模式需要 DASHSCOPE_API_KEY 和 QWEN_IMAGE_ENDPOINT，参见 README"
            )
        if not _allowed_provider_url(endpoint) or not endpoint.endswith("/images/generations"):
            raise ImageProviderError(
                "QWEN_IMAGE_ENDPOINT 必须是阿里云 HTTPS compatible-mode /images/generations 地址"
            )
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    else:
        raise ImageProviderError("不支持的 POSTER_IMAGE_PROVIDER")
    payload = {"model": model, "prompt": make_prompt(style), "size": "1024x1024", "n": 1}
    if provider == "vllm_omni":
        payload["response_format"] = "b64_json"
    timeout = httpx.Timeout(300.0, connect=20.0)
    try:
        client_options = {"trust_env": False} if provider == "vllm_omni" else {}
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, **client_options
        ) as client:
            # AsyncClient.post() eagerly buffers the whole response. Stream the
            # potentially Base64-backed JSON and enforce the limit first.
            async with client.stream("POST", endpoint, json=payload, headers=headers) as response:
                response.raise_for_status()
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_IMAGE_RESPONSE_BYTES:
                        raise ImageProviderError("模型响应内容过大")
                    chunks.append(chunk)
                data = json.loads(b"".join(chunks))
            items = data.get("data") if isinstance(data, dict) else None
            if not isinstance(items, list) or not items or not isinstance(items[0], dict):
                raise ImageProviderError("模型响应没有有效的图片数据")
            result = items[0]
            # If Base64 is supplied but malformed, never fall back to a URL:
            # an ambiguous payload must not silently change its trusted source.
            if "b64_json" in result:
                blob = _decode_inline_image(result["b64_json"])
            elif provider == "vllm_omni":
                raise ImageProviderError("Omni 必须返回内联 Base64 图片")
            else:
                img_url = result.get("url")
                if not isinstance(img_url, str) or not _allowed_provider_url(img_url):
                    raise ImageProviderError("模型响应图片 URL 不在允许的阿里云域名范围内")
                async with client.stream("GET", img_url) as img_response:
                    img_response.raise_for_status()
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in img_response.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_GENERATED_IMAGE_BYTES:
                            raise ImageProviderError("模型返回图片过大")
                        chunks.append(chunk)
                blob = b"".join(chunks)
            return _open_image(blob)
    except ImageProviderError:
        raise
    except (
        httpx.HTTPError,
        KeyError,
        IndexError,
        ValueError,
        UnidentifiedImageError,
        OSError,
    ) as exc:
        if provider == "vllm_omni":
            raise ImageProviderError("调用本机 Omni 图像服务失败，请检查服务状态") from exc
        # 不回显完整异常、带签名的图片 URL 或 API 密钥
        raise ImageProviderError(
            "调用图像模型失败，请检查 API Key、Workspace 区域、模型名称和网络连接"
        ) from exc
