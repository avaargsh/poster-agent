"""Compose bounded candidate PNGs from pinned text and verified product bytes.

This is an in-memory preview path, not a stored design or approved export.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from io import BytesIO

import PIL
from PIL import Image, ImageOps

from .font_profile import FontProfile
from .template_catalog import Catalog, CatalogError, GeometrySlot
from .template_identity import TemplateBinding, TemplateInputs
from .text_raster import TextRasterError, TextRasterPlan, render_text_layers

_BACKGROUND = "#0b1f3a"
_MAX_PIXELS = 8_000_000
_MAX_PNG = 24 * 1024 * 1024


class CompositionError(ValueError):
    pass


@dataclass(frozen=True)
class PosterComposition:
    text: TextRasterPlan
    width: int
    height: int
    oriented_size: tuple[int, int]
    product_box: tuple[int, int, int, int]
    png_sha256: str
    pixel_sha256: str
    composition_sha256: str
    png: bytes


def _contain(size: tuple[int, int], slot: GeometrySlot) -> tuple[int, int, int, int]:
    w, h = size
    if slot.width * h <= slot.height * w:
        width, height = slot.width, max(1, h * slot.width // w)
    else:
        width, height = max(1, w * slot.height // h), slot.height
    return slot.x + (slot.width - width) // 2, slot.y + (slot.height - height) // 2, width, height


def compose_poster(
    catalog: Catalog,
    pin: TemplateBinding,
    inputs: TemplateInputs,
    product: bytes,
    profile: FontProfile,
) -> PosterComposition:
    """Recompute all candidate evidence; never accept caller-supplied raster layers."""
    if type(catalog) is not Catalog:
        raise CompositionError("trusted catalog required")
    try:
        record = catalog.resolve(pin)
        if record.width * record.height > _MAX_PIXELS:
            raise CompositionError("canvas exceeds pixel limit")
        text = render_text_layers(catalog, pin, inputs, product, profile)
        slot = next(s for s in record.slots if s.role == "product")
        # The immutable source bytes were verified by the underlying slot binding.
        # Orient after verification; never change the source asset's identity.
        with Image.open(BytesIO(product)) as source:
            orientation = source.getexif().get(274, 1)
            if type(orientation) is not int or not 1 <= orientation <= 8:
                raise CompositionError("invalid product orientation")
            oriented = ImageOps.exif_transpose(source).convert("RGBA")
        box = _contain(oriented.size, slot)
        x, y, w, h = box
        scaled = oriented.resize((w, h), Image.Resampling.LANCZOS)
        if scaled.getchannel("A").getbbox() is None:
            raise CompositionError("product has no visible pixels")
        canvas = Image.new("RGBA", (record.width, record.height), _BACKGROUND)
        canvas.alpha_composite(scaled, (x, y))
        for layer in text.layers:
            with Image.open(BytesIO(layer.png)) as image:
                canvas.alpha_composite(image, (layer.x, layer.y))
        buf = BytesIO()
        canvas.save(buf, format="PNG", optimize=False, compress_level=9)
        png = buf.getvalue()
        if len(png) > _MAX_PNG:
            raise CompositionError("poster PNG exceeds byte limit")
    except CompositionError:
        raise
    except (CatalogError, TextRasterError, OSError, ValueError, SyntaxError) as exc:
        raise CompositionError("poster composition failed") from exc
    png_hash = hashlib.sha256(png).hexdigest()
    pixel_hash = hashlib.sha256(canvas.tobytes()).hexdigest()
    payload = {
        "domain": "poster-agent/poster-compositor/candidate-1",
        "raster": text.raster_sha256,
        "canvas": [record.width, record.height],
        "background": _BACKGROUND,
        "product_box": box,
        "oriented_size": oriented.size,
        "orientation": orientation,
        "pillow": PIL.__version__,
        "resampling": "LANCZOS",
        "pixel_sha256": pixel_hash,
        "png_sha256": png_hash,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return PosterComposition(
        text,
        record.width,
        record.height,
        oriented.size,
        box,
        png_hash,
        pixel_hash,
        hashlib.sha256(raw.encode()).hexdigest(),
        png,
    )
