"""Candidate text layers from one pinned face, without SVG font substitution."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .font_profile import FontProfile, FontProfileError
from .template_catalog import Catalog, GeometrySlot
from .template_identity import TemplateBinding, TemplateInputs
from .template_layout_plan import (
    PlanError,
    SlotLayout,
    TemplateLayoutPlan,
    _plan_template_layout_with_fonts,
)

_GUARD = 256
_MAX_WORK_PIXELS = 8_000_000
_COLORS = {"title": "#f8fafc", "price": "#67e8f9", "cta": "#f8fafc"}


class TextRasterError(ValueError):
    pass


@dataclass(frozen=True)
class TextLayer:
    slot_id: str
    role: str
    x: int
    y: int
    width: int
    height: int
    color: str
    ink_bbox: tuple[int, int, int, int]
    alpha_sha256: str
    png_sha256: str
    png: bytes


@dataclass(frozen=True)
class TextRasterPlan:
    plan: TemplateLayoutPlan
    layers: tuple[TextLayer, ...]
    raster_sha256: str


def _layer(
    font: ImageFont.FreeTypeFont,
    item: SlotLayout,
    geom: GeometrySlot,
    color: str,
    *,
    retained_images: list[Image.Image] | None = None,
) -> TextLayer:
    # Validate each line on an expanded canvas, before cropping to the slot.
    # Reject bounds outside the guard as well as actual ink outside the slot.
    w, h = geom.width, geom.height
    g = _GUARD
    work_size = (w + 2 * g, h + 2 * g)
    if work_size[0] * work_size[1] > _MAX_WORK_PIXELS:
        raise TextRasterError("text raster work area exceeds limit")
    combined = Image.new("L", work_size)
    if font.size != item.layout.font_size:
        raise TextRasterError("selected font size does not match layout")
    padding = min(12, w // 12, h // 12)
    previous_bottom = None
    for line in item.layout.lines:
        x, y = line.x - geom.x + g, line.baseline - geom.y + g
        l, t, r, b = font.getbbox(line.text, anchor="ls")
        if not (0 < x + l <= x + r < work_size[0] and 0 < y + t <= y + b < work_size[1]):
            raise TextRasterError("text metrics exceed raster guard")
        mask = Image.new("L", work_size)
        ImageDraw.Draw(mask).text((x, y), line.text, font=font, anchor="ls", fill=255)
        ink = mask.getbbox()
        if ink is None:
            raise TextRasterError("text line has no ink")
        if not (
            g + padding <= ink[0] < ink[2] <= g + w - padding
            and g + padding <= ink[1] < ink[3] <= g + h - padding
        ):
            raise TextRasterError("ink outside padded slot")
        if previous_bottom is not None and ink[1] < previous_bottom:
            raise TextRasterError("overlapping text lines")
        previous_bottom = ink[3]
        combined = ImageChops.lighter(combined, mask)
    alpha = combined.crop((g, g, g + w, g + h))
    ink = alpha.getbbox()
    if ink is None:
        raise TextRasterError("empty text layer")
    image = Image.new("RGBA", (w, h), color)
    image.putalpha(alpha)
    buf = BytesIO()
    image.save(buf, format="PNG", optimize=False, compress_level=9)
    png = buf.getvalue()
    layer = TextLayer(
        geom.slot_id,
        item.role,
        geom.x,
        geom.y,
        w,
        h,
        color,
        (geom.x + ink[0], geom.y + ink[1], geom.x + ink[2], geom.y + ink[3]),
        hashlib.sha256(alpha.tobytes()).hexdigest(),
        hashlib.sha256(png).hexdigest(),
        png,
    )
    # The private compositor owns retained images until the final canvas is saved.
    # Public callers still receive only the immutable layer PNG and digests.
    if retained_images is not None:
        retained_images.append(image)
    else:
        image.close()
    return layer


def render_text_layers(
    catalog: Catalog,
    pin: TemplateBinding,
    inputs: TemplateInputs,
    product: bytes,
    profile: FontProfile,
) -> TextRasterPlan:
    """Recompute the trusted plan; raster layers are not persisted or approved."""
    return _render_text_layers(catalog, pin, inputs, product, profile, _COLORS)


def _render_text_layers(
    catalog: Catalog,
    pin: TemplateBinding,
    inputs: TemplateInputs,
    product: bytes,
    profile: FontProfile,
    colors: dict[str, str],
    *,
    retained_images: list[Image.Image] | None = None,
) -> TextRasterPlan:
    try:
        plan, fonts = _plan_template_layout_with_fonts(catalog, pin, inputs, product, profile)
        record = catalog.resolve(pin)
        slots = {slot.slot_id: slot for slot in record.slots}
        layers = tuple(
            _layer(
                font, item, slots[item.slot_id], colors[item.role], retained_images=retained_images
            )
            for item, font in zip(plan.text, fonts, strict=True)
        )
    except (PlanError, FontProfileError, OSError) as exc:
        raise TextRasterError("text raster cannot be produced") from exc
    payload = {
        "domain": "poster-agent/pinned-text-raster/candidate-1",
        "plan": plan.plan_sha256,
        "layers": [
            {
                "slot_id": layer.slot_id,
                "role": layer.role,
                "box": [layer.x, layer.y, layer.width, layer.height],
                "color": layer.color,
                "ink_bbox": layer.ink_bbox,
                "alpha_sha256": layer.alpha_sha256,
                "png_sha256": layer.png_sha256,
            }
            for layer in layers
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return TextRasterPlan(plan, layers, hashlib.sha256(raw.encode()).hexdigest())
