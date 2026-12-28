"""Exercise real font measurements across all trusted template records."""

import hashlib
from dataclasses import replace
from decimal import Decimal
from io import BytesIO

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from PIL import Image

from app.designs.font_profile import FontProfile
from app.designs.template_catalog import builtin_catalog
from app.designs.template_identity import TemplateInputs
from app.designs.template_layout_plan import PlanError, plan_template_layout


@pytest.fixture
def profile():
    chars = "新品立即选购ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789¥. "
    mapping = {ord(c): f"uni{ord(c):04X}" for c in chars}
    order = [".notdef", *mapping.values()]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(mapping)
    glyphs = {}
    for name in order:
        pen = TTGlyphPen(None)
        if name != mapping[32]:
            pen.moveTo((0, -100))
            pen.lineTo((500, -100))
            pen.lineTo((500, 750))
            pen.lineTo((0, 750))
            pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Synthetic", "styleName": "Bold"})
    builder.setupOS2(usWeightClass=700)
    builder.setupPost()
    buf = BytesIO()
    builder.save(buf)
    raw = buf.getvalue()
    return FontProfile(raw, hashlib.sha256(raw).hexdigest(), 0, "Synthetic", 700)


def product(color="red"):
    buf = BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, format="PNG")
    raw = buf.getvalue()
    inputs = TemplateInputs(
        "新品 ABC", Decimal("129.00"), "product", hashlib.sha256(raw).hexdigest(), "立即选购"
    )
    return raw, inputs


@pytest.mark.parametrize("index", range(6))
def test_six_measured_plans(profile, index):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw, inputs = product()
    result = plan_template_layout(catalog, pin, inputs, raw, profile)
    assert result == plan_template_layout(catalog, pin, inputs, raw, profile)
    assert result.binding == pin
    assert result.asset.sha256 == inputs.product_digest
    assert result.font_fingerprint == profile.fingerprint
    assert len(result.plan_sha256) == 64
    values = {slot.role: "".join(line.text for line in slot.layout.lines) for slot in result.text}
    assert values == {
        "title": inputs.title,
        "price": "¥129.00",
        "cta": inputs.cta,
    }
    for slot in result.text:
        geom = next(s for s in catalog.resolve(pin).slots if s.role == slot.role)
        font = profile.font(slot.layout.font_size)
        if slot.role != "title":
            assert len(slot.layout.lines) == 1
        for line in slot.layout.lines:
            left, top, right, bottom = font.getbbox(line.text, anchor="ls")
            assert line.x + left >= geom.x
            assert line.x + max(right, font.getlength(line.text)) <= geom.x + geom.width
            assert line.baseline + top >= geom.y
            assert line.baseline + bottom <= geom.y + geom.height


def test_plan_binds_business_asset_and_template(profile):
    catalog = builtin_catalog()
    pin, other = catalog.bindings()[:2]
    raw, inputs = product()
    first = plan_template_layout(catalog, pin, inputs, raw, profile)
    altered, other_inputs = product("blue")
    for binding, data, image in (
        (other, inputs, raw),
        (pin, replace(inputs, price=Decimal("129.01")), raw),
        (pin, other_inputs, altered),
        (pin, replace(inputs, cta=None), raw),
    ):
        assert plan_template_layout(catalog, binding, data, image, profile).plan_sha256 != (
            first.plan_sha256
        )


def test_optional_cta(profile):
    catalog = builtin_catalog()
    raw, inputs = product()
    result = plan_template_layout(
        catalog, catalog.bindings()[0], replace(inputs, cta=None), raw, profile
    )
    assert {slot.role for slot in result.text} == {"title", "price"}


@pytest.mark.parametrize("kind", ["missing_glyph", "wrong_asset", "wrong_pin", "wrong_profile"])
def test_failure_closed(profile, kind):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    if kind == "missing_glyph":
        inputs = replace(inputs, title="一")
    elif kind == "wrong_asset":
        raw, _ = product("blue")
    elif kind == "wrong_pin":
        pin = replace(pin, digest="a" * 64)
    else:
        profile = None
    with pytest.raises(PlanError):
        plan_template_layout(catalog, pin, inputs, raw, profile)
