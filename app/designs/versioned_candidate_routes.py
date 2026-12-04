"""Local HTTP lifecycle for pinned V3 design candidates.

This surface creates, reads and title-edits V3 candidates only. It does not
admit them to legacy approvals, production export or release authority.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .approvals import snapshot_digests
from .brand_registry import BrandRegistryUnavailable
from .errors import (
    AssetInvalidError,
    DesignError,
    InvalidCommandError,
    LockedNodeError,
    NotFoundError,
    RevisionConflictError,
    StorageError,
)
from .models import VersionedDesignDocument
from .rendering import DesignRenderError, render_svg
from .revision_render_target import RevisionRenderTarget
from .service import DesignManager, DesignStorageBusy, DesignStorageUnavailable
from .slot_binding import MAX_BYTES, BindingError, bind_slots
from .template_catalog import CatalogError, builtin_catalog
from .template_identity import TemplateBinding, TemplateInputs
from .template_preview import versioned_document_from_bound

router = APIRouter(prefix="/api/design-candidates", tags=["design candidates"])
_CATALOG = builtin_catalog()
_MAX_BASE64 = 4 * ((MAX_BYTES + 2) // 3)
_MAX_CREATE_BODY = _MAX_BASE64 + 8192
_MAX_EDIT_BODY = 4096
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_CSP = "default-src 'none'; img-src data:; sandbox"


class CandidateCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    template_id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    version: Annotated[int, Field(ge=1, le=2**31 - 1)]
    digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    title: Annotated[str, Field(min_length=1, max_length=35)]
    price: Annotated[str, Field(pattern=r"^[0-9]{1,6}(\.[0-9]{1,2})?$")]
    product_base64: Annotated[str, Field(min_length=1, max_length=_MAX_BASE64)]
    cta: Annotated[str | None, Field(min_length=1, max_length=12)] = None


class CandidateTitleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: Annotated[int, Field(ge=1, le=128)]
    title: Annotated[str, Field(min_length=1, max_length=35)]


class CandidateRequestError(ValueError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("non-JSON constant")


async def _read_json(request: Request, *, maximum: int) -> bytearray:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if content_type != "application/json" or encoding != "identity":
        raise CandidateRequestError(415, "UNSUPPORTED_MEDIA_TYPE", "use uncompressed JSON")
    payload = bytearray()
    async for chunk in request.stream():
        if len(chunk) > maximum - len(payload):
            raise CandidateRequestError(413, "CANDIDATE_TOO_LARGE", "request exceeds size limit")
        payload.extend(chunk)
    return payload


def _model(payload: bytearray, model_type):
    try:
        raw = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        return model_type.model_validate(raw)
    except (UnicodeDecodeError, ValueError, TypeError, RecursionError, ValidationError):
        raise CandidateRequestError(
            422, "CANDIDATE_INVALID", "invalid candidate request"
        ) from None


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers=_NO_STORE,
    )


def _domain_error(exc: DesignError) -> JSONResponse:
    status = {
        "NOT_FOUND": 404,
        "REVISION_CONFLICT": 409,
        "LOCKED_NODE": 409,
        "DESIGN_STORAGE_BUSY": 503,
        "DESIGN_STORAGE_UNAVAILABLE": 503,
        "STORAGE_ERROR": 503,
        "BRAND_REGISTRY_UNAVAILABLE": 503,
    }.get(exc.code, 422)
    return _error(status, exc.code, exc.message)


def _manager(request: Request) -> DesignManager:
    manager = getattr(request.app.state, "design_manager", None)
    if not isinstance(manager, DesignManager):
        raise DesignStorageUnavailable("design service lifecycle is not running")
    return manager


def _document_payload(document: VersionedDesignDocument) -> dict:
    return {
        "document": document.model_dump(mode="json"),
        "release_ready": False,
        "preview_url": (
            f"/api/design-candidates/{document.document_id}/revisions/"
            f"{document.revision}/preview.svg"
        ),
    }


@router.post("", status_code=201)
async def create_candidate(request: Request):
    try:
        payload = await _read_json(request, maximum=_MAX_CREATE_BODY)
        submitted = _model(payload, CandidateCreateInput)
        try:
            pin = TemplateBinding(submitted.template_id, submitted.version, submitted.digest)
            record = _CATALOG.resolve(pin)
        except (CatalogError, ValueError):
            return _error(409, "TEMPLATE_PIN_MISMATCH", "refresh the template catalog")
        if submitted.cta is not None and not any(
            slot.role == "cta" for slot in record.slots
        ):
            return _error(422, "CANDIDATE_INVALID", "CTA is not supported by this template")
        try:
            raw = base64.b64decode(submitted.product_base64, validate=True)
        except (binascii.Error, ValueError):
            return _error(422, "ASSET_INVALID", "invalid product image encoding")
        if not 1 <= len(raw) <= MAX_BYTES:
            return _error(413, "ASSET_TOO_LARGE", "product image exceeds upload limit")
        digest = hashlib.sha256(raw).hexdigest()
        try:
            inputs = TemplateInputs(
                submitted.title, Decimal(submitted.price), "product", digest, submitted.cta
            )
            bound = bind_slots(_CATALOG, pin, inputs, raw)
            document = versioned_document_from_bound(bound)
        except BindingError:
            return _error(422, "ASSET_INVALID", "product image is invalid")
        except (ValueError, ValidationError):
            return _error(422, "CANDIDATE_INVALID", "invalid candidate values")

        manager = _manager(request)
        repository = await run_in_threadpool(manager.repository)
        stored = await run_in_threadpool(
            repository.create_versioned_candidate,
            document,
            catalog=_CATALOG,
            assets={"product": raw},
        )
        return JSONResponse(
            status_code=201,
            content=_document_payload(stored),
            headers=_NO_STORE,
        )
    except CandidateRequestError as exc:
        return _error(exc.status, exc.code, str(exc))
    except DesignError as exc:
        return _domain_error(exc)


@router.get("/{document_id}")
async def get_candidate(document_id: str, request: Request):
    try:
        manager = _manager(request)
        repository = await run_in_threadpool(manager.repository)
        document = await run_in_threadpool(repository.get_versioned_revision, document_id)
        return JSONResponse(_document_payload(document), headers=_NO_STORE)
    except DesignError as exc:
        return _domain_error(exc)


@router.get("/{document_id}/revisions")
async def list_candidate_revisions(
    document_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[int | None, Query(ge=1, le=128)] = None,
):
    try:
        manager = _manager(request)
        repository = await run_in_threadpool(manager.repository)
        result = await run_in_threadpool(
            repository.list_versioned_revisions,
            document_id,
            limit=limit,
            cursor=cursor,
        )
        return JSONResponse(result, headers=_NO_STORE)
    except DesignError as exc:
        return _domain_error(exc)


@router.get("/{document_id}/revisions/{revision}")
async def get_candidate_revision(
    document_id: str,
    revision: Annotated[int, Path(ge=1, le=128)],
    request: Request,
):
    try:
        manager = _manager(request)
        repository = await run_in_threadpool(manager.repository)
        document = await run_in_threadpool(
            repository.get_versioned_revision, document_id, revision=revision
        )
        return JSONResponse(_document_payload(document), headers=_NO_STORE)
    except DesignError as exc:
        return _domain_error(exc)


@router.patch("/{document_id}/title")
async def edit_candidate_title(document_id: str, request: Request):
    try:
        payload = await _read_json(request, maximum=_MAX_EDIT_BODY)
        submitted = _model(payload, CandidateTitleInput)
        manager = _manager(request)
        repository = await run_in_threadpool(manager.repository)
        root = await run_in_threadpool(repository.get_versioned_candidate, document_id)
        registry = (
            await run_in_threadpool(manager.brand_registry)
            if root.brand_policy is not None
            else None
        )
        document = await run_in_threadpool(
            repository.set_versioned_title,
            document_id,
            expected_revision=submitted.expected_revision,
            title=submitted.title,
            catalog=_CATALOG,
            brand_registry=registry,
        )
        return JSONResponse(_document_payload(document), headers=_NO_STORE)
    except CandidateRequestError as exc:
        return _error(exc.status, exc.code, str(exc))
    except DesignError as exc:
        return _domain_error(exc)


@router.get("/{document_id}/revisions/{revision}/preview.svg", response_class=Response)
async def preview_candidate_revision(
    document_id: str,
    revision: Annotated[int, Path(ge=1, le=128)],
    request: Request,
):
    try:
        manager = _manager(request)
        repository = await run_in_threadpool(manager.repository)
        document = await run_in_threadpool(
            repository.get_versioned_revision, document_id, revision=revision
        )
        assets = await run_in_threadpool(repository.read_versioned_candidate_assets, document)
        svg = await run_in_threadpool(
            render_svg, document, assets=assets, normalize_orientation=True
        )
        spec_digest, asset_manifest_digest = snapshot_digests(document)
        target = RevisionRenderTarget(
            document_id=document.document_id,
            revision=document.revision,
            template=document.source.binding,
            spec_digest=spec_digest,
            asset_manifest_digest=asset_manifest_digest,
        )
        return Response(
            svg,
            media_type="image/svg+xml; charset=utf-8",
            headers={
                **_NO_STORE,
                "Content-Security-Policy": _CSP,
                "X-Preview-Svg-Sha256": hashlib.sha256(svg.encode("utf-8")).hexdigest(),
                "X-Revision-Render-Target-Sha256": target.digest,
                "X-Template-Sha256": document.source.template_digest,
                "X-Template-Preview-Only": "true",
                "X-Design-Release-Ready": "false",
            },
        )
    except DesignError as exc:
        return _domain_error(exc)
    except DesignRenderError:
        return _error(422, "ASSET_INVALID", "candidate preview could not be rendered")
