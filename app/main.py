"""M1 REST API + 极简页面。仅适合本地或可信环境使用。"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import time
import warnings
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from . import brief_request_store, execution_store, storage, worker_lock
from .acceptance_routes import router as acceptance_router
from .batch_import_routes import router as batch_import_router
from .brief_routes import router as brief_router
from .campaign_presets import router as campaign_presets_router
from .channel_export_routes import router as channel_export_router
from .cli_batch_status_routes import router as cli_batch_status_router
from .color_management import InvalidColorProfile, normalize_upload_color
from .compositor import compose, local_background, validate_square_layout
from .cutout_service import (
    CutoutExecutionError,
    CutoutRejected,
    CutoutUnavailable,
    local_preview,
    png_sha256,
    verify_candidate,
)
from .designs.agent_routes import router as design_agent_router
from .designs.agent_runs import DesignAgentManager
from .designs.preview_font import configured_preview_font
from .designs.routes import router as design_router
from .designs.service import create_design_manager
from .designs.template_preview_routes import router as design_template_preview_router
from .designs.versioned_candidate_routes import router as versioned_candidate_router
from .generation_metrics import GenerationMetrics
from .human_review_routes import router as human_review_router
from .image_provider import ImageProviderError, generate_ai_background
from .layout_collision import repair_square_layout
from .m6_batch_package_routes import router as m6_batch_package_router
from .m6_cutout_review_routes import router as m6_cutout_review_router
from .m6_ocr_capture_routes import router as m6_ocr_capture_router
from .m6_overlay_routes import router as m6_overlay_router
from .m6_package_download_routes import router as m6_package_download_router
from .m6_review_progress_routes import router as m6_review_progress_router
from .m6_review_sidecar_routes import router as m6_review_sidecar_router
from .native_acceptance_routes import router as native_acceptance_router
from .native_human_review_routes import router as native_human_review_router
from .ops_metrics import CONTENT_TYPE, HttpMetrics
from .review_draft_routes import router as review_draft_router
from .review_routes import router as review_router
from .review_service import ReviewNotFound, get_run
from .schemas import PosterEdit, PosterSpec
from .trial_queue_routes import router as trial_queue_router

load_dotenv()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Claim exclusive ownership before inspecting abandoned RUNNING tasks.
    # A second worker must never reconcile an execution that is still active.
    with worker_lock.single_worker():
        execution_store.recover_incomplete()
        brief_request_store.recover_abandoned()
        # Design storage is lazy: this only captures process configuration.
        # Locks and SQLite are created on the first /api/designs request.
        design_manager = create_design_manager()
        # Freeze local reviewer policy per server lifespan. Runtime env changes
        # must never silently enable or disable HTTP approval authorization.
        app.state.design_reviewer_policy_raw = os.environ.get("POSTER_DESIGN_REVIEWERS_JSON")
        app.state.design_ocr_runs_enabled = os.environ.get("POSTER_DESIGN_OCR_RUNS_ENABLED") == "1"
        app.state.design_ocr_model_profile_raw = os.environ.get(
            "POSTER_DESIGN_OCR_MODEL_CONFIG_JSON"
        )
        # Never turn on model execution merely by configuring its name.
        app.state.design_vlm_runs_enabled = os.environ.get("POSTER_DESIGN_VLM_RUNS_ENABLED") == "1"
        app.state.design_vlm_model_profile_raw = os.environ.get(
            "POSTER_DESIGN_VLM_MODEL_CONFIG_JSON"
        )
        app.state.design_manager = design_manager
        app.state.template_preview_font = configured_preview_font()
        app.state.design_agent = DesignAgentManager(
            design_manager,
            enabled=os.environ.get("POSTER_DESIGN_AGENT_ENABLED") == "1",
            origin=os.environ.get("POSTER_DESIGN_AGENT_BASE_URL", "http://127.0.0.1:8000"),
        )
        try:
            yield
        finally:
            try:
                await app.state.design_agent.close()
            finally:
                design_manager.close()
            app.state.design_manager = None
            app.state.template_preview_font = None
            app.state.design_reviewer_policy_raw = None
            app.state.design_ocr_runs_enabled = False
            app.state.design_ocr_model_profile_raw = None
            app.state.design_vlm_runs_enabled = False
            app.state.design_vlm_model_profile_raw = None


app = FastAPI(title="Poster Agent M3c", version="0.3.2", lifespan=lifespan)
http_metrics = HttpMetrics()
generation_metrics = GenerationMetrics()
app.mount(
    "/static", StaticFiles(directory=Path(__file__).resolve().parent / "static"), name="static"
)


def _is_loopback_peer(host: str | None) -> bool:
    """Allow loopback client IPs; Starlette TestClient uses a synthetic hostname."""
    if host == "testclient":
        return True
    if not host:
        return False
    try:
        address = ip_address(host)
    except ValueError:
        return False
    mapped_address = getattr(address, "ipv4_mapped", None)
    if mapped_address is not None:
        address = mapped_address
    return address.is_loopback


def _is_loopback_hostname(hostname: str | None, *, test_client: bool = False) -> bool:
    """Allow loopback IPs and localhost, but reject arbitrary Host names (DNS rebinding)."""
    if not hostname:
        return False
    normalized = hostname.rstrip(".").lower()
    if normalized == "localhost":
        return True
    if normalized == "testserver":
        return test_client
    try:
        address = ip_address(normalized)
    except ValueError:
        return False
    mapped_address = getattr(address, "ipv4_mapped", None)
    if mapped_address is not None:
        address = mapped_address
    return address.is_loopback


def _effective_port(scheme: str, port: int | None) -> int:
    if port is not None:
        return port
    return 443 if scheme.lower() == "https" else 80


def _is_same_local_origin(origin: str, request: Request, *, test_client: bool = False) -> bool:
    """Accept browser writes only from the exact local origin serving the request."""
    try:
        parsed = urlsplit(origin)
        request_url = request.url
        origin_host = parsed.hostname
        request_host = request_url.hostname
        origin_port = parsed.port
        request_port = request_url.port
    except ValueError:
        return False
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or not _is_loopback_hostname(origin_host, test_client=test_client)
        or not _is_loopback_hostname(request_host, test_client=test_client)
        or parsed.scheme.lower() != request_url.scheme.lower()
        or origin_host.lower() != request_host.lower()
        or _effective_port(parsed.scheme, origin_port)
        != _effective_port(request_url.scheme, request_port)
    ):
        return False
    return True


@app.middleware("http")
async def enforce_local_only_network_boundary(request: Request, call_next):
    """Reject remote peers, untrusted Host names, and cross-origin browser writes."""
    peer_host = request.client.host if request.client is not None else None
    if not _is_loopback_peer(peer_host):
        return JSONResponse(
            status_code=403,
            content={"detail": ("Poster Agent 仅允许本机直连；网络共享和反向代理部署未受支持")},
        )

    test_client = peer_host == "testclient"
    try:
        request_host = request.url.hostname
    except ValueError:
        request_host = None
    if not _is_loopback_hostname(request_host, test_client=test_client):
        return JSONResponse(
            status_code=403,
            content={"detail": "Host 仅允许 localhost 或回环 IP；反向代理和 DNS 重绑定未受支持"},
        )

    fetch_site = request.headers.get("sec-fetch-site", "").lower()
    if fetch_site in {"cross-site", "same-site"}:
        return JSONResponse(
            status_code=403,
            content={"detail": "已拒绝跨站请求；请从本机 Poster Agent 页面操作"},
        )
    origin = request.headers.get("origin")
    if origin and not _is_same_local_origin(origin, request, test_client=test_client):
        return JSONResponse(
            status_code=403,
            content={"detail": "Origin 与本机页面不一致；已拒绝跨源请求"},
        )
    if request.url.path == "/metrics":
        return await call_next(request)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        http_metrics.observe(request.method, status, time.perf_counter() - started)


@app.get("/metrics", include_in_schema=False)
def metrics_endpoint():
    return Response(
        http_metrics.render() + generation_metrics.render(), headers={"Content-Type": CONTENT_TYPE}
    )


app.include_router(brief_router)
app.include_router(review_router)
app.include_router(acceptance_router)
app.include_router(human_review_router)
app.include_router(channel_export_router)
app.include_router(native_acceptance_router)
app.include_router(native_human_review_router)
app.include_router(trial_queue_router)
app.include_router(batch_import_router)
app.include_router(campaign_presets_router)
app.include_router(cli_batch_status_router)
app.include_router(m6_review_progress_router)
app.include_router(m6_batch_package_router)
app.include_router(m6_package_download_router)
app.include_router(m6_cutout_review_router)
app.include_router(m6_overlay_router)
app.include_router(m6_review_sidecar_router)
app.include_router(review_draft_router)
app.include_router(m6_ocr_capture_router)
app.include_router(design_router)
app.include_router(design_template_preview_router)
app.include_router(versioned_candidate_router)
app.include_router(design_agent_router)
MAX_UPLOAD = 10 * 1024 * 1024
# These limits apply to the *decoded* image, not the compressed upload size.
# Enforce them BEFORE image.load() to prevent high-memory decompression.
MAX_DECODED_PIXELS = 16_000_000
MAX_IMAGE_EDGE = 8_192
# Pillow also raises for very large dimensions, including formats where its
# safety check occurs during Image.open().
Image.MAX_IMAGE_PIXELS = MAX_DECODED_PIXELS


async def read_upload(upload: UploadFile, *, required: bool = True) -> Image.Image:
    blob = await upload.read(MAX_UPLOAD + 1)
    if not blob:
        raise HTTPException(status_code=422, detail="图片为空")
    if len(blob) > MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="图片超过 10 MB 限制")
    try:
        # Treat Pillow's decompression warnings as upload rejection, not a
        # warning followed by allocating potentially huge raster buffers.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(blob)) as image:
                if image.format not in {"PNG", "JPEG", "WEBP"}:
                    raise ValueError("格式不支持")
                width, height = image.size
                if (
                    width > MAX_IMAGE_EDGE
                    or height > MAX_IMAGE_EDGE
                    or width * height > MAX_DECODED_PIXELS
                ):
                    raise HTTPException(
                        status_code=413,
                        detail="图片像素或边长超限（最多 1600 万像素，单边最多 8192）",
                    )
                if width < 64 or height < 64:
                    raise ValueError("图片太小")
                image.load()
                # Capture ICC before EXIF transpose, perform profile-aware
                # conversion to sRGB, then discard all original metadata.
                # Removing ICC without conversion can alter SKU/brand colors.
                source_icc = image.info.get("icc_profile")
                oriented = ImageOps.exif_transpose(image)
                return normalize_upload_color(oriented, source_icc)
    except HTTPException:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=413, detail="图片解码像素超出安全限制") from exc
    except InvalidColorProfile as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="请上传有效的 PNG/JPG/WEBP 图片（尺寸至少 64×64）"
        ) from exc


@app.get("/", response_class=HTMLResponse)
async def home():
    return (Path(__file__).resolve().parent / "templates" / "index.html").read_text(
        encoding="utf-8"
    )


@app.get("/canvas", response_class=HTMLResponse)
async def canvas_workspace():
    return (Path(__file__).resolve().parent / "templates" / "canvas.html").read_text(
        encoding="utf-8"
    )


@app.get("/health")
async def health():
    return {"ok": True, "version": "0.3.2"}


def _fingerprint(
    spec: PosterSpec,
    product: Image.Image,
    logo: Image.Image | None,
    cutout: Image.Image | None = None,
) -> str:
    """Hash normalized input pixels and fields, not arbitrary file paths."""
    digest = hashlib.sha256()
    fields = spec.model_dump(mode="json")
    if spec.product_source_mode == "original":
        # Preserve existing default-mode idempotency hashes across upgrades.
        # Old persisted receipts were computed before this optional field.
        fields.pop("product_source_mode", None)
    digest.update(json.dumps(fields, sort_keys=True).encode("utf-8"))
    for asset in (product, logo):
        if asset is None:
            digest.update(b"none")
        else:
            digest.update(f"{asset.mode}:{asset.width}x{asset.height}".encode())
            digest.update(asset.tobytes())
    if cutout is not None:
        digest.update(b"product-cutout:")
        digest.update(f"{cutout.mode}:{cutout.width}x{cutout.height}".encode())
        digest.update(cutout.tobytes())
    return digest.hexdigest()


@app.get("/api/executions")
def list_executions(
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    status: Literal["RUNNING", "COMPLETED", "UNKNOWN"] | None = Query(default=None),
):
    """Page recent execution summaries; never expose full request or result payloads."""
    return execution_store.list_recent_page(limit=limit, offset=offset, status=status)


@app.get("/api/executions/{key}")
def get_execution(key: str):
    try:
        return execution_store.get(key)
    except execution_store.InvalidExecutionKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/executions/{key}/reconcile")
def reconcile_execution(key: str):
    """Inspect a completed on-disk output without dispatching a provider call."""
    try:
        return execution_store.reconcile_unknown(key)
    except execution_store.InvalidExecutionKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/layout/inspect")
def inspect_layout(spec: PosterSpec):
    """Preview square-layer safety and proposed offsets without any writes.

    Returns the actual Pillow glyph geometry for the template, along with a
    deterministic Y-axis repair candidate. Operator explicitly applies it.
    """
    try:
        repair = repair_square_layout(spec)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**repair["before"], "repair": repair}


@app.post("/api/product-cutouts/preview")
async def preview_product_cutout(product: UploadFile = File(...)):
    """Explicit local CLI inference only; PNG is transient and never published."""
    original = await read_upload(product)
    try:
        result = await asyncio.to_thread(local_preview, original)
    except CutoutUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except CutoutRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CutoutExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(
        content=result,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "X-Cutout-Model": "u2netp",
            "X-Cutout-Sha256": png_sha256(result),
        },
    )


@app.post("/api/posters", status_code=201)
async def create_poster(
    product: Annotated[UploadFile, File(description="SKU 商品图片")],
    title: Annotated[str, Form()],
    price: Annotated[str, Form()],
    style: Annotated[str, Form()] = "蓝色科技风",
    subtitle: Annotated[str, Form()] = "品质生活 · 限时优惠",
    original_price: Annotated[str, Form()] = "",
    cta: Annotated[str, Form()] = "立即抢购",
    background_mode: Annotated[str, Form()] = "local",
    layout_id: Annotated[str, Form()] = "classic",
    product_align: Annotated[str, Form()] = "center",
    product_scale: Annotated[str, Form()] = "full",
    product_source_mode: Annotated[str, Form()] = "original",
    layer_layout: Annotated[str, Form()] = "",
    product_cutout: UploadFile | None = File(default=None),
    logo: UploadFile | None = File(default=None),
    review_run_id: Annotated[str, Form()] = "",
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    # Direct Python callers of the route (used in cancellation/recovery
    # tests) receive FastAPI Form/File sentinel defaults. Normalize only
    # these two new optional parameters; HTTP clients are parsed normally.
    if not isinstance(product_source_mode, str):
        product_source_mode = "original"
    if not isinstance(product_cutout, StarletteUploadFile):
        # Direct route calls receive a FastAPI File sentinel, while a real
        # multipart request is parsed to StarletteUploadFile.
        product_cutout = None
    # Never accept executable layer definitions or an unbounded JSON payload.
    # The nested Pydantic schema also rejects unknown properties and overflows.
    if len(layer_layout.encode("utf-8")) > 2048:
        raise HTTPException(status_code=422, detail="图层参数超出大小限制")
    try:
        offsets = json.loads(layer_layout) if layer_layout else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="图层参数必须是 JSON 对象") from exc
    if not isinstance(offsets, dict):
        raise HTTPException(status_code=422, detail="图层参数必须是 JSON 对象")
    try:
        spec = PosterSpec(
            title=title,
            price=price,
            subtitle=subtitle,
            style=style,
            original_price=original_price.strip() or None,
            cta=cta,
            background_mode=background_mode,
            layout_id=layout_id,
            product_align=product_align,
            product_scale=product_scale,
            product_source_mode=product_source_mode,
            layer_layout=offsets,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail=exc.errors(include_context=False, include_input=False)
        ) from exc
    # Fail fast for paid AI requests before reading or decoding uploaded files.
    # A stable key lets the ledger prevent accidental duplicate provider calls.
    if spec.background_mode == "ai" and not idempotency_key:
        raise HTTPException(
            status_code=428,
            detail=(
                "AI 生图可能产生费用，必须提供 Idempotency-Key。若上次请求结果未知，"
                "请先查询执行记录，不要直接发起新的付费请求。"
            ),
        )
    if spec.background_mode == "ai":
        try:
            execution_store.validate_key(idempotency_key)
        except execution_store.InvalidExecutionKey as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    # M2b: creating an image from an approved Brief must use exactly the
    # confirmed structured specification. Existing manually-filled M1 requests
    # without review_run_id remain supported.
    if review_run_id:
        try:
            review = get_run(review_run_id)
        except ReviewNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if review["status"] != "APPROVED":
            raise HTTPException(status_code=409, detail="请先完成并确认海报规格，再生成海报")
        # Historical approved checkpoints lack newer optional layout fields.
        # Normalize the approved spec before an exact comparison; defaults are
        # compatible, but a changed layout still requires renewed approval.
        try:
            confirmed = PosterSpec.model_validate(review["confirmed_spec"])
        except ValidationError as exc:
            raise HTTPException(
                status_code=409, detail="审批规格格式不兼容，请重新编译确认"
            ) from exc
        if confirmed.model_dump(mode="json") != spec.model_dump(mode="json"):
            raise HTTPException(
                status_code=409, detail="当前字段与已确认的规格不一致，请重新编译并确认"
            )
    sku = await read_upload(product)
    brand_logo = await read_upload(logo) if logo is not None and logo.filename else None
    has_cutout = product_cutout is not None and bool(product_cutout.filename)
    if has_cutout != (spec.product_source_mode == "cutout"):
        raise HTTPException(
            status_code=422,
            detail="选择抠图时必须同时上传抠图 PNG；使用原图时请移除抠图文件",
        )
    cutout_candidate = None
    if has_cutout:
        if product_cutout.content_type != "image/png":
            raise HTTPException(status_code=422, detail="抠图候选只接受 PNG")
        cutout_candidate = await read_upload(product_cutout)
        try:
            cutout_candidate = verify_candidate(sku, cutout_candidate)
        except CutoutRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Layout errors are deterministic input failures. Reject them before the
    # idempotency claim and before any paid image-provider call.
    try:
        validate_square_layout(spec, brand_logo)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Record the same normalized hash in SQLite and the completed disk receipt.
    request_hash = (
        _fingerprint(spec, sku, brand_logo, cutout_candidate)
        if idempotency_key is not None
        else None
    )
    # Claim BEFORE calling a paid model. Local-background requests retain the
    # legacy optional-key behavior; AI requests above cannot proceed without a key.
    if idempotency_key is not None:
        try:
            previous = execution_store.begin(
                idempotency_key,
                request_hash,
                paid=spec.background_mode == "ai",
            )
            if previous is not None:
                generation_metrics.replay(spec.background_mode)
                return previous
        except execution_store.InvalidExecutionKey as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except execution_store.PaidGenerationLimitExceeded as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except execution_store.ExecutionConfigurationError as exc:
            logger.error("Invalid paid generation limit configuration: %s", exc)
            raise HTTPException(
                status_code=500, detail="AI 生图限额配置无效，请检查服务端环境变量"
            ) from exc
        except execution_store.ExecutionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    started = time.perf_counter()
    outcome = "internal_error"
    try:
        if spec.background_mode == "ai":
            background = await generate_ai_background(spec.style)
        else:
            background = local_background(spec.style)
        rendered = compose(
            spec, cutout_candidate if cutout_candidate is not None else sku, brand_logo, background
        )
        result = storage.create(
            spec,
            sku,
            brand_logo,
            background,
            rendered,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            product_cutout=cutout_candidate,
        )
        if idempotency_key is not None:
            execution_store.finish(idempotency_key, result)
        outcome = "completed"
        return result
    except asyncio.CancelledError:
        outcome = "cancelled"
        # Cancelling an in-flight paid request does not prove the provider
        # stopped or refunded the call. Release the local worker slot while
        # retaining the idempotency claim and possible-billing reservation.
        if idempotency_key is not None:
            execution_store.mark_unknown(idempotency_key)
        raise
    except ImageProviderError as exc:
        outcome = "provider_error"
        if idempotency_key is not None:
            execution_store.mark_unknown(idempotency_key)
        logger.warning("Qwen background generation failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception:
        if idempotency_key is not None:
            execution_store.mark_unknown(idempotency_key)
        logger.exception("poster creation failure")
        raise HTTPException(
            status_code=500, detail="海报生成异常，可能存在未知结果，请查询执行记录"
        ) from None
    finally:
        generation_metrics.observe(spec.background_mode, outcome, time.perf_counter() - started)


@app.get("/api/posters/{poster_id}")
async def get_poster(poster_id: str):
    try:
        return storage.view(poster_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/posters/{poster_id}/revisions", status_code=201)
async def revise_poster(poster_id: str, edit: PosterEdit):
    try:
        changes = edit.model_dump(exclude_unset=True)
        expected_version = changes.pop("expected_version", None)
        if not changes:
            raise HTTPException(status_code=422, detail="至少修改一个字段")
        # Keep the version comparison and write under one process lock. Without
        # it, two browser tabs could both pass the stale-version check before
        # either revision was committed. Multi-worker deployment is unsupported.
        with storage.LOCK:
            current = storage.view(poster_id)
            if expected_version is not None and current["version"] != expected_version:
                raise HTTPException(
                    status_code=409,
                    detail="海报已有更新版本，请重新打开最新版本后再保存修改",
                )
            existing = PosterSpec.model_validate(current["spec"])
            spec = PosterSpec.model_validate({**existing.model_dump(), **changes})
            product, logo, background = storage.read_assets_for_spec(poster_id, spec)
            rendered = compose(spec, product, logo, background)
            return storage.new_version(poster_id, spec, rendered)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail=exc.errors(include_context=False, include_input=False)
        ) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/posters/{poster_id}/versions/{version}")
async def poster_version(poster_id: str, version: int):
    try:
        return storage.version_view(poster_id, version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/posters/{poster_id}/versions/{version}/image")
async def poster_image(poster_id: str, version: int):
    try:
        return FileResponse(storage.version_path(poster_id, version), media_type="image/png")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
