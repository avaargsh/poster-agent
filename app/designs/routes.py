"""Local HTTP adapter for the persistent AI canvas documents.

The routes are intentionally thin: validation, command semantics and asset
integrity live in the design repository.  This module owns only HTTP concerns
such as upload limits, status mapping and the stable error envelope.

Blocking SQLite and SVG work runs in Starlette's thread pool.  The service
manager is read from ``request.app.state`` and is never shared through a
module-level repository.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, File, Form, Path, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.review_service import ReviewNotFound, get_run
from app.schemas import PosterSpec

from .approvals import ApprovalRequest, snapshot_digests
from .background_candidates import (
    BackgroundCandidateRequest,
    list_candidates,
    read_candidate,
    submit_candidate,
)
from .background_mask import plan_background_mask
from .commands import CommandBatch
from .errors import (
    AssetInvalidError,
    DesignError,
    NotFoundError,
    StorageError,
)
from .inspection_discovery import InspectionKind, list_inspection_runs
from .models import MAX_ASSET_BYTES, DesignDocument
from .ocr_model_policy import OCRModelProfileError
from .ocr_observations import OCRObservationRequest, assess_unattested
from .ocr_repair_review import plan_ocr_review
from .ocr_run_comparison import compare_journaled_ocr_run
from .ocr_runs import OCRRunJournal, OCRRunRequest, submit_ocr_run
from .proposals import EditProposalRequest
from .rasterization import RasterFontUnavailable, RasterInvalid, RasterUnavailable, rasterize_svg
from .rendering import render_svg
from .repair_planner import plan_visual_repairs
from .repair_progress import RepairProgressRequest, summarize_repair_progress
from .repair_sessions import AppendRepairRun, CreateRepairSession, RepairSessionStore
from .reviewer_auth import ReviewerAccessError, reviewer_for_request
from .service import (
    DesignManager,
    DesignStorageBusy,
    DesignStorageUnavailable,
)
from .unified_repair import combine_repair_reviews
from .visual_comparison import compare_visual_runs
from .visual_critic import (
    VisualCriticObservationRequest,
    VisualSourceMismatch,
    preview_unattested_visual,
)
from .visual_runs import VisualRunJournal, VisualRunRequest, submit_visual_run
from .vlm_local import VLMModelProfileError, VLMProviderUnavailable

logger = logging.getLogger(__name__)

router = APIRouter(tags=["designs"])

_PREVIEW_CSP = "default-src 'none'; img-src data:; sandbox"

_DOMAIN_STATUS = {
    "NOT_FOUND": 404,
    "BRAND_REGISTRY_UNAVAILABLE": 503,
    "REVISION_CONFLICT": 409,
    "LOCKED_NODE": 409,
    "IDEMPOTENCY_CONFLICT": 409,
    "NOTHING_TO_UNDO": 409,
    "NOTHING_TO_REDO": 409,
    "INVALID_COMMAND": 422,
    "APPROVAL_REQUIRED": 409,
    "APPROVAL_DIGEST_CONFLICT": 409,
    "APPROVAL_CONFLICT": 409,
    "OCR_TARGET_INCOMPLETE": 409,
    "OCR_SOURCE_MISMATCH": 409,
    "OCR_JOURNAL_CORRUPT": 409,
    "OCR_RUN_NOT_EXECUTED": 409,
    "VISUAL_SOURCE_MISMATCH": 409,
    "BACKGROUND_MASK_UNAVAILABLE": 409,
    "MASK_EXECUTION_BUSY": 409,
    "MASK_LIMIT_REACHED": 409,
    "VLM_REVIEWER_REQUIRED": 403,
    "VLM_EXECUTION_BUSY": 409,
    "VLM_JOURNAL_CORRUPT": 409,
}


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def _design_error_response(
    exc: DesignError,
    *,
    asset_invalid_status: int = 409,
) -> JSONResponse:
    if isinstance(exc, DesignStorageBusy):
        return _error_response(503, exc.code, exc.message)
    if isinstance(exc, DesignStorageUnavailable):
        return _error_response(503, exc.code, exc.message)
    if isinstance(exc, StorageError) or exc.code == "STORAGE_ERROR":
        return _error_response(
            503,
            "DESIGN_STORAGE_UNAVAILABLE",
            "design storage is unavailable",
        )
    if isinstance(exc, AssetInvalidError):
        return _error_response(asset_invalid_status, exc.code, exc.message)
    status = _DOMAIN_STATUS.get(exc.code, 422)
    return _error_response(status, exc.code, exc.message)


def _unexpected_error_response() -> JSONResponse:
    logger.exception("unexpected design storage failure")
    return _error_response(
        503,
        "DESIGN_STORAGE_UNAVAILABLE",
        "design storage is unavailable",
    )


def _manager(request: Request) -> DesignManager:
    manager = getattr(request.app.state, "design_manager", None)
    if not isinstance(manager, DesignManager):
        raise DesignStorageUnavailable("design service lifecycle is not running")
    return manager


def _preview_url(document: DesignDocument) -> str:
    return f"/api/designs/{document.document_id}/revisions/{document.revision}/preview.svg"


def _create_document(
    manager: DesignManager,
    title: str,
    price: Decimal,
    product_bytes: bytes,
    cta: str | None = None,
) -> DesignDocument:
    return manager.repository().create(
        title=title,
        price=price,
        product_bytes=product_bytes,
        cta=cta,
    )


@router.get("/api/design-brand-kits")
def list_brand_kits(request: Request):
    """Read-only local catalog; public V2 creation remains explicitly disabled."""

    try:
        registry = _manager(request).brand_registry()
    except DesignError as exc:
        return _design_error_response(exc)
    return JSONResponse(
        {
            "schema_version": 1,
            "entries": [policy.model_dump(mode="json") for policy in registry.entries],
            "public_create_enabled": False,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/designs", status_code=201)
async def create_design(
    request: Request,
    product: Annotated[UploadFile, File(description="商品图片")],
    title: Annotated[str, Form()],
    price: Annotated[str, Form()],
    cta: Annotated[str | None, Form()] = None,
):
    try:
        manager = _manager(request)
    except DesignError as exc:
        return _design_error_response(exc)

    try:
        price_value = Decimal(price.strip())
    except (InvalidOperation, ValueError):
        return _error_response(422, "INVALID_COMMAND", "price must be a decimal number")

    try:
        raw = await product.read(MAX_ASSET_BYTES + 1)
    finally:
        await product.close()

    if not raw:
        return _error_response(422, "ASSET_INVALID", "product image is empty")
    if len(raw) > MAX_ASSET_BYTES:
        return _error_response(
            413,
            "ASSET_TOO_LARGE",
            f"product image exceeds {MAX_ASSET_BYTES} bytes",
        )

    try:
        document = await run_in_threadpool(
            _create_document,
            manager,
            title,
            price_value,
            raw,
            cta,
        )
    except DesignError as exc:
        # Every ASSET_INVALID raised during create concerns the uploaded bytes;
        # persisted asset corruption is only possible on later reads.
        return _design_error_response(exc, asset_invalid_status=422)
    except Exception:
        return _unexpected_error_response()

    return {
        "document": document.model_dump(mode="json"),
        "preview_url": _preview_url(document),
    }


@router.get("/api/designs")
def list_designs(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[
        str | None, Query(max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    ] = None,
):
    try:
        result = _manager(request).repository().list_designs(limit=limit, cursor=cursor)
        for item in result["designs"]:
            item["canvas_url"] = f"/canvas?document={item['document_id']}"
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}")
def get_design(document_id: str, request: Request):
    try:
        document = _manager(request).repository().get(document_id)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()

    return {
        "document": document.model_dump(mode="json"),
        "preview_url": _preview_url(document),
    }


@router.get("/api/designs/{document_id}/revisions")
def list_design_revisions(
    document_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[int | None, Query(ge=1)] = None,
):
    try:
        result = _manager(request).repository().list_revisions(document_id, limit, cursor)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/revisions/{revision}")
def get_design_revision(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    try:
        document = _manager(request).repository().get(document_id, revision=revision)
    except NotFoundError as exc:
        return _design_error_response(exc)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()

    return {
        "document": document.model_dump(mode="json"),
        "preview_url": _preview_url(document),
    }


class BriefLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brief_run_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def _brief_link_token_valid(request: Request) -> bool:
    """Local operator credential, not an authenticated reviewer identity."""
    expected = os.environ.get("POSTER_BRIEF_LINK_TOKEN", "")
    authorization = request.headers.get("authorization", "")
    if len(expected) < 32 or not authorization.startswith("Bearer "):
        return False
    provided = authorization.removeprefix("Bearer ")
    return hmac.compare_digest(provided, expected)


@router.post("/api/designs/{document_id}/brief-link", status_code=201)
def bind_design_brief(document_id: str, payload: BriefLinkRequest, request: Request):
    """Link only an approved Brief checkpoint; never infer design approval."""
    if not _brief_link_token_valid(request):
        return _error_response(401, "BRIEF_LINK_UNAUTHORIZED", "operator token required")
    try:
        run = get_run(payload.brief_run_id)
        if run["status"] != "APPROVED" or run["pending_approval"]:
            return _error_response(409, "BRIEF_NOT_APPROVED", "Brief is not approved")
        spec = PosterSpec.model_validate(run["confirmed_spec"])
        digest = hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()
        result = (
            _manager(request)
            .repository()
            .bind_brief_run(
                document_id,
                run_id=payload.brief_run_id,
                confirmed_spec_digest=digest,
                confirmed_title=spec.title,
                confirmed_price=spec.price,
                confirmed_cta=spec.cta,
            )
        )
    except ReviewNotFound:
        return _error_response(404, "BRIEF_NOT_FOUND", "Brief checkpoint not found")
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()
    if result["replayed"]:
        return JSONResponse(status_code=200, content=result)
    return result


@router.get("/api/designs/{document_id}/brief-link")
def get_design_brief_link(document_id: str, request: Request):
    if not _brief_link_token_valid(request):
        return _error_response(401, "BRIEF_LINK_UNAUTHORIZED", "operator token required")
    try:
        return {"link": _manager(request).repository().brief_link(document_id)}
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/approval-target")
def get_design_approval_target(document_id: str, request: Request):
    """Return current server-calculated digests for explicit local review."""
    try:
        return _manager(request).repository().approval_target(document_id)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/approvals")
def get_design_approval_history(document_id: str, request: Request):
    """Inspect recorded local approvals without granting export authorization."""
    try:
        reviewer_for_request(request, "audit.read")
        return _manager(request).repository().approval_history(document_id)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/approvals", status_code=201)
def approve_design(document_id: str, decision: ApprovalRequest, request: Request):
    """Approve one exact current revision; same ID replay returns HTTP 200."""
    try:
        reviewer = reviewer_for_request(request, "approve")
        result = _manager(request).repository().approve(document_id, decision, reviewer=reviewer)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()
    if result["replayed"]:
        return JSONResponse(status_code=200, content=result)
    return result


@router.post("/api/designs/{document_id}/commands")
def execute_design_commands(
    document_id: str,
    batch: CommandBatch,
    request: Request,
):
    try:
        manager = _manager(request)
    except DesignError as exc:
        return _design_error_response(exc)

    if batch.actor != "user":
        # Actor is audit metadata in the repository.  This manual HTTP entry
        # grants only user edits; future engines and external agents need a
        # separate authorization path instead of asserting a different actor.
        return _error_response(
            422,
            "INVALID_COMMAND",
            "this HTTP entry only accepts actor=user",
        )

    try:
        result = manager.repository().execute(document_id, batch)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()

    return {
        "document": result.document.model_dump(mode="json"),
        "command_id": result.command_id,
        "replayed": result.replayed,
        "preview_url": _preview_url(result.document),
    }


@router.get("/api/designs/{document_id}/revisions/{revision}/preview.svg")
def preview_design_revision(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    try:
        manager = _manager(request)
        repository = manager.repository()
        document = repository.get(document_id, revision=revision)
        assets = repository.read_assets(document)
        svg = render_svg(document, assets=assets)
    except DesignError as exc:
        # A persisted asset that no longer matches its index/hash is a storage
        # integrity conflict, not an invalid user upload.
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()

    return Response(
        content=svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={
            "Content-Security-Policy": _PREVIEW_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/approved.svg")
def export_approved_design(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Protected export, separate from the public draft preview endpoint."""
    try:
        reviewer = reviewer_for_request(request, "export")
        svg = (
            _manager(request)
            .repository()
            .approved_svg(
                document_id,
                revision,
                required_policy_digest=reviewer.policy_digest if reviewer is not None else None,
            )
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()

    return Response(
        content=svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={
            "Content-Security-Policy": _PREVIEW_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/ocr-target")
def get_design_ocr_target(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Read a frozen, approved SVG input description; never claim OCR acceptance."""
    try:
        reviewer = reviewer_for_request(request, "export")
        target = (
            _manager(request)
            .repository()
            .ocr_target(
                document_id,
                revision,
                required_policy_digest=reviewer.policy_digest if reviewer is not None else None,
            )
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=target,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/api/designs/{document_id}/revisions/{revision}/ocr-evaluation-preview")
def evaluate_design_ocr_observations(
    document_id: str,
    payload: OCRObservationRequest,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Compare declared observations only; never attest OCR execution or publish."""
    try:
        reviewer = reviewer_for_request(request, "export")
        target = (
            _manager(request)
            .repository()
            .ocr_target(
                document_id,
                revision,
                required_policy_digest=reviewer.policy_digest if reviewer is not None else None,
            )
        )
        report = assess_unattested(target, payload)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=report,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/api/designs/{document_id}/revisions/{revision}/visual-runs")
def execute_design_visual_shadow_run(
    document_id: str,
    payload: VisualRunRequest,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Run an explicitly opted-in local model, never an automatic quality gate."""
    if getattr(request.app.state, "design_vlm_runs_enabled", False) is not True:
        return _error_response(403, "VLM_EXECUTION_DISABLED", "local VLM execution disabled")
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result, created = submit_visual_run(
            _manager(request).repository(),
            document_id,
            revision,
            payload,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            model_config_raw=getattr(request.app.state, "design_vlm_model_profile_raw", None),
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except VLMModelProfileError:
        return _error_response(
            503, "VLM_LOCAL_MODEL_PROFILE_UNAVAILABLE", "pinned local VLM profile unavailable"
        )
    except VLMProviderUnavailable:
        return _error_response(503, "VLM_LOCAL_MODEL_UNAVAILABLE", "local model unavailable")
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}")
def get_design_visual_shadow_run(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^vlm_[0-9a-f]{32}$")],
):
    """Read a local journal record without contacting Ollama or repeating inference."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result = VisualRunJournal(_manager(request).repository()).get(
            document_id,
            revision,
            operation_id,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
        )
        if result is None:
            raise NotFoundError()
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/inspection-runs")
def discover_inspection_runs(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    kind: InspectionKind,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    after: Annotated[str | None, Query(pattern=r"^(ocr|vlm)_[0-9a-f]{32}$")] = None,
):
    """Discover inspection records; individual review must revalidate evidence."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        prefix = "ocr_" if kind == "ocr" else "vlm_"
        if after is not None and not after.startswith(prefix):
            return _error_response(422, "INVALID_COMMAND", "cursor inspection kind mismatch")
        result = list_inspection_runs(
            _manager(request).repository(),
            document_id,
            revision,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            kind=kind,
            limit=limit,
            after=after,
        )
        return _session_response(result)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


def _repair_session_store(document_id: str, request: Request):
    reviewer = reviewer_for_request(request, "export")
    if reviewer is None:
        raise DesignError("named export reviewer policy required", code="VLM_REVIEWER_REQUIRED")
    return RepairSessionStore(
        _manager(request).repository(), document_id, reviewer.principal_id, reviewer.policy_digest
    )


def _session_response(result: dict, status: int = 200):
    return JSONResponse(
        content=result,
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/designs/{document_id}/repair-sessions")
def list_repair_sessions(
    document_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    after: Annotated[str | None, Query(pattern=r"^repair_[0-9a-f]{32}$")] = None,
):
    """Discover persisted sessions without executing models or accepting quality."""
    try:
        result = _repair_session_store(document_id, request).list(limit=limit, after=after)
        return _session_response(result)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/repair-sessions")
def create_repair_session(document_id: str, payload: CreateRepairSession, request: Request):
    try:
        result, created = _repair_session_store(document_id, request).create(payload)
        return _session_response(result, 201 if created else 200)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/repair-sessions/{session_id}")
def read_repair_session(
    document_id: str,
    request: Request,
    session_id: Annotated[str, Path(pattern=r"^repair_[0-9a-f]{32}$")],
):
    try:
        return _session_response(_repair_session_store(document_id, request).get(session_id))
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/repair-sessions/{session_id}/runs")
def append_repair_session_run(
    document_id: str,
    payload: AppendRepairRun,
    request: Request,
    session_id: Annotated[str, Path(pattern=r"^repair_[0-9a-f]{32}$")],
):
    try:
        result = _repair_session_store(document_id, request).append(session_id, payload)
        return _session_response(result)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/repair-progress-preview")
def preview_repair_progress(document_id: str, payload: RepairProgressRequest, request: Request):
    """Read a bounded, consecutive chain of visual runs; never execute edits."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        repository = _manager(request).repository()
        journal = VisualRunJournal(repository)
        runs = []
        assets = []
        for item in payload.runs:
            run = journal.get(
                document_id,
                item.revision,
                item.operation_id,
                principal=reviewer.principal_id,
                policy=reviewer.policy_digest,
            )
            if run is None:
                raise NotFoundError()
            snapshot = repository.get(document_id, revision=item.revision)
            if snapshot_digests(snapshot)[1] != run["asset_manifest_digest"]:
                raise VisualSourceMismatch()
            runs.append(run)
            assets.append(
                sorted(
                    (ref.model_dump(mode="json") for ref in snapshot.asset_refs),
                    key=lambda ref: ref["asset_id"],
                )
            )
        if repository.get(document_id).revision != payload.runs[-1].revision:
            raise VisualSourceMismatch()
        result = summarize_repair_progress(runs, assets, max_rounds=payload.max_rounds)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}/comparison")
def compare_design_visual_shadow_runs(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^vlm_[0-9a-f]{32}$")],
    before_revision: Annotated[int, Query(ge=1)],
    before_operation_id: Annotated[str, Query(pattern=r"^vlm_[0-9a-f]{32}$")],
):
    """Compare two authorized historical records without inference or edits."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        repository = _manager(request).repository()
        journal = VisualRunJournal(repository)
        before = journal.get(
            document_id,
            before_revision,
            before_operation_id,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
        )
        after = journal.get(
            document_id,
            revision,
            operation_id,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
        )
        if before is None or after is None:
            raise NotFoundError()
        before_document = repository.get(document_id, revision=before_revision)
        after_document = repository.get(document_id, revision=revision)
        for run, document in ((before, before_document), (after, after_document)):
            if snapshot_digests(document)[1] != run["asset_manifest_digest"]:
                raise VisualSourceMismatch()
        before_assets = sorted(
            (ref.model_dump(mode="json") for ref in before_document.asset_refs),
            key=lambda ref: ref["asset_id"],
        )
        after_assets = sorted(
            (ref.model_dump(mode="json") for ref in after_document.asset_refs),
            key=lambda ref: ref["asset_id"],
        )
        result = compare_visual_runs(before, after, same_assets=before_assets == after_assets)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get(
    "/api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}/repair-plan"
)
def get_journaled_visual_repair_plan(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^vlm_[0-9a-f]{32}$")],
):
    """Draft from an executed journal entry without another model invocation."""
    return _journaled_repair_plan(document_id, request, revision, operation_id)


@router.get(
    "/api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}/unified-repair"
)
def get_unified_repair_plan(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^vlm_[0-9a-f]{32}$")],
    ocr_operation_id: Annotated[str, Query(pattern=r"^ocr_[0-9a-f]{32}$")],
):
    """Combine current OCR and visual findings without executing either model."""
    return _journaled_repair_plan(document_id, request, revision, operation_id, ocr_operation_id)


def _journaled_repair_plan(
    document_id: str,
    request: Request,
    revision: int,
    operation_id: str,
    ocr_operation_id: str | None = None,
):
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        repository = _manager(request).repository()
        policy = reviewer.policy_digest
        run = VisualRunJournal(repository).get(
            document_id,
            revision,
            operation_id,
            principal=reviewer.principal_id,
            policy=policy,
        )
        if run is None:
            raise NotFoundError()
        if run["status"] != "EXECUTED":
            return _error_response(
                409, "VLM_RUN_NOT_EXECUTED", "visual run has no completed findings"
            )
        target = repository.ocr_target(document_id, revision, required_policy_digest=policy)
        if any(
            target[key] != run[key]
            for key in (
                "document_id",
                "revision",
                "approval_id",
                "spec_digest",
                "asset_manifest_digest",
                "renderer_version",
                "svg_sha256",
            )
        ):
            raise VisualSourceMismatch()
        svg = repository.approved_svg(document_id, revision, required_policy_digest=policy)
        raster = rasterize_svg(svg)
        if raster.rasterizer != run["rasterizer"]:
            raise VisualSourceMismatch()
        observations = VisualCriticObservationRequest(
            svg_sha256=run["svg_sha256"],
            png_sha256=run["png_sha256"],
            findings=run["findings"],
        )
        checked = preview_unattested_visual(target, raster, observations)
        document = repository.get(document_id)
        if document.revision != revision:
            raise VisualSourceMismatch()
        result = plan_visual_repairs(document, observations, checked["critic_fingerprint_sha256"])
        if repository.ocr_target(document_id, revision, required_policy_digest=policy) != target:
            raise VisualSourceMismatch()
        result["source_operation_id"] = operation_id
        result["source_model_profile_sha256"] = run["model_profile_sha256"]
        if ocr_operation_id is not None:
            ocr = compare_journaled_ocr_run(
                repository,
                document_id,
                revision,
                ocr_operation_id,
                principal=reviewer.principal_id,
                policy=policy,
                model_config_raw=getattr(request.app.state, "design_ocr_model_profile_raw", None),
            )
            try:
                result = combine_repair_reviews(ocr, plan_ocr_review(ocr), checked, result)
            except ValueError:
                raise VisualSourceMismatch() from None
            if (
                repository.ocr_target(document_id, revision, required_policy_digest=policy)
                != target
            ):
                raise VisualSourceMismatch()
    except OCRModelProfileError:
        return _error_response(
            503, "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE", "pinned local OCR model profile unavailable"
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/api/designs/{document_id}/revisions/{revision}/visual-critic-preview")
def preview_design_visual_critic(
    document_id: str,
    payload: VisualCriticObservationRequest,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Compare untrusted visual suggestions with the current approved raster."""
    return _visual_preview(document_id, payload, request, revision, repair=False)


@router.post("/api/designs/{document_id}/revisions/{revision}/repair-plan-preview")
def preview_design_repair_plan(
    document_id: str,
    payload: VisualCriticObservationRequest,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Draft a version-bound proposal without persisting or applying edits."""
    return _visual_preview(document_id, payload, request, revision, repair=True)


def _visual_preview(document_id, payload, request, revision, *, repair: bool):
    try:
        reviewer = reviewer_for_request(request, "export")
        repository = _manager(request).repository()
        policy_digest = reviewer.policy_digest if reviewer is not None else None
        target = repository.ocr_target(document_id, revision, required_policy_digest=policy_digest)
        svg = repository.approved_svg(document_id, revision, required_policy_digest=policy_digest)
        raster = rasterize_svg(svg)
        result = preview_unattested_visual(target, raster, payload)
        if repair:
            document = repository.get(document_id)
            if document.revision != revision:
                raise VisualSourceMismatch()
            result = plan_visual_repairs(document, payload, result["critic_fingerprint_sha256"])
        if (
            repository.ocr_target(document_id, revision, required_policy_digest=policy_digest)
            != target
        ):
            raise VisualSourceMismatch()
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/approved.png")
def export_approved_design_raster(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Protected pixels of a current approval; never an OCR or release receipt."""
    try:
        reviewer = reviewer_for_request(request, "export")
        repository = _manager(request).repository()
        policy_digest = reviewer.policy_digest if reviewer is not None else None
        svg = repository.approved_svg(document_id, revision, required_policy_digest=policy_digest)
        raster = rasterize_svg(svg)
        # Rasterization happens outside the SQLite read transaction. Re-check
        # current approval, revision, policy and asset integrity before returning.
        # Consumers must still revalidate before any downstream release decision.
        checked_svg = repository.approved_svg(
            document_id, revision, required_policy_digest=policy_digest
        )
        if not hmac.compare_digest(
            hashlib.sha256(checked_svg.encode("utf-8")).hexdigest(), raster.svg_sha256
        ):
            return _error_response(409, "RASTER_SOURCE_CHANGED", "approved SVG changed")
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except RasterFontUnavailable:
        return _error_response(
            503, "DESIGN_RASTER_FONT_UNAVAILABLE", "fixed raster fonts unavailable"
        )
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()

    return Response(
        content=raster.png,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Approved-SVG-SHA256": raster.svg_sha256,
            "X-Raster-PNG-SHA256": raster.png_sha256,
            "X-Design-Rasterizer": raster.rasterizer,
            "X-Design-OCR-Status": "NOT_RUN",
            "X-Design-Release-Ready": "false",
        },
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/background-mask.png")
def preview_background_mask(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    svg_sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    png_sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
):
    """Read-only binary mask bound to current approved pixels and reviewer policy."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        repository = _manager(request).repository()
        policy = reviewer.policy_digest
        target = repository.ocr_target(document_id, revision, required_policy_digest=policy)
        svg = repository.approved_svg(document_id, revision, required_policy_digest=policy)
        raster = rasterize_svg(svg)
        if (
            raster.svg_sha256 != svg_sha256
            or raster.png_sha256 != png_sha256
            or target["svg_sha256"] != svg_sha256
        ):
            raise VisualSourceMismatch()
        document = repository.get(document_id, revision=revision)
        if snapshot_digests(document) != (target["spec_digest"], target["asset_manifest_digest"]):
            raise VisualSourceMismatch()
        mask = plan_background_mask(document, svg, raster)
        if repository.ocr_target(document_id, revision, required_policy_digest=policy) != target:
            raise VisualSourceMismatch()
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()
    return Response(
        content=mask.png,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Approved-SVG-SHA256": raster.svg_sha256,
            "X-Raster-PNG-SHA256": raster.png_sha256,
            "X-Design-Rasterizer": raster.rasterizer,
            "X-Mask-SHA256": hashlib.sha256(mask.png).hexdigest(),
            "X-Mask-Editable-Pixels": str(mask.editable_pixels),
            "X-Design-Release-Ready": "false",
        },
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/background-candidates")
def discover_background_candidates(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    limit: Annotated[int, Query(ge=1, le=8)] = 8,
    after: Annotated[str | None, Query(pattern=r"^mask_[0-9a-f]{32}$")] = None,
):
    """Read journal metadata only; never execute or authorize a candidate."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result = list_candidates(
            _manager(request).repository(),
            document_id,
            revision,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            limit=limit,
            after=after,
        )
        return _session_response(result)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/revisions/{revision}/background-candidates")
def execute_background_candidate(
    document_id: str,
    payload: BackgroundCandidateRequest,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Explicit local edit; only a separate candidate, never a design command."""
    if os.environ.get("POSTER_DESIGN_MASKED_REPAIR_ENABLED") != "1":
        return _error_response(403, "MASK_EXECUTION_DISABLED", "local masked repair disabled")
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        model = os.environ.get("OMNI_EDIT_MODEL", "Qwen/Qwen-Image-Edit-2511")
        if not model.strip() or len(model) > 256:
            return _error_response(503, "MASK_MODEL_UNAVAILABLE", "local edit model unavailable")
        result, created = submit_candidate(
            _manager(request).repository(),
            document_id,
            revision,
            payload,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            model=model,
        )
        return JSONResponse(
            content=result,
            status_code=201 if created else 200,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/revisions/{revision}/background-candidates/{operation_id}")
@router.get(
    "/api/designs/{document_id}/revisions/{revision}/background-candidates/"
    "{operation_id}/candidate.png"
)
def get_background_candidate(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^mask_[0-9a-f]{32}$")],
):
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result, blob = read_candidate(
            _manager(request).repository(),
            document_id,
            revision,
            operation_id,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
        )
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        if request.url.path.endswith("/candidate.png"):
            if blob is None:
                return _error_response(409, "MASK_CANDIDATE_UNAVAILABLE", "no candidate image")
            return Response(
                content=blob,
                media_type="image/png",
                headers={
                    **headers,
                    "X-Candidate-SHA256": result["candidate_sha256"],
                    "X-Design-Release-Ready": "false",
                },
            )
        return JSONResponse(content=result, headers=headers)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()


class BackgroundApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_sha256: str = Field(pattern=r"^[0-9a-f]{64}$", strict=True)
    confirm: StrictBool

    @field_validator("confirm")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("explicit background application confirmation required")
        return value


@router.post(
    "/api/designs/{document_id}/revisions/{revision}/background-candidates/{operation_id}/apply"
)
def apply_background_candidate(
    document_id: str,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^mask_[0-9a-f]{32}$")],
    payload: BackgroundApplyRequest,
    request: Request,
):
    """Explicitly apply an owned candidate; the result does not inherit approval."""
    if os.environ.get("POSTER_DESIGN_BACKGROUND_APPLY_ENABLED") != "1":
        return _error_response(403, "MASK_APPLY_DISABLED", "background application disabled")
    try:
        reviewer = reviewer_for_request(request, "repair.apply")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named background application reviewer required"
            )
        reviewer_for_request(request, "export")
        repository = _manager(request).repository()
        result = repository.apply_background_candidate(
            document_id,
            revision,
            operation_id,
            payload.candidate_sha256,
            reviewer=reviewer,
        )
        return _session_response(
            {
                "document": result.document.model_dump(mode="json"),
                "preview_url": _preview_url(result.document),
                "command_id": result.command_id,
                "replayed": result.replayed,
                "quality_verified": False,
                "release_ready": False,
            },
            200 if result.replayed else 201,
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()


@router.get(
    "/api/designs/{document_id}/revisions/{revision}/background-candidates/{operation_id}/apply"
)
def get_background_application(
    document_id: str,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^mask_[0-9a-f]{32}$")],
    candidate_sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    request: Request,
):
    """Recover a committed application without enabling writes or calling a model."""
    try:
        reviewer = reviewer_for_request(request, "repair.apply")
        if reviewer is None:
            return _error_response(
                403, "VLM_REVIEWER_REQUIRED", "named background application reviewer required"
            )
        reviewer_for_request(request, "export")
        result = (
            _manager(request)
            .repository()
            .read_background_application(
                document_id, revision, operation_id, candidate_sha256, reviewer=reviewer
            )
        )
        return _session_response(result)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/revisions/{revision}/ocr-runs")
def submit_design_ocr_execution(
    document_id: str,
    payload: OCRRunRequest,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
):
    """Explicit opt-in local OCR. A journaled observation is NOT attestation."""
    if getattr(request.app.state, "design_ocr_runs_enabled", False) is not True:
        return _error_response(403, "OCR_EXECUTION_DISABLED", "local OCR execution disabled")
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "OCR_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result, created = submit_ocr_run(
            _manager(request).repository(),
            document_id,
            revision,
            payload,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            model_config_raw=getattr(request.app.state, "design_ocr_model_profile_raw", None),
        )
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except OCRModelProfileError:
        return _error_response(
            503, "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE", "pinned local OCR model profile unavailable"
        )
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        status_code=201 if created else 200,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/designs/{document_id}/revisions/{revision}/ocr-runs/{operation_id}")
def get_design_ocr_execution(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^ocr_[0-9a-f]{32}$")],
):
    """Query a local journal record without repeating a provider invocation."""
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "OCR_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result = OCRRunJournal(_manager(request).repository()).get(
            document_id,
            revision,
            operation_id,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
        )
        if result is None:
            raise NotFoundError()
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except Exception:
        return _unexpected_error_response()
    return JSONResponse(
        content=result,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get(
    "/api/designs/{document_id}/revisions/{revision}/ocr-runs/{operation_id}/comparison-preview"
)
def get_design_ocr_run_comparison(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^ocr_[0-9a-f]{32}$")],
):
    """Recheck completed local journal observations; never certify OCR or release."""
    return _read_design_ocr_artifact(document_id, request, revision, operation_id)


@router.get("/api/designs/{document_id}/revisions/{revision}/ocr-runs/{operation_id}/repair-review")
def get_design_ocr_repair_review(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^ocr_[0-9a-f]{32}$")],
):
    """Convert current, revalidated OCR observations into manual review tasks."""
    return _read_design_ocr_artifact(
        document_id, request, revision, operation_id, repair_review=True
    )


@router.get(
    "/api/designs/{document_id}/revisions/{revision}/ocr-runs/{operation_id}/evidence-bundle"
)
def get_design_ocr_evidence_bundle(
    document_id: str,
    request: Request,
    revision: Annotated[int, Path(ge=1)],
    operation_id: Annotated[str, Path(pattern=r"^ocr_[0-9a-f]{32}$")],
):
    """Export exact locally revalidated evidence, never a trusted receipt."""
    return _read_design_ocr_artifact(
        document_id, request, revision, operation_id, include_evidence_bundle=True
    )


def _read_design_ocr_artifact(
    document_id: str,
    request: Request,
    revision: int,
    operation_id: str,
    *,
    include_evidence_bundle: bool = False,
    repair_review: bool = False,
):
    try:
        reviewer = reviewer_for_request(request, "export")
        if reviewer is None:
            return _error_response(
                403, "OCR_REVIEWER_REQUIRED", "named export reviewer policy required"
            )
        result = compare_journaled_ocr_run(
            _manager(request).repository(),
            document_id,
            revision,
            operation_id,
            principal=reviewer.principal_id,
            policy=reviewer.policy_digest,
            model_config_raw=getattr(request.app.state, "design_ocr_model_profile_raw", None),
            include_evidence_bundle=include_evidence_bundle,
        )
        if repair_review:
            result = plan_ocr_review(result)
    except ReviewerAccessError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except DesignError as exc:
        return _design_error_response(exc, asset_invalid_status=409)
    except OCRModelProfileError:
        return _error_response(
            503, "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE", "pinned local OCR model profile unavailable"
        )
    except RasterUnavailable:
        return _error_response(503, "DESIGN_RASTER_UNAVAILABLE", "rasterizer unavailable")
    except RasterInvalid:
        return _error_response(503, "DESIGN_RASTER_INVALID", "approved raster unavailable")
    except Exception:
        return _unexpected_error_response()
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if include_evidence_bundle:
        headers["Content-Disposition"] = 'attachment; filename="ocr-evidence-v1.json"'
    return JSONResponse(content=result, headers=headers)


def _proposal_links(proposal: dict) -> dict:
    document_id, proposal_id = proposal["document_id"], proposal["proposal_id"]
    return {
        **proposal,
        "preview_url": f"/api/designs/{document_id}/proposals/{proposal_id}/preview.svg",
        "confirmation_url": f"/canvas?document={document_id}&proposal={proposal_id}",
    }


@router.post("/api/designs/{document_id}/proposals", status_code=201)
def propose_design_edit(document_id: str, payload: EditProposalRequest, request: Request):
    try:
        return _proposal_links(_manager(request).repository().propose_edit(document_id, payload))
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/proposals")
def list_design_edit_proposals(
    document_id: str, request: Request, limit: Annotated[int, Query(ge=1, le=50)] = 20
):
    try:
        return {
            "proposals": [
                _proposal_links(item)
                for item in _manager(request).repository().list_edit_proposals(document_id, limit)
            ]
        }
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/proposals/{proposal_id}")
def get_design_edit_proposal(document_id: str, proposal_id: str, request: Request):
    try:
        return _proposal_links(
            _manager(request).repository().get_edit_proposal(document_id, proposal_id)
        )
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.get("/api/designs/{document_id}/proposals/{proposal_id}/preview.svg")
def preview_design_edit_proposal(document_id: str, proposal_id: str, request: Request):
    try:
        repository = _manager(request).repository()
        proposal = repository.get_edit_proposal(document_id, proposal_id)
        candidate = DesignDocument.model_validate(proposal["candidate_document"])
        svg = render_svg(candidate, assets=repository.read_assets(candidate))
        return Response(
            svg,
            media_type="image/svg+xml",
            headers={
                "Content-Security-Policy": _PREVIEW_CSP,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()


@router.post("/api/designs/{document_id}/proposals/{proposal_id}/apply")
def apply_design_edit_proposal(document_id: str, proposal_id: str, request: Request):
    try:
        result = _manager(request).repository().apply_edit_proposal(document_id, proposal_id)
        return {**result.model_dump(mode="json"), "preview_url": _preview_url(result.document)}
    except DesignError as exc:
        return _design_error_response(exc)
    except Exception:
        return _unexpected_error_response()
