"""Translate only an exact recomputed branded preview into editable V3 nodes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from io import BytesIO

import pytest
from fontTools.ttLib import TTFont
from PIL import Image
from test_design_brand_preview_api import configured as configured
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_template_layout_plan import product
from test_design_template_preview_api import _case
from test_design_template_preview_api import local_client as local_client

from app.designs.brand_registry import BrandRegistry
from app.designs.errors import AssetInvalidError, InvalidCommandError, NotFoundError, StorageError
from app.designs.font_profile import FontProfile
from app.designs.models import BrandPolicy, DesignDocument, VersionedDesignDocument
from app.designs.native_preview_receipt import NativePreviewArtifact
from app.designs.native_template_candidate import (
    NativeCandidateError,
    build_native_template_candidate,
)
from app.designs.pinned_template_source import verify_initial_geometry
from app.designs.poster_composite import compose_branded_template_png
from app.designs.service import DesignManager
from app.designs.template_catalog import builtin_catalog
from app.designs.template_identity import TemplateInputs
from app.designs.template_layout_plan import plan_template_layout


def _inputs(raw, cta="立即选购"):
    digest = hashlib.sha256(raw).hexdigest()
    return TemplateInputs("新品 ABC", Decimal("129.00"), "asset_" + digest[:48], digest, cta)


def _receipt(catalog, pin, raw, facts, profile, kit):
    return compose_branded_template_png(
        catalog, pin, facts, raw, profile, kit=kit, brand_pin=kit.binding
    )


@pytest.mark.parametrize("index", range(6))
@pytest.mark.parametrize("cta", ["立即选购", None])
def test_native_layers_match_actual_measured_preview(brand_face, kit, index, cta):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw, _ = product()
    facts = _inputs(raw, cta)
    preview = _receipt(catalog, pin, raw, facts, brand_face, kit)
    plan = plan_template_layout(catalog, pin, facts, raw, brand_face)
    policy = BrandPolicy(kit=kit, pin=kit.binding)
    registry = BrandRegistry((policy,))
    result = build_native_template_candidate(
        catalog,
        pin,
        title=facts.title,
        price=facts.price,
        product=raw,
        cta=facts.cta,
        profile=brand_face,
        registry=registry,
        brand_pin=kit.binding,
        expected_preview_sha256=preview.receipt_sha256,
    )
    document = result.document
    assert type(document) is VersionedDesignDocument
    assert document.schema_version == 3 and document.revision == 1
    assert (
        document.document_id.startswith("draft_")
        and document.document_id != preview.poster.document_id
    )
    assert result.preview == preview
    assert result.preview.poster.layout_plan == plan
    assert document.source.binding == pin
    assert document.brand_policy == policy
    assert document.page.background == kit.palette.background
    assert document.facts.price == facts.price
    assert [font.weight for font in document.font_refs] == [brand_face.weight]
    record = verify_initial_geometry(document, document.source, catalog)
    assert [node.node_id for node in document.nodes] == [
        slot.slot_id for slot in record.slots if slot.role != "cta" or cta is not None
    ]
    actual = {node.role: node for node in document.nodes}
    assert actual["product"].asset_id == plan.asset.asset_id
    assert actual["product"].fit == "contain"
    assert actual["product"].locked and actual["price"].locked
    assert not actual["title"].locked
    if cta:
        assert actual["cta"].locked
    else:
        assert "cta" not in actual
    ref = document.asset_refs[0]
    assert (ref.asset_id, ref.sha256, ref.byte_size, ref.media_type) == (
        plan.asset.asset_id,
        hashlib.sha256(raw).hexdigest(),
        len(raw),
        "image/png",
    )
    for item in plan.text:
        node = actual[item.role]
        assert [(line.text, line.x, line.y) for line in node.lines] == [
            (line.text, line.x, line.baseline) for line in item.layout.lines
        ]
        assert node.font_size == item.layout.font_size and node.font_weight == brand_face.weight
        assert node.color == (
            kit.palette.accent if item.role == "price" else kit.palette.foreground
        )
    assert actual["title"].plain_text == facts.title
    assert actual["price"].plain_text == "¥129.00"
    assert VersionedDesignDocument.model_validate_json(document.model_dump_json()) == document
    with pytest.raises(ValueError):
        DesignDocument.model_validate_json(document.model_dump_json())


@pytest.mark.parametrize(
    "kind",
    [
        "template",
        "title",
        "price",
        "cta",
        "product",
        "brand_version",
        "forged_receipt",
        "unknown_brand",
        "font",
        "untrusted_registry",
        "unsupported_glyph",
    ],
)
def test_confirmation_fails_closed(brand_face, kit, profile, kind):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, _ = product()
    facts = _inputs(raw)
    preview = _receipt(catalog, pin, raw, facts, brand_face, kit)
    new = kit.model_copy(update={"version": 2})
    registry = BrandRegistry(
        (BrandPolicy(kit=kit, pin=kit.binding), BrandPolicy(kit=new, pin=new.binding))
    )
    args = dict(
        catalog=catalog,
        pin=pin,
        title=facts.title,
        price=facts.price,
        product=raw,
        cta=facts.cta,
        profile=brand_face,
        registry=registry,
        brand_pin=kit.binding,
        expected_preview_sha256=preview.receipt_sha256,
    )
    if kind == "template":
        args["pin"] = catalog.bindings()[1]
    elif kind == "title":
        args["title"] = "新品 XYZ"
    elif kind == "price":
        args["price"] = Decimal("130.00")
    elif kind == "cta":
        args["cta"] = None
    elif kind == "product":
        args["product"], _ = product("blue")
    elif kind == "brand_version":
        args["brand_pin"] = new.binding
        assert _receipt(catalog, pin, raw, facts, brand_face, new).poster.png == preview.poster.png
    elif kind == "forged_receipt":
        args["expected_preview_sha256"] = "0" * 64
    elif kind == "unknown_brand":
        args["registry"] = BrandRegistry()
    elif kind == "font":
        args["profile"] = profile
    elif kind == "untrusted_registry":
        args["registry"] = {"kit": kit}
    else:
        args["title"] = "一"
    with pytest.raises(NativeCandidateError) as exc:
        build_native_template_candidate(**args)
    if kind in {"template", "title", "price", "cta", "product", "brand_version", "forged_receipt"}:
        assert exc.value.code == "PREVIEW_RECEIPT_MISMATCH"


def test_matching_preview_receipt_is_not_fabricated_pixel_authority(brand_face, kit):
    catalog = builtin_catalog()
    raw, _ = product()
    facts = _inputs(raw)
    pin = catalog.bindings()[0]
    preview = _receipt(catalog, pin, raw, facts, brand_face, kit)
    changed = replace(facts, product_asset_id="different")
    # Even if decoded pixels are equal, the product identity is part of the receipt.
    other = _receipt(catalog, pin, raw, changed, brand_face, kit)
    assert other.poster.png == preview.poster.png
    assert other.receipt_sha256 != preview.receipt_sha256
    with pytest.raises(NativeCandidateError):
        build_native_template_candidate(
            catalog,
            pin,
            title=facts.title,
            price=facts.price,
            product=raw,
            cta=facts.cta,
            profile=brand_face,
            registry=BrandRegistry((BrandPolicy(kit=kit, pin=kit.binding),)),
            brand_pin=kit.binding,
            expected_preview_sha256=other.receipt_sha256,
        )


def test_transparent_product_cannot_form_native_candidate(brand_face, kit):
    catalog = builtin_catalog()
    buf = BytesIO()
    Image.new("RGBA", (16, 16), (0, 0, 0, 0)).save(buf, format="PNG")
    with pytest.raises(NativeCandidateError):
        build_native_template_candidate(
            catalog,
            catalog.bindings()[0],
            title="新品",
            price=Decimal("1.00"),
            product=buf.getvalue(),
            profile=brand_face,
            registry=BrandRegistry((BrandPolicy(kit=kit, pin=kit.binding),)),
            brand_pin=kit.binding,
            expected_preview_sha256="a" * 64,
        )


def test_same_pixels_different_physical_font_receipt_rejected(brand_face, kit):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, _ = product()
    facts = _inputs(raw)
    preview = _receipt(catalog, pin, raw, facts, brand_face, kit)
    with TTFont(BytesIO(brand_face.data)) as font:
        font["name"].setName("Different metadata only", 3, 3, 1, 1033)
        stream = BytesIO()
        font.save(stream)
    data = stream.getvalue()
    alternate = FontProfile(
        data, hashlib.sha256(data).hexdigest(), 0, brand_face.family, brand_face.weight
    )
    newer = _receipt(catalog, pin, raw, facts, alternate, kit)
    assert newer.poster.png == preview.poster.png
    assert newer.font_fingerprint != preview.font_fingerprint
    with pytest.raises(NativeCandidateError) as exc:
        build_native_template_candidate(
            catalog,
            pin,
            title=facts.title,
            price=facts.price,
            product=raw,
            cta=facts.cta,
            profile=alternate,
            registry=BrandRegistry((BrandPolicy(kit=kit, pin=kit.binding),)),
            brand_pin=kit.binding,
            expected_preview_sha256=preview.receipt_sha256,
        )
    assert exc.value.code == "PREVIEW_RECEIPT_MISMATCH"


def test_exact_http_preview_receipt_drives_native_conversion_without_storage(
    configured, local_client, product_bytes
):
    policy, _ = configured
    client, db, assets = local_client
    options = client.get("/api/design-templates/brand-preview").json()
    url, request = _case(client, product_bytes)
    request.update(
        title="新品 ABC",
        cta="立即选购",
        brand=policy.pin.model_dump(mode="json"),
        font_fingerprint=options["font_fingerprint"],
    )
    response = client.post(url.replace("preview.svg", "brand-preview.png"), json=request)
    assert response.status_code == 200, response.text[:200]
    catalog = builtin_catalog()
    pin = next(pin for pin in catalog.bindings() if pin.digest == request["digest"])
    candidate = build_native_template_candidate(
        catalog,
        pin,
        title=request["title"],
        price=Decimal(request["price"]),
        product=product_bytes,
        cta=request["cta"],
        profile=client.app.state.template_preview_font,
        registry=client.app.state.design_manager.brand_registry(),
        brand_pin=policy.pin,
        expected_preview_sha256=response.headers["x-preview-candidate-sha256"],
    )
    assert candidate.preview.poster.png == response.content
    assert candidate.document.brand_policy == policy
    assert candidate.document.source.binding.digest == response.headers["x-template-sha256"]
    assert not db.exists() and not assets.exists()


def test_confirmed_candidate_persists_and_reopens_without_current_registry(
    tmp_path, brand_face, kit
):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, _ = product()
    facts = _inputs(raw)
    preview = _receipt(catalog, pin, raw, facts, brand_face, kit)
    registry = BrandRegistry((BrandPolicy(kit=kit, pin=kit.binding),))
    manager = DesignManager(
        tmp_path / "designs.sqlite3", tmp_path / "assets", brand_registry=registry
    )
    args = dict(
        template_pin=pin,
        brand_pin=kit.binding,
        title=facts.title,
        price=facts.price,
        product_bytes=raw,
        cta=facts.cta,
        profile=brand_face,
        expected_preview_sha256=preview.receipt_sha256,
    )
    try:
        # A different business input must fail before initializing SQLite/assets.
        with pytest.raises(NativeCandidateError) as exc:
            manager.create_confirmed_template_candidate(**(args | {"title": "新品 XYZ"}))
        assert exc.value.code == "PREVIEW_RECEIPT_MISMATCH"
        assert not manager.db_path.exists() and not manager.asset_dir.exists()
        expected = build_native_template_candidate(
            catalog,
            pin,
            title=facts.title,
            price=facts.price,
            product=raw,
            cta=facts.cta,
            profile=brand_face,
            registry=registry,
            brand_pin=kit.binding,
            expected_preview_sha256=preview.receipt_sha256,
        ).document
        stored = manager.create_confirmed_template_candidate(**args)
        assert manager.create_confirmed_template_candidate(**args) == stored
        assert stored.document_id.startswith("doc_")
        assert stored.document_id != expected.document_id
        assert stored.model_dump() == expected.model_dump() | {"document_id": stored.document_id}
        assert manager.repository().list_designs()["designs"] == []
        with pytest.raises(NotFoundError):
            manager.repository().approval_target(stored.document_id)
    finally:
        manager.close()
    reopened = DesignManager(manager.db_path, manager.asset_dir, brand_registry=BrandRegistry())
    try:
        repository = reopened.repository()
        restored = repository.get_versioned_candidate(stored.document_id)
        assert restored == stored
        evidence = repository.read_versioned_candidate_preview(stored.document_id)
        assert evidence.png == preview.poster.png
        assert evidence.receipt.preview_sha256 == preview.receipt_sha256
        assert evidence.receipt.layout_plan_sha256 == preview.poster.layout_plan.plan_sha256
        assert evidence.receipt.font.sha256 == brand_face.sha256
        assert evidence.receipt.font.index == brand_face.index
        assert evidence.receipt.font.fingerprint == preview.font_fingerprint
        assert repository.read_versioned_candidate_assets(restored) == {facts.product_asset_id: raw}
        with pytest.raises(NotFoundError):
            repository.get(stored.document_id)
        with pytest.raises(NotFoundError):
            repository.approval_target(stored.document_id)
    finally:
        reopened.close()


def test_http_preview_to_real_isolated_storage(configured, local_client, product_bytes):
    policy, _ = configured
    client, db, assets = local_client
    options = client.get("/api/design-templates/brand-preview").json()
    url, request = _case(client, product_bytes)
    request.update(
        title="新品 ABC",
        cta="立即选购",
        brand=policy.pin.model_dump(mode="json"),
        font_fingerprint=options["font_fingerprint"],
    )
    response = client.post(url.replace("preview.svg", "brand-preview.png"), json=request)
    assert response.status_code == 200, response.text[:200]
    assert not db.exists() and not assets.exists()
    pin = next(pin for pin in builtin_catalog().bindings() if pin.digest == request["digest"])
    manager = client.app.state.design_manager
    stored = manager.create_confirmed_template_candidate(
        template_pin=pin,
        brand_pin=policy.pin,
        title=request["title"],
        price=Decimal(request["price"]),
        product_bytes=product_bytes,
        cta=request["cta"],
        profile=client.app.state.template_preview_font,
        expected_preview_sha256=response.headers["x-preview-candidate-sha256"],
    )
    assert db.exists() and assets.exists()
    assert manager.repository().get_versioned_candidate(stored.document_id) == stored
    persisted = manager.repository().read_versioned_candidate_preview(stored.document_id)
    assert persisted.png == response.content
    assert persisted.receipt.preview_sha256 == response.headers["x-preview-candidate-sha256"]
    assert persisted.receipt.png_sha256 == response.headers["x-preview-png-sha256"]
    assert manager.repository().read_versioned_candidate_assets(stored) == {
        stored.asset_refs[0].asset_id: product_bytes
    }
    assert client.get(f"/api/designs/{stored.document_id}").status_code == 404
    assert client.get("/api/design-brand-kits").json()["public_create_enabled"] is False


@pytest.fixture
def confirmed_case(tmp_path, brand_face, kit):
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw, _ = product()
    facts = _inputs(raw)
    preview = _receipt(catalog, pin, raw, facts, brand_face, kit)
    registry = BrandRegistry((BrandPolicy(kit=kit, pin=kit.binding),))
    manager = DesignManager(
        tmp_path / "designs.sqlite3", tmp_path / "assets", brand_registry=registry
    )
    args = dict(
        template_pin=pin,
        brand_pin=kit.binding,
        title=facts.title,
        price=facts.price,
        product_bytes=raw,
        cta=facts.cta,
        profile=brand_face,
        expected_preview_sha256=preview.receipt_sha256,
    )
    try:
        yield manager, args, preview, registry
    finally:
        manager.close()


def _counts(path):
    with sqlite3.connect(path) as db:
        return tuple(
            db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in (
                "design_versioned_candidates",
                "design_versioned_candidate_assets",
                "design_versioned_candidate_previews",
            )
        )


def test_concurrent_save_and_restart_replay_one_id(confirmed_case):
    manager, args, preview, registry = confirmed_case
    with ThreadPoolExecutor(max_workers=4) as pool:
        documents = list(
            pool.map(lambda _: manager.create_confirmed_template_candidate(**args), range(8))
        )
    assert len({doc.document_id for doc in documents}) == 1
    assert all(doc == documents[0] for doc in documents)
    assert _counts(manager.db_path) == (1, 1, 1)
    manager.close()
    reopened = DesignManager(manager.db_path, manager.asset_dir, brand_registry=registry)
    try:
        assert reopened.create_confirmed_template_candidate(**args) == documents[0]
        assert (
            reopened.repository().read_versioned_candidate_preview(documents[0].document_id).png
            == preview.poster.png
        )
        assert _counts(reopened.db_path) == (1, 1, 1)
    finally:
        reopened.close()


def test_receipt_insert_failure_rolls_back_candidate_and_retry(confirmed_case):
    manager, args, _, _ = confirmed_case
    manager.repository()
    with sqlite3.connect(manager.db_path) as db:
        db.execute("""CREATE TRIGGER reject_receipt BEFORE INSERT
                      ON design_versioned_candidate_previews
                      BEGIN SELECT RAISE(ABORT, 'test receipt write failure'); END""")
    with pytest.raises(StorageError):
        manager.create_confirmed_template_candidate(**args)
    assert _counts(manager.db_path) == (0, 0, 0)
    with sqlite3.connect(manager.db_path) as db:
        db.execute("DROP TRIGGER reject_receipt")
    stored = manager.create_confirmed_template_candidate(**args)
    assert manager.create_confirmed_template_candidate(**args) == stored
    assert _counts(manager.db_path) == (1, 1, 1)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_row",
        "missing_marker",
        "bad_binding",
        "bad_receipt_key",
        "png",
        "plan",
        "font",
        "pixel",
        "draft",
    ],
)
def test_corrupted_preview_refuses_read_and_exact_replay(confirmed_case, mutation):
    manager, args, _, _ = confirmed_case
    doc = manager.create_confirmed_template_candidate(**args)
    with sqlite3.connect(manager.db_path) as db:
        if mutation == "missing_row":
            db.execute("DELETE FROM design_versioned_candidate_previews")
        elif mutation == "missing_marker":
            db.execute("UPDATE design_versioned_candidates SET preview_receipt_sha256=NULL")
        elif mutation == "bad_binding":
            db.execute(
                "UPDATE design_versioned_candidate_previews SET binding_sha256=?", ("0" * 64,)
            )
        elif mutation == "bad_receipt_key":
            db.execute(
                "UPDATE design_versioned_candidate_previews SET preview_sha256=?", ("0" * 64,)
            )
        elif mutation == "png":
            db.execute("UPDATE design_versioned_candidate_previews SET png=?", (b"not a png",))
        else:
            raw = db.execute(
                "SELECT receipt_json FROM design_versioned_candidate_previews"
            ).fetchone()[0]
            receipt = json.loads(raw)
            if mutation == "plan":
                receipt["layout_plan_sha256"] = "0" * 64
            elif mutation == "font":
                receipt["font"]["sha256"] = "0" * 64
            elif mutation == "pixel":
                receipt["pixel_sha256"] = "0" * 64
            else:
                receipt["draft_spec_sha256"] = "0" * 64
            db.execute(
                "UPDATE design_versioned_candidate_previews SET receipt_json=?",
                (json.dumps(receipt),),
            )
    repository = manager.repository()
    with pytest.raises(StorageError):
        repository.get_versioned_candidate(doc.document_id)
    with pytest.raises(StorageError):
        repository.read_versioned_candidate_preview(doc.document_id)
    # A missing marker needs special handling: without an independent receipt
    # key the old snapshot could appear to be an unrelated unconfirmed row.
    with pytest.raises(StorageError):
        manager.create_confirmed_template_candidate(**args)
    assert _counts(manager.db_path)[0] == 1


def test_missing_source_asset_is_not_repaired_by_replay(confirmed_case):
    manager, args, _, _ = confirmed_case
    doc = manager.create_confirmed_template_candidate(**args)
    path = manager.asset_dir / (doc.asset_refs[0].sha256 + ".bin")
    path.unlink()
    with pytest.raises(AssetInvalidError):
        manager.repository().read_versioned_candidate_preview(doc.document_id)
    with pytest.raises(AssetInvalidError):
        manager.create_confirmed_template_candidate(**args)
    assert not path.exists()
    assert _counts(manager.db_path) == (1, 1, 1)


def test_different_valid_receipt_can_create_distinct_document(confirmed_case):
    manager, args, _, _ = confirmed_case
    first = manager.create_confirmed_template_candidate(**args)
    other = args | {"price": Decimal("131.00")}
    facts = TemplateInputs(
        args["title"],
        other["price"],
        first.asset_refs[0].asset_id,
        first.asset_refs[0].sha256,
        args["cta"],
    )
    preview = _receipt(
        builtin_catalog(),
        args["template_pin"],
        args["product_bytes"],
        facts,
        args["profile"],
        first.brand_policy.kit,
    )
    second = manager.create_confirmed_template_candidate(
        **(other | {"expected_preview_sha256": preview.receipt_sha256})
    )
    assert first.document_id != second.document_id
    assert _counts(manager.db_path) == (2, 2, 2)


def test_preview_artifact_cannot_attach_to_different_native_snapshot(confirmed_case):
    manager, args, _, registry = confirmed_case
    catalog = builtin_catalog()
    built = build_native_template_candidate(
        catalog,
        args["template_pin"],
        title=args["title"],
        price=args["price"],
        product=args["product_bytes"],
        cta=args["cta"],
        profile=args["profile"],
        registry=registry,
        brand_pin=args["brand_pin"],
        expected_preview_sha256=args["expected_preview_sha256"],
    )
    evidence = NativePreviewArtifact.from_candidate(built, args["profile"])
    title = next(node for node in built.document.nodes if node.role == "title")
    edited = title.model_copy(
        update={"lines": [title.lines[0].model_copy(update={"text": "新品 XYZ"})]}
    )
    changed = built.document.model_copy(
        update={
            "nodes": [edited if node.role == "title" else node for node in built.document.nodes]
        }
    )
    repository = manager.repository()
    with pytest.raises(InvalidCommandError, match="VERSIONED_PREVIEW_INVALID"):
        repository.create_versioned_candidate(
            changed,
            catalog=catalog,
            assets={changed.asset_refs[0].asset_id: args["product_bytes"]},
            brand_registry=registry,
            preview=evidence,
        )
    assert _counts(manager.db_path) == (0, 0, 0)
