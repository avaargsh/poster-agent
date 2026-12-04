"""Local-only template discovery and transient previews; no storage dependency."""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import asdict
from decimal import Decimal
from typing import Annotated, TypeVar

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .errors import DesignError
from .font_profile import FontProfile
from .models import BrandKitBinding
from .poster_composite import CompositeError, compose_branded_template_png
from .rendering import DesignRenderError
from .service import DesignManager
from .slot_binding import MAX_BYTES, BindingError, inputs_for_product
from .template_catalog import CatalogError, builtin_catalog
from .template_identity import TemplateBinding, TemplateInputs
from .template_preview import PreviewLayoutError, TemplatePreview, render_template_preview

router = APIRouter(prefix="/api/design-templates", tags=["design templates"])

_CATALOG = builtin_catalog()
_MAX_BASE64 = 4 * ((MAX_BYTES + 2) // 3)
MAX_PREVIEW_BODY = _MAX_BASE64 + 4096
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: Annotated[int, Field(ge=1, le=2**31 - 1)]
    digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    title: Annotated[str, Field(min_length=1, max_length=35)]
    price: Annotated[str, Field(pattern=r"^[0-9]{1,6}(\.[0-9]{1,2})?$")]
    product_base64: Annotated[str, Field(min_length=1, max_length=MAX_PREVIEW_BODY)]
    cta: Annotated[str | None, Field(min_length=1, max_length=12)] = None


class BrandPreviewInput(PreviewInput):
    brand: BrandKitBinding
    font_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ConfirmCandidateInput(BrandPreviewInput):
    expected_preview_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class PreviewRequestError(ValueError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON field")
        result[name] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("non-JSON constant")


_Input = TypeVar("_Input", bound=PreviewInput)


def _parse(
    template_id: str, payload: bytearray, model: type[_Input]
) -> tuple[_Input, TemplateBinding, TemplateInputs, bytes]:
    try:
        # Validate the bounded UTF-8 payload without accepting last-key-wins
        # ambiguity for exact pins, business values, or product bytes.
        raw_object = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
        request = model.model_validate(raw_object)
        pin = TemplateBinding(template_id, request.version, request.digest)
        _CATALOG.resolve(pin)
    except CatalogError:
        raise PreviewRequestError(
            409, "TEMPLATE_PIN_MISMATCH", "refresh the template catalog"
        ) from None
    except (ValidationError, ValueError, RecursionError):
        raise PreviewRequestError(
            422, "PREVIEW_INVALID", "invalid template preview request"
        ) from None

    if len(request.product_base64) > _MAX_BASE64:
        raise PreviewRequestError(413, "ASSET_TOO_LARGE", "product image exceeds upload limit")
    try:
        raw = base64.b64decode(request.product_base64, validate=True)
    except (binascii.Error, ValueError):
        raise PreviewRequestError(422, "ASSET_INVALID", "invalid product image encoding") from None
    if len(raw) > MAX_BYTES:
        raise PreviewRequestError(413, "ASSET_TOO_LARGE", "product image exceeds upload limit")
    try:
        facts = inputs_for_product(request.title, Decimal(request.price), raw, request.cta)
    except BindingError:
        raise PreviewRequestError(422, "ASSET_INVALID", "invalid product image") from None
    except ValueError:
        raise PreviewRequestError(422, "PREVIEW_INVALID", "invalid title, price or CTA") from None
    return request, pin, facts, raw


def _render(template_id: str, payload: bytearray) -> TemplatePreview:
    _, pin, facts, raw = _parse(template_id, payload, PreviewInput)
    try:
        return render_template_preview(_CATALOG, pin, facts, raw)
    except (BindingError, DesignRenderError):
        raise PreviewRequestError(
            422, "ASSET_INVALID", "product image could not be rendered"
        ) from None
    except PreviewLayoutError:
        raise PreviewRequestError(
            422, "PREVIEW_LAYOUT_INVALID", "text could not fit the template"
        ) from None


def _error(exc: PreviewRequestError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content={"error": {"code": exc.code, "message": str(exc)}},
        headers=_NO_STORE,
    )


@router.get("")
def list_templates():
    templates = []
    for pin in _CATALOG.bindings():
        record = _CATALOG.resolve(pin)
        templates.append(
            {
                "template_id": pin.template_id,
                "version": pin.version,
                "digest": pin.digest,
                "width": record.width,
                "height": record.height,
                "slots": [asdict(slot) for slot in record.slots],
            }
        )
    return JSONResponse({"preview_only": True, "templates": templates}, headers=_NO_STORE)


async def _read_payload(request: Request) -> bytearray:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if content_type != "application/json" or encoding != "identity":
        raise PreviewRequestError(415, "UNSUPPORTED_MEDIA_TYPE", "use uncompressed JSON")
    payload = bytearray()
    async for chunk in request.stream():
        if len(chunk) > MAX_PREVIEW_BODY - len(payload):
            raise PreviewRequestError(413, "ASSET_TOO_LARGE", "request exceeds preview limit")
        payload.extend(chunk)
    return payload


@router.post(
    "/{template_id}/preview.svg",
    response_class=Response,
    responses={200: {"content": {"image/svg+xml": {"schema": {"type": "string"}}}}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": PreviewInput.model_json_schema()}},
        },
    },
)
async def preview_template(template_id: str, request: Request) -> Response:
    try:
        payload = await _read_payload(request)
        result = await run_in_threadpool(_render, template_id, payload)
    except PreviewRequestError as exc:
        return _error(exc)

    return Response(
        result.svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={
            **_NO_STORE,
            "Content-Security-Policy": "default-src 'none'; img-src data:; sandbox",
            "X-Preview-Svg-Sha256": result.svg_sha256,
            "X-Template-Sha256": result.template.digest,
            "X-Template-Preview-Only": "true",
            "X-Design-Release-Ready": "false",
        },
    )


def _registry(request: Request):
    manager = getattr(request.app.state, "design_manager", None)
    if not isinstance(manager, DesignManager):
        raise PreviewRequestError(503, "BRAND_PREVIEW_UNAVAILABLE", "brand preview unavailable")
    try:
        return manager.brand_registry()
    except DesignError:
        raise PreviewRequestError(
            503, "BRAND_PREVIEW_UNAVAILABLE", "brand preview unavailable"
        ) from None


def _profile(request: Request) -> FontProfile | None:
    profile = getattr(request.app.state, "template_preview_font", None)
    return profile if type(profile) is FontProfile else None


@router.get("/brand-preview")
def list_brand_preview_options(request: Request):
    """Only advertise operator-owned, logo-free policies compatible with the pinned face."""
    profile = _profile(request)
    try:
        entries = (
            []
            if profile is None
            else [
                policy.model_dump(mode="json")
                for policy in _registry(request).entries
                if policy.kit.logo is None
                and policy.kit.font_family == profile.family
                and profile.weight in policy.kit.font_weights
            ]
        )
    except PreviewRequestError as exc:
        return _error(exc)
    return JSONResponse(
        {
            "preview_only": True,
            "entries": entries,
            "font_fingerprint": None if profile is None else profile.fingerprint,
            "font_weight": None if profile is None else profile.weight,
        },
        headers=_NO_STORE,
    )


def _brand_render(template_id: str, payload: bytearray, request: Request):
    selection, pin, facts, raw = _parse(template_id, payload, BrandPreviewInput)
    profile = _profile(request)
    if profile is None:
        raise PreviewRequestError(503, "BRAND_PREVIEW_UNAVAILABLE", "brand preview unavailable")
    if selection.font_fingerprint != profile.fingerprint:
        raise PreviewRequestError(409, "FONT_PIN_MISMATCH", "refresh the brand preview catalog")
    try:
        policy = _registry(request).resolve(selection.brand)
    except DesignError:
        raise PreviewRequestError(
            409, "BRAND_PIN_MISMATCH", "refresh the brand preview catalog"
        ) from None
    try:
        result = compose_branded_template_png(
            _CATALOG, pin, facts, raw, profile, kit=policy.kit, brand_pin=policy.pin
        )
    except CompositeError:
        raise PreviewRequestError(
            422, "BRAND_PREVIEW_INVALID", "brand, text, font or product is incompatible"
        ) from None
    return result, pin


@router.post(
    "/{template_id}/brand-preview.png",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
async def preview_branded_template(template_id: str, request: Request) -> Response:
    """Transient measured PNG only; no repository access, creation or approval."""
    try:
        payload = await _read_payload(request)
        result, pin = await run_in_threadpool(_brand_render, template_id, payload, request)
    except PreviewRequestError as exc:
        return _error(exc)
    return Response(
        result.poster.png,
        media_type="image/png",
        headers={
            **_NO_STORE,
            "X-Template-Sha256": pin.digest,
            "X-Brand-Sha256": result.brand.digest,
            "X-Preview-Font-Fingerprint": result.font_fingerprint,
            "X-Preview-Png-Sha256": result.poster.png_sha256,
            "X-Preview-Candidate-Sha256": result.receipt_sha256,
            "X-Template-Preview-Only": "true",
            "X-Design-Release-Ready": "false",
        },
    )


def _candidate_design_error(exc: DesignError) -> JSONResponse:
    status = (
        409
        if exc.code in {"PREVIEW_RECEIPT_MISMATCH", "FONT_PIN_MISMATCH", "BRAND_PIN_MISMATCH"}
        else 503
        if exc.code
        in {
            "BRAND_REGISTRY_UNAVAILABLE",
            "DESIGN_STORAGE_BUSY",
            "DESIGN_STORAGE_UNAVAILABLE",
            "STORAGE_ERROR",
        }
        else 422
    )
    return _error(PreviewRequestError(status, exc.code, exc.message))


@router.post(
    "/{template_id}/confirm",
    status_code=201,
    responses={201: {"description": "Persisted unapproved V3 candidate"}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": ConfirmCandidateInput.model_json_schema()}},
        },
    },
)
async def confirm_template_candidate(template_id: str, request: Request) -> JSONResponse:
    """Persist only the exact branded preview candidate the user just confirmed."""
    try:
        payload = await _read_payload(request)
        selection, pin, facts, raw = _parse(template_id, payload, ConfirmCandidateInput)
        profile = _profile(request)
        if profile is None:
            raise PreviewRequestError(
                503, "BRAND_PREVIEW_UNAVAILABLE", "brand preview unavailable"
            )
        if selection.font_fingerprint != profile.fingerprint:
            raise PreviewRequestError(
                409, "FONT_PIN_MISMATCH", "refresh the brand preview catalog"
            )
        manager = getattr(request.app.state, "design_manager", None)
        if not isinstance(manager, DesignManager):
            raise PreviewRequestError(
                503, "CANDIDATE_STORAGE_UNAVAILABLE", "candidate storage unavailable"
            )
        document = await run_in_threadpool(
            manager.create_confirmed_template_candidate,
            template_pin=pin,
            brand_pin=selection.brand,
            title=facts.title,
            price=facts.price,
            product_bytes=raw,
            profile=profile,
            expected_preview_sha256=selection.expected_preview_sha256,
            cta=facts.cta,
        )
        return JSONResponse(
            status_code=201,
            content={
                "document": document.model_dump(mode="json"),
                "candidate_status": "persisted_unapproved",
                "release_ready": False,
            },
            headers=_NO_STORE,
        )
    except PreviewRequestError as exc:
        return _error(exc)
    except DesignError as exc:
        return _candidate_design_error(exc)

