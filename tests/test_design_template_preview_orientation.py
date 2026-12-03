"""Normalize phone JPEG pixels only in transient template previews."""

import base64
import hashlib
from decimal import Decimal
from io import BytesIO

import pytest
from defusedxml.ElementTree import fromstring
from PIL import Image

from app.designs.template_catalog import builtin_catalog
from app.designs.template_identity import TemplateInputs
from app.designs.template_preview import render_template_preview

SVG = "{http://www.w3.org/2000/svg}"


def phone_jpeg(orientation):
    with Image.new("RGB", (40, 24), (230, 16, 16)) as photo:
        photo.paste((16, 16, 230), (20, 0, 40, 24))
        exif = photo.getexif()
        exif[274] = orientation
        exif[270] = "synthetic-device metadata"
        out = BytesIO()
        photo.save(out, "JPEG", quality=100, subsampling=0, exif=exif)
    return out.getvalue()


@pytest.mark.parametrize(
    "orientation, size, top_left",
    [
        (1, (40, 24), "red"),
        (2, (40, 24), "blue"),
        (3, (40, 24), "blue"),
        (6, (24, 40), "red"),
        (8, (24, 40), "blue"),
    ],
)
def test_embedded_product_is_upright_without_exif(orientation, size, top_left):
    raw = phone_jpeg(orientation)
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    facts = TemplateInputs("商品", Decimal("39.90"), "sku", hashlib.sha256(raw).hexdigest())
    result = render_template_preview(catalog, pin, facts, raw)
    root = fromstring(result.svg)
    product = root.find(f".//{SVG}image")
    assert product is not None
    uri = product.attrib["href"]
    assert uri.startswith("data:image/png;base64,")
    with Image.open(BytesIO(base64.b64decode(uri.split(",", 1)[1]))) as embedded:
        assert embedded.size == size
        pixel = embedded.getpixel((2, 2))
        red, blue = pixel[0], pixel[2]
        assert ("red" if red > blue else "blue") == top_left
        assert not embedded.getexif(), "raw camera EXIF should not reach the transient SVG"
    assert result.svg_sha256 == hashlib.sha256(result.svg.encode("utf-8")).hexdigest()
