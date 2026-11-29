"""Visual comparisons report observation trends, not quality acceptance."""

import pytest

from app.designs.visual_comparison import compare_visual_runs


def _run(version, findings, **changes):
    result = {
        "document_id": "doc_demo",
        "revision": version,
        "operation_id": "vlm_" + str(version) * 32,
        "status": "EXECUTED",
        "model_profile_sha256": "a" * 64,
        "asset_manifest_digest": str(version) * 64,
        "asset_content_sha256": "b" * 64,
        "renderer_version": "svg/1",
        "rasterizer": "png/1",
        "png_sha256": str(version) * 64,
        "findings": findings,
    }
    result.update(changes)
    return result


def _finding(category="text_legibility", severity="major"):
    return {"category": category, "severity": severity}


def test_fewer_major_findings_without_new_categories_is_improved():
    report = compare_visual_runs(_run(1, [_finding()]), _run(2, [_finding(severity="minor")]))
    assert report["trend"] == "IMPROVED"
    assert report["quality_verified"] is False
    assert report["release_ready"] is False
    assert report["requires_human_review"] is True


def test_new_defect_category_is_mixed_not_improved():
    report = compare_visual_runs(
        _run(1, [_finding()]), _run(2, [_finding(category="contrast", severity="minor")])
    )
    assert report["trend"] == "MIXED"


def test_new_major_finding_is_regressed():
    report = compare_visual_runs(_run(1, []), _run(2, [_finding()]))
    assert report["trend"] == "REGRESSED"


def test_empty_findings_do_not_establish_quality():
    report = compare_visual_runs(_run(1, []), _run(2, []))
    assert report["trend"] == "NO_FINDINGS"
    assert report["quality_verified"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "UNKNOWN"},
        {"model_profile_sha256": "c" * 64},
        {"document_id": "other"},
        {"asset_content_sha256": "c" * 64},
        {"rasterizer": "other"},
        {"renderer_version": "other"},
        {"png_sha256": "1" * 64},
        {"revision": 1},
    ],
)
def test_incomparable_runs_abstain(changes):
    result = compare_visual_runs(_run(1, [_finding()]), _run(2, [], **changes))
    assert result["trend"] == "INCOMPARABLE"
    assert result["quality_verified"] is False
    assert result["categories"] == []


def test_revision_bound_manifest_is_not_asset_content_identity():
    before = _run(1, [_finding()])
    after = _run(2, [])
    assert before["asset_manifest_digest"] != after["asset_manifest_digest"]
    assert compare_visual_runs(before, after)["trend"] == "IMPROVED"
