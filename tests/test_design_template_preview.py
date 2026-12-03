"""End-to-end checks for read-only pinned template previews."""

import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from io import BytesIO

import pytest
from defusedxml.ElementTree import fromstring
from PIL import Image

from app.designs.rasterization import RasterFontUnavailable, RasterUnavailable, rasterize_svg
from app.designs.slot_binding import BindingError
from app.designs.template_catalog import SCHEMA, Catalog, builtin_catalog
from app.designs.template_identity import TemplateBinding, TemplateInputs
from app.designs.template_preview import PreviewLayoutError, render_template_preview

NS = {"s": "http://www.w3.org/2000/svg"}
PINS = builtin_catalog().bindings()


@pytest.fixture
def asset():
    out = BytesIO()
    Image.new("RGB", (40, 30), (224, 45, 88)).save(out, format="PNG")
    raw = out.getvalue()
    facts = TemplateInputs(
        "中文活动新品<&>真可编辑电商海报系列商品主标题长文案七八九",
        Decimal("199.90"),
        "sample_sku",
        hashlib.sha256(raw).hexdigest(),
        "立即预订<&>",
    )
    return facts, raw


@pytest.mark.parametrize("pin", PINS, ids=lambda pin: pin.template_id)
def test_catalog_geometry_and_exact_text_preserved(pin, asset):
    catalog = builtin_catalog()
    facts, raw = asset
    preview = render_template_preview(catalog, pin, facts, raw)
    record = catalog.resolve(pin)
    root = fromstring(preview.svg)
    assert preview.template == pin
    assert (preview.width, preview.height) == (record.width, record.height)
    assert preview.document_id.startswith("doc_v2_")
    assert preview.svg_sha256 == hashlib.sha256(preview.svg.encode("utf-8")).hexdigest()
    assert preview == render_template_preview(catalog, pin, facts, raw)
    expected = {"title": facts.title, "price": "¥199.90", "cta": facts.cta}
    groups = {group.get("data-role"): group for group in root.findall("s:g", NS)}
    assert groups.keys() == {"title", "price", "cta", "product"}
    for slot in record.slots:
        group = groups[slot.role]
        assert group.get("data-node-id") == slot.slot_id
        if slot.role == "product":
            image = group.find("s:image", NS)
            assert image is not None and image.get("href", "").startswith("data:image/png;base64,")
            assert [int(image.attrib[k]) for k in ("x", "y", "width", "height")] == [
                slot.x,
                slot.y,
                slot.width,
                slot.height,
            ]
            continue
        spans = group.findall("s:text/s:tspan", NS)
        assert "".join(span.text for span in spans) == expected[slot.role]
        assert all(slot.x <= float(span.attrib["x"]) <= slot.x + slot.width for span in spans)
        assert all(slot.y <= float(span.attrib["y"]) <= slot.y + slot.height for span in spans)
        ref = group.attrib["clip-path"]
        box = root.find(f"s:defs/s:clipPath[@id='{ref[5:-1]}']/s:rect", NS)
        assert box is not None
        assert [int(box.attrib[k]) for k in ("x", "y", "width", "height")] == [
            slot.x,
            slot.y,
            slot.width,
            slot.height,
        ]


def test_no_cta_has_no_group_and_asset_or_pin_mismatch_fails(asset):
    catalog, pin = builtin_catalog(), PINS[0]
    facts, raw = asset
    no_cta = render_template_preview(catalog, pin, replace(facts, cta=None), raw)
    with_cta = render_template_preview(catalog, pin, facts, raw)
    assert 'data-role="cta"' not in no_cta.svg
    assert no_cta.document_id != with_cta.document_id
    with pytest.raises(BindingError, match="digest"):
        render_template_preview(catalog, pin, facts, raw + b"changed")
    with pytest.raises(BindingError, match="template"):
        render_template_preview(catalog, replace(pin, digest="0" * 64), facts, raw)


@pytest.mark.parametrize("pin", PINS, ids=lambda pin: pin.template_id)
def test_real_png_matches_slot_pixels(pin, asset):
    facts, raw = asset
    catalog = builtin_catalog()
    preview = render_template_preview(catalog, pin, facts, raw)
    try:
        png = rasterize_svg(preview.svg)
    except (RasterFontUnavailable, RasterUnavailable) as exc:
        pytest.skip(str(exc))
    assert png.svg_sha256 == preview.svg_sha256
    with Image.open(BytesIO(png.png)) as decoded:
        bitmap = decoded.convert("RGB")
    assert bitmap.size == (preview.width, preview.height)
    assert bitmap.getpixel((0, 0)) == (11, 31, 58)
    record = catalog.resolve(pin)
    product = next(slot for slot in record.slots if slot.role == "product")
    assert bitmap.getpixel((product.x + product.width // 2, product.y + product.height // 2)) == (
        224,
        45,
        88,
    )
    for slot in (slot for slot in record.slots if slot.kind in {"text", "price"}):
        box = bitmap.crop((slot.x, slot.y, slot.x + slot.width, slot.y + slot.height))
        assert any(pixel != (11, 31, 58) for pixel in box.get_flattened_data()), slot.role
    # The non-overlapping template slots fully contain all active pixels.
    mask = Image.new("1", bitmap.size)
    for slot in record.slots:
        mask.paste(1, (slot.x, slot.y, slot.x + slot.width, slot.y + slot.height))
    bitmap.paste((11, 31, 58), (0, 0, png.width, png.height), mask)
    for low, high in bitmap.getextrema():
        assert low == high


def test_catalog_with_unusable_optional_slot_refuses_instead_of_dropping_text(asset):
    catalog = builtin_catalog()
    original = catalog.resolve(PINS[0])
    slots = [
        {
            "slot_id": slot.slot_id,
            "role": slot.role,
            "kind": slot.kind,
            "required": slot.required,
            "x": slot.x,
            "y": slot.y,
            "width": 1 if slot.role == "cta" else slot.width,
            "height": slot.height,
        }
        for slot in original.slots
    ]
    raw = json.dumps(
        dict(
            schema=SCHEMA,
            template_id=original.binding.template_id,
            version=2,
            width=original.width,
            height=original.height,
            slots=slots,
        ),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    pin = TemplateBinding(original.binding.template_id, 2, hashlib.sha256(raw).hexdigest())
    tiny_cta_catalog = Catalog(((pin, raw),))
    facts, asset_bytes = asset
    with pytest.raises(PreviewLayoutError, match="cta"):
        render_template_preview(tiny_cta_catalog, pin, facts, asset_bytes)
    assert (
        'data-role="cta"'
        not in render_template_preview(
            tiny_cta_catalog, pin, replace(facts, cta=None), asset_bytes
        ).svg
    )
