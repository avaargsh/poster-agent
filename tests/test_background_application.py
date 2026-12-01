"""Real SQLite acceptance of an explicitly authorized background application."""

import hashlib
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.designs import background_preview
from app.designs.approvals import ApprovalRequest
from app.designs.commands import CommandBatch, Undo
from app.designs.errors import (
    ApprovalRequiredError,
    IdempotencyConflictError,
    InvalidCommandError,
    NotFoundError,
    RevisionConflictError,
    StorageError,
)
from app.designs.models import AssetRef, DesignDocument, ImageNode
from app.designs.rasterization import RasterArtifact
from app.designs.repair_sessions import RepairSessionStore
from app.designs.repository import DesignRepository
from app.designs.reviewer_auth import ReviewerContext
from app.designs.visual_critic import VisualSourceMismatch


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
        raster = RasterArtifact(candidate, "f" * 64, digest, "fixture/1", 1024, 1024)
        return background_preview.BackgroundPreview(
            DesignDocument.model_validate(payload), ref, candidate, raster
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


def test_failed_commit_rolls_back_asset_index_and_head(scene):
    repo, doc, reviewer, operation, digest, _ = scene

    # Abort the final command INSERT, after revision and head writes.
    with repo._write_transaction() as db:
        db.execute(
            """
            CREATE TRIGGER fail_application_receipt BEFORE INSERT ON commands
            WHEN NEW.command_id LIKE 'apply_mask_%'
            BEGIN
                SELECT RAISE(ABORT, 'synthetic receipt failure');
            END
            """
        )
    with pytest.raises(StorageError):
        _apply(repo, doc, reviewer, operation, digest)
    assert repo.get(doc.document_id) == doc
    assert repo.approval_target(doc.document_id)["approved"] is True
    with repo._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM commands").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 1
    with repo._write_transaction() as db:
        assert db.execute("SELECT undo_stack, redo_stack FROM heads").fetchone()[:] == ("[]", "[]")
        db.execute("DROP TRIGGER fail_application_receipt")
    assert _apply(repo, doc, reviewer, operation, digest).document.revision == 2


def test_replay_rejects_rotated_policy_and_corrupted_candidate(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    result = _apply(repo, doc, reviewer, operation, digest)
    assert result.document.revision == 2

    with pytest.raises(NotFoundError):
        _apply(repo, doc, ReviewerContext(reviewer.principal_id, "f" * 64), operation, digest)
    with repo._write_transaction() as db:
        db.execute(
            "UPDATE design_background_candidates SET candidate_png = ? WHERE operation_id = ?",
            (_png("green"), operation),
        )
    with pytest.raises(StorageError):
        _apply(repo, doc, reviewer, operation, digest)
    assert repo.get(doc.document_id) == result.document
    assert calls == [operation]


def test_normal_command_cannot_reserve_background_application_identity(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    command = CommandBatch(
        command_id="apply_" + operation,
        expected_revision=1,
        actor="user",
        operations=[{"op": "set_text", "node_id": "title", "text": "Unexpected"}],
    )
    with pytest.raises(InvalidCommandError):
        repo.execute(doc.document_id, command)
    assert repo.get(doc.document_id) == doc
    assert calls == []
    result = _apply(repo, doc, reviewer, operation, digest)
    assert result.document.revision == 2
    assert result.command_id == command.command_id
    with pytest.raises(IdempotencyConflictError):
        repo.execute(doc.document_id, command)
    assert repo.get(doc.document_id) == result.document


def test_read_application_receipt_is_read_only_and_survives_newer_head(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    args = (doc.document_id, doc.revision, operation, digest)
    with pytest.raises(NotFoundError):
        repo.read_background_application(*args, reviewer=reviewer)
    assert calls == []
    applied = _apply(repo, doc, reviewer, operation, digest)
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    receipt = reopened.read_background_application(*args, reviewer=reviewer)
    assert receipt == {
        "document_id": doc.document_id,
        "source_revision": 1,
        "operation_id": operation,
        "candidate_sha256": digest,
        "command_id": applied.command_id,
        "applied_revision": 2,
        "current_revision": 2,
        "quality_verified": False,
        "release_ready": False,
    }
    reopened.execute(
        doc.document_id,
        CommandBatch(
            command_id="advance-after-application",
            expected_revision=2,
            actor="user",
            operations=[Undo()],
        ),
    )
    assert reopened.read_background_application(*args, reviewer=reviewer) == {
        **receipt,
        "current_revision": 3,
    }
    assert reopened.get(doc.document_id).revision == 3
    assert calls == [operation]


def test_read_application_receipt_rejects_wrong_identity_and_corrupt_journal(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    _apply(repo, doc, reviewer, operation, digest)
    args = (doc.document_id, doc.revision, operation, digest)
    for other in (
        ReviewerContext("another", reviewer.policy_digest),
        ReviewerContext(reviewer.principal_id, "f" * 64),
    ):
        with pytest.raises(NotFoundError):
            repo.read_background_application(*args, reviewer=other)
    with pytest.raises(IdempotencyConflictError):
        repo.read_background_application(*args[:3], "0" * 64, reviewer=reviewer)
    with repo._write_transaction() as db:
        db.execute(
            "UPDATE commands SET result_revision = 1 WHERE document_id = ? AND command_id = ?",
            (doc.document_id, "apply_" + operation),
        )
    with pytest.raises(StorageError):
        repo.read_background_application(*args, reviewer=reviewer)
    assert repo.get(doc.document_id).revision == 2
    assert calls == [operation]


def _approve_applied(repo, document_id, reviewer):
    target = repo.approval_target(document_id)
    repo.approve(
        document_id,
        ApprovalRequest(
            approval_id="approval-background-revalidation",
            expected_revision=target["revision"],
            spec_digest=target["spec_digest"],
            asset_manifest_digest=target["asset_manifest_digest"],
        ),
        reviewer=reviewer,
    )


def test_verify_transition_requires_new_approval_and_same_owner(scene):
    repo, doc, reviewer, operation, digest, calls = scene
    args = (doc.document_id, doc.revision, operation, digest)
    _apply(repo, doc, reviewer, operation, digest)
    with pytest.raises(ApprovalRequiredError):
        repo.verify_background_application_transition(*args, reviewer=reviewer)
    _approve_applied(repo, doc.document_id, reviewer)
    with pytest.raises(NotFoundError):
        repo.verify_background_application_transition(
            *args, reviewer=ReviewerContext("another", reviewer.policy_digest)
        )
    proof = repo.verify_background_application_transition(*args, reviewer=reviewer)
    assert proof["operation_id"] == operation
    assert proof["source_revision"] == 1
    assert proof["applied_revision"] == 2
    assert proof["source_approval_id"] == "approval-background-fixture"
    assert proof["result_approval_id"] == "approval-background-revalidation"
    assert proof["source_png_sha256"] == "d" * 64
    assert proof["result_png_sha256"] == digest
    assert proof["rasterizer"] == "fixture/1"
    assert proof["quality_verified"] is False
    assert proof["release_ready"] is False
    assert repo.get(doc.document_id).revision == 2
    assert calls == [operation, operation]


@pytest.mark.parametrize("revision", [1, 2])
def test_verify_transition_rejects_rotated_historical_approval(scene, revision):
    repo, doc, reviewer, operation, digest, _ = scene
    _apply(repo, doc, reviewer, operation, digest)
    _approve_applied(repo, doc.document_id, reviewer)
    with repo._write_transaction() as db:
        db.execute(
            """
            UPDATE design_approval_attributions SET policy_digest = ?
            WHERE document_id = ? AND approval_id IN (
                SELECT approval_id FROM design_approvals
                WHERE document_id = ? AND revision = ?
            )
            """,
            ("f" * 64, doc.document_id, doc.document_id, revision),
        )
    with pytest.raises(ApprovalRequiredError):
        repo.verify_background_application_transition(
            doc.document_id, doc.revision, operation, digest, reviewer=reviewer
        )
    assert repo.get(doc.document_id).revision == 2


def test_session_resolves_only_exact_committed_background_raster(scene):
    repo, doc, reviewer, operation, digest, _ = scene
    _apply(repo, doc, reviewer, operation, digest)
    _approve_applied(repo, doc.document_id, reviewer)
    session = RepairSessionStore(
        repo, doc.document_id, reviewer.principal_id, reviewer.policy_digest
    )
    before = {
        "document_id": doc.document_id,
        "revision": 1,
        "approval_id": "approval-background-fixture",
        "svg_sha256": "c" * 64,
        "png_sha256": "d" * 64,
        "rasterizer": "fixture/1",
    }
    after = {
        **before,
        "revision": 2,
        "approval_id": "approval-background-revalidation",
        "svg_sha256": "f" * 64,
        "png_sha256": digest,
    }
    with repo._write_transaction() as db:
        evidence = session._background_transition(db, before, after)
        assert evidence.operation_id == operation
        assert evidence.matches(before, after)
        with pytest.raises(VisualSourceMismatch):
            session._background_transition(db, before, {**after, "svg_sha256": "0" * 64})

    repo.execute(
        doc.document_id,
        CommandBatch(
            command_id="undo-verified-background",
            expected_revision=2,
            actor="user",
            operations=[Undo()],
        ),
    )
    with repo._write_transaction() as db:
        assert session._background_transition(db, after, {**after, "revision": 3}) is None

@pytest.mark.parametrize(
    "statement,params",
    [
        ("UPDATE commands SET result_revision = ? WHERE command_id = ?", (1,)),
        ("UPDATE commands SET request_json = ? WHERE command_id = ?", ("{}",)),
        ("UPDATE commands SET actor = ? WHERE command_id = ?", ("agent",)),
        ("UPDATE revisions SET parent_revision = ? WHERE command_id = ?", (None,)),
    ],
)
def test_apply_replay_rejects_corrupted_committed_receipt(scene, statement, params):
    repo, doc, reviewer, operation, digest, calls = scene
    applied = _apply(repo, doc, reviewer, operation, digest)
    with repo._write_transaction() as db:
        db.execute(statement, (*params, applied.command_id))
    with pytest.raises(StorageError):
        _apply(repo, doc, reviewer, operation, digest)
    with pytest.raises(StorageError):
        repo.read_background_application(
            doc.document_id, doc.revision, operation, digest, reviewer=reviewer
        )
    assert repo.get(doc.document_id) == applied.document
    assert calls == [operation]

