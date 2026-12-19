"""Fail closed at candidate compositor resource and image boundaries."""

import hashlib
import json
from dataclasses import replace
from io import BytesIO

import pytest
import test_design_template_layout_plan as layout_fixtures
from PIL import Image, ImageDraw

from app.designs.poster_composite import CompositeError, compose_template_png
from app.designs.template_catalog import Catalog, builtin_catalog
from app.designs.template_identity import TemplateBinding

profile = layout_fixtures.profile
product = layout_fixtures.product


def encoded(facts, image, fmt="PNG", **kwargs):
    stream = BytesIO()
    image.save(stream, fmt, **kwargs)
    raw = stream.getvalue()
    return raw, replace(facts, product_digest=hashlib.sha256(raw).hexdigest())


def test_canvas_pixel_budget(profile):
    base_catalog = builtin_catalog()
    base = base_catalog.resolve(base_catalog.bindings()[0])
    obj = {
        "schema": "poster-template-record/candidate-1",
        "template_id": "large-page",
        "version": 1,
        "width": 4096,
        "height": 4096,
        "slots": [vars(s) for s in base.slots],
    }
    data = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    pin = TemplateBinding("large-page", 1, hashlib.sha256(data).hexdigest())
    catalog = Catalog(((pin, data),))
    raw, facts = product()
    with pytest.raises(CompositeError, match="canvas"):
        compose_template_png(catalog, pin, facts, raw, profile)


def test_invisible_product_refused(profile):
    catalog = builtin_catalog()
    _, facts = product()
    raw, facts = encoded(facts, Image.new("RGBA", (16, 16)))
    with pytest.raises(CompositeError, match="visible"):
        compose_template_png(catalog, catalog.bindings()[0], facts, raw, profile)


def test_invalid_orientation_refused(profile):
    catalog = builtin_catalog()
    _, facts = product()
    exif = Image.Exif()
    exif[274] = 9
    raw, facts = encoded(facts, Image.new("RGB", (16, 16), "red"), "JPEG", exif=exif)
    with pytest.raises(CompositeError, match="orientation"):
        compose_template_png(catalog, catalog.bindings()[0], facts, raw, profile)


def test_actual_phone_orientation_and_transparent_pixels(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    _, facts = product()
    source = Image.new("RGB", (80, 40), "red")
    ImageDraw.Draw(source).rectangle((40, 0, 79, 39), fill="blue")
    exif = Image.Exif()
    exif[274] = 6
    raw, facts = encoded(facts, source, "JPEG", exif=exif, quality=100)
    result = compose_template_png(catalog, pin, facts, raw, profile)
    x, y, w, h = result.product_box
    assert abs(h - 2 * w) <= 1
    assert result.asset_sha256 == hashlib.sha256(raw).hexdigest()
    with Image.open(BytesIO(result.png)) as image:
        red = image.getpixel((x + w // 2, y + h // 4))
        blue = image.getpixel((x + w // 2, y + 3 * h // 4))
        assert red[0] > 240 and red[2] < 15
        assert blue[2] > 240 and blue[0] < 15
        assert not image.getexif()
    source = Image.new("RGBA", (30, 10), (0, 0, 0, 0))
    ImageDraw.Draw(source).rectangle((10, 0, 19, 9), fill="green")
    raw, facts = encoded(facts, source)
    result = compose_template_png(catalog, pin, facts, raw, profile)
    x, y, w, h = result.product_box
    with Image.open(BytesIO(result.png)) as image:
        assert image.getpixel((x + 1, y + h // 2)) == (11, 31, 58, 255)
        assert image.getpixel((x + w // 2, y + h // 2)) == (0, 128, 0, 255)
