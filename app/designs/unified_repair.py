"""Combine internally revalidated OCR and VLM observations; never apply edits."""

_SOURCE_KEYS = (
    "document_id",
    "revision",
    "approval_id",
    "spec_digest",
    "asset_manifest_digest",
    "renderer_version",
    "svg_sha256",
    "png_sha256",
)


def combine_repair_reviews(ocr: dict, review: dict, visual_source: dict, visual: dict) -> dict:
    """Require identical source identity and give unresolved OCR tasks priority."""
    if any(ocr[key] != visual_source[key] for key in _SOURCE_KEYS):
        raise ValueError("inspection source mismatch")
    tasks = review["tasks"]
    findings = visual["findings"]
    proposal = visual["proposal"]
    if tasks:
        action = "REVIEW_OCR_FIRST"
        proposal = None
    elif proposal is not None:
        action = "REVIEW_VISUAL_PROPOSAL"
    elif findings:
        action = "MANUAL_REVIEW"
    else:
        action = "REVIEW_AND_STOP"

    return {
        "schema_version": 1,
        **{key: visual_source[key] for key in _SOURCE_KEYS},
        "ocr_operation_id": review["source_operation_id"],
        "visual_operation_id": visual["source_operation_id"],
        "ocr_tasks": tasks,
        "visual_findings": findings,
        "visual_observations": visual_source["findings"],
        "evidence": {
            "ocr_model_profile_sha256": ocr["model_profile_sha256"],
            "ocr_comparison_fingerprint_sha256": ocr["comparison_fingerprint_sha256"],
            "ocr_layout_fingerprint_sha256": ocr["design_node_overlap_fingerprint_sha256"],
            "visual_model_profile_sha256": visual["source_model_profile_sha256"],
            "visual_critic_fingerprint_sha256": visual["critic_fingerprint_sha256"],
            "rasterizer": visual_source["rasterizer"],
        },
        "proposal": proposal,
        "next_action": action,
        "requires_human_review": True,
        "model_execution_attested": False,
        "quality_verified": False,
        "repair_authorized": False,
        "release_ready": False,
    }
