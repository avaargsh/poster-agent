"""Trusted, exact Brand Kit selection without exposing a V2 create API."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.designs.brand_kit import parse_brand_kit
from app.designs.brand_registry import (
    MAX_BRAND_REGISTRY_BYTES,
    BrandRegistryUnavailable,
    load_brand_registry,
    parse_brand_registry,
)
from app.designs.errors import DesignError
from app.main import app


def entry(brand_id="synthetic-night", version=1, *, background="#102030", logo=None):
    kit = parse_brand_kit(
        json.dumps(
            {
                "brand_id": brand_id,
                "version": version,
                "palette": {
                    "background": background,
                    "foreground": "#fafafa",
                    "accent": "#ffcc00",
                },
                "font_family": "Noto Sans CJK SC",
                "font_weights": [400],
                "logo": logo,
            }
        ).encode()
    )
    return {"kit": kit.model_dump(mode="json"), "pin": kit.binding.model_dump(mode="json")}


def manifest(*entries):
    return json.dumps({"schema_version": 1, "entries": list(entries)}).encode()


def create(manager, pin, product_bytes):
    return manager.create_branded(
        brand_pin=pin,
        title="夏日特惠",
        price=Decimal("19.90"),
        product_bytes=product_bytes,
        cta="立即购买",
    )


def pin(value):
    from app.designs.models import BrandKitBinding

    return BrandKitBinding.model_validate(value["pin"])


def test_registry_orders_versions_and_requires_exact_pin():
    older, newer, other = entry(version=1), entry(version=2), entry("synthetic-day")
    registry = parse_brand_registry(manifest(newer, older, other))
    assert [p.pin for p in registry.entries] == [pin(other), pin(older), pin(newer)]
    assert registry.resolve(pin(older)).kit.palette.background == "#102030"
    assert registry.resolve(pin(newer)).pin.version == 2
    for selector, code in (
        (pin(older).model_copy(update={"version": 3}), "BRAND_NOT_FOUND"),
        (pin(older).model_copy(update={"digest": "0" * 64}), "BRAND_PIN_MISMATCH"),
        (pin(older).model_copy(update={"digest": "bad"}), "BRAND_SELECTION_INVALID"),
        (older, "BRAND_SELECTION_INVALID"),
    ):
        with pytest.raises(DesignError) as exc:
            registry.resolve(selector)
        assert exc.value.code == code


def test_checked_in_synthetic_manifest_is_valid():
    example = Path(__file__).resolve().parents[1] / "docs/examples/brand-registry.synthetic.json"
    registry = load_brand_registry(example)
    assert len(registry.entries) == 1
    assert registry.entries[0].pin.digest == (
        "0c7616a414b5a5ad67391544ab99a5882e202465a60d1d1d2735fd8817bf4106"
    )


def test_duplicate_version_rejected_even_for_identical_kit():
    old = entry()
    for duplicate in (old, entry(background="#222222")):
        with pytest.raises(ValueError):
            parse_brand_registry(manifest(old, duplicate))


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff",
        b'{"schema_version":1,"schema_version":1,"entries":[]}',
        b'{"schema_version":true,"entries":[]}',
        b'{"schema_version":2,"entries":[]}',
        b'{"schema_version":1,"entries":[],"other":null}',
        b'{"schema_version":1,"entries":NaN}',
        b'{"schema_version":1,"entries":{}}',
        b'{"schema_version":1,"entries":[{"kit":{},"pin":{}}]}',
        b" " * (MAX_BRAND_REGISTRY_BYTES + 1),
        manifest(*(entry(f"synthetic-{i}") for i in range(65))),
    ],
)
def test_manifest_rejects_invalid_payload(raw):
    with pytest.raises(ValueError):
        parse_brand_registry(raw)


def test_manifest_rejects_nested_duplicate_and_pin_mismatch():
    item = entry()
    raw = manifest(item).replace(
        b'"background": "#102030"', b'"background":"#102030","background":"#102030"'
    )
    with pytest.raises(ValueError):
        parse_brand_registry(raw)
    item["pin"]["digest"] = "0" * 64
    with pytest.raises(ValueError):
        parse_brand_registry(manifest(item))


def test_loader_rejects_missing_nonregular_symlink_and_oversize(tmp_path):
    file = tmp_path / "kit.json"
    file.write_bytes(manifest(entry()))
    assert load_brand_registry(file).entries[0].pin == pin(entry())
    linked = tmp_path / "alias.json"
    linked.symlink_to(file)
    huge = tmp_path / "huge.json"
    huge.write_bytes(b" " * (MAX_BRAND_REGISTRY_BYTES + 1))
    cases = [tmp_path / "missing.json", tmp_path, linked, huge]
    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "fifo.json"
        os.mkfifo(fifo)
        cases.append(fifo)
    for path in cases:
        with pytest.raises(BrandRegistryUnavailable) as exc:
            load_brand_registry(path)
        assert str(path) not in str(exc.value)


@pytest.fixture
def configuration(tmp_path, monkeypatch):
    db = tmp_path / "designs.sqlite3"
    assets = tmp_path / "assets"
    file = tmp_path / "brands.json"
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "ledger.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_DB", str(db))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(assets))
    monkeypatch.setenv("POSTER_DESIGN_BRAND_REGISTRY_FILE", str(file))
    return db, assets, file


def test_catalog_exact_service_create_restart_and_legacy_http(configuration, product_bytes):
    db, assets, file = configuration
    old, new = entry(), entry(version=2, background="#111111")
    file.write_bytes(manifest(new, old))
    with TestClient(app) as client:
        manager = client.app.state.design_manager
        catalog = client.get("/api/design-brand-kits")
        assert catalog.status_code == 200
        assert catalog.headers["cache-control"] == "no-store"
        assert client.post("/api/design-brand-kits", json=old).status_code == 405
        assert catalog.json() == {
            "schema_version": 1,
            "entries": [old, new],
            "public_create_enabled": False,
        }
        assert not db.exists() and not assets.exists()
        # A bad selector must not open SQLite or create files.
        with pytest.raises(DesignError) as exc:
            create(manager, pin(old).model_copy(update={"digest": "0" * 64}), product_bytes)
        assert exc.value.code == "BRAND_PIN_MISMATCH"
        assert not db.exists() and not assets.exists()
        # Registry contents are frozen for a service lifespan.
        file.write_bytes(manifest(new))
        assert client.get("/api/design-brand-kits").json() == catalog.json()
        doc = create(manager, pin(old), product_bytes)
        assert doc.schema_version == 2 and doc.brand_policy.pin == pin(old)
        assert doc.page.background == "#102030"
        legacy = client.post(
            "/api/designs",
            data={"title": "旧版", "price": "19.90", "brand_pin": json.dumps(new["pin"])},
            files={"product": ("product.png", product_bytes, "image/png")},
        )
        assert legacy.status_code == 201
        assert legacy.json()["document"]["schema_version"] == 1
        assert "brand_policy" not in legacy.json()["document"]
    with TestClient(app) as client:
        assert client.get("/api/design-brand-kits").json()["entries"] == [new]
        manager = client.app.state.design_manager
        with pytest.raises(DesignError) as exc:
            create(manager, pin(old), product_bytes)
        assert exc.value.code == "BRAND_NOT_FOUND"
        assert manager.repository().get(doc.document_id) == doc
        newer_doc = create(manager, pin(new), product_bytes)
        assert newer_doc.brand_policy.pin == pin(new)
        assert newer_doc.page.background == "#111111"


def test_invalid_registry_isolated_from_legacy_and_no_path_leak(configuration, product_bytes):
    db, assets, file = configuration
    file.write_bytes(manifest(entry(), "PRIVATE_PATH"))
    with TestClient(app) as client:
        response = client.get("/api/design-brand-kits")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "BRAND_REGISTRY_UNAVAILABLE"
        assert str(file) not in response.text and "PRIVATE_PATH" not in response.text
        manager = client.app.state.design_manager
        with pytest.raises(BrandRegistryUnavailable):
            create(manager, pin(entry()), product_bytes)
        assert not db.exists() and not assets.exists()
        assert client.get("/health").status_code == 200
        # Repair requires a fresh lifespan, not request-time hot reload.
        file.write_bytes(manifest(entry()))
        assert client.get("/api/design-brand-kits").status_code == 503
        legacy = client.post(
            "/api/designs",
            data={"title": "旧版", "price": "1"},
            files={"product": ("product.png", product_bytes, "image/png")},
        )
        assert legacy.status_code == 201


def test_unconfigured_registry_is_empty_without_storage(configuration, monkeypatch, product_bytes):
    db, assets, _ = configuration
    monkeypatch.delenv("POSTER_DESIGN_BRAND_REGISTRY_FILE")
    with TestClient(app) as client:
        assert client.get("/api/design-brand-kits").json() == {
            "schema_version": 1,
            "entries": [],
            "public_create_enabled": False,
        }
        with pytest.raises(DesignError) as exc:
            create(client.app.state.design_manager, pin(entry()), product_bytes)
        assert exc.value.code == "BRAND_NOT_FOUND"
        assert not db.exists() and not assets.exists()


def test_required_logo_not_silently_dropped(configuration, product_bytes):
    _, assets, file = configuration
    logo = {"asset_id": "logo", "sha256": "1" * 64, "media_type": "image/png", "byte_size": 50}
    required = entry(logo=logo)
    file.write_bytes(manifest(required))
    with TestClient(app) as client:
        assert client.get("/api/design-brand-kits").json()["entries"] == [required]
        manager = client.app.state.design_manager
        with pytest.raises(DesignError, match="BRAND_LOGO"):
            create(manager, pin(required), product_bytes)
        assert manager.repository().list_designs()["designs"] == []
        assert not any(p.is_file() for p in assets.rglob("*"))


def test_changed_content_cannot_reinterpret_an_old_pin_after_restart(configuration, product_bytes):
    _, _, file = configuration
    old = entry()
    # Operator error: reusing a version with different bytes is unsupported,
    # but the old selector must not resolve to the new content.
    new = entry(background="#444444")
    file.write_bytes(manifest(old))
    with TestClient(app) as client:
        doc = create(client.app.state.design_manager, pin(old), product_bytes)
    file.write_bytes(manifest(new))
    with TestClient(app) as client:
        manager = client.app.state.design_manager
        with pytest.raises(DesignError) as exc:
            create(manager, pin(old), product_bytes)
        assert exc.value.code == "BRAND_PIN_MISMATCH"
        assert manager.repository().get(doc.document_id).brand_policy.pin == pin(old)
