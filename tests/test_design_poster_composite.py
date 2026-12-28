"""Exercise real bounded full PNG composition from pinned text and product inputs."""

import hashlib
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image
from test_design_template_layout_plan import product
from test_design_template_layout_plan import profile as profile

from app.designs.poster_composite import CompositeError, compose_template_png
from app.designs.template_catalog import builtin_catalog
from app.designs.text_raster import render_text_layers

BACKGROUND = (11, 31, 58, 255)


@pytest.mark.parametrize("index", range(6))
def test_real_full_poster_png_matches_pinned_layers(profile, index):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    product_bytes, inputs = product("blue")
    result = compose_template_png(catalog, pin, inputs, product_bytes, profile)
    assert result == compose_template_png(catalog, pin, inputs, product_bytes, profile)
    assert result.png_sha256 == hashlib.sha256(result.png).hexdigest()
    raster = render_text_layers(catalog, pin, inputs, product_bytes, profile)
    assert result.text_raster_sha256 == raster.raster_sha256
    record = catalog.resolve(pin)
    with Image.open(BytesIO(result.png)) as bitmap:
        assert bitmap.size == (record.width, record.height)
        assert bitmap.mode == "RGBA"
        assert bitmap.getpixel((0, 0)) == BACKGROUND
        x, y, w, h = result.product_box
        slot = next(s for s in record.slots if s.role == "product")
        assert slot.x <= x < x + w <= slot.x + slot.width
        assert slot.y <= y < y + h <= slot.y + slot.height
        assert bitmap.getpixel((x + w // 2, y + h // 2)) == (0, 0, 255, 255)
        for layer in raster.layers:
            with Image.open(BytesIO(layer.png)) as rgba:
                expected = Image.new("RGBA", rgba.size, BACKGROUND)
                expected.alpha_composite(rgba)
                actual = bitmap.crop(
                    (layer.x, layer.y, layer.x + layer.width, layer.y + layer.height)
                )
                assert actual.tobytes() == expected.tobytes()


def test_optional_cta_remains_blank_and_tampered_product_fails(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, facts = product()
    result = compose_template_png(catalog, pin, replace(facts, cta=None), raw, profile)
    slot = next(s for s in catalog.resolve(pin).slots if s.role == "cta")
    with Image.open(BytesIO(result.png)) as img:
        crop = img.crop((slot.x, slot.y, slot.x + slot.width, slot.y + slot.height))
        assert crop.getextrema() == tuple((v, v) for v in BACKGROUND)
    with pytest.raises(CompositeError):
        compose_template_png(catalog, pin, facts, raw + b"tampered", profile)


def test_extreme_aspect_asset_never_becomes_zero_pixels(profile):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    _, facts = product()
    with Image.new("RGB", (4096, 1), "red") as stripe:
        stream = BytesIO()
        stripe.save(stream, "PNG")
    raw = stream.getvalue()
    result = compose_template_png(
        catalog, pin, replace(facts, product_digest=hashlib.sha256(raw).hexdigest()), raw, profile
    )
    assert result.product_box[3] == 1
