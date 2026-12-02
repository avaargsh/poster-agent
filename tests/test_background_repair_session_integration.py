"""Real SQLite and CairoSVG repair-session acceptance; model outputs are synthetic."""

import hashlib
import json
from contextlib import nullcontext
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.designs import background_candidates
from app.designs.approvals import ApprovalRequest
from app.designs.background_candidates import BackgroundCandidateRequest, submit_candidate
from app.designs.background_mask import plan_background_mask
from app.designs.errors import ApprovalRequiredError, AssetInvalidError, NotFoundError, StorageError
from app.designs.rasterization import rasterize_svg
from app.designs.repair_progress import RepairRunRef
from app.designs.repair_sessions import AppendRepairRun, CreateRepairSession, RepairSessionStore
from app.designs.repository import DesignRepository
from app.designs.reviewer_auth import ReviewerContext
from app.designs.visual_critic import VisualSourceMismatch
from app.designs.visual_runs import VisualRunJournal, VisualRunRequest, _fingerprint
from app.designs.vlm_local import load_vlm_profile
from app.mask_composite import compose_masked_candidate, read_binary_mask
from app.masked_repair import MaskedRepairResult


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _approve(repo, doc, reviewer, approval_id):
    target = repo.approval_target(doc.document_id)
    repo.approve(
        doc.document_id,
        ApprovalRequest(
            approval_id=approval_id,
            expected_revision=doc.revision,
            spec_digest=target["spec_digest"],
            asset_manifest_digest=target["asset_manifest_digest"],
        ),
        reviewer=reviewer,
    )


def _visual_run(repo, doc, reviewer, operation, severity, *, deployment_digest=None):
    raster = rasterize_svg(
        repo.approved_svg(
            doc.document_id, doc.revision, required_policy_digest=reviewer.policy_digest
        )
    )
    profile = load_vlm_profile(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "vllm",
                "model": "fixture/vision",
                "deployment_digest": deployment_digest or ("sha256:" + "a" * 64),
            }
        )
    )
    request = VisualRunRequest(
        operation_id=operation, svg_sha256=raster.svg_sha256, png_sha256=raster.png_sha256
    )
    journal = VisualRunJournal(repo)
    _, admitted = journal.begin(
        doc.document_id,
        doc.revision,
        request,
        principal=reviewer.principal_id,
        policy=reviewer.policy_digest,
        fingerprint=_fingerprint(
            doc.document_id,
            doc.revision,
            request,
            reviewer.principal_id,
            reviewer.policy_digest,
            profile.fingerprint,
        ),
        rasterizer=raster.rasterizer,
        model_name=profile.model,
        model_profile_sha256=profile.fingerprint,
    )
    assert admitted
    run = journal.finish(
        operation,
        status="EXECUTED",
        findings=[
            {
                "finding_id": "contrast-1",
                "category": "contrast",
                "severity": severity,
                "confidence": 0.72,
                "explanation": "Synthetic contrast observation",
                "region": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.2},
                "suggested_action": "REVIEW_STYLE",
            }
        ],
        runtime={
            "source": "local_vllm",
            "operator_deployment_digest": profile.digest,
            "execution_evidence": "OPERATOR_LOCAL_NOT_ATTESTED",
            "attested": False,
        },
    )
    assert run["status"] == "EXECUTED"
    return RepairRunRef(revision=doc.revision, operation_id=operation)


def test_verified_background_application_revalidates_existing_session(tmp_path, monkeypatch):
    pytest.importorskip("cairosvg")
    repo = DesignRepository(tmp_path / "design.sqlite3", tmp_path / "assets")
    product = BytesIO()
    Image.new("RGBA", (16, 16), (210, 40, 70, 128)).save(product, format="PNG")
    original = repo.create(title="Demo", price=Decimal("12"), product_bytes=product.getvalue())
    reviewer = ReviewerContext("reviewer", "a" * 64)
    doc_id = original.document_id
    _approve(repo, original, reviewer, "approval-background-baseline")
    baseline = _visual_run(repo, original, reviewer, "vlm_" + "1" * 32, "major")
    store = RepairSessionStore(repo, doc_id, reviewer.principal_id, reviewer.policy_digest)
    session_id = "repair_" + "1" * 32
    initial, created = store.create(
        CreateRepairSession(session_id=session_id, baseline=baseline, max_rounds=2)
    )
    assert created and initial["version"] == 1 and initial["state"] == "OPEN"

    svg = repo.approved_svg(doc_id, 1, required_policy_digest=reviewer.policy_digest)
    raster = rasterize_svg(svg)
    mask = plan_background_mask(original, svg, raster)
    operation = "mask_" + "1" * 32
    request = BackgroundCandidateRequest(
        operation_id=operation,
        svg_sha256=raster.svg_sha256,
        png_sha256=raster.png_sha256,
        mask_sha256=_sha(mask.png),
        prompt="Use a teal background",
    )
    calls = []

    def synthetic_edit(client, model, source, mask_blob, prompt):
        calls.append(model)
        with Image.open(BytesIO(source)) as image:
            before = image.convert("RGB")
        binary = read_binary_mask(mask_blob, before.size)
        edited = Image.new("RGB", before.size, "#2a7d9f")
        return MaskedRepairResult(
            compose_masked_candidate(before, edited, binary),
            _sha(source),
            _sha(mask_blob),
            binary.histogram()[255],
        )

    monkeypatch.setattr(background_candidates, "local_client", lambda: nullcontext(None))
    monkeypatch.setattr(background_candidates, "execute_masked_repair", synthetic_edit)
    receipt, admitted = submit_candidate(
        repo,
        doc_id,
        1,
        request,
        principal=reviewer.principal_id,
        policy=reviewer.policy_digest,
        model="fixture/edit",
    )
    assert admitted and receipt["status"] == "EXECUTED"
    digest = receipt["candidate_sha256"]
    applied = repo.apply_background_candidate(doc_id, 1, operation, digest, reviewer=reviewer)
    assert applied.document.revision == 2 and not applied.replayed
    assert repo.approval_target(doc_id)["approved"] is False
    with pytest.raises(ApprovalRequiredError):
        repo.verify_background_application_transition(
            doc_id, 1, operation, digest, reviewer=reviewer
        )
    _approve(repo, applied.document, reviewer, "approval-background-result")
    after = _visual_run(repo, applied.document, reviewer, "vlm_" + "2" * 32, "minor")
    payload = AppendRepairRun(expected_version=1, run=after)

    # A damaged historical mask must not consume the remaining round budget.
    with repo._write_transaction() as db:
        db.execute(
            "UPDATE design_background_candidates SET mask_sha256 = ? WHERE operation_id = ?",
            ("0" * 64, operation),
        )
    with pytest.raises(StorageError):
        store.append(session_id, payload)
    assert store.get(session_id)["version"] == 1
    with repo._write_transaction() as db:
        db.execute(
            "UPDATE design_background_candidates SET mask_sha256 = ? WHERE operation_id = ?",
            (request.mask_sha256, operation),
        )
    # A different reviewer or policy cannot extend the session.
    for principal, policy in (
        ("another-reviewer", reviewer.policy_digest),
        (reviewer.principal_id, "f" * 64),
    ):
        other = RepairSessionStore(repo, doc_id, principal, policy)
        with pytest.raises(NotFoundError):
            other.append(session_id, payload)
        assert store.get(session_id)["version"] == 1

    # Corrupt each historical binding independently and restore the fixture
    # only after verifying that no observation or round was consumed.
    with repo._write_transaction() as db:
        candidate_bytes = db.execute(
            "SELECT candidate_png FROM design_background_candidates WHERE operation_id = ?",
            (operation,),
        ).fetchone()[0]
    for statement, identity, damaged, restored in (
        ("UPDATE commands SET actor = ? WHERE command_id = ?", applied.command_id, "agent", "user"),
        (
            "UPDATE revisions SET parent_revision = ? WHERE command_id = ?",
            applied.command_id,
            None,
            1,
        ),
        (
            "UPDATE design_background_candidates SET candidate_png = ? WHERE operation_id = ?",
            operation,
            b"corrupt",
            candidate_bytes,
        ),
    ):
        with repo._write_transaction() as db:
            db.execute(statement, (damaged, identity))
        with pytest.raises(StorageError):
            store.append(session_id, payload)
        assert store.get(session_id)["version"] == 1
        assert store.get(session_id)["remaining_rounds"] == 2
        with repo._write_transaction() as db:
            db.execute(statement, (restored, identity))

    # A missing or changed indexed asset is not a comparable repair.
    for ref in applied.document.asset_refs:
        asset_path = repo._asset_path(ref.sha256)
        asset_bytes = asset_path.read_bytes()
        asset_path.write_bytes(b"corrupt")
        try:
            with pytest.raises(AssetInvalidError):
                store.append(session_id, payload)
            assert store.get(session_id)["version"] == 1
            assert store.get(session_id)["remaining_rounds"] == 2
        finally:
            asset_path.write_bytes(asset_bytes)

    # A valid but differently configured critic cannot consume a background repair round.
    incompatible = _visual_run(
        repo,
        applied.document,
        reviewer,
        "vlm_" + "3" * 32,
        "minor",
        deployment_digest="sha256:" + "b" * 64,
    )
    with pytest.raises(VisualSourceMismatch):
        store.append(session_id, AppendRepairRun(expected_version=1, run=incompatible))
    unchanged = store.get(session_id)
    assert unchanged["version"] == 1
    assert unchanged["remaining_rounds"] == 2
    assert unchanged["state"] == "OPEN"
    assert unchanged["runs"] == initial["runs"]

    report = store.append(session_id, payload)
    comparison = report["comparisons"][0]
    assert comparison["trend"] == "IMPROVED"
    assert comparison["background_transition"]["operation_id"] == operation
    assert report["version"] == 2 and report["remaining_rounds"] == 1
    assert report["next_action"] == "REVIEW_NEXT_PROPOSAL"
    assert not any(
        report[key] for key in ("quality_verified", "repair_authorized", "release_ready")
    )

    reopened = DesignRepository(repo.db_path, repo.asset_dir)
    recovered = RepairSessionStore(reopened, doc_id, reviewer.principal_id, reviewer.policy_digest)
    assert recovered.get(session_id) == report
    assert recovered.append(session_id, payload) == report
    assert calls == ["fixture/edit"]
    assert reopened.get(doc_id, 1) == original
    assert reopened.get(doc_id) == applied.document
