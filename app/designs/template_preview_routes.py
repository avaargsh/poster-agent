"""Local-only template discovery and transient previews; no storage dependency."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from dataclasses import asdict
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .rendering import DesignRenderError
from .slot_binding import MAX_BYTES, BindingError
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


def _render(template_id: str, payload: bytearray) -> TemplatePreview:
    try:
        # Validate the bounded UTF-8 payload without accepting last-key-wins
        # ambiguity for exact pins, business values, or product bytes.
        raw_object = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
        request = PreviewInput.model_validate(raw_object)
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
    digest = hashlib.sha256(raw).hexdigest()
    try:
        facts = TemplateInputs(
            request.title, Decimal(request.price), "asset_" + digest[:48], digest, request.cta
        )
    except ValueError:
        raise PreviewRequestError(422, "PREVIEW_INVALID", "invalid title, price or CTA") from None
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
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if content_type != "application/json" or encoding != "identity":
        return _error(PreviewRequestError(415, "UNSUPPORTED_MEDIA_TYPE", "use uncompressed JSON"))

    # Do not declare a FastAPI request-body parameter: that would make the
    # framework collect the body before this streaming limit can be applied.
    payload = bytearray()
    try:
        async for chunk in request.stream():
            if len(chunk) > MAX_PREVIEW_BODY - len(payload):
                raise PreviewRequestError(413, "ASSET_TOO_LARGE", "request exceeds preview limit")
            payload.extend(chunk)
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
