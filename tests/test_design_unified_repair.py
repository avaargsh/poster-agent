"""Combine already revalidated inspection evidence without automatic edits."""

import pytest

from app.designs.unified_repair import combine_repair_reviews

_SOURCE = {
    "document_id": "demo",
    "revision": 1,
    "approval_id": "approval-demo",
    "spec_digest": "a" * 64,
    "asset_manifest_digest": "b" * 64,
    "renderer_version": "svg/1",
    "svg_sha256": "c" * 64,
    "png_sha256": "d" * 64,
}


def _reviews(tasks=None, proposal=None, findings=None):
    ocr = {
        **_SOURCE,
        "operation_id": "ocr_" + "a" * 32,
        "model_profile_sha256": "e" * 64,
        "comparison_fingerprint_sha256": "f" * 64,
        "design_node_overlap_fingerprint_sha256": "1" * 64,
    }
    review = {
        "source_operation_id": ocr["operation_id"],
        "tasks": tasks or [],
    }
    visual = {
        "source_operation_id": "vlm_" + "b" * 32,
        "source_model_profile_sha256": "2" * 64,
        "critic_fingerprint_sha256": "3" * 64,
        "findings": findings or [],
        "proposal": proposal,
    }
    return ocr, review, {**_SOURCE, "findings": findings or [], "rasterizer": "png/1"}, visual


def test_ocr_tasks_take_precedence_without_losing_visual_evidence():
    proposal = {"expected_revision": 1, "operations": [{"op": "set_style"}]}
    inputs = _reviews(tasks=[{"field": "price"}], proposal=proposal)
    result = combine_repair_reviews(*inputs)
    assert result["next_action"] == "REVIEW_OCR_FIRST"
    assert result["proposal"] is None
    assert result["visual_findings"] == inputs[3]["findings"]
    assert inputs[3]["proposal"] == proposal
    assert result["repair_authorized"] is False


def test_clean_ocr_allows_existing_proposal_for_review_only():
    proposal = {"expected_revision": 1}
    result = combine_repair_reviews(*_reviews(proposal=proposal))
    assert result["next_action"] == "REVIEW_VISUAL_PROPOSAL"
    assert result["proposal"] == proposal
    assert result["quality_verified"] is False


def test_no_proposal_with_visual_findings_requires_manual_review():
    result = combine_repair_reviews(*_reviews(findings=[{"finding_id": "contrast-1"}]))
    assert result["next_action"] == "MANUAL_REVIEW"
    assert result["proposal"] is None


def test_empty_observations_are_not_quality_acceptance():
    result = combine_repair_reviews(*_reviews())
    assert result["next_action"] == "REVIEW_AND_STOP"
    assert result["release_ready"] is False
    assert result["requires_human_review"] is True


@pytest.mark.parametrize("key", list(_SOURCE))
def test_different_source_cannot_be_combined(key):
    inputs = _reviews()
    inputs[0][key] = "different"
    with pytest.raises(ValueError, match="inspection source mismatch"):
        combine_repair_reviews(*inputs)


def test_joint_report_retains_reviewable_evidence_and_fingerprints():
    ocr, review, source, visual = _reviews(tasks=[{"field": "price"}])
    source["findings"] = [
        {"finding_id": "contrast-1", "severity": "major", "explanation": "Low contrast"}
    ]
    visual["findings"] = [{"finding_id": "contrast-1", "disposition": "MANUAL_REVIEW"}]
    result = combine_repair_reviews(ocr, review, source, visual)
    assert result["visual_observations"] == source["findings"]
    assert result["visual_findings"] == visual["findings"]
    assert result["evidence"]["ocr_model_profile_sha256"] == ocr["model_profile_sha256"]
    assert result["evidence"]["ocr_comparison_fingerprint_sha256"] == (
        ocr["comparison_fingerprint_sha256"]
    )
    assert result["evidence"]["ocr_layout_fingerprint_sha256"] == (
        ocr["design_node_overlap_fingerprint_sha256"]
    )
    assert result["evidence"]["visual_model_profile_sha256"] == (
        visual["source_model_profile_sha256"]
    )
    assert result["evidence"]["visual_critic_fingerprint_sha256"] == (
        visual["critic_fingerprint_sha256"]
    )
    assert result["evidence"]["rasterizer"] == "png/1"
    assert result["quality_verified"] is False
