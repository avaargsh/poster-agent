"""Repair progress is advisory and cannot authorize edits or model execution."""

import pytest
from pydantic import ValidationError

from app.designs.repair_progress import RepairProgressRequest, summarize_repair_progress
from app.designs.visual_comparison import BackgroundTransitionEvidence


def _run(revision, severity=None, status="EXECUTED"):
    findings = [] if severity is None else [{"category": "text_legibility", "severity": severity}]
    return {
        "document_id": "doc_demo",
        "revision": revision,
        "operation_id": "vlm_" + str(revision) * 32,
        "status": status,
        "model_profile_sha256": "a" * 64,
        "renderer_version": "svg/1",
        "rasterizer": "png/1",
        "png_sha256": str(revision) * 64,
        "findings": findings,
    }


def test_progress_recommends_first_review_then_bounded_next_review():
    baseline = _run(1, "major")
    initial = summarize_repair_progress([baseline], [[]], max_rounds=2)
    assert initial["next_action"] == "REVIEW_FIRST_PROPOSAL"
    assert initial["remaining_rounds"] == 2
    runs = [baseline, _run(2, "minor")]
    progress = summarize_repair_progress(runs, [[], []], max_rounds=2)
    assert progress["next_action"] == "REVIEW_NEXT_PROPOSAL"
    assert progress["remaining_rounds"] == 1
    exhausted = summarize_repair_progress(runs, [[], []], max_rounds=1)
    assert exhausted["next_action"] == "MANUAL_REVIEW"
    assert exhausted["reason"] == "ROUND_LIMIT_REACHED"
    assert exhausted["repair_authorized"] is False


def test_empty_after_findings_recommend_review_and_stop_even_at_limit():
    runs = [_run(1, "major"), _run(2)]
    report = summarize_repair_progress(runs, [[], []], max_rounds=1)
    assert report["next_action"] == "REVIEW_AND_STOP"
    assert report["quality_verified"] is False
    assert report["release_ready"] is False


def test_regression_or_unknown_never_recommends_another_proposal():
    for after in (_run(2, "major"), _run(2, status="UNKNOWN")):
        report = summarize_repair_progress([_run(1, "minor"), after], [[], []], max_rounds=3)
        assert report["next_action"] == "MANUAL_REVIEW"


def test_request_rejects_skips_and_duplicate_operations():
    first = {"revision": 1, "operation_id": "vlm_" + "a" * 32}
    for second in (
        {"revision": 3, "operation_id": "vlm_" + "b" * 32},
        {"revision": 2, "operation_id": first["operation_id"]},
    ):
        with pytest.raises(ValidationError):
            RepairProgressRequest.model_validate({"runs": [first, second]})


def test_progress_does_not_restart_after_prior_stop_or_regression():
    runs = [_run(1, "minor"), _run(2, "major"), _run(3, "minor")]
    report = summarize_repair_progress(runs, [[], [], []], max_rounds=3)
    assert report["next_action"] == "MANUAL_REVIEW"
    assert report["reason"] == "PRIOR_REVIEW_REQUIRED"


def test_verified_background_transition_uses_existing_round_budget():
    before = {**_run(1, "major"), "approval_id": "source"}
    after = {**_run(2, "minor"), "approval_id": "result"}
    evidence = BackgroundTransitionEvidence(
        document_id="doc_demo",
        source_revision=1,
        applied_revision=2,
        operation_id="mask_" + "a" * 32,
        source_approval_id="source",
        result_approval_id="result",
        source_png_sha256=before["png_sha256"],
        result_png_sha256=after["png_sha256"],
        rasterizer="png/1",
    )
    runs = [before, after]
    assets = [[{"asset_id": "product"}], [{"asset_id": "product"}, {"asset_id": "bg"}]]
    without = summarize_repair_progress(runs, assets, max_rounds=2)
    assert without["reason"] == "ASSETS_CHANGED"
    with_proof = summarize_repair_progress(
        runs, assets, max_rounds=2, background_transitions={2: evidence}
    )
    assert with_proof["next_action"] == "REVIEW_NEXT_PROPOSAL"
    assert with_proof["observed_rounds"] == 1
    assert with_proof["remaining_rounds"] == 1
    exhausted = summarize_repair_progress(
        runs, assets, max_rounds=1, background_transitions={2: evidence}
    )
    assert exhausted["reason"] == "ROUND_LIMIT_REACHED"
    assert exhausted["repair_authorized"] is False
    assert exhausted["release_ready"] is False
