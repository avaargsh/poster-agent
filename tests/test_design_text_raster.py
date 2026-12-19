"""Verify actual pinned text raster output without host SVG font fallback."""

import hashlib
from dataclasses import FrozenInstanceError, replace
from io import BytesIO

import pytest
import test_design_template_layout_plan as layout_fixtures
from PIL import Image, ImageDraw

from app.designs import text_raster
from app.designs.template_catalog import builtin_catalog
from app.designs.template_layout_plan import plan_template_layout
from app.designs.text_raster import TextRasterError, render_text_layers

profile = layout_fixtures.profile
product = layout_fixtures.product


@pytest.mark.parametrize("index", range(6))
def test_six_raster_layouts(profile, index):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw, inputs = product()
    result = render_text_layers(catalog, pin, inputs, raw, profile)
    assert result == render_text_layers(catalog, pin, inputs, raw, profile)
    plan = plan_template_layout(catalog, pin, inputs, raw, profile)
    assert result.plan == plan
    assert len(result.raster_sha256) == 64
    assert {layer.role for layer in result.layers} == {"title", "price", "cta"}
    for layer, slot in zip(result.layers, plan.text, strict=True):
        geom = next(s for s in catalog.resolve(pin).slots if s.slot_id == layer.slot_id)
        assert hashlib.sha256(layer.png).hexdigest() == layer.png_sha256
        with Image.open(BytesIO(layer.png)) as image:
            assert image.mode == "RGBA"
            assert image.size == (geom.width, geom.height)
            alpha = image.getchannel("A")
        expected = Image.new("L", alpha.size)
        font = profile.font(slot.layout.font_size)
        for line in slot.layout.lines:
            ImageDraw.Draw(expected).text(
                (line.x - geom.x, line.baseline - geom.y),
                line.text,
                anchor="ls",
                font=font,
                fill=255,
            )
        assert alpha.tobytes() == expected.tobytes()
        assert hashlib.sha256(alpha.tobytes()).hexdigest() == layer.alpha_sha256
        left, top, right, bottom = alpha.getbbox()
        assert layer.ink_bbox == (geom.x + left, geom.y + top, geom.x + right, geom.y + bottom)
        assert (layer.x, layer.y) == (geom.x, geom.y)
    with pytest.raises(FrozenInstanceError):
        result.layers[0].role = "other"


def test_optional_cta_and_changed_input(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    first = render_text_layers(catalog, pin, inputs, raw, profile)
    second = render_text_layers(catalog, pin, replace(inputs, cta=None), raw, profile)
    assert second.raster_sha256 != first.raster_sha256
    assert {layer.role for layer in second.layers} == {"title", "price"}
    assert second.plan.plan_sha256 != first.plan.plan_sha256


@pytest.mark.parametrize("kind", ["asset", "glyph", "font", "pin"])
def test_invalid_input_fails_closed(profile, kind):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    if kind == "asset":
        raw, _ = product("blue")
    elif kind == "glyph":
        inputs = replace(inputs, title="一")
    elif kind == "font":
        profile = None
    else:
        pin = replace(pin, digest="a" * 64)
    with pytest.raises(TextRasterError):
        render_text_layers(catalog, pin, inputs, raw, profile)


def test_unclipped_negative_position_rejected(profile, monkeypatch):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    plan = plan_template_layout(catalog, pin, inputs, raw, profile)
    slot = plan.text[0]
    geom = next(s for s in catalog.resolve(pin).slots if s.slot_id == slot.slot_id)
    line = replace(slot.layout.lines[0], x=geom.x - 5)
    damaged = replace(slot, layout=replace(slot.layout, lines=(line,)))
    fonts = tuple(profile.font(item.layout.font_size) for item in plan.text)
    monkeypatch.setattr(
        text_raster,
        "_plan_template_layout_with_fonts",
        lambda *args: (replace(plan, text=(damaged, *plan.text[1:])), fonts),
    )
    with pytest.raises(TextRasterError, match="ink outside"):
        render_text_layers(catalog, pin, inputs, raw, profile)


def test_raster_reuses_selected_layout_fonts(profile, monkeypatch):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    expected = render_text_layers(catalog, pin, inputs, raw, profile)
    original = type(profile).font
    loads = []

    def counted(self, size):
        loads.append(size)
        return original(self, size)

    monkeypatch.setattr(type(profile), "font", counted)
    plan = plan_template_layout(catalog, pin, inputs, raw, profile)
    plan_loads = loads.copy()
    loads.clear()
    result = render_text_layers(catalog, pin, inputs, raw, profile)
    assert result == expected
    assert result.plan == plan
    assert plan_loads
    assert loads == plan_loads
    loads.clear()
    assert render_text_layers(catalog, pin, inputs, raw, profile) == expected
    assert loads == plan_loads
