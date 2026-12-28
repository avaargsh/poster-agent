"""Compose a candidate PNG from server-pinned layout and verified assets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageColor, ImageOps

from .brand_kit import BrandKit, BrandKitBinding, _trusted_kit
from .font_profile import FontProfile
from .template_catalog import Catalog, GeometrySlot
from .template_identity import TemplateBinding, TemplateInputs
from .template_layout_plan import TemplateLayoutPlan
from .text_raster import _COLORS, _render_text_layers

_BACKGROUND = (11, 31, 58, 255)
_MAX_PNG_BYTES = 24 * 1024 * 1024
_MAX_PAGE_PIXELS = 8_000_000


class CompositeError(ValueError):
    """No candidate image is emitted if any constituent cannot be rendered."""


@dataclass(frozen=True)
class PosterComposite:
    width: int
    height: int
    document_id: str
    asset_sha256: str
    text_raster_sha256: str
    layout_plan: TemplateLayoutPlan
    product_box: tuple[int, int, int, int]
    png_sha256: str
    png: bytes


def _product_thumbnail(verified: bytes, slot: GeometrySlot) -> Image.Image:
    # Only called after render_text_layers binds the same immutable bytes and
    # checks the source digest, file type, pixel dimensions and frame count.
    with Image.open(BytesIO(verified), formats=["PNG", "JPEG", "WEBP"]) as source:
        source.load()
        orientation = source.getexif().get(274, 1)
        if type(orientation) is not int or not 1 <= orientation <= 8:
            raise CompositeError("invalid product orientation")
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
    poster, _ = _compose(catalog, pin, facts, raw, profile, _BACKGROUND, _COLORS)
    return poster


def _compose(
    catalog: Catalog,
    pin: TemplateBinding,
    facts: TemplateInputs,
    raw: bytes,
    profile: FontProfile,
    background: tuple[int, int, int, int],
    colors: dict[str, str],
    *,
    include_pixel_digest: bool = False,
) -> tuple[PosterComposite, str | None]:
    if type(catalog) is not Catalog:
        raise CompositeError("trusted catalog required")
    retained_images: list[Image.Image] = []
    try:
        record = catalog.resolve(pin)
        if record.width * record.height > _MAX_PAGE_PIXELS:
            raise CompositeError("canvas exceeds pixel limit")
        raster = _render_text_layers(
            catalog, pin, facts, raw, profile, colors, retained_images=retained_images
        )
        slot = next(item for item in record.slots if item.role == "product")
        stream = BytesIO()
        with (
            Image.new("RGBA", (record.width, record.height), background) as canvas,
            _product_thumbnail(raw, slot) as thumbnail,
        ):
            if thumbnail.getchannel("A").getbbox() is None:
                raise CompositeError("product has no visible pixels")
            width, height = thumbnail.size
            x = slot.x + (slot.width - width) // 2
            y = slot.y + (slot.height - height) // 2
            canvas.alpha_composite(thumbnail, (x, y))
            # A nonempty alpha mask can still render exactly the background
            # (matching RGB or rounding at very low alpha). Check actual
            # composited pixels before any text is painted in other slots.
            with canvas.crop((x, y, x + width, y + height)) as rendered_product:
                if all(
                    low == high == channel
                    for (low, high), channel in zip(
                        rendered_product.getextrema(), background, strict=True
                    )
                ):
                    raise CompositeError("product is indistinguishable from poster background")
            for layer, image in zip(raster.layers, retained_images, strict=True):
                canvas.alpha_composite(image, (layer.x, layer.y))
            # A fresh canvas contains no uploaded photo metadata.
            canvas.save(stream, "PNG", optimize=False)
            pixel_sha256 = (
                hashlib.sha256(canvas.tobytes()).hexdigest() if include_pixel_digest else None
            )
    except CompositeError:
        raise
    except (OSError, SyntaxError, ValueError) as exc:
        raise CompositeError("poster candidate could not be composed") from exc
    finally:
        for image in retained_images:
            image.close()

    if not 0 < stream.tell() <= _MAX_PNG_BYTES:
        raise CompositeError("candidate PNG size outside supported limit")
    png = stream.getvalue()
    poster = PosterComposite(
        width=record.width,
        height=record.height,
        document_id=raster.plan.document_id,
        asset_sha256=raster.plan.asset.sha256,
        text_raster_sha256=raster.raster_sha256,
        layout_plan=raster.plan,
        product_box=(x, y, width, height),
        png_sha256=hashlib.sha256(png).hexdigest(),
        png=png,
    )
    return poster, pixel_sha256


@dataclass(frozen=True)
class BrandedPosterComposite:
    brand: BrandKitBinding
    font_fingerprint: str
    poster: PosterComposite
    pixel_sha256: str
    receipt_sha256: str


def _luminance(color: str) -> float:
    channels = (value / 255 for value in ImageColor.getrgb(color))
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


def compose_branded_template_png(
    catalog: Catalog,
    pin: TemplateBinding,
    facts: TemplateInputs,
    raw: bytes,
    profile: FontProfile,
    *,
    kit: BrandKit,
    brand_pin: BrandKitBinding,
) -> BrandedPosterComposite:
    """Internal preview only; caller supplies independently trusted kit and face pins."""
    if type(kit) is not BrandKit or type(brand_pin) is not BrandKitBinding:
        raise CompositeError("trusted brand kit and pin required")
    try:
        checked = _trusted_kit(kit, brand_pin)
    except ValueError as exc:
        raise CompositeError("brand pin or kit rejected") from exc
    if checked.logo is not None:
        raise CompositeError("required logo has no supported template slot")
    if (
        type(profile) is not FontProfile
        or profile.family != checked.font_family
        or profile.weight not in checked.font_weights
    ):
        raise CompositeError("brand font mismatch")
    palette = checked.palette
    # Conservative candidate legibility guard, not a general WCAG certification.
    if (
        min(
            _contrast(palette.foreground, palette.background),
            _contrast(palette.accent, palette.background),
        )
        < 4.5
    ):
        raise CompositeError("brand text contrast below candidate minimum")
    colors = {"title": palette.foreground, "price": palette.accent, "cta": palette.foreground}
    poster, pixel_sha256 = _compose(
        catalog,
        pin,
        facts,
        raw,
        profile,
        ImageColor.getcolor(palette.background, "RGBA"),
        colors,
        include_pixel_digest=True,
    )
    if pixel_sha256 is None:
        raise CompositeError("candidate pixel digest missing")
    receipt = branded_candidate_digest(
        brand=checked.binding,
        font_fingerprint=profile.fingerprint,
        document_id=poster.document_id,
        asset_sha256=poster.asset_sha256,
        text_raster_sha256=poster.text_raster_sha256,
        canvas=(poster.width, poster.height),
        product_box=poster.product_box,
        png_sha256=poster.png_sha256,
        pixel_sha256=pixel_sha256,
    )
    return BrandedPosterComposite(
        checked.binding,
        profile.fingerprint,
        poster,
        pixel_sha256,
        receipt,
    )


def branded_candidate_digest(
    *,
    brand: BrandKitBinding,
    font_fingerprint: str,
    document_id: str,
    asset_sha256: str,
    text_raster_sha256: str,
    canvas: tuple[int, int],
    product_box: tuple[int, int, int, int],
    png_sha256: str,
    pixel_sha256: str,
) -> str:
    """The unchanged candidate-1 receipt protocol, shared with durable reads."""
    payload = {
        "domain": "poster-agent/branded-composite/candidate-1",
        "brand": brand.model_dump(mode="json"),
        "font": font_fingerprint,
        "document_id": document_id,
        "asset_sha256": asset_sha256,
        "text_raster_sha256": text_raster_sha256,
        "canvas": canvas,
        "product_box": product_box,
        "png_sha256": png_sha256,
        "pixel_sha256": pixel_sha256,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()
