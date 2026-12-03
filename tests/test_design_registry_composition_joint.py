"""Joint candidate evidence only; no persisted-preview approval binding."""

import hashlib
import json
from io import BytesIO

import pytest
import test_design_branded_composite as brand_fixtures
import test_design_template_layout_plan as layout_fixtures
from PIL import Image, ImageColor

from app.designs.brand_registry import BrandRegistry, load_brand_registry
from app.designs.errors import DesignError
from app.designs.poster_composite import compose_branded_template_png
from app.designs.service import DesignManager
from app.designs.template_catalog import builtin_catalog

profile = layout_fixtures.profile
product = layout_fixtures.product
brand_face = brand_fixtures.brand_face
kit = brand_fixtures.kit


def _registry(tmp_path, *kits):
    manifest = {
        "schema_version": 1,
        "entries": [
            {"kit": item.model_dump(mode="json"), "pin": item.binding.model_dump(mode="json")}
            for item in kits
        ],
    }
    path = tmp_path / "operator-brands.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return load_brand_registry(path)


@pytest.mark.parametrize("index", range(6))
def test_registered_exact_version_produces_measured_png(tmp_path, brand_face, kit, index):
    latest = kit.model_copy(update={"version": 2})
    registry = _registry(tmp_path, latest, kit)
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw, facts = product()
    policy = registry.resolve(kit.binding)
    assert policy.pin.version == 1
    result = compose_branded_template_png(
        catalog, pin, facts, raw, brand_face, kit=policy.kit, brand_pin=policy.pin
    )
    assert result.brand == policy.pin
    assert result.poster.asset_sha256 == hashlib.sha256(raw).hexdigest()
    assert result.poster.png_sha256 == hashlib.sha256(result.poster.png).hexdigest()
    with Image.open(BytesIO(result.poster.png)) as image:
        assert image.size == (catalog.resolve(pin).width, catalog.resolve(pin).height)
        assert image.getpixel((0, 0)) == ImageColor.getcolor(policy.kit.palette.background, "RGBA")
        assert hashlib.sha256(image.tobytes()).hexdigest() == result.pixel_sha256
    changed = registry.resolve(latest.binding)
    other = compose_branded_template_png(
        catalog, pin, facts, raw, brand_face, kit=changed.kit, brand_pin=changed.pin
    )
    assert other.poster.png == result.poster.png
    assert other.receipt_sha256 != result.receipt_sha256
    for selector in (
        kit.binding.model_copy(update={"digest": "a" * 64}),
        kit.binding.model_copy(update={"version": 99}),
    ):
        with pytest.raises(DesignError):
            registry.resolve(selector)


def test_persisted_policy_is_not_preview_document_identity(tmp_path, brand_face, kit):
    registry = _registry(tmp_path, kit)
    raw, facts = product()
    db = tmp_path / "designs.sqlite3"
    assets = tmp_path / "assets"
    manager = DesignManager(db, assets, brand_registry=registry)
    try:
        stored = manager.create_branded(
            brand_pin=kit.binding,
            title=facts.title,
            price=facts.price,
            product_bytes=raw,
            cta=facts.cta,
        )
        assert stored.schema_version == 2
        assert stored.brand_policy == registry.resolve(kit.binding)
        assert any(ref.sha256 == facts.product_digest for ref in stored.asset_refs)
        catalog = builtin_catalog()
        policy = registry.resolve(kit.binding)
        result = compose_branded_template_png(
            catalog,
            catalog.bindings()[0],
            facts,
            raw,
            brand_face,
            kit=policy.kit,
            brand_pin=policy.pin,
        )
        assert result.brand == stored.brand_policy.pin
        # Sharing a brand and source asset does NOT bind this transient output
        # to the stored legacy-geometry V2 revision or its approval.
        assert result.poster.document_id != stored.document_id
    finally:
        manager.close()
    reopened = DesignManager(db, assets, brand_registry=BrandRegistry())
    try:
        assert reopened.repository().get(stored.document_id) == stored
        with pytest.raises(DesignError):
            reopened.brand_registry().resolve(kit.binding)
    finally:
        reopened.close()
