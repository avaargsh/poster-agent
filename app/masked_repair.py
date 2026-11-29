"""Reusable candidate-only masked repair; no design mutations or release authority."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO

import httpx
from PIL import Image

from app.local_model_provider import EDIT_BASE, _normalize_png, edit_image, verify_model
from app.mask_composite import MaskError, compose_masked_candidate, read_binary_mask


@dataclass(frozen=True)
class MaskedRepairResult:
    image: Image.Image
    source_sha256: str
    mask_sha256: str
    editable_pixels: int


def execute_masked_repair(
    client: httpx.Client,
    model: str,
    source: bytes,
    mask_blob: bytes,
    prompt: str,
    *,
    size: str | None = None,
) -> MaskedRepairResult:
    """Validate geometry before I/O, then return a new protected RGB candidate.

    Model identity is a local service assertion, not weight attestation.
    Caller owns operation admission, persistence, approval and retry policy.
    """
    normalized = _normalize_png(source)
    with Image.open(BytesIO(normalized)) as raster:
        source_rgb = raster.copy()
    if source_rgb.size not in {(512, 512), (1024, 1024)}:
        raise MaskError("masked repair requires a supported square source size")
    mask = read_binary_mask(mask_blob, source_rgb.size)
    actual_size = f"{source_rgb.width}x{source_rgb.height}"
    if size is not None and size != actual_size:
        raise MaskError("masked repair source does not match requested output size")
    verify_model(client, EDIT_BASE, model)
    candidate = edit_image(client, model, source, prompt, size=actual_size)
    image = compose_masked_candidate(source_rgb, candidate, mask)
    return MaskedRepairResult(
        image=image,
        source_sha256=hashlib.sha256(source).hexdigest(),
        mask_sha256=hashlib.sha256(mask_blob).hexdigest(),
        editable_pixels=mask.histogram()[255],
    )
