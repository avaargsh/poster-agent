"""Compose a candidate PNG from server-pinned layout and verified assets."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps

from .font_profile import FontProfile
from .template_catalog import Catalog, GeometrySlot
from .template_identity import TemplateBinding, TemplateInputs
from .text_raster import render_text_layers

_BACKGROUND = (11, 31, 58, 255)
_MAX_PNG_BYTES = 24 * 1024 * 1024


class CompositeError(ValueError):
    """No candidate image is emitted if any constituent cannot be rendered."""


@dataclass(frozen=True)
class PosterComposite:
    width: int
    height: int
    document_id: str
    asset_sha256: str
    text_raster_sha256: str
    product_box: tuple[int, int, int, int]
    png_sha256: str
    png: bytes


def _product_thumbnail(verified: bytes, slot: GeometrySlot) -> Image.Image:
    # Only called after render_text_layers binds the same immutable bytes and
    # checks the source digest, file type, pixel dimensions and frame count.
    with Image.open(BytesIO(verified), formats=["PNG", "JPEG", "WEBP"]) as source:
        source.load()
        ImageOps.exif_transpose(source, in_place=True)
        width, height = source.size
        if width * slot.height >= height * slot.width:
            size = (slot.width, max(1, height * slot.width // width))
        else:
            size = (max(1, width * slot.height // height), slot.height)
        with source.convert("RGBA") as image:
            return image.resize(size, Image.Resampling.LANCZOS)


def compose_template_png(
    catalog: Catalog, pin: TemplateBinding, facts: TemplateInputs, raw: bytes, profile: FontProfile
) -> PosterComposite:
    """Return a transient composite, not a saved document or approved export."""
    try:
        raster = render_text_layers(catalog, pin, facts, raw, profile)
        record = catalog.resolve(pin)
        slot = next(item for item in record.slots if item.role == "product")
        stream = BytesIO()
        with (
            Image.new("RGBA", (record.width, record.height), _BACKGROUND) as canvas,
            _product_thumbnail(raw, slot) as thumbnail,
        ):
            width, height = thumbnail.size
            x = slot.x + (slot.width - width) // 2
            y = slot.y + (slot.height - height) // 2
            canvas.alpha_composite(thumbnail, (x, y))
            for layer in raster.layers:
                with Image.open(BytesIO(layer.png), formats=["PNG"]) as image:
                    canvas.alpha_composite(image, (layer.x, layer.y))
            # A fresh canvas contains no uploaded photo metadata.
            canvas.save(stream, "PNG", optimize=False)
    except (OSError, SyntaxError, ValueError) as exc:
        raise CompositeError("poster candidate could not be composed") from exc

    if not 0 < stream.tell() <= _MAX_PNG_BYTES:
        raise CompositeError("candidate PNG size outside supported limit")
    png = stream.getvalue()
    return PosterComposite(
        width=record.width,
        height=record.height,
        document_id=raster.plan.document_id,
        asset_sha256=raster.plan.asset.sha256,
        text_raster_sha256=raster.raster_sha256,
        product_box=(x, y, width, height),
        png_sha256=hashlib.sha256(png).hexdigest(),
        png=png,
    )
