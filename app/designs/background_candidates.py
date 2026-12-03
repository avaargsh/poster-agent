"""Bounded candidate-only local image editing with durable operation identity."""

import hashlib
import json
import sqlite3
import threading
from io import BytesIO

from PIL import Image, ImageChops
from pydantic import BaseModel, ConfigDict, Field

from app.local_model_provider import local_client
from app.mask_composite import read_binary_mask
from app.masked_repair import execute_masked_repair

from .background_mask import plan_background_mask
from .errors import (
    DesignError,
    IdempotencyConflictError,
    InvalidCommandError,
    NotFoundError,
    StorageError,
)
from .rasterization import rasterize_svg
from .repository import DesignRepository
from .visual_critic import VisualSourceMismatch

_LOCK = threading.Lock()
_MAX_BYTES = 4 * 1024 * 1024


class BackgroundCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(pattern=r"^mask_[0-9a-f]{32}$")
    svg_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    png_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    mask_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt: str = Field(min_length=1, max_length=2000)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _row(db, operation_id):
    return db.execute(
        "SELECT * FROM design_background_candidates WHERE operation_id = ?", (operation_id,)
    ).fetchone()


def _authorize(row, document_id, revision, principal, policy):
    if row is None or row["principal_id"] != principal or row["policy_digest"] != policy:
        raise NotFoundError()
    if row["document_id"] != document_id or row["revision"] != revision:
        raise IdempotencyConflictError()


def _result(row, *, replayed=False):
    blob = row["candidate_png"]
    digest = row["candidate_sha256"]
    if row["status"] == "EXECUTED":
        if not isinstance(blob, bytes) or not 0 < len(blob) <= _MAX_BYTES or _sha(blob) != digest:
            raise StorageError()
    elif blob is not None or digest is not None:
        raise StorageError()
    return _metadata(row, replayed=replayed)


def _metadata(row, *, replayed=False):
    return {
        **{
            key: row[key]
            for key in (
                "operation_id",
                "document_id",
                "revision",
                "approval_id",
                "svg_sha256",
                "png_sha256",
                "mask_sha256",
                "candidate_sha256",
                "model_name",
                "rasterizer",
                "status",
                "reason",
            )
        },
        "replayed": replayed,
        "requires_human_review": True,
        "repair_authorized": False,
        "quality_verified": False,
        "model_execution_attested": False,
        "release_ready": False,
    }


def read_candidate(repository, document_id, revision, operation_id, *, principal, policy):
    try:
        with repository._connect() as db:
            row = _row(db, operation_id)
            _authorize(row, document_id, revision, principal, policy)
            return _result(row), row["candidate_png"]
    except sqlite3.Error:
        raise StorageError() from None


def list_candidates(
    repository: DesignRepository,
    document_id: str,
    revision: int,
    *,
    principal: str,
    policy: str,
    limit: int,
    after: str | None = None,
) -> dict:
    """Discover bounded journal metadata; read_candidate verifies actual PNG bytes."""
    if not 1 <= limit <= 8:
        raise ValueError("invalid background candidate limit")
    try:
        with repository._connect() as db:
            db.execute("BEGIN")
            exists = db.execute(
                "SELECT 1 FROM revisions WHERE document_id = ? AND revision = ?",
                (document_id, revision),
            ).fetchone()
            if exists is None:
                raise NotFoundError()
            rows = db.execute(
                """
                SELECT operation_id, document_id, revision, approval_id,
                       svg_sha256, png_sha256, mask_sha256, candidate_sha256,
                       model_name, rasterizer, status, reason
                FROM design_background_candidates
                WHERE document_id = ? AND revision = ? AND principal_id = ?
                  AND policy_digest = ? AND operation_id > ?
                ORDER BY operation_id LIMIT ?
                """,
                (document_id, revision, principal, policy, after or "", limit + 1),
            ).fetchall()
            candidates = [_metadata(row) for row in rows[:limit]]
            return {
                "schema_version": 1,
                "document_id": document_id,
                "revision": revision,
                "candidates": candidates,
                "next_cursor": candidates[-1]["operation_id"] if len(rows) > limit else None,
            }
    except sqlite3.Error:
        raise StorageError() from None


def _source(repository, db, document_id, revision, policy, payload):
    document, spec, assets, svg = repository._approved_snapshot(
        db, document_id, revision, required_policy_digest=policy
    )
    # This version's brand policy does not permit rasterized backgrounds.
    # Refuse before reserving a candidate, rasterization or a model invocation.
    if document.brand_policy is not None:
        raise InvalidCommandError("BRAND_BACKGROUND_IMAGE")
    approval = repository._approval_record(db, document_id, revision)
    raster = rasterize_svg(svg)
    if raster.svg_sha256 != payload.svg_sha256 or raster.png_sha256 != payload.png_sha256:
        raise VisualSourceMismatch()
    mask = plan_background_mask(document, svg, raster)
    if _sha(mask.png) != payload.mask_sha256:
        raise VisualSourceMismatch()
    return (approval["approval_id"], spec, assets, raster.rasterizer), raster, mask


def submit_candidate(
    repository: DesignRepository,
    document_id: str,
    revision: int,
    payload: BackgroundCandidateRequest,
    *,
    principal: str,
    policy: str,
    model: str,
):
    """Admit once, preserve uncertain attempts, never apply or publish a candidate."""
    fingerprint = _sha(
        json.dumps(
            [document_id, revision, principal, policy, model, payload.model_dump()],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    )
    if not _LOCK.acquire(blocking=False):
        raise DesignError("local background edit is busy", code="MASK_EXECUTION_BUSY")
    try:
        with repository._write_transaction() as db:
            old = _row(db, payload.operation_id)
            if old is not None:
                _authorize(old, document_id, revision, principal, policy)
                if old["request_fingerprint"] != fingerprint:
                    raise IdempotencyConflictError()
                return _result(old, replayed=True), False
            count = db.execute(
                "SELECT COUNT(*) FROM design_background_candidates WHERE document_id = ?",
                (document_id,),
            ).fetchone()[0]
            if count >= 8:
                raise DesignError("candidate storage limit reached", code="MASK_LIMIT_REACHED")
            identity, raster, mask = _source(repository, db, document_id, revision, policy, payload)
            db.execute(
                """
                INSERT INTO design_background_candidates (
                    operation_id, document_id, revision, approval_id, principal_id,
                    policy_digest, request_fingerprint, svg_sha256, png_sha256,
                    mask_sha256, model_name, rasterizer, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'EXECUTING')
                """,
                (
                    payload.operation_id,
                    document_id,
                    revision,
                    identity[0],
                    principal,
                    policy,
                    fingerprint,
                    payload.svg_sha256,
                    payload.png_sha256,
                    payload.mask_sha256,
                    model,
                    raster.rasterizer,
                ),
            )
        blob = None
        reason = "MASK_EXECUTION_AMBIGUOUS"
        try:
            with local_client() as client:
                result = execute_masked_repair(client, model, raster.png, mask.png, payload.prompt)
            with Image.open(BytesIO(raster.png)) as source:
                original = source.convert("RGB")
            binary = read_binary_mask(mask.png, original.size)
            if (
                result.source_sha256 != payload.png_sha256
                or result.mask_sha256 != payload.mask_sha256
                or result.editable_pixels != mask.editable_pixels
                or result.image.mode != "RGB"
                or result.image.size != original.size
            ):
                raise ValueError("candidate identity mismatch")
            changed = ImageChops.difference(original, result.image)
            if Image.composite(Image.new("RGB", original.size), changed, binary).getbbox():
                raise ValueError("protected pixels changed")
            if not changed.getbbox():
                raise ValueError("candidate did not change pixels")
            output = BytesIO()
            result.image.save(output, format="PNG", optimize=False)
            if not 0 < output.tell() <= _MAX_BYTES:
                raise ValueError("candidate exceeds storage limit")
            blob = output.getvalue()
        except Exception:
            # A lost response or invalid candidate is not permission to run again.
            blob = None
        with repository._write_transaction() as db:
            if blob is not None:
                try:
                    checked, _, _ = _source(repository, db, document_id, revision, policy, payload)
                    if checked != identity:
                        raise VisualSourceMismatch()
                except Exception:
                    blob, reason = None, "SOURCE_CHANGED"
            db.execute(
                """
                UPDATE design_background_candidates
                SET status = ?, reason = ?, candidate_png = ?, candidate_sha256 = ?
                WHERE operation_id = ? AND status = 'EXECUTING'
                """,
                (
                    "EXECUTED" if blob is not None else "UNKNOWN",
                    None if blob is not None else reason,
                    blob,
                    _sha(blob) if blob is not None else None,
                    payload.operation_id,
                ),
            )
            return _result(_row(db, payload.operation_id)), True
    except sqlite3.Error:
        raise StorageError() from None
    finally:
        _LOCK.release()
