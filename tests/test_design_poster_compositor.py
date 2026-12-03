"""Exercise complete candidate PNG composition using trusted source bytes."""

import hashlib
import json
from dataclasses import replace
from io import BytesIO

import pytest
import test_design_template_layout_plan as layout_fixtures
from PIL import Image, ImageDraw

from app.designs.poster_compositor import CompositionError, compose_poster
from app.designs.template_catalog import Catalog, builtin_catalog
from app.designs.template_identity import TemplateBinding
from app.designs.text_raster import render_text_layers

profile = layout_fixtures.profile
product = layout_fixtures.product


def with_image(inputs, image, fmt="PNG", **kwargs):
    buf = BytesIO()
    image.save(buf, format=fmt, **kwargs)
    raw = buf.getvalue()
    return raw, replace(inputs, product_digest=hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize("index", range(6))
def test_complete_poster_matches_bound_layers(profile, index):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw, inputs = product()
    result = compose_poster(catalog, pin, inputs, raw, profile)
    assert result == compose_poster(catalog, pin, inputs, raw, profile)
    record = catalog.resolve(pin)
    assert (result.width, result.height) == (record.width, record.height)
    assert result.text == render_text_layers(catalog, pin, inputs, raw, profile)
    assert hashlib.sha256(result.png).hexdigest() == result.png_sha256
    assert len(result.composition_sha256) == 64
    expected = Image.new("RGBA", (record.width, record.height), "#0b1f3a")
    x, y, w, h = result.product_box
    slot = next(s for s in record.slots if s.role == "product")
    assert w == h == min(slot.width, slot.height)
    assert (x, y) == (slot.x + (slot.width - w) // 2, slot.y + (slot.height - h) // 2)
    expected.alpha_composite(Image.new("RGBA", (w, h), "red"), (x, y))
    for layer in result.text.layers:
        with Image.open(BytesIO(layer.png)) as image:
            expected.alpha_composite(image, (layer.x, layer.y))
    with Image.open(BytesIO(result.png)) as image:
        assert image.format == "PNG" and image.mode == "RGBA"
        assert image.tobytes() == expected.tobytes()
        assert hashlib.sha256(image.tobytes()).hexdigest() == result.pixel_sha256
        assert image.getchannel("A").getextrema() == (255, 255)
        assert not image.getexif()


def test_oriented_phone_image_and_original_digest(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    _, inputs = product()
    source = Image.new("RGB", (80, 40), "red")
    ImageDraw.Draw(source).rectangle((40, 0, 79, 39), fill="blue")
    exif = Image.Exif()
    exif[274] = 6
    raw, inputs = with_image(inputs, source, "JPEG", exif=exif, quality=100)
    result = compose_poster(catalog, pin, inputs, raw, profile)
    assert result.text.plan.asset.sha256 == hashlib.sha256(raw).hexdigest()
    assert result.oriented_size == (40, 80)
    x, y, w, h = result.product_box
    assert h == 2 * w or abs(h - 2 * w) == 1
    with Image.open(BytesIO(result.png)) as image:
        red = image.getpixel((x + w // 2, y + h // 4))
        blue = image.getpixel((x + w // 2, y + 3 * h // 4))
        assert red[0] > 240 and red[2] < 15
        assert blue[2] > 240 and blue[0] < 15
        assert not image.getexif()


def test_transparent_product_and_no_cta(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    _, inputs = product()
    source = Image.new("RGBA", (30, 10), (0, 0, 0, 0))
    ImageDraw.Draw(source).rectangle((10, 0, 19, 9), fill="green")
    raw, inputs = with_image(replace(inputs, cta=None), source)
    result = compose_poster(catalog, pin, inputs, raw, profile)
    x, y, w, h = result.product_box
    assert abs(w - 3 * h) <= 2
    with Image.open(BytesIO(result.png)) as image:
        assert image.getpixel((x + 1, y + h // 2)) == (11, 31, 58, 255)
        assert image.getpixel((x + w // 2, y + h // 2)) == (0, 128, 0, 255)
    assert {layer.role for layer in result.text.layers} == {"title", "price"}


def test_digest_changes_with_source_and_text(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    first = compose_poster(catalog, pin, inputs, raw, profile)
    other_raw, other_inputs = product("blue")
    for data, image in ((other_inputs, other_raw), (replace(inputs, title="新品 ABCD"), raw)):
        changed = compose_poster(catalog, pin, data, image, profile)
        assert changed.composition_sha256 != first.composition_sha256
        assert changed.png_sha256 != first.png_sha256


@pytest.mark.parametrize("kind", ["asset", "pin", "glyph", "blank_product"])
def test_reject_invalid_or_empty_product(profile, kind):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, inputs = product()
    if kind == "asset":
        raw, _ = product("blue")
    elif kind == "pin":
        pin = replace(pin, digest="a" * 64)
    elif kind == "glyph":
        inputs = replace(inputs, title="一")
    else:
        raw, inputs = with_image(inputs, Image.new("RGBA", (16, 16)))
    with pytest.raises(CompositionError):
        compose_poster(catalog, pin, inputs, raw, profile)


def test_excessive_page_rejected_before_render(profile):
    catalog = builtin_catalog()
    base = catalog.resolve(catalog.bindings()[0])
    record = {
        "schema": "poster-template-record/candidate-1",
        "template_id": "large-page",
        "version": 1,
        "width": 4096,
        "height": 4096,
        "slots": [vars(s) for s in base.slots],
    }
    raw_record = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    pin = TemplateBinding("large-page", 1, hashlib.sha256(raw_record).hexdigest())
    catalog = Catalog(((pin, raw_record),))
    raw, inputs = product()
    with pytest.raises(CompositionError, match="canvas"):
        compose_poster(catalog, pin, inputs, raw, profile)
