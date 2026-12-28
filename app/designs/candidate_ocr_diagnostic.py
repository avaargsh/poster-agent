"""Read-only OCR diagnostics for the current unapproved native candidate."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from app.ocr_provider import OCRLines

from .errors import RevisionConflictError
from .models import TextNode, VersionedDesignDocument
from .ocr_model_policy import load_model_profile
from .ocr_observations import _canonical_sha256, _normalize
from .ocr_runs import _capture_model_output, _recognize_serialized
from .ocr_spatial_evidence import _bounded_box
from .repository import DesignRepository


def _inside(node: TextNode, box: object, *, width: int, height: int) -> bool:
    return (
        _bounded_box(box, width=width, height=height)
        and node.x <= box[0] < box[2] <= node.x + node.width
        and node.y <= box[1] < box[3] <= node.y + node.height
    )


def _intersects(node: TextNode, box: object, *, width: int, height: int) -> bool:
    return (
        _bounded_box(box, width=width, height=height)
        and box[0] < node.x + node.width
        and node.x < box[2]
        and box[1] < node.y + node.height
        and node.y < box[3]
    )


def _wrapped_title_matches(
    node: TextNode, lines: list[dict], *, width: int, height: int
) -> list[int]:
    """A wrapped title may match only the complete authored, vertically ordered lines.

    Never concatenate arbitrary OCR fragments or accept an ambiguous second
    recognition. A partially out-of-region, weak, extra, or duplicated line
    leaves this diagnostic in human review.
    """
    expected = [_normalize(line.text) for line in node.lines]
    if not all(expected) or any(a.y >= b.y for a, b in zip(node.lines, node.lines[1:])):
        return []
    candidates: list[int] = []
    for index, line in enumerate(lines):
        value = _normalize(line["text"])
        box = line["bbox"]
        inside = _inside(node, box, width=width, height=height)
        intersects = _intersects(node, box, width=width, height=height)
        if inside:
            if line["score"] < 0.4 or value not in expected:
                return []
            candidates.append(index)
        elif intersects or value in expected:
            return []
    if len(candidates) != len(expected):
        return []
    candidates.sort(key=lambda index: lines[index]["bbox"][1] + lines[index]["bbox"][3])
    if [_normalize(lines[index]["text"]) for index in candidates] != expected:
        return []
    for upper, lower in zip(candidates, candidates[1:]):
        a, b = lines[upper]["bbox"], lines[lower]["bbox"]
        # Small glyph-edge overlap is normal. Bound the actual vertical
        # intersection relative to the smaller observation: a tall box must
        # not hide a second, substantially overlapping recognition.
        overlap = min(a[3], b[3]) - max(a[1], b[1])
        if 2 * overlap > min(a[3] - a[1], b[3] - b[1]):
            return []
    return candidates


def candidate_region_checks(
    document: VersionedDesignDocument,
    lines: list[dict],
    *,
    unrecognized_boxes: list[list[int]] | None = None,
) -> list[dict]:
    """Conservative role-bounded literal checks, not calibrated quality judgments."""
    used: set[int] = set()
    checks = []
    width, height = document.page.width, document.page.height
    for role in ("title", "price", "cta"):
        # An omitted optional role has no authored text to verify. A present
        # but hidden, malformed or unmatched role must still require review.
        if role == "cta" and not any(node.role == "cta" for node in document.nodes):
            checks.append({
                "field": role,
                "expected": "",
                "status": "OPTIONAL_NOT_PRESENT",
                "matched_line_indices": [],
            })
            continue
        nodes = [
            node for node in document.nodes if node.role == role and isinstance(node, TextNode)
        ]
        node = nodes[0] if len(nodes) == 1 else None
        expected = (
            f"{document.facts.price:.2f}" if role == "price" else node.plain_text if node else ""
        )
        matches: list[int] = []
        if (
            node is not None
            and node.visible
            and node.opacity == 1
            and node.rotation == 0
            and expected
            # An explicitly detected but unreadable region intersecting the
            # role is unresolved evidence, even if another line matches.
            and not any(
                _intersects(node, box, width=width, height=height)
                for box in unrecognized_boxes or ()
            )
        ):
            if role == "title" and len(node.lines) > 1:
                matches = _wrapped_title_matches(node, lines, width=width, height=height)
            else:
                outside: list[int] = []
                contradictory_overlap = False
                target = _normalize(expected)
                for index, line in enumerate(lines):
                    inside = _inside(node, line["bbox"], width=width, height=height)
                    value = _normalize(line["text"])
                    # The native price slot renders one yuan amount. A matching
                    # substring inside another amount, a different currency or
                    # a combined offer is not literal evidence of that slot.
                    same = value in (target, f"¥{target}") if role == "price" else value == target
                    # A single correct observation is not sufficient proof when
                    # another recognized line is weak or contradictory and
                    # intersects that region, even when its OCR box crosses
                    # an edge. Non-intersecting neighboring text is irrelevant.
                    if _intersects(node, line["bbox"], width=width, height=height) and (
                        line["score"] < 0.4 or not same
                    ):
                        contradictory_overlap = True
                    if line["score"] < 0.4 or not same:
                        continue
                    if inside:
                        matches.append(index)
                    else:
                        outside.append(index)
                if len(matches) != 1 or outside or contradictory_overlap:
                    matches = []
        matched = bool(matches) and not any(index in used for index in matches)
        if matched:
            used.update(matches)
        checks.append(
            {
                "field": role,
                "expected": expected,
                "status": "REGION_MATCH" if matched else "REVIEW_REQUIRED",
                "matched_line_indices": matches if matched else [],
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
    checks = candidate_region_checks(snapshot.document, lines, unrecognized_boxes=unrecognized)
    result = {
        "schema_version": "native-candidate-ocr-diagnostic.v3",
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
