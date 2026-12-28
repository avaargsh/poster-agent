"""Brand-bound candidate output must use the actual pinned palette and face."""

import hashlib
from decimal import Decimal
from io import BytesIO

import pytest
import test_design_template_layout_plan as layout_fixtures
from fontTools.ttLib import TTFont
from PIL import Image, ImageColor

from app.designs import poster_composite
from app.designs.brand_kit import BrandKit, BrandLogo, BrandPalette
from app.designs.font_profile import FontProfile
from app.designs.poster_composite import CompositeError, compose_branded_template_png
from app.designs.template_catalog import builtin_catalog
from app.designs.text_raster import _render_text_layers, render_text_layers

profile = layout_fixtures.profile
product = layout_fixtures.product


@pytest.fixture
def brand_face(profile):
    # Synthetic fixture, not the actual redistributable Noto font.
    with TTFont(BytesIO(profile.data)) as font:
        for name in font["name"].names:
            if name.nameID in (1, 16):
                name.string = "Noto Sans CJK SC"
        stream = BytesIO()
        font.save(stream)
    data = stream.getvalue()
    return FontProfile(data, hashlib.sha256(data).hexdigest(), 0, "Noto Sans CJK SC", 700)


@pytest.fixture
def kit():
    return BrandKit(
        brand_id="fixture-brand",
        version=1,
        palette=BrandPalette(background="#ffffff", foreground="#172554", accent="#991b1b"),
        font_family="Noto Sans CJK SC",
        font_weights=(700,),
        logo=None,
    )


@pytest.mark.parametrize("index", range(6))
def test_actual_brand_pixels(brand_face, kit, index, monkeypatch):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw, facts = product()
    result = compose_branded_template_png(
        catalog, pin, facts, raw, brand_face, kit=kit, brand_pin=kit.binding
    )
    colors = {
        "title": kit.palette.foreground,
        "price": kit.palette.accent,
        "cta": kit.palette.foreground,
    }
    layers = _render_text_layers(catalog, pin, facts, raw, brand_face, colors)
    forbidden_pngs = {layer.png for layer in layers.layers}
    forbidden_pngs.add(result.poster.png)
    original_open = Image.open

    def reject_redundant_decode(fp, *args, **kwargs):
        if isinstance(fp, BytesIO) and fp.getvalue() in forbidden_pngs:
            pytest.fail("fresh text layer or final PNG must not be decoded a second time")
        return original_open(fp, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Image, "open", reject_redundant_decode)
        assert result == compose_branded_template_png(
            catalog, pin, facts, raw, brand_face, kit=kit, brand_pin=kit.binding
        )
    assert result.brand == kit.binding
    assert result.font_fingerprint == brand_face.fingerprint
    assert len(result.receipt_sha256) == 64
    image = result.poster
    assert image.png_sha256 == hashlib.sha256(image.png).hexdigest()
    uncolored = render_text_layers(catalog, pin, facts, raw, brand_face)
    background = ImageColor.getcolor(kit.palette.background, "RGBA")
    with Image.open(BytesIO(image.png)) as final:
        assert final.getpixel((0, 0)) == background
        x, y, w, h = image.product_box
        assert final.getpixel((x + w // 2, y + h // 2)) == (255, 0, 0, 255)
        for layer in uncolored.layers:
            value = kit.palette.accent if layer.role == "price" else kit.palette.foreground
            expected = Image.new("RGBA", (layer.width, layer.height), background)
            with Image.open(BytesIO(layer.png)) as source:
                colored = Image.new("RGBA", source.size, value)
                colored.putalpha(source.getchannel("A"))
                expected.alpha_composite(colored)
            box = (layer.x, layer.y, layer.x + layer.width, layer.y + layer.height)
            assert final.crop(box).tobytes() == expected.tobytes()
        assert result.pixel_sha256 == hashlib.sha256(final.tobytes()).hexdigest()


def test_brand_version_binds_receipt_even_when_pixels_equal(brand_face, kit):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, facts = product()
    new = kit.model_copy(update={"version": 2})
    a = compose_branded_template_png(
        catalog, pin, facts, raw, brand_face, kit=kit, brand_pin=kit.binding
    )
    b = compose_branded_template_png(
        catalog, pin, facts, raw, brand_face, kit=new, brand_pin=new.binding
    )
    assert a.poster.png == b.poster.png
    assert a.receipt_sha256 != b.receipt_sha256


@pytest.mark.parametrize("kind", ["pin", "font", "weight", "logo", "contrast", "bypass"])
def test_brand_rejects_incompatible_policy(profile, brand_face, kit, kind):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, facts = product()
    brand_pin = kit.binding
    if kind == "pin":
        brand_pin = brand_pin.model_copy(update={"digest": "a" * 64})
    elif kind == "font":
        brand_face = profile
    elif kind == "weight":
        kit = kit.model_copy(update={"font_weights": (400,)})
        brand_pin = kit.binding
    elif kind == "logo":
        logo = BrandLogo(asset_id="logo", sha256="a" * 64, media_type="image/png", byte_size=12)
        kit = kit.model_copy(update={"logo": logo})
        brand_pin = kit.binding
    elif kind == "contrast":
        kit = kit.model_copy(
            update={"palette": kit.palette.model_copy(update={"accent": "#ffffff"})}
        )
        brand_pin = kit.binding
    else:
        kit = kit.model_copy(update={"font_weights": (True,)})
        brand_pin = kit.binding
    with pytest.raises(CompositeError):
        compose_branded_template_png(
            catalog, pin, facts, raw, brand_face, kit=kit, brand_pin=brand_pin
        )


@pytest.mark.parametrize("fail_after_raster", [False, True])
def test_composer_releases_retained_images(brand_face, kit, monkeypatch, fail_after_raster):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, facts = product()
    retained = []
    original_render = poster_composite._render_text_layers

    def track(*args, **kwargs):
        images = kwargs["retained_images"]
        try:
            result = original_render(*args, **kwargs)
            if fail_after_raster:
                raise ValueError("injected failure after raster")
            return result
        finally:
            retained.extend(images)

    monkeypatch.setattr(poster_composite, "_render_text_layers", track)
    if fail_after_raster:
        with pytest.raises(CompositeError, match="could not be composed"):
            compose_branded_template_png(
                catalog, pin, facts, raw, brand_face, kit=kit, brand_pin=kit.binding
            )
    else:
        compose_branded_template_png(
            catalog, pin, facts, raw, brand_face, kit=kit, brand_pin=kit.binding
        )
    assert retained
    for image in retained:
        with pytest.raises(ValueError, match="closed image"):
            image.getbbox()


@pytest.mark.parametrize("index", range(6))
@pytest.mark.parametrize("kind", ["opaque-background", "rounded-alpha", "transparent", "visible"])
def test_product_must_have_distinguishable_composited_pixels(brand_face, kit, index, kind):
    """A nonempty alpha mask alone does not establish any visible product pixels."""
    from app.designs.slot_binding import inputs_for_product

    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    color = {
        "opaque-background": (255, 255, 255, 255),
        "rounded-alpha": (254, 255, 255, 1),
        "transparent": (255, 0, 0, 0),
        "visible": (255, 255, 255, 255),
    }[kind]
    raw = BytesIO()
    with Image.new("RGBA", (40, 60), color) as source:
        if kind == "visible":
            # Preserve real detail on a brand-matched background.
            source.paste((255, 0, 0, 255), (10, 15, 30, 45))
        source.save(raw, "PNG")
    png = raw.getvalue()
    facts = inputs_for_product("新品 ABC", Decimal("129.00"), png, "立即选购")

    if kind == "visible":
        result = compose_branded_template_png(
            catalog, pin, facts, png, brand_face, kit=kit, brand_pin=kit.binding
        )
        x, y, width, height = result.poster.product_box
        with Image.open(BytesIO(result.poster.png)) as final:
            assert final.getpixel((x + width // 2, y + height // 2)) == (255, 0, 0, 255)
    else:
        with pytest.raises(CompositeError, match="product"):
            compose_branded_template_png(
                catalog, pin, facts, png, brand_face, kit=kit, brand_pin=kit.binding
            )
