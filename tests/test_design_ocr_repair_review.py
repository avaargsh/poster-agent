"""OCR repair review never treats recognition output as authoritative text."""

from app.designs.ocr_repair_review import plan_ocr_review


def _report(title="MATCHED", price="MATCHED", cta="MATCHED", geometry="OVERLAP_UNCALIBRATED"):
    checks = []
    hints = []
    for field, status in zip(("title", "price", "cta"), (title, price, cta), strict=True):
        checks.append({"field": field, "status": status})
        hints.append({"field": field, "status": geometry, "node_id": field})
    return {
        "document_id": "doc_demo",
        "revision": 1,
        "operation_id": "ocr_" + "a" * 32,
        "comparison_fingerprint_sha256": "b" * 64,
        "design_node_overlap_fingerprint_sha256": "c" * 64,
        "field_checks": checks,
        "design_node_overlap_checks": hints,
    }


def test_ocr_review_routes_mismatch_and_missing_fields_to_review():
    result = plan_ocr_review(
        _report(title="MISMATCH", price="NO_OBSERVATION", cta="MISSING_IN_DESIGN")
    )
    assert [item["action"] for item in result["tasks"]] == [
        "REVIEW_TEXT_RENDERING",
        "REVIEW_FIELD_VISIBILITY",
        "REVIEW_MISSING_DESIGN_FIELD",
    ]
    assert result["tasks"][1]["protected_business_field"] is True
    assert result["tasks"][0]["node_id"] == "title"
    assert result["proposal"] is None
    assert result["repair_authorized"] is False


def test_matching_text_outside_node_requires_layout_review():
    result = plan_ocr_review(_report(geometry="OUTSIDE_DESIGN_NODE"))
    assert len(result["tasks"]) == 3
    assert all(item["action"] == "REVIEW_LAYOUT" for item in result["tasks"])


def test_missing_geometry_is_not_proof_of_bad_layout():
    result = plan_ocr_review(_report(geometry="NO_VALID_OCR_BOX"))
    assert all(item["action"] == "REVIEW_SPATIAL_EVIDENCE" for item in result["tasks"])


def test_all_matched_and_overlapping_is_not_quality_acceptance():
    result = plan_ocr_review(_report())
    assert result["tasks"] == []
    assert result["next_action"] == "REVIEW_AND_STOP"
    assert result["quality_verified"] is False
    assert result["release_ready"] is False
    assert result["requires_human_review"] is True
