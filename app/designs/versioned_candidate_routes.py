"""Read-only HTTP access to persisted, unapproved native V3 candidates."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .errors import DesignError
from .models import VersionedDesignDocument
from .service import DesignManager, DesignStorageUnavailable
from .versioned_edits import MAX_VERSIONED_REVISIONS

router = APIRouter(prefix="/api/design-candidates", tags=["design candidates"])
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers=_NO_STORE,
    )


def _design_error(exc: DesignError) -> JSONResponse:
    status = {
        "NOT_FOUND": 404,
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
