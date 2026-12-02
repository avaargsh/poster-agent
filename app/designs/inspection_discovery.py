"""Read-only discovery of inspection attempts, not a quality or evidence decision."""

import sqlite3
from typing import Literal

from .errors import NotFoundError, StorageError
from .repository import DesignRepository

InspectionKind = Literal["ocr", "visual"]


def list_inspection_runs(
    repository: DesignRepository,
    document_id: str,
    revision: int,
    *,
    principal: str,
    policy: str,
    kind: InspectionKind,
    limit: int,
    after: str | None = None,
) -> dict:
    """Return bounded metadata under the existing reviewer and revision scope."""
    if kind not in ("ocr", "visual") or not 1 <= limit <= 20:
        raise ValueError("invalid inspection query")
    try:
        with repository._connect() as db:
            db.execute("BEGIN")
            exists = db.execute(
                "SELECT 1 FROM revisions WHERE document_id = ? AND revision = ?",
                (document_id, revision),
            ).fetchone()
            if exists is None:
                raise NotFoundError()
            parameters = (document_id, revision, principal, policy, after or "", limit + 1)
            if kind == "ocr":
                rows = db.execute(
                    """
                    SELECT operation_id, status, approval_id, svg_sha256, png_sha256,
                           rasterizer, model_profile_sha256, started_at, finished_at
                    FROM design_ocr_runs
                    WHERE document_id = ? AND revision = ? AND principal_id = ?
                      AND policy_digest = ? AND operation_id > ?
                    ORDER BY operation_id LIMIT ?
                    """,
                    parameters,
                ).fetchall()
            else:
                rows = db.execute(
                    """
                    SELECT operation_id, status, approval_id, svg_sha256, png_sha256,
                           rasterizer, model_profile_sha256, started_at, finished_at
                    FROM design_vlm_runs
                    WHERE document_id = ? AND revision = ? AND principal_id = ?
                      AND policy_digest = ? AND operation_id > ?
                    ORDER BY operation_id LIMIT ?
                    """,
                    parameters,
                ).fetchall()
            runs = [dict(row) for row in rows[:limit]]
            return {
                "schema_version": 1,
                "document_id": document_id,
                "revision": revision,
                "kind": kind,
                "runs": runs,
                "next_cursor": runs[-1]["operation_id"] if len(rows) > limit else None,
            }
    except sqlite3.Error:
        raise StorageError() from None
