"""Brand Kit v1 is a trusted, read-only policy over real editable snapshots."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image
from pydantic import ValidationError

from app.designs.brand_kit import (
    BrandPolicyError,
    parse_brand_kit,
    validate_brand_document,
    validate_brand_transition,
)
from app.designs.commands import CommandBatch, SetText
from app.designs.models import DesignDocument
from app.designs.rendering import AssetValidationError, render_svg
from app.designs.repository import DesignRepository


def payload():
    return {
        "brand_id": "synthetic-summer",
        "version": 1,
        "palette": {"background": "#0b1f3a", "foreground": "#f8fafc", "accent": "#67e8f9"},
        "font_family": "Noto Sans CJK SC",
        "font_weights": [400, 700],
        "logo": None,
    }


def kit_from(data):
    return parse_brand_kit(json.dumps(data, ensure_ascii=False).encode())


@pytest.fixture
def kit():
    return kit_from(payload())


@pytest.fixture
def stored(tmp_path):
    buffer = BytesIO()
    Image.new("RGB", (32, 32), "red").save(buffer, format="PNG")
    repo = DesignRepository(tmp_path / "designs.sqlite3", tmp_path / "assets")
    document = repo.create(
        title="夏日特惠", price=Decimal("19.90"), product_bytes=buffer.getvalue(), cta="立即购买"
    )
    return repo, document


def node(data, role):
    return next(n for n in data["nodes"] if n["role"] == role)


def changed(document, change, *, next_revision=True):
    data = document.model_dump(mode="json")
    data["revision"] += int(next_revision)
    change(data)
    return DesignDocument.model_validate(data)


def failure(code, func, *args, **kwargs):
    with pytest.raises(BrandPolicyError) as err:
        func(*args, **kwargs)
    assert err.value.code == code


def test_kit_canonical_digest_is_stable_and_identity_sensitive(kit):
    data = payload()
    data["font_weights"].reverse()
    data["palette"]["accent"] = "#67E8F9"
    assert kit_from(data).binding == kit.binding
    # Independent canonical JSON fixture pins the digest format.
    canonical = (
        b'{"domain":"poster-agent/brand-kit/v1","kit":{"brand_id":"synthetic-summer",'
        b'"font_family":"Noto Sans CJK SC","font_weights":[400,700],"logo":null,'
        b'"palette":{"accent":"#67e8f9","background":"#0b1f3a","foreground":"#f8fafc"},'
        b'"version":1}}'
    )
    assert kit.binding.digest == hashlib.sha256(canonical).hexdigest()

    data["palette"]["accent"] = "#123456"
    assert kit_from(data).binding.digest != kit.binding.digest
    data = payload()
    data["version"] = 2
    assert kit_from(data).binding.digest != kit.binding.digest
    data = payload()
    data["brand_id"] = "other"
    assert kit_from(data).binding.digest != kit.binding.digest


def test_nested_models_are_immutable(kit):
    with pytest.raises(ValidationError):
        kit.palette.accent = "#123456"
    with pytest.raises(ValidationError):
        kit.version = 2
    assert isinstance(kit.font_weights, tuple)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(version=True),
        lambda d: d.update(version="1"),
        lambda d: d.update(version=0),
        lambda d: d.update(version=2**31),
        lambda d: d.update(brand_id="../brand"),
        lambda d: d.update(unknown=True),
        lambda d: d.update(font_family="https://example.com/font"),
        lambda d: d.update(font_weights=[]),
        lambda d: d.update(font_weights=[400, 400]),
        lambda d: d.update(font_weights=[400.0]),
        lambda d: d.update(font_weights=[True]),
        lambda d: d.update(font_weights=[600]),
        lambda d: d["palette"].update(accent="url(https://example.com/style)"),
        lambda d: d["palette"].update(extra="#000000"),
        lambda d: d.update(logo={"asset_id": "logo"}),
    ],
)
def test_invalid_kit_contract_rejected(change):
    data = payload()
    change(data)
    with pytest.raises((ValueError, ValidationError)):
        kit_from(data)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"version":1,"version":2}',
        b'{"palette":{"accent":"#123456","accent":"#000000"}}',
        b'{"version":NaN}',
        b"[]",
        b"\xff",
        b"[" * 2000 + b"]" * 2000,
        b" " * (16 * 1024 + 1),
    ],
)
def test_bad_kit_json_rejected(raw):
    with pytest.raises(ValueError):
        parse_brand_kit(raw)


def test_actual_repository_snapshot_and_command_are_brand_compliant(kit, stored):
    repo, before = stored
    before_raw = before.model_dump_json()
    validate_brand_document(before, kit=kit, pin=kit.binding)
    assert before.model_dump_json() == before_raw
    after = repo.execute(
        before.document_id,
        CommandBatch(
            command_id="brand-demo-edit",
            expected_revision=1,
            actor="user",
            operations=[SetText(node_id="title", text="夏季上新")],
        ),
    ).document
    validate_brand_transition(before, after, kit=kit, pin=kit.binding)
    assert repo.get(before.document_id, 1) == before
    assert repo.get(before.document_id) == after
    assert "#67e8f9" in render_svg(after, assets=repo.read_assets(after))


def test_stale_pin_refuses_even_compliant_document(kit, stored):
    _, doc = stored
    data = payload()
    data["version"] = 2
    newer = kit_from(data)
    failure("BRAND_PIN_MISMATCH", validate_brand_document, doc, kit=newer, pin=kit.binding)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda d: d["page"].update(background="#123456"), "BRAND_COLOR"),
        (lambda d: node(d, "title").update(color="#123456"), "BRAND_COLOR"),
        (lambda d: node(d, "decoration").update(fill="#123456"), "BRAND_COLOR"),
        (lambda d: node(d, "decoration").update(stroke="#123456"), "BRAND_COLOR"),
        (lambda d: node(d, "price").update(visible=False), "BRAND_PROTECTED_VISIBILITY"),
        (lambda d: node(d, "cta").update(opacity=0.5), "BRAND_PROTECTED_VISIBILITY"),
        (lambda d: d["nodes"].remove(node(d, "product")), "BRAND_PRODUCT_REQUIRED"),
        (
            lambda d: d["asset_refs"][0].update(sha256=None, media_type=None, byte_size=None),
            "BRAND_ASSET_UNBOUND",
        ),
    ],
)
def test_document_policy_does_not_mutate_rejected_snapshot(kit, stored, change, code):
    _, before = stored
    after = changed(before, change)
    raw = after.model_dump_json()
    failure(code, validate_brand_document, after, kit=kit, pin=kit.binding)
    assert after.model_dump_json() == raw


def test_font_policy_covers_declared_and_used_font_faces(stored):
    _, before = stored
    data = payload()
    data["font_weights"] = [700]
    kit = kit_from(data)
    failure("BRAND_FONT", validate_brand_document, before, kit=kit, pin=kit.binding)
    after = changed(
        before, lambda d: d.update(font_refs=[f for f in d["font_refs"] if f["weight"] == 700])
    )
    validate_brand_document(after, kit=kit, pin=kit.binding)


def add_logo(data):
    logo = BytesIO()
    Image.new("RGB", (12, 12), "#67e8f9").save(logo, format="PNG")
    raw = logo.getvalue()
    ref = {
        "asset_id": "logo",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "media_type": "image/png",
        "byte_size": len(raw),
    }
    data["asset_refs"].append(ref)
    data["nodes"].append(
        {
            "node_id": "logo",
            "node_type": "image",
            "role": "logo",
            "asset_id": "logo",
            "x": 5,
            "y": 5,
            "width": 12,
            "height": 12,
        }
    )
    return ref, raw


def test_logo_binding_is_exact_and_unpinned_logo_refused(kit, stored):
    repo, before = stored
    data = before.model_dump(mode="json")
    logo_pin, logo_bytes = add_logo(data)
    doc = DesignDocument.model_validate(data)
    failure("BRAND_LOGO", validate_brand_document, doc, kit=kit, pin=kit.binding)
    brand = payload()
    brand["logo"] = logo_pin
    pinned = kit_from(brand)
    validate_brand_document(doc, kit=pinned, pin=pinned.binding)
    assets = repo.read_assets(before) | {"logo": logo_bytes}
    assert 'data-role="logo"' in render_svg(doc, assets=assets)
    # The policy binds metadata; bytes still require the existing renderer check.
    with pytest.raises(AssetValidationError, match="sha256 hash mismatch"):
        render_svg(doc, assets=assets | {"logo": b"not-the-pinned-logo"})
    failure("BRAND_LOGO", validate_brand_document, before, kit=pinned, pin=pinned.binding)
    tampered = changed(doc, lambda d: d["asset_refs"][-1].update(sha256="0" * 64))
    failure("BRAND_LOGO", validate_brand_document, tampered, kit=pinned, pin=pinned.binding)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda d: d.update(document_id="doc_other"), "BRAND_DOCUMENT_ID"),
        (lambda d: d.update(revision=5), "BRAND_REVISION"),
        (lambda d: d["page"].update(width=1080), "BRAND_DOCUMENT_SHAPE"),
        (lambda d: node(d, "product").update(x=1), "BRAND_PROTECTED_ROLE"),
        (lambda d: node(d, "price").update(font_size=32), "BRAND_PROTECTED_ROLE"),
        (lambda d: node(d, "cta")["lines"][0].update(text="立即抢购"), "BRAND_PROTECTED_ROLE"),
        (lambda d: d["nodes"].remove(node(d, "cta")), "BRAND_PROTECTED_ROLE"),
        (lambda d: d["asset_refs"][0].update(sha256="0" * 64), "BRAND_PROTECTED_ASSET"),
    ],
)
def test_transition_rejects_protected_changes(kit, stored, change, code):
    repo, before = stored
    after = changed(before, change)
    failure(code, validate_brand_transition, before, after, kit=kit, pin=kit.binding)
    assert repo.get(before.document_id) == before


def test_price_fact_change_rejected_even_when_rendered_price_matches(kit, stored):
    _, before = stored

    def change(data):
        data["facts"]["price"] = "20.00"
        node(data, "price")["lines"][0]["text"] = "¥20.00"

    after = changed(before, change)
    failure(
        "BRAND_PROTECTED_FACTS", validate_brand_transition, before, after, kit=kit, pin=kit.binding
    )


def test_ordinary_transition_cannot_bootstrap_from_noncompliant_snapshot(kit, stored):
    _, before = stored
    broken = changed(before, lambda d: d["page"].update(background="#123456"), next_revision=False)
    after = changed(before, lambda d: None)
    failure("BRAND_COLOR", validate_brand_transition, broken, after, kit=kit, pin=kit.binding)


def test_invalid_model_copy_not_trusted(kit, stored):
    _, before = stored
    corrupt = before.model_copy(update={"nodes": []})
    with pytest.raises(ValidationError):
        validate_brand_document(corrupt, kit=kit, pin=kit.binding)
    bad_kit = kit.model_copy(update={"version": True})
    with pytest.raises(ValidationError):
        validate_brand_document(before, kit=bad_kit, pin=kit.binding)


def test_outside_or_rotated_protected_nodes_are_rejected(kit, stored):
    _, before = stored
    for fields in ({"x": -1}, {"y": 1000}, {"rotation": 2}):
        after = changed(before, lambda data: node(data, "product").update(fields))
        failure("BRAND_PROTECTED_BOUNDS", validate_brand_document, after, kit=kit, pin=kit.binding)


def test_reordering_cannot_change_protected_stacking_relations(kit, stored):
    _, before = stored
    after = changed(before, lambda data: data["nodes"].reverse())
    failure("BRAND_NODE_ORDER", validate_brand_transition, before, after, kit=kit, pin=kit.binding)


def test_image_background_rejected_without_pixel_policy(kit, stored):
    _, before = stored

    def background(data):
        data["nodes"].insert(
            0,
            {
                "node_id": "background",
                "node_type": "image",
                "role": "background",
                "asset_id": "product",
                "x": 0,
                "y": 0,
                "width": 1024,
                "height": 1024,
            },
        )

    after = changed(before, background)
    failure("BRAND_BACKGROUND_IMAGE", validate_brand_document, after, kit=kit, pin=kit.binding)


def test_logo_cannot_alias_product_even_with_same_pin(stored):
    _, before = stored
    data = before.model_dump(mode="json")
    add_logo(data)
    data["asset_refs"].pop()
    node(data, "logo")["asset_id"] = "product"
    brand = payload()
    brand["logo"] = data["asset_refs"][0]
    kit = kit_from(brand)
    failure(
        "BRAND_LOGO",
        validate_brand_document,
        DesignDocument.model_validate(data),
        kit=kit,
        pin=kit.binding,
    )


def test_unprotected_title_edit_allowed_but_original_price_is_protected(kit, stored):
    _, before = stored
    data = before.model_dump(mode="json")
    original = dict(node(data, "price"))
    original["node_id"] = "original-price"
    original["role"] = "original_price"
    data["nodes"].append(original)
    old = DesignDocument.model_validate(data)
    after = changed(old, lambda d: node(d, "original_price")["lines"][0].update(text="¥88.00"))
    failure("BRAND_PROTECTED_ROLE", validate_brand_transition, old, after, kit=kit, pin=kit.binding)
