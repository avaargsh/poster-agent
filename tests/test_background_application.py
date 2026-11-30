"""Real SQLite acceptance of an explicitly authorized background application."""

import hashlib
import sqlite3
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.designs import background_preview
from app.designs.approvals import ApprovalRequest
from app.designs.commands import CommandBatch, Undo
from app.designs.errors import (
    IdempotencyConflictError,
    NotFoundError,
    RevisionConflictError,
    StorageError,
)
from app.designs.models import AssetRef, DesignDocument, ImageNode
from app.designs.repository import DesignRepository
from app.designs.reviewer_auth import ReviewerContext


def _png(color):
    stream = BytesIO()
    Image.new("RGB", (1024, 1024), color).save(stream, format="PNG")
    return stream.getvalue()


@pytest.fixture
def scene(tmp_path, monkeypatch):
    repo = DesignRepository(tmp_path / "design.sqlite3", tmp_path / "assets")
    document = repo.create(title="Demo", price=Decimal("12"), product_bytes=_png("red"))
    doc = document.document_id
    reviewer = ReviewerContext("reviewer", "a" * 64)
    target = repo.approval_target(doc)
    approval = "approval-background-fixture"
    repo.approve(
        doc,
        ApprovalRequest(
            approval_id=approval,
            expected_revision=1,
            spec_digest=target["spec_digest"],
            asset_manifest_digest=target["asset_manifest_digest"],
        ),
        reviewer=reviewer,
    )
    operation = "mask_" + "1" * 32
    candidate = _png("blue")
    digest = hashlib.sha256(candidate).hexdigest()
    with repo._write_transaction() as db:
        db.execute(
            """
            INSERT INTO design_background_candidates (
                operation_id, document_id, revision, approval_id, principal_id,
                policy_digest, request_fingerprint, svg_sha256, png_sha256,
                mask_sha256, model_name, rasterizer, status, candidate_png, candidate_sha256
            ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'EXECUTED', ?, ?)
            """,
            (
                operation,
                doc,
                approval,
                reviewer.principal_id,
                reviewer.policy_digest,
                "b" * 64,
                "c" * 64,
                "d" * 64,
                "e" * 64,
                "fixture",
                "fixture/1",
                candidate,
                digest,
            ),
        )
    calls = []

    def verified(source, assets, receipt, png):
        assert source == document
        assert set(assets) == {"product"}
        assert receipt["operation_id"] == operation
        assert png == candidate
        calls.append(operation)
        ref = AssetRef(
            asset_id="bg_" + digest[:60],
            sha256=digest,
            media_type="image/png",
            byte_size=len(candidate),
        )
        node = ImageNode(
            node_id="background_asset",
            role="background",
            x=0,
            y=0,
            width=1024,
            height=1024,
            asset_id=ref.asset_id,
        )
        payload = source.model_dump()
        payload["nodes"] = [node.model_dump()] + [n.model_dump() for n in source.nodes]
        payload["asset_refs"] = [r.model_dump() for r in source.asset_refs] + [ref.model_dump()]
        return background_preview.BackgroundPreview(
            DesignDocument.model_validate(payload), ref, candidate, None
        )

    monkeypatch.setattr(background_preview, "prepare_background_preview", verified)
    return repo, document, reviewer, operation, digest, calls


def _apply(repo, doc, reviewer, operation, digest):
    return repo.apply_background_candidate(
        doc.document_id, doc.revision, operation, digest, reviewer=reviewer
    )


def test_apply_commits_asset_and_unapproved_revision_once(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    result = _apply(repo, doc, reviewer, operation, digest)
    assert result.document.revision == 2
    assert result.document.nodes[1:] == doc.nodes
    assert result.replayed is False
    assert repo.get(doc.document_id, 1) == doc
    assert repo.approval_target(doc.document_id)["approved"] is False
    assert repo.read_assets(result.document)["bg_" + digest[:60]] == _png("blue")
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    replay = _apply(reopened, doc, reviewer, operation, digest)
    assert replay.replayed is True
    assert replay.document == result.document
    assert calls == [operation]
    assert reopened.list_revisions(doc.document_id)["revisions"][0]["operations"] == [
        "apply_background_candidate"
    ]
    undo = reopened.execute(
        doc.document_id,
        CommandBatch(
            command_id="undo-background", expected_revision=2, actor="user", operations=[Undo()]
        ),
    )
    assert undo.document.revision == 3
    assert undo.document.nodes == doc.nodes
    assert reopened.read_assets(undo.document) == repo.read_assets(doc)


def test_apply_rejects_other_reviewer_wrong_digest_and_stale_head(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    with pytest.raises(NotFoundError):
        _apply(repo, doc, ReviewerContext("another", reviewer.policy_digest), operation, digest)
    with pytest.raises(IdempotencyConflictError):
        _apply(repo, doc, reviewer, operation, "0" * 64)
    repo.execute(
        doc.document_id,
        CommandBatch(
            command_id="advance-head",
            expected_revision=1,
            actor="user",
            operations=[{"op": "set_text", "node_id": "title", "text": "Changed"}],
        ),
    )
    with pytest.raises(RevisionConflictError):
        _apply(repo, doc, reviewer, operation, digest)
    assert calls == []
    assert repo.get(doc.document_id).revision == 2


def test_failed_commit_rolls_back_asset_index_and_head(scene, monkeypatch):
    repo, doc, reviewer, operation, digest, _ = scene

    def failed(*args, **kwargs):
        raise sqlite3.OperationalError("synthetic transaction failure")

    with monkeypatch.context() as patch:
        patch.setattr(repo, "_commit_revision", failed)
        with pytest.raises(StorageError):
            _apply(repo, doc, reviewer, operation, digest)
    assert repo.get(doc.document_id) == doc
    assert repo.approval_target(doc.document_id)["approved"] is True
    with repo._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM commands").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 1
    assert _apply(repo, doc, reviewer, operation, digest).document.revision == 2
