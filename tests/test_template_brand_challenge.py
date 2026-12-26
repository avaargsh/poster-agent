import hashlib
from collections import Counter
from io import BytesIO

import pytest
from PIL import Image, ImageDraw
from test_template_brand_benchmark import brand_face as brand_face
from test_template_brand_benchmark import kit as kit

from app.designs.poster_composite import compose_branded_template_png
from app.designs.template_catalog import builtin_catalog
from app.designs.template_identity import TemplateInputs
from evals.template_brand_challenge import challenge_specs


def test_challenge_is_balanced_and_deterministic():
    specs = challenge_specs()
    assert specs == challenge_specs()
    assert len(specs) == 60
    assert len({spec.case_id for spec in specs}) == 60
    assert Counter(spec.cohort for spec in specs) == {
        name: 12 for name in ("long_cjk", "wide_latin", "mixed_copy", "price_cta", "asset_ratio")
    }
    assert Counter(spec.template_index for spec in specs) == dict.fromkeys(range(6), 10)
    pairs = Counter((spec.brief_id, spec.variant) for spec in specs)
    assert len(pairs) == 60
    assert all(count == 1 for count in pairs.values())
    for brief in {spec.brief_id for spec in specs}:
        pair = [spec for spec in specs if spec.brief_id == brief]
        assert {spec.variant for spec in pair} == {"A", "B"}
        assert len({spec.template_index for spec in pair}) == 1


def test_challenge_respects_input_limits_and_exercises_boundaries():
    specs = challenge_specs()
    assert all(1 <= len(spec.title) <= 35 and 1 <= len(spec.cta) <= 12 for spec in specs)
    assert max(len(spec.title) for spec in specs) == 35
    assert max(len(spec.cta) for spec in specs) == 12
    assert {str(spec.price) for spec in specs} >= {"0.01", "999999.00"}
    assert {spec.product_size for spec in specs} >= {(240, 24), (24, 240)}


@pytest.mark.parametrize(
    "spec",
    [spec for spec in challenge_specs() if spec.cohort == "asset_ratio"],
    ids=lambda spec: spec.case_id,
)
def test_extreme_product_ratio_preserves_all_four_corners(spec, brand_face, kit):
    w, h = spec.product_size
    markers = (
        (0.22, 0.22, (255, 0, 0)),
        (0.78, 0.22, (0, 255, 0)),
        (0.22, 0.78, (0, 0, 255)),
        (0.78, 0.78, (255, 255, 0)),
    )
    data = BytesIO()
    with Image.new("RGB", (w, h), "#c0c0c0") as source:
        draw = ImageDraw.Draw(source)
        for x, y, color in markers:
            draw.rectangle(
                (
                    int((x - 0.13) * w),
                    int((y - 0.13) * h),
                    int((x + 0.13) * w),
                    int((y + 0.13) * h),
                ),
                fill=color,
            )
        source.save(data, format="PNG")
    raw = data.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    catalog = builtin_catalog()
    pin = catalog.bindings()[spec.template_index]
    inputs = TemplateInputs(
        title=spec.title,
        price=spec.price,
        cta=spec.cta,
        product_asset_id="asset_" + digest[:48],
        product_digest=digest,
    )
    poster = compose_branded_template_png(
        catalog,
        pin,
        inputs,
        raw,
        brand_face,
        kit=kit,
        brand_pin=kit.binding,
    ).poster

    assert poster.asset_sha256 == digest
    x, y, width, height = poster.product_box
    slot = next(s for s in catalog.resolve(pin).slots if s.role == "product")
    assert slot.x <= x and x + width <= slot.x + slot.width
    assert slot.y <= y and y + height <= slot.y + slot.height
    assert abs(width * h - height * w) < max(w, h)  # One rounded output pixel at most.
    with Image.open(BytesIO(poster.png)) as pixels:
        for fx, fy, color in markers:
            assert pixels.getpixel(
                (
                    x + round(fx * (width - 1)),
                    y + round(fy * (height - 1)),
                )
            ) == (*color, 255)
