"""Visual comparisons report observation trends, not quality acceptance."""

import pytest

from app.designs.visual_comparison import BackgroundTransitionEvidence, compare_visual_runs


def _run(base_revision, findings, **changes):
    result = {
        "document_id": "doc_demo",
        "revision": base_revision,
        "operation_id": "vlm_" + str(base_revision) * 32,
        "status": "EXECUTED",
        "model_profile_sha256": "a" * 64,
        "asset_manifest_digest": "b" * 64,
        "renderer_version": "svg/1",
        "rasterizer": "png/1",
        "png_sha256": str(base_revision) * 64,
        "findings": findings,
    }
    result.update(changes)
    return result


def _compare(before, after, *, same_assets=True):
    return compare_visual_runs(before, after, same_assets=same_assets)


def _finding(category="text_legibility", severity="major"):
    return {"category": category, "severity": severity}


def test_fewer_major_findings_without_new_categories_is_improved():
    report = _compare(_run(1, [_finding()]), _run(2, [_finding(severity="minor")]))
    assert report["trend"] == "IMPROVED"
    assert report["quality_verified"] is False
    assert report["release_ready"] is False
    assert report["requires_human_review"] is True


def test_new_defect_category_is_mixed_not_improved():
    report = _compare(
        _run(1, [_finding()]), _run(2, [_finding(category="contrast", severity="minor")])
    )
    assert report["trend"] == "MIXED"


def test_new_major_finding_is_regressed():
    report = _compare(_run(1, []), _run(2, [_finding()]))
    assert report["trend"] == "REGRESSED"


def test_empty_findings_do_not_establish_quality():
    report = _compare(_run(1, []), _run(2, []))
    assert report["trend"] == "NO_FINDINGS"
    assert report["quality_verified"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "UNKNOWN"},
        {"model_profile_sha256": "c" * 64},
        {"document_id": "other"},
        {"rasterizer": "other"},
        {"renderer_version": "other"},
        {"png_sha256": "1" * 64},
        {"revision": 1},
    ],
)
def test_incomparable_runs_abstain(changes):
    result = _compare(_run(1, [_finding()]), _run(2, [], **changes))
    assert result["trend"] == "INCOMPARABLE"
    assert result["quality_verified"] is False
    assert result["categories"] == []


def test_revision_scoped_manifest_digests_may_differ_with_unchanged_assets():
    before = _run(1, [_finding()])
    after = _run(2, [_finding(severity="minor")], asset_manifest_digest="c" * 64)
    result = _compare(before, after)
    assert result["trend"] == "IMPROVED"
    assert result["next_action"] == "REVIEW_NEXT_PROPOSAL"
    assert _compare(before, after, same_assets=False)["reason"] == "ASSETS_CHANGED"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ([_finding()], [], "REVIEW_AND_STOP"),
        ([], [], "REVIEW_AND_STOP"),
        ([_finding()], [_finding()], "MANUAL_REVIEW"),
        ([], [_finding()], "MANUAL_REVIEW"),
    ],
)
def test_repair_next_action_is_advisory(before, after, expected):
    report = _compare(_run(1, before), _run(2, after))
    assert report["next_action"] == expected
    assert report["requires_human_review"] is True
    assert report["repair_authorized"] is False


def _background_evidence():
    return BackgroundTransitionEvidence(
        document_id="doc_demo",
        source_revision=1,
        applied_revision=2,
        operation_id="mask_" + "a" * 32,
        source_approval_id="source-approval",
        result_approval_id="result-approval",
        source_png_sha256="1" * 64,
        result_png_sha256="2" * 64,
        rasterizer="png/1",
    )


def test_verified_background_transition_is_comparable_but_never_authorizes_release():
    before = _run(1, [_finding()], approval_id="source-approval")
    after = _run(2, [_finding(severity="minor")], approval_id="result-approval")
    result = compare_visual_runs(
        before, after, same_assets=False, background_transition=_background_evidence()
    )
    assert result["trend"] == "IMPROVED"
    assert result["background_transition"]["operation_id"] == "mask_" + "a" * 32
    assert result["quality_verified"] is False
    assert result["repair_authorized"] is False
    assert result["release_ready"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"approval_id": "unrelated"},
        {"png_sha256": "f" * 64},
        {"revision": 3},
    ],
)
def test_background_transition_cannot_override_unbound_observation(changes):
    before = _run(1, [_finding()], approval_id="source-approval")
    after = _run(2, [], **{"approval_id": "result-approval", **changes})
    result = compare_visual_runs(
        before, after, same_assets=False, background_transition=_background_evidence()
    )
    assert result["trend"] == "INCOMPARABLE"
    assert result["reason"] == "BACKGROUND_TRANSITION_MISMATCH"


def test_background_transition_preserves_model_compatibility_gate():
    before = _run(1, [_finding()], approval_id="source-approval")
    after = _run(2, [], approval_id="result-approval", model_profile_sha256="f" * 64)
    result = compare_visual_runs(
        before, after, same_assets=False, background_transition=_background_evidence()
    )
    assert result["reason"] == "SOURCE_CONTEXT_CHANGED"
