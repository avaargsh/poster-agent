"""Read-only repair planning from untrusted, revision-bound visual findings.

Geometry is a heuristic over document boxes, not pixel-level attribution.
Only a modest text-size suggestion is drafted; the existing proposal preview
and explicit application remain separate. No inference or mutation occurs.
"""

from __future__ import annotations

from .models import DesignDocument, TextNode
from .proposals import EditProposalRequest
from .visual_critic import VisualCriticObservationRequest


def plan_visual_repairs(
    document: DesignDocument,
    observations: VisualCriticObservationRequest,
    critic_fingerprint: str,
) -> dict:
    """Plan against a document and fingerprint already checked by the caller."""
    findings = []
    operations = {}
    for finding in observations.findings:
        region = finding.region
        candidates = []
        if region is not None:
            left = region.x * document.page.width
            top = region.y * document.page.height
            right = (region.x + region.width) * document.page.width
            bottom = (region.y + region.height) * document.page.height
            candidates = [
                node
                for node in document.nodes
                if node.visible
                and node.role != "background"
                and node.x < right
                and node.x + node.width > left
                and node.y < bottom
                and node.y + node.height > top
            ]
        disposition = "MANUAL_REVIEW"
        if (
            finding.category == "text_legibility"
            and finding.suggested_action == "REVIEW_STYLE"
            and finding.severity in ("minor", "major")
            and len(candidates) == 1
        ):
            node = candidates[0]
            if (
                isinstance(node, TextNode)
                and node.role in ("title", "subtitle")
                and not node.locked
                and node.rotation == 0
                and node.font_size < 256
            ):
                operations[node.node_id] = {
                    "op": "set_style",
                    "node_id": node.node_id,
                    "font_size": min(256, round(node.font_size * 1.1, 2)),
                }
                disposition = "PROPOSAL_DRAFTED"
        findings.append(
            {
                "finding_id": finding.finding_id,
                "candidate_node_ids": [node.node_id for node in candidates],
                "disposition": disposition,
            }
        )
    proposal = None
    if operations:
        proposal = EditProposalRequest.model_validate(
            {
                "request_id": "repair-" + critic_fingerprint,
                "expected_revision": document.revision,
                "summary": "Review suggested text size changes before applying",
                "operations": list(operations.values()),
            }
        ).model_dump(mode="json", exclude_none=True)
    return {
        "schema_version": 1,
        "document_id": document.document_id,
        "revision": document.revision,
        "critic_fingerprint_sha256": critic_fingerprint,
        "findings": findings,
        "proposal": proposal,
        "requires_human_review": True,
        "model_execution_attested": False,
        "repair_authorized": False,
        "quality_verified": False,
        "release_ready": False,
    }
