"""Local HTTP access to persisted, unapproved native V3 candidates."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from app.ocr_provider import OCRExecutionError, OCRUnavailable

from .candidate_ocr_diagnostic import diagnose_current_candidate
from .commands import CommandBatch
from .errors import DesignError
from .font_profile import FontProfile
from .models import VersionedDesignDocument
from .ocr_model_policy import OCRModelProfileError
from .reviewer_auth import ReviewerAccessError, reviewer_for_request
from .service import DesignManager, DesignStorageUnavailable
from .template_preview_routes import _reject_json_constant, _unique_json_object
from .versioned_edits import MAX_VERSIONED_REVISIONS, checked_versioned_batch

router = APIRouter(prefix="/api/design-candidates", tags=["design candidates"])
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
MAX_COMMAND_BODY = 8192


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers=_NO_STORE,
    )


def _design_error(exc: DesignError) -> JSONResponse:
    status = {
        "NOT_FOUND": 404,
        "REVISION_CONFLICT": 409,
        "IDEMPOTENCY_CONFLICT": 409,
        "BRAND_REGISTRY_UNAVAILABLE": 503,
        "BRAND_PREVIEW_UNAVAILABLE": 503,
        "DESIGN_STORAGE_BUSY": 503,
        "DESIGN_STORAGE_UNAVAILABLE": 503,
        "STORAGE_ERROR": 503,
    }.get(exc.code, 422)
    return _error(status, exc.code, exc.message)


def _manager(request: Request) -> DesignManager:
    manager = getattr(request.app.state, "design_manager", None)
    if not isinstance(manager, DesignManager):
        raise DesignStorageUnavailable("design service lifecycle is not running")
    return manager


def _payload(document: VersionedDesignDocument) -> dict:
    return {
        "document": document.model_dump(mode="json"),
        "candidate_status": "persisted_unapproved",
        "release_ready": False,
    }


@router.get("/{document_id}")
async def get_candidate(document_id: str, request: Request):
    try:
        repository = await run_in_threadpool(_manager(request).repository)
        document = await run_in_threadpool(repository.get_versioned_revision, document_id)
        return JSONResponse(_payload(document.document), headers=_NO_STORE)
    except DesignError as exc:
        return _design_error(exc)


@router.get("/{document_id}/revisions")
async def list_candidate_revisions(
    document_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[int | None, Query(ge=1, le=MAX_VERSIONED_REVISIONS)] = None,
):
    try:
        repository = await run_in_threadpool(_manager(request).repository)
        result = await run_in_threadpool(
            repository.list_versioned_revisions,
            document_id,
            limit=limit,
            cursor=cursor,
        )
        return JSONResponse(
            result | {"candidate_status": "persisted_unapproved", "release_ready": False},
            headers=_NO_STORE,
        )
    except DesignError as exc:
        return _design_error(exc)


@router.get("/{document_id}/revisions/{revision}")
async def get_candidate_revision(
    document_id: str,
    revision: Annotated[int, Path(ge=1, le=MAX_VERSIONED_REVISIONS)],
    request: Request,
):
    try:
        repository = await run_in_threadpool(_manager(request).repository)
        document = await run_in_threadpool(
            repository.get_versioned_revision, document_id, revision=revision
        )
        return JSONResponse(_payload(document.document), headers=_NO_STORE)
    except DesignError as exc:
        return _design_error(exc)


@router.post("/{document_id}/commands")
async def execute_candidate_commands(document_id: str, request: Request) -> JSONResponse:
    """Apply one explicit local copy/restore command to the receipt-bound store."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if media_type != "application/json" or encoding != "identity":
        return _error(415, "UNSUPPORTED_MEDIA_TYPE", "use uncompressed JSON")
    body = bytearray()
    async for chunk in request.stream():
        if len(chunk) > MAX_COMMAND_BODY - len(body):
            return _error(413, "COMMAND_TOO_LARGE", "command exceeds request limit")
        body.extend(chunk)
    try:
        raw = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
        batch = checked_versioned_batch(CommandBatch.model_validate(raw, strict=True))
    except (ValidationError, ValueError, RecursionError):
        return _error(422, "INVALID_COMMAND", "invalid candidate command")
    except DesignError as exc:
        return _design_error(exc)

    profile = getattr(request.app.state, "template_preview_font", None)
    if not isinstance(profile, FontProfile):
        profile = None
    try:
        result = await run_in_threadpool(
            _manager(request).apply_versioned_commands, document_id, batch, profile=profile
        )
        revision = result.revision
        return JSONResponse(
            _payload(revision.document)
            | {
                "command_id": batch.command_id,
                "replayed": result.replayed,
                "binding_sha256": revision.binding_sha256,
                "restored_from": revision.restored_from,
            },
            headers=_NO_STORE,
        )
    except DesignError as exc:
        return _design_error(exc)


@router.get("/{document_id}/revisions/{revision}/preview.png")
async def get_candidate_preview(
    document_id: str,
    revision: Annotated[int, Path(ge=1, le=MAX_VERSIONED_REVISIONS)],
    request: Request,
) -> Response:
    """Serve only the verified PNG of an exact, still-unapproved V3 revision."""
    try:
        repository = await run_in_threadpool(_manager(request).repository)
        snapshot = await run_in_threadpool(
            repository.get_versioned_revision, document_id, revision=revision
        )
        receipt = snapshot.preview.receipt
        return Response(
            snapshot.preview.png,
            media_type="image/png",
            headers=_NO_STORE
            | {
                "X-Design-Revision": str(snapshot.document.revision),
                "X-Preview-Binding-Sha256": snapshot.binding_sha256,
                "X-Preview-Png-Sha256": receipt.png_sha256,
                "X-Template-Preview-Only": "true",
                "X-Design-Release-Ready": "false",
            },
        )
    except DesignError as exc:
        return _design_error(exc)


@router.post("/{document_id}/revisions/{revision}/ocr-diagnostic")
def candidate_ocr_diagnostic(
    document_id: str,
    revision: Annotated[int, Path(ge=1, le=MAX_VERSIONED_REVISIONS)],
    binding_sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    png_sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    request: Request,
) -> JSONResponse:
    """Explicit local read-only OCR; it cannot authorize approval or export."""
    if getattr(request.app.state, "design_ocr_runs_enabled", False) is not True:
        return _error(403, "OCR_EXECUTION_DISABLED", "local OCR execution disabled")
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error(403, "OCR_REVIEWER_REQUIRED", "named reviewer policy required")
        if set(request.query_params.keys()) != {"binding_sha256", "png_sha256"} or any(
            len(request.query_params.getlist(key)) != 1 for key in request.query_params
        ):
            return _error(422, "INVALID_OCR_BINDING", "ambiguous candidate preview binding")
        result = diagnose_current_candidate(
            _manager(request).repository(),
            document_id,
            revision,
            binding_sha256=binding_sha256,
            png_sha256=png_sha256,
            model_config_raw=getattr(request.app.state, "design_ocr_model_profile_raw", None),
        )
        return JSONResponse(result, headers=_NO_STORE)
    except ReviewerAccessError as exc:
        return _error(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error(exc)
    except OCRModelProfileError:
        return _error(503, "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE", "local model profile unavailable")
    except (OCRExecutionError, OCRUnavailable, ValueError, OSError):
        return _error(503, "OCR_DIAGNOSTIC_UNAVAILABLE", "local candidate diagnostic unavailable")
