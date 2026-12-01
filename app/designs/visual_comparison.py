"""Compare local VLM observation counts without inferring actual quality."""

from collections import Counter
from dataclasses import asdict, dataclass

_SEVERITIES = ("info", "minor", "major")
_SOURCE_FIELDS = (
    "document_id",
    "model_profile_sha256",
    "renderer_version",
    "rasterizer",
)


@dataclass(frozen=True)
class BackgroundTransitionEvidence:
    """Internal comparison evidence; only construct from repository verification."""

    document_id: str
    source_revision: int
    applied_revision: int
    operation_id: str
    source_approval_id: str
    result_approval_id: str
    source_png_sha256: str
    result_png_sha256: str
    rasterizer: str

    def matches(self, before: dict, after: dict) -> bool:
        return (
            self.source_revision + 1 == self.applied_revision
            and before["document_id"] == after["document_id"] == self.document_id
            and before["revision"] == self.source_revision
            and after["revision"] == self.applied_revision
            and before.get("approval_id") == self.source_approval_id
            and after.get("approval_id") == self.result_approval_id
            and self.source_approval_id != self.result_approval_id
            and before["png_sha256"] == self.source_png_sha256
            and after["png_sha256"] == self.result_png_sha256
            and before["rasterizer"] == after["rasterizer"] == self.rasterizer
        )


def compare_visual_runs(
    before: dict,
    after: dict,
    *,
    same_assets: bool,
    background_transition: BackgroundTransitionEvidence | None = None,
) -> dict:
    """Consume validated journal results; never call a model or mutate a design.

    Cumulative severity counts avoid treating a major-to-minor downgrade as a
    new independent defect. Category counts are not finding-level matches.
    """
    result = {
        "schema_version": 1,
        "before_operation_id": before["operation_id"],
        "after_operation_id": after["operation_id"],
        "before_revision": before["revision"],
        "after_revision": after["revision"],
        "categories": [],
        "trend": "INCOMPARABLE",
        "reason": None,
        "next_action": "MANUAL_REVIEW",
        "requires_human_review": True,
        "model_execution_attested": False,
        "quality_verified": False,
        "repair_authorized": False,
        "release_ready": False,
    }
    if before["status"] != "EXECUTED" or after["status"] != "EXECUTED":
        result["reason"] = "RUN_NOT_EXECUTED"
        return result
    if after["revision"] <= before["revision"]:
        result["reason"] = "INVALID_REVISION_ORDER"
        return result
    if any(before[key] != after[key] for key in _SOURCE_FIELDS):
        result["reason"] = "SOURCE_CONTEXT_CHANGED"
        return result
    if background_transition is not None:
        if not background_transition.matches(before, after):
            result["reason"] = "BACKGROUND_TRANSITION_MISMATCH"
            return result
        result["background_transition"] = asdict(background_transition)
    elif not same_assets:
        result["reason"] = "ASSETS_CHANGED"
        return result
    if before["png_sha256"] == after["png_sha256"]:
        result["reason"] = "SAME_RASTER"
        return result

    counts = [
        Counter((item["category"], item["severity"]) for item in run["findings"])
        for run in (before, after)
    ]
    categories = sorted({category for counter in counts for category, _ in counter})
    improved = regressed = False
    for category in categories:
        first, second = (
            {
                severity: sum(counter[category, level] for level in _SEVERITIES[index:])
                for index, severity in enumerate(_SEVERITIES)
            }
            for counter in counts
        )
        delta = {level: second[level] - first[level] for level in _SEVERITIES}
        improved |= any(value < 0 for value in delta.values())
        regressed |= any(value > 0 for value in delta.values())
        result["categories"].append(
            {
                "category": category,
                "before_at_least": first,
                "after_at_least": second,
                "delta": delta,
            }
        )
    if not categories:
        result["trend"] = "NO_FINDINGS"
    elif improved and regressed:
        result["trend"] = "MIXED"
    elif improved:
        result["trend"] = "IMPROVED"
    elif regressed:
        result["trend"] = "REGRESSED"
    else:
        result["trend"] = "UNCHANGED"
    if not after["findings"]:
        result["next_action"] = "REVIEW_AND_STOP"
    elif result["trend"] == "IMPROVED":
        result["next_action"] = "REVIEW_NEXT_PROPOSAL"
    return result
