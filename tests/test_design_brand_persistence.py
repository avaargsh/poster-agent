"""Persistent brand policies share the existing revision/approval transaction."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from decimal import Decimal
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from app.designs.approvals import ApprovalRequest, snapshot_digests
from app.designs.brand_kit import parse_brand_kit
from app.designs.commands import (
    CommandBatch,
    Redo,
    RestoreRevision,
    SetNodeLock,
    SetPrice,
    SetStyle,
    SetText,
    TransformNode,
    Undo,
)
from app.designs.errors import ApprovalRequiredError, InvalidCommandError, StorageError
from app.designs.models import BrandPolicy, DesignDocument
from app.designs.proposals import EditProposalRequest
from app.designs.repository import DesignRepository
from app.designs.reviewer_auth import ReviewerContext
from app.designs.templates import create_template
from app.main import app


def make_policy(*, version=1, logo=None):
    kit = parse_brand_kit(
        json.dumps(
            {
                "brand_id": "synthetic-night",
                "version": version,
                "palette": {"background": "#102030", "foreground": "#fafafa", "accent": "#ffcc00"},
                "font_family": "Noto Sans CJK SC",
                "font_weights": [400],
                "logo": logo,
            }
        ).encode()
    )
    return BrandPolicy(kit=kit, pin=kit.binding)


@pytest.fixture
def repo(tmp_path):
    return DesignRepository(tmp_path / "designs.sqlite3", tmp_path / "assets")


@pytest.fixture
def product():
    buf = BytesIO()
    Image.new("RGB", (32, 32), "red").save(buf, format="PNG")
    return buf.getvalue()


def create(repo, product, **kwargs):
    return repo.create(
        title="夏日特惠", price=Decimal("19.90"), product_bytes=product, cta="立即购买", **kwargs
    )


def batch(revision, *ops, command_id="brand-edit-01", actor="user"):
    return CommandBatch(
        command_id=command_id, expected_revision=revision, actor=actor, operations=list(ops)
    )


def state(repo):
    with sqlite3.connect(repo.db_path) as db:
        return (
            db.execute("PRAGMA user_version").fetchone()[0],
            {
                table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in (
                    "designs",
                    "design_brand_bindings",
                    "heads",
                    "revisions",
                    "commands",
                    "assets",
                    "design_edit_proposals",
                    "design_approvals",
                    "design_background_candidates",
                )
            },
            {
                str(p.relative_to(repo.asset_dir)): p.read_bytes()
                for p in repo.asset_dir.rglob("*")
                if p.is_file()
            },
        )


def approve(repo, doc, id="brand-approval-01"):
    target = repo.approval_target(doc.document_id)
    return repo.approve(
        doc.document_id,
        ApprovalRequest(
            approval_id=id,
            expected_revision=doc.revision,
            spec_digest=target["spec_digest"],
            asset_manifest_digest=target["asset_manifest_digest"],
        ),
    )


def test_legacy_serialization_and_approval_digest_remain_byte_exact():
    doc = create_template(
        title="历史快照", price=Decimal("19.90"), product_asset_id="product", cta="立即购买"
    )
    assert doc.schema_version == 1
    assert "brand_policy" not in doc.model_dump(mode="json")
    assert (
        hashlib.sha256(doc.model_dump_json().encode()).hexdigest()
        == "51bf9c3393b809a58fffd6eb5cbee605440e3b0812af8500b406eea1d6613600"
    )
    assert snapshot_digests(doc) == (
        "13ab08bbd721aa5145aaeb99261abb56d186448c87ca17b3b2cb92ca817ba0d1",
        "e847d4b686f2527e7effeecaf08d71541297731038d5ee5c5ab314a503526ec0",
    )


def test_create_reopen_and_legacy_approval_preserved(repo, product):
    legacy = create(repo, product)
    approve(repo, legacy, "legacy-approval-01")
    before = repo.approval_target(legacy.document_id)
    policy = make_policy()
    branded = create(repo, product, brand_policy=policy)
    assert branded.schema_version == 2 and branded.brand_policy == policy
    assert branded.page.background == "#102030"
    assert {f.weight for f in branded.font_refs} == {400}
    assert next(n for n in branded.nodes if n.role == "price").color == "#ffcc00"
    assert state(repo)[0] == 2
    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    assert reopened.get(branded.document_id) == branded
    assert reopened.get(legacy.document_id) == legacy
    assert reopened.approval_target(legacy.document_id) == before
    assert reopened.read_assets(branded) == {"product": product}
    assert reopened.list_designs()["designs"]
    assert reopened.list_revisions(branded.document_id)["current_revision"] == 1


def test_model_requires_version_and_exact_policy_pairing(repo, product):
    branded = create(repo, product, brand_policy=make_policy())
    payload = branded.model_dump(mode="json")
    for bad in (
        {**payload, "schema_version": 1},
        {**payload, "brand_policy": None},
        {
            **payload,
            "brand_policy": {
                **payload["brand_policy"],
                "pin": {**payload["brand_policy"]["pin"], "digest": "0" * 64},
            },
        },
    ):
        with pytest.raises(ValidationError):
            DesignDocument.model_validate(bad)


@pytest.mark.parametrize(
    "operation",
    [
        SetPrice(price=Decimal("20.00"), source_text="20"),
        SetText(node_id="cta", text="立即抢购"),
        SetStyle(node_id="title", color="#ff0000"),
        SetStyle(node_id="price", font_size=40),
        TransformNode(node_id="product", x=30),
        SetNodeLock(node_id="cta", locked=True),
    ],
)
def test_brand_governed_command_failure_is_atomic(repo, product, operation):
    doc = create(repo, product, brand_policy=make_policy())
    approve(repo, doc)
    before = state(repo)
    # Valid first operation must not escape the rejected batch either.
    with pytest.raises(InvalidCommandError, match="BRAND_"):
        repo.execute(doc.document_id, batch(1, SetText(node_id="title", text="新品"), operation))
    assert state(repo) == before
    assert repo.approval_target(doc.document_id)["approved"] is True


def test_valid_commands_replay_undo_redo_restore_keep_immutable_policy(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    approve(repo, doc)
    cmd = batch(1, SetText(node_id="title", text="秋季上新"))
    result = repo.execute(doc.document_id, cmd)
    assert result.document.brand_policy == doc.brand_policy and result.document.revision == 2
    assert repo.execute(doc.document_id, cmd).replayed is True
    assert repo.approval_target(doc.document_id)["approved"] is False
    for expected_revision, operation in [
        (2, Undo()),
        (3, Redo()),
        (4, RestoreRevision(revision=1)),
    ]:
        out = repo.execute(
            doc.document_id,
            batch(expected_revision, operation, command_id=f"history-{expected_revision}"),
        )
        assert out.document.brand_policy == doc.brand_policy
        assert out.document.revision == expected_revision + 1
    assert repo.get(doc.document_id, 1) == doc


def test_brand_pin_is_part_of_spec_digest(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    newer = doc.model_copy(update={"brand_policy": make_policy(version=2)})
    assert snapshot_digests(newer)[0] != snapshot_digests(doc)[0]
    assert snapshot_digests(newer)[1] == snapshot_digests(doc)[1]


def test_proposals_use_same_validation_and_apply_path(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    before = state(repo)
    bad = EditProposalRequest(
        request_id="bad-proposal-01",
        expected_revision=1,
        summary="bad style",
        operations=[SetStyle(node_id="title", color="#ff0000")],
    )
    with pytest.raises(InvalidCommandError, match="BRAND_COLOR"):
        repo.propose_edit(doc.document_id, bad)
    assert state(repo) == before
    good = EditProposalRequest(
        request_id="good-proposal-01",
        expected_revision=1,
        summary="new title",
        operations=[SetText(node_id="title", text="新品上架")],
    )
    p = repo.propose_edit(doc.document_id, good)
    assert p["candidate_document"]["brand_policy"] == doc.brand_policy.model_dump(mode="json")
    out = repo.apply_edit_proposal(doc.document_id, p["proposal_id"])
    assert out.document.brand_policy == doc.brand_policy and out.document.revision == 2


def test_initial_unsupported_logo_rejected_before_asset_publication(repo, product):
    policy = make_policy(
        logo={"asset_id": "logo", "sha256": "a" * 64, "media_type": "image/png", "byte_size": 1}
    )
    before = state(repo)
    with pytest.raises(InvalidCommandError, match="BRAND_LOGO"):
        create(repo, product, brand_policy=policy)
    assert state(repo) == before


def test_history_restore_cannot_strip_brand_under_transaction(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    out = repo.execute(doc.document_id, batch(1, SetText(node_id="title", text="新版")))
    # Simulate historical corruption/unsupported legacy import, not a public API.
    payload = doc.model_dump(mode="json")
    payload.update(schema_version=1)
    payload.pop("brand_policy")
    with sqlite3.connect(repo.db_path) as db:
        db.execute(
            "UPDATE revisions SET document_json=? WHERE document_id=? AND revision=1",
            (json.dumps(payload), doc.document_id),
        )
    before = state(repo)
    with pytest.raises((InvalidCommandError, StorageError)):
        repo.execute(
            doc.document_id, batch(2, RestoreRevision(revision=1), command_id="restore-corrupt")
        )
    assert state(repo) == before
    assert repo.get(doc.document_id) == out.document


def test_tampered_brand_snapshot_refused_by_read_and_approval(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    payload = doc.model_dump(mode="json")
    payload["page"]["background"] = "#ffffff"
    with sqlite3.connect(repo.db_path) as db:
        db.execute(
            "UPDATE revisions SET document_json=? WHERE document_id=? AND revision=1",
            (json.dumps(payload), doc.document_id),
        )
    for read in (repo.get, repo.approval_target, repo.list_revisions):
        with pytest.raises(StorageError):
            read(doc.document_id)


def test_invalid_intermediate_operation_cannot_be_hidden_by_later_correction(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    before = state(repo)
    with pytest.raises(InvalidCommandError, match="BRAND_COLOR"):
        repo.execute(
            doc.document_id,
            batch(
                1,
                SetStyle(node_id="title", color="#ff0000"),
                SetStyle(node_id="title", color="#fafafa"),
            ),
        )
    assert state(repo) == before


def test_database_version_downgrade_refused_before_recovery_writes(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    with sqlite3.connect(repo.db_path) as db:
        db.execute("PRAGMA user_version=0")
    raw = repo.db_path.read_bytes()
    with pytest.raises(StorageError):
        DesignRepository(repo.db_path, repo.asset_dir)
    assert repo.db_path.read_bytes() == raw
    with pytest.raises(StorageError):
        repo.get(doc.document_id)


def test_changed_policy_in_snapshot_is_not_authoritative(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    payload = doc.model_dump(mode="json")
    # A valid self-consistent but different kit+pin must not replace the anchor.
    payload["brand_policy"] = make_policy(version=2).model_dump(mode="json")
    with sqlite3.connect(repo.db_path) as db:
        db.execute(
            "UPDATE revisions SET document_json=? WHERE document_id=?",
            (json.dumps(payload), doc.document_id),
        )
    with pytest.raises(StorageError, match="binding mismatch"):
        repo.get(doc.document_id)
    with pytest.raises(StorageError):
        repo.approval_target(doc.document_id)


def test_failed_initial_revision_rolls_back_brand_and_version(repo, product):
    with sqlite3.connect(repo.db_path) as db:
        db.execute(
            "CREATE TRIGGER fail_new_revision BEFORE INSERT ON revisions BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
        )
    before = state(repo)
    with pytest.raises(StorageError):
        create(repo, product, brand_policy=make_policy())
    # Existing content-addressed publication can leave an unreferenced file;
    # the document, anchor, revision, command and schema marker all roll back.
    assert state(repo)[:2] == before[:2]


def test_approved_svg_binds_branded_head_and_reapproval(repo, product):
    doc = create(repo, product, brand_policy=make_policy())
    approve(repo, doc)
    old_svg = repo.approved_svg(doc.document_id, 1)
    assert "#102030" in old_svg and "#ffcc00" in old_svg and "19.90" in old_svg
    out = repo.execute(doc.document_id, batch(1, SetText(node_id="title", text="新品")))
    with pytest.raises(ApprovalRequiredError):
        repo.approved_svg(doc.document_id, 2)
    approve(repo, out.document, "brand-approval-02")
    assert repo.approved_svg(doc.document_id, 2) != old_svg


def test_branded_background_apply_refused_before_prepare_or_publication(repo, product, monkeypatch):
    from app.designs import background_preview

    doc = create(repo, product, brand_policy=make_policy())
    reviewer = ReviewerContext("reviewer", "a" * 64)
    target = repo.approval_target(doc.document_id)
    approval = "brand-background-approval"
    repo.approve(
        doc.document_id,
        ApprovalRequest(
            approval_id=approval,
            expected_revision=1,
            spec_digest=target["spec_digest"],
            asset_manifest_digest=target["asset_manifest_digest"],
        ),
        reviewer=reviewer,
    )
    operation = "mask_" + "1" * 32
    stream = BytesIO()
    Image.new("RGB", (1024, 1024), "blue").save(stream, format="PNG")
    raw = stream.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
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
                doc.document_id,
                approval,
                reviewer.principal_id,
                reviewer.policy_digest,
                "b" * 64,
                "c" * 64,
                "d" * 64,
                "e" * 64,
                "fixture",
                "fixture/1",
                raw,
                digest,
            ),
        )

    def forbidden(*args, **kwargs):
        raise AssertionError("background preparation must not execute")

    monkeypatch.setattr(background_preview, "prepare_background_preview", forbidden)
    before = state(repo)
    with pytest.raises(InvalidCommandError, match="BRAND_BACKGROUND_IMAGE"):
        repo.apply_background_candidate(doc.document_id, 1, operation, digest, reviewer=reviewer)
    assert state(repo) == before


def test_existing_http_commands_enforce_seeded_brand_and_client_cannot_self_bind(
    repo, product, monkeypatch, tmp_path
):
    doc = create(repo, product, brand_policy=make_policy())
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "execution.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_DB", str(repo.db_path))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(repo.asset_dir))
    with TestClient(app) as client:
        get = client.get(f"/api/designs/{doc.document_id}")
        assert get.status_code == 200
        assert get.json()["document"]["brand_policy"] == doc.brand_policy.model_dump(mode="json")
        bad = batch(1, SetPrice(price=Decimal("20.00"), source_text="20"))
        resp = client.post(
            f"/api/designs/{doc.document_id}/commands", json=bad.model_dump(mode="json")
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["error"]["code"] == "INVALID_COMMAND"
        assert repo.get(doc.document_id) == doc
        good = batch(1, SetText(node_id="title", text="新品"), command_id="brand-http-good")
        resp = client.post(
            f"/api/designs/{doc.document_id}/commands", json=good.model_dump(mode="json")
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["document"]["revision"] == 2
        # Public V1 multipart creation does not accept a caller-supplied policy.
        created = client.post(
            "/api/designs",
            data={
                "title": "legacy",
                "price": "12.00",
                "brand_policy": doc.brand_policy.model_dump_json(),
            },
            files={"product": ("product.png", product, "image/png")},
        )
        assert created.status_code == 201, created.text
        assert created.json()["document"]["schema_version"] == 1
        assert "brand_policy" not in created.json()["document"]


def test_branded_background_candidate_admission_never_calls_model(repo, product, monkeypatch):
    from app.designs import background_candidates

    doc = create(repo, product, brand_policy=make_policy())
    reviewer = ReviewerContext("reviewer", "a" * 64)
    target = repo.approval_target(doc.document_id)
    repo.approve(
        doc.document_id,
        ApprovalRequest(
            approval_id="brand-background-admit",
            expected_revision=1,
            spec_digest=target["spec_digest"],
            asset_manifest_digest=target["asset_manifest_digest"],
        ),
        reviewer=reviewer,
    )
    payload = background_candidates.BackgroundCandidateRequest(
        operation_id="mask_" + "2" * 32,
        svg_sha256="b" * 64,
        png_sha256="c" * 64,
        mask_sha256="d" * 64,
        prompt="synthetic",
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("model or raster path must not execute")

    monkeypatch.setattr(background_candidates, "rasterize_svg", forbidden)
    monkeypatch.setattr(background_candidates, "local_client", forbidden)
    before = state(repo)
    with pytest.raises(InvalidCommandError, match="BRAND_BACKGROUND_IMAGE"):
        background_candidates.submit_candidate(
            repo,
            doc.document_id,
            1,
            payload,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            model="fixture",
        )
    assert state(repo) == before
