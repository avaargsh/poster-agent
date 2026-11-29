"""Offline pixel-level comparison for an explicitly selected repair candidate."""

from __future__ import annotations

import hashlib
from io import BytesIO

from PIL import Image, ImageChops

from app.local_model_provider import _normalize_png
from app.mask_composite import MaskError, read_binary_mask


def _rgb(blob: bytes) -> Image.Image:
    with Image.open(BytesIO(_normalize_png(blob))) as image:
        return image.copy()


def recheck_candidate(source: bytes, candidate: bytes, mask_blob: bytes) -> dict:
    """Compare normalized RGB pixels, not visual quality or semantic fidelity."""
    original = _rgb(source)
    repaired = _rgb(candidate)
    if original.size != repaired.size:
        raise MaskError("source and candidate geometry must match")
    mask = read_binary_mask(mask_blob, original.size)
    red, green, blue = ImageChops.difference(original, repaired).split()
    changed = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(
        [0] + [255] * 255
    )
    editable = mask.histogram()[255]
    changed_editable = ImageChops.multiply(changed, mask).histogram()[255]
    changed_protected = changed.histogram()[255] - changed_editable
    if changed_protected:
        status = "PROTECTED_PIXELS_CHANGED"
    elif not changed_editable:
        status = "NO_PIXEL_CHANGE"
    else:
        status = "MASK_PRESERVED"
    return {
        "schema_version": 1,
        "status": status,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "candidate_sha256": hashlib.sha256(candidate).hexdigest(),
        "mask_sha256": hashlib.sha256(mask_blob).hexdigest(),
        "image_size": list(original.size),
        "editable_pixels": editable,
        "changed_editable_pixels": changed_editable,
        "changed_protected_pixels": changed_protected,
        "outside_mask_preserved": changed_protected == 0,
        "quality_verified": False,
        "model_execution_attested": False,
        "repair_authorized": False,
        "release_ready": False,
    }
