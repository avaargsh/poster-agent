"""Read-only OCR diagnostics for the current unapproved native candidate."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from app.ocr_provider import OCRLines

from .errors import RevisionConflictError
from .models import TextNode, VersionedDesignDocument
from .ocr_model_policy import load_model_profile
from .ocr_observations import _canonical_sha256, _normalize, _price_matches
from .ocr_runs import _capture_model_output, _recognize_serialized
from .ocr_spatial_evidence import _bounded_box
from .repository import DesignRepository


def candidate_region_checks(document: VersionedDesignDocument, lines: list[dict]) -> list[dict]:
    """Conservative role-bounded literal checks, not calibrated quality judgments."""
    used: set[int] = set()
    checks = []
    for role in ("title", "price", "cta"):
        nodes = [
            node for node in document.nodes if node.role == role and isinstance(node, TextNode)
        ]
        node = nodes[0] if len(nodes) == 1 else None
        expected = (
            f"{document.facts.price:.2f}" if role == "price" else node.plain_text if node else ""
        )
        matches: list[int] = []
        outside: list[int] = []
        if (
            node is not None
            and node.visible
            and node.opacity == 1
            and node.rotation == 0
            and expected
        ):
            for index, line in enumerate(lines):
                if line["score"] < 0.4:
                    continue
                value = _normalize(line["text"])
                target = _normalize(expected)
                same = _price_matches(value, target) if role == "price" else value == target
                if not same:
                    continue
                box = line["bbox"]
                if (
                    _bounded_box(box, width=document.page.width, height=document.page.height)
                    and node.x <= box[0] < box[2] <= node.x + node.width
                    and node.y <= box[1] < box[3] <= node.y + node.height
                ):
                    matches.append(index)
                else:
                    outside.append(index)
        matched = len(matches) == 1 and not outside and matches[0] not in used
        if matched:
            used.add(matches[0])
        checks.append(
            {
                "field": role,
                "expected": expected,
                "status": "REGION_MATCH" if matched else "REVIEW_REQUIRED",
                "matched_line_index": matches[0] if matched else None,
            }
        )
    return checks


def diagnose_current_candidate(
    repository: DesignRepository,
    document_id: str,
    revision: int,
    *,
    binding_sha256: str,
    png_sha256: str,
    model_config_raw: str | None,
) -> dict:
    """Re-use the verified persisted PNG and serialized pinned inference.

    No approval, export, legacy journal, file persistence or second render.
    Rechecking the current snapshot is an observation, not an atomic egress lock.
    """

    def current():
        snapshot = repository.get_versioned_revision(document_id)
        if (
            snapshot.document.revision != revision
            or snapshot.binding_sha256 != binding_sha256
            or snapshot.preview.receipt.png_sha256 != png_sha256
        ):
            raise RevisionConflictError()
        return snapshot

    snapshot = current()
    profile = load_model_profile(model_config_raw)
    with TemporaryDirectory(prefix="poster-candidate-ocr-") as directory:
        path = Path(directory) / "candidate.png"
        path.write_bytes(snapshot.preview.png)
        rows = _recognize_serialized(path, profile=profile, model_config_raw=model_config_raw)
        # Paddle returns an explicit empty, zero-confidence detection for
        # some non-text areas. Preserve its bounds separately; it is not
        # a recognized text line and cannot satisfy any role. All other
        # malformed observations still fail closed in the shared validator.
        if not isinstance(rows, list) or len(rows) > 200:
            raise ValueError("unexpected OCR line collection")
        width, height = snapshot.document.page.width, snapshot.document.page.height
        unrecognized = []
        recognized = []
        for row in rows:
            if (
                type(row) is dict
                and set(row) == {"text", "score", "bbox"}
                and row["text"] == ""
                and type(row["score"]) in (float, int)
                and row["score"] == 0
                and _bounded_box(row["bbox"], width=width, height=height)
            ):
                unrecognized.append(row["bbox"])
            else:
                recognized.append(row)
        lines, runtime = _capture_model_output(
            OCRLines(recognized, getattr(rows, "runtime", {})), width=width, height=height
        )
    current()
    checks = candidate_region_checks(snapshot.document, lines)
    result = {
        "schema_version": "native-candidate-ocr-diagnostic.v1",
        "document_id": document_id,
        "revision": revision,
        "binding_sha256": binding_sha256,
        "png_sha256": png_sha256,
        "model_profile_sha256": profile.fingerprint,
        "observations": lines,
        "unrecognized_zero_confidence_boxes": unrecognized,
        "field_checks": checks,
        "runtime": runtime,
        "candidate_status": "persisted_unapproved",
        "quality_verified": False,
        "release_ready": False,
        "journaled": False,
    }
    return result | {"diagnostic_sha256": _canonical_sha256(result)}
