"""SQLite persistence tests for the isolated V3 candidate store."""

from __future__ import annotations

import hashlib
import sqlite3
from io import BytesIO

import pytest
from PIL import Image

from app.designs.brand_registry import BrandRegistry
from app.designs.errors import AssetInvalidError, InvalidCommandError, NotFoundError, StorageError
from app.designs.models import (
    BrandKit,
    BrandPalette,
    BrandPolicy,
    PinnedTemplateSource,
    VersionedDesignDocument,
)
from app.designs.repository import DesignRepository
from app.designs.template_catalog import builtin_catalog
from app.designs.template_identity import TemplateBinding

CATALOG = builtin_catalog()
PIN = CATALOG.bindings()[0]


def png_bytes(color=(40, 100, 180, 255)) -> bytes:
    buffer = BytesIO()
    Image.new("RGBA", (32, 24), color).save(buffer, format="PNG")
    return buffer.getvalue()


def brand_policy() -> BrandPolicy:
    kit = BrandKit(
        brand_id="demo-brand",
        version=1,
        palette=BrandPalette(background="#ffffff", foreground="#111111", accent="#cc0000"),
        font_family="Noto Sans CJK SC",
        font_weights=(700,),
        logo=None,
    )
    return BrandPolicy(kit=kit, pin=kit.binding)


def candidate(raw: bytes, *, branded: bool = False, pin: TemplateBinding = PIN):
    record = CATALOG.resolve(PIN)
    digest = hashlib.sha256(raw).hexdigest()
    nodes = []
    palette = brand_policy().kit.palette if branded else None
    for slot in record.slots:
        common = dict(
            node_id=slot.slot_id,
            role=slot.role,
            x=slot.x,
            y=slot.y,
            width=slot.width,
            height=slot.height,
        )
        if slot.role == "product":
            nodes.append(common | {"node_type": "image", "asset_id": "product"})
        else:
            value = (
                "¥129.00" if slot.role == "price" else "立即购买" if slot.role == "cta" else "新品"
            )
            color = (
                (palette.accent if slot.role == "price" else palette.foreground)
                if palette
                else "#111111"
            )
            nodes.append(
                common
                | {
                    "node_type": "text",
                    "lines": [{"text": value, "x": slot.x, "y": slot.y}],
                    "font_family": "Noto Sans CJK SC",
                    "font_weight": 700,
                    "font_size": 32,
                    "color": color,
                }
            )
    payload = {
        "schema_version": 3,
        "document_id": "draft_document_01",
        "revision": 1,
        "page": {
            "width": record.width,
            "height": record.height,
            "background": palette.background if palette else "#ffffff",
        },
        "nodes": nodes,
        "asset_refs": [
            {
                "asset_id": "product",
                "sha256": digest,
                "media_type": "image/png",
                "byte_size": len(raw),
            }
        ],
        "font_refs": [{"family": "Noto Sans CJK SC", "weight": 700}],
        "facts": {"price": "129.00", "currency": "CNY"},
        "source": PinnedTemplateSource.from_binding(pin).model_dump(mode="python"),
    }
    if branded:
        payload["brand_policy"] = brand_policy().model_dump(mode="python")
    return VersionedDesignDocument.model_validate(payload)


@pytest.fixture
def repo(tmp_path):
    return DesignRepository(tmp_path / "designs.sqlite3", tmp_path / "assets")


def row_count(repo, table: str) -> int:
    with sqlite3.connect(repo.db_path) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_v3_candidate_persists_brand_template_and_assets_across_restart(repo):
    raw = png_bytes()
    policy = brand_policy()
    document = candidate(raw, branded=True)
    stored = repo.create_versioned_candidate(
        document,
        catalog=CATALOG,
        assets={"product": raw},
        brand_registry=BrandRegistry((policy,)),
    )
    assert stored.document_id.startswith("doc_")
    assert stored.document_id != document.document_id
    assert stored.revision == 1
    assert stored.source.binding == PIN

    with sqlite3.connect(repo.db_path) as connection:
        row = connection.execute(
            """SELECT schema_version, template_id, template_version, template_digest,
                      brand_id, brand_version, brand_digest, spec_digest,
                      asset_manifest_digest
               FROM design_versioned_candidates WHERE document_id=?""",
            (stored.document_id,),
        ).fetchone()
        assert row[:4] == (3, PIN.template_id, PIN.version, PIN.digest)
        assert row[4:7] == (policy.pin.brand_id, policy.pin.version, policy.pin.digest)
        assert all(len(value) == 64 for value in row[7:])

    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    restored = reopened.get_versioned_candidate(stored.document_id)
    assert restored == stored
    assert reopened.read_versioned_candidate_assets(restored) == {"product": raw}
    with pytest.raises(NotFoundError):
        reopened.get(stored.document_id)


def test_unbranded_v3_candidate_does_not_require_brand_registry(repo):
    raw = png_bytes()
    stored = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    assert repo.get_versioned_candidate(stored.document_id) == stored


def test_exact_brand_registry_pin_is_required_before_asset_publication(repo):
    raw = png_bytes()
    document = candidate(raw, branded=True)
    with pytest.raises(InvalidCommandError):
        repo.create_versioned_candidate(
            document,
            catalog=CATALOG,
            assets={"product": raw},
            brand_registry=BrandRegistry(),
        )
    assert row_count(repo, "design_versioned_candidates") == 0
    assert list(repo.asset_dir.iterdir()) == []


def test_unknown_template_pin_is_rejected_before_asset_publication(repo):
    raw = png_bytes()
    forged = TemplateBinding(PIN.template_id, PIN.version, "0" * 64)
    document = candidate(raw, pin=forged)
    with pytest.raises(InvalidCommandError):
        repo.create_versioned_candidate(document, catalog=CATALOG, assets={"product": raw})
    assert row_count(repo, "design_versioned_candidates") == 0
    assert list(repo.asset_dir.iterdir()) == []


def test_asset_bytes_must_match_snapshot_before_publication(repo):
    raw = png_bytes()
    document = candidate(raw)
    other = png_bytes((180, 100, 40, 255))
    assert hashlib.sha256(other).hexdigest() != hashlib.sha256(raw).hexdigest()
    with pytest.raises(AssetInvalidError):
        repo.create_versioned_candidate(document, catalog=CATALOG, assets={"product": other})
    assert row_count(repo, "design_versioned_candidates") == 0
    assert list(repo.asset_dir.iterdir()) == []


def test_server_assigns_distinct_persistent_ids_for_identical_drafts(repo):
    raw = png_bytes()
    first = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    second = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    assert first.document_id != second.document_id
    assert row_count(repo, "design_versioned_candidates") == 2


def test_candidate_and_asset_index_rollback_together(repo):
    raw = png_bytes()
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute(
            """CREATE TRIGGER reject_v3_asset BEFORE INSERT
               ON design_versioned_candidate_assets
               BEGIN SELECT RAISE(ABORT, 'injected index failure'); END"""
        )
    with pytest.raises(StorageError):
        repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    assert row_count(repo, "design_versioned_candidates") == 0
    assert row_count(repo, "design_versioned_candidate_assets") == 0


def test_template_anchor_tampering_is_rejected_after_restart(repo):
    raw = png_bytes()
    stored = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute(
            "UPDATE design_versioned_candidates SET template_digest=? WHERE document_id=?",
            ("0" * 64, stored.document_id),
        )
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    with pytest.raises(StorageError):
        reopened.get_versioned_candidate(stored.document_id)


def test_brand_anchor_tampering_is_rejected_after_restart(repo):
    raw = png_bytes()
    policy = brand_policy()
    stored = repo.create_versioned_candidate(
        candidate(raw, branded=True),
        catalog=CATALOG,
        assets={"product": raw},
        brand_registry=BrandRegistry((policy,)),
    )
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute(
            "UPDATE design_versioned_candidates SET brand_digest=? WHERE document_id=?",
            ("0" * 64, stored.document_id),
        )
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    with pytest.raises(StorageError):
        reopened.get_versioned_candidate(stored.document_id)


def test_asset_file_tampering_is_rejected_after_restart(repo):
    raw = png_bytes()
    stored = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    asset_path = repo._asset_path(stored.asset_refs[0].sha256)
    asset_path.write_bytes(b"corrupt")
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    with pytest.raises(AssetInvalidError):
        reopened.read_versioned_candidate_assets(
            reopened.get_versioned_candidate(stored.document_id)
        )


def test_versioned_candidate_is_not_visible_to_legacy_document_apis(repo):
    raw = png_bytes()
    stored = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    with pytest.raises(NotFoundError):
        repo.get(stored.document_id)
    assert row_count(repo, "designs") == 0


def test_pre_receipt_v3_schema_migrates_without_fabricating_confirmation(repo):
    raw = png_bytes()
    stored = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    with sqlite3.connect(repo.db_path) as db:
        db.execute("DROP TABLE design_versioned_candidate_previews")
        db.execute("DROP INDEX idx_versioned_preview_receipt")
        db.execute("ALTER TABLE design_versioned_candidates DROP COLUMN preview_receipt_sha256")
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    assert reopened.get_versioned_candidate(stored.document_id) == stored
    assert reopened.read_versioned_candidate_assets(stored) == {"product": raw}
    with pytest.raises(NotFoundError):
        reopened.read_versioned_candidate_preview(stored.document_id)
    assert row_count(reopened, "design_versioned_candidate_previews") == 0
    second = reopened.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    assert second.document_id != stored.document_id


def test_asset_read_refuses_forged_v3_snapshot(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    payload = root.model_dump(mode="python")
    title = next(node for node in payload["nodes"] if node["role"] == "title")
    title["lines"][0]["text"] = "伪造标题"
    forged = VersionedDesignDocument.model_validate(payload)
    with pytest.raises(StorageError):
        repo.read_versioned_candidate_assets(forged)
    assert repo.read_versioned_candidate_assets(root) == {"product": raw}
