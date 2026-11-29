"""Read-only OCR review advice; recognition is not authoritative business text."""

_FIELD_ACTIONS = {
    "MISMATCH": "REVIEW_TEXT_RENDERING",
    "NO_OBSERVATION": "REVIEW_FIELD_VISIBILITY",
    "MISSING_IN_DESIGN": "REVIEW_MISSING_DESIGN_FIELD",
}


def plan_ocr_review(report: dict) -> dict:
    """Consume only an internally revalidated current OCR comparison report."""
    hints = {item["field"]: item for item in report["design_node_overlap_checks"]}
    tasks = []
    for check in report["field_checks"]:
        field = check["field"]
        hint = hints[field]
        status = check["status"]
        geometry = hint["status"]
        if status != "MATCHED":
            action = _FIELD_ACTIONS[status]
        elif geometry == "OUTSIDE_DESIGN_NODE":
            action = "REVIEW_LAYOUT"
        elif geometry != "OVERLAP_UNCALIBRATED":
            action = "REVIEW_SPATIAL_EVIDENCE"
        else:
            continue
        tasks.append(
            {
                "field": field,
                "node_id": hint["node_id"],
                "field_status": status,
                "geometry_status": geometry,
                "action": action,
                "protected_business_field": field in ("price", "cta"),
            }
        )
    return {
        "schema_version": 1,
        "document_id": report["document_id"],
        "revision": report["revision"],
        "source_operation_id": report["operation_id"],
        "comparison_fingerprint_sha256": report["comparison_fingerprint_sha256"],
        "design_node_overlap_fingerprint_sha256": report[
            "design_node_overlap_fingerprint_sha256"
        ],
        "tasks": tasks,
        "next_action": "MANUAL_REVIEW" if tasks else "REVIEW_AND_STOP",
        "proposal": None,
        "requires_human_review": True,
        "runtime_attested": False,
        "repair_authorized": False,
        "quality_verified": False,
        "release_ready": False,
    }
