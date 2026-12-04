"""SQLite persistence tests for the isolated V3 candidate store."""

from __future__ import annotations

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from PIL import Image

from app.designs.brand_registry import BrandRegistry
from app.designs.errors import (
    AssetInvalidError,
    InvalidCommandError,
    LockedNodeError,
    NotFoundError,
    RevisionConflictError,
    StorageError,
)
from app.designs.models import (
    BrandKit,
    BrandPalette,
    BrandPolicy,
    PinnedTemplateSource,
    VersionedDesignDocument,
)
from app.designs.repository import DesignRepository
from app.designs.template_catalog import Catalog, builtin_catalog
from app.designs.template_identity import TemplateBinding

CATALOG = builtin_catalog()
PIN = CATALOG.bindings()[0]


def png_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("RGBA", (32, 24), (40, 100, 180, 255)).save(buffer, format="PNG")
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
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM designs").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM design_brand_bindings").fetchone()[0] == 0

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
    with pytest.raises(AssetInvalidError):
        repo.create_versioned_candidate(
            document, catalog=CATALOG, assets={"product": raw + b"corrupt"}
        )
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


def test_title_edit_preserves_initial_snapshot_and_historical_versions(repo):
    raw = png_bytes()
    policy = brand_policy()
    registry = BrandRegistry((policy,))
    root = repo.create_versioned_candidate(
        candidate(raw, branded=True),
        catalog=CATALOG,
        assets={"product": raw},
        brand_registry=registry,
    )
    second = repo.set_versioned_title(
        root.document_id,
        expected_revision=1,
        title="第二版",
        catalog=CATALOG,
        brand_registry=registry,
    )
    third = repo.set_versioned_title(
        root.document_id,
        expected_revision=2,
        title="第三版",
        catalog=CATALOG,
        brand_registry=registry,
    )
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    assert reopened.get_versioned_candidate(root.document_id) == root
    assert reopened.get_versioned_revision(root.document_id, revision=1) == root
    assert reopened.get_versioned_revision(root.document_id, revision=2) == second
    assert reopened.get_versioned_revision(root.document_id) == third
    assert third.revision == 3
    assert next(node for node in third.nodes if node.role == "title").plain_text == "第三版"
    assert third.source == root.source
    assert third.brand_policy == root.brand_policy
    assert third.asset_refs == root.asset_refs
    assert third.facts == root.facts
    assert [n for n in third.nodes if n.role != "title"] == [
        n for n in root.nodes if n.role != "title"
    ]
    assert row_count(repo, "designs") == 0
    assert row_count(repo, "design_approvals") == 0


def test_concurrent_title_edit_has_exactly_one_cas_winner(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    other = DesignRepository(repo.db_path, repo.asset_dir)

    def write(store, title):
        try:
            return store.set_versioned_title(
                root.document_id, expected_revision=1, title=title, catalog=CATALOG
            )
        except RevisionConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(write, repo, "甲")
        second = executor.submit(write, other, "乙")
        results = [first.result(), second.result()]
    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert repo.get_versioned_revision(root.document_id) == winners[0]
    assert winners[0].revision == 2
    assert row_count(repo, "design_versioned_title_revisions") == 1


def test_title_edit_rejects_stale_invalid_or_locked_inputs(repo):
    raw = png_bytes()
    payload = candidate(raw).model_dump(mode="python")
    next(node for node in payload["nodes"] if node["role"] == "title")["locked"] = True
    root = repo.create_versioned_candidate(
        VersionedDesignDocument.model_validate(payload),
        catalog=CATALOG,
        assets={"product": raw},
    )
    with pytest.raises(LockedNodeError):
        repo.set_versioned_title(
            root.document_id, expected_revision=1, title="新版", catalog=CATALOG
        )
    unlocked = repo.create_versioned_candidate(
        candidate(raw), catalog=CATALOG, assets={"product": raw}
    )
    with pytest.raises(RevisionConflictError):
        repo.set_versioned_title(
            unlocked.document_id, expected_revision=2, title="新版", catalog=CATALOG
        )
    for title in ("", "\n", "新品"):
        with pytest.raises(InvalidCommandError):
            repo.set_versioned_title(
                unlocked.document_id, expected_revision=1, title=title, catalog=CATALOG
            )
    assert row_count(repo, "design_versioned_title_revisions") == 0


def test_title_edit_requires_current_exact_template_and_brand_authority(repo):
    raw = png_bytes()
    policy = brand_policy()
    registry = BrandRegistry((policy,))
    root = repo.create_versioned_candidate(
        candidate(raw, branded=True),
        catalog=CATALOG,
        assets={"product": raw},
        brand_registry=registry,
    )
    other_pin = CATALOG.bindings()[1]
    other_catalog = Catalog(((other_pin, CATALOG.export_record(other_pin)),))
    with pytest.raises(InvalidCommandError):
        repo.set_versioned_title(
            root.document_id,
            expected_revision=1,
            title="新版",
            catalog=other_catalog,
            brand_registry=registry,
        )
    with pytest.raises(InvalidCommandError):
        repo.set_versioned_title(
            root.document_id,
            expected_revision=1,
            title="新版",
            catalog=CATALOG,
            brand_registry=BrandRegistry(),
        )
    assert repo.get_versioned_revision(root.document_id) == root


def test_title_edit_rolls_back_if_head_publication_fails(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute(
            """CREATE TRIGGER reject_title_head BEFORE INSERT
               ON design_versioned_title_heads
               BEGIN SELECT RAISE(ABORT, 'injected head failure'); END"""
        )
    with pytest.raises(StorageError):
        repo.set_versioned_title(
            root.document_id, expected_revision=1, title="新版", catalog=CATALOG
        )
    assert row_count(repo, "design_versioned_title_revisions") == 0
    assert repo.get_versioned_revision(root.document_id) == root


def test_title_history_detects_tampered_revision(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    repo.set_versioned_title(root.document_id, expected_revision=1, title="新版", catalog=CATALOG)
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute(
            "UPDATE design_versioned_title_revisions SET title=? WHERE document_id=?",
            ("被篡改", root.document_id),
        )
    with pytest.raises(StorageError):
        repo.get_versioned_revision(root.document_id)


def test_title_edit_rejects_corrupt_asset_before_committing(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    repo._asset_path(root.asset_refs[0].sha256).write_bytes(b"corrupt")
    with pytest.raises(AssetInvalidError):
        repo.set_versioned_title(
            root.document_id, expected_revision=1, title="新版", catalog=CATALOG
        )
    assert repo.get_versioned_revision(root.document_id) == root


def test_title_revision_reads_the_same_verified_content_addressed_assets(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    updated = repo.set_versioned_title(
        root.document_id, expected_revision=1, title="新版", catalog=CATALOG
    )

    historical = repo.get_versioned_revision(root.document_id, revision=1)
    assert repo.read_versioned_candidate_assets(historical) == {"product": raw}
    assert repo.read_versioned_candidate_assets(updated) == {"product": raw}

    forged_payload = updated.model_dump(mode="python")
    next(node for node in forged_payload["nodes"] if node["role"] == "title")["lines"][0][
        "text"
    ] = "伪造标题"
    forged = VersionedDesignDocument.model_validate(forged_payload)
    with pytest.raises(StorageError):
        repo.read_versioned_candidate_assets(forged)


@pytest.mark.parametrize("tamper", ["missing", "ahead", "behind"])
def test_title_history_rejects_missing_or_inconsistent_head(repo, tamper):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    repo.set_versioned_title(root.document_id, expected_revision=1, title="新版", catalog=CATALOG)
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        if tamper == "missing":
            connection.execute(
                "DELETE FROM design_versioned_title_heads WHERE document_id=?",
                (root.document_id,),
            )
        else:
            revision = 3 if tamper == "ahead" else 1
            connection.execute(
                "UPDATE design_versioned_title_heads SET revision=? WHERE document_id=?",
                (revision, root.document_id),
            )
    with pytest.raises(StorageError):
        repo.get_versioned_revision(root.document_id)


def test_title_history_rejects_revision_gap_and_extra_rows(repo):
    raw = png_bytes()
    root = repo.create_versioned_candidate(candidate(raw), catalog=CATALOG, assets={"product": raw})
    repo.set_versioned_title(root.document_id, expected_revision=1, title="第二版", catalog=CATALOG)
    repo.set_versioned_title(root.document_id, expected_revision=2, title="第三版", catalog=CATALOG)
    with sqlite3.connect(repo.db_path) as connection:
        connection.execute(
            "UPDATE design_versioned_title_revisions SET revision=4 "
            "WHERE document_id=? AND revision=3",
            (root.document_id,),
        )
        connection.execute(
            "UPDATE design_versioned_title_heads SET revision=4 WHERE document_id=?",
            (root.document_id,),
        )
    with pytest.raises(StorageError):
        repo.get_versioned_revision(root.document_id)
