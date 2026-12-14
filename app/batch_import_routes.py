"""Local-only web API for staged, resumable real-SKU batch imports."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, UploadFile

from .batch_artifact_integrity import (
    BatchArtifactIntegrityError,
    verify_batch_artifact,
)
from .layout_templates import embed_template, read_template

router = APIRouter(prefix="/api/batches", tags=["batch-import"])
logger = logging.getLogger(__name__)

MAX_MANIFEST_BYTES = 1 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_BATCH_BYTES = 100 * 1024 * 1024
MAX_IMAGE_FILES = 200
_ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
_BATCH_ID = re.compile(r"^[0-9a-f]{32}$")
_BATCH_SHA = re.compile(r"^[0-9a-f]{64}$")
_BATCH_SKU = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
_ACTIVE_BATCHES: set[str] = set()
_ACTIVE_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root() -> Path:
    return (
        Path(os.environ.get("POSTER_BATCH_DIR", "data/eval_runs/web_batches"))
        .expanduser()
        .resolve()
    )


def _batch_dir(batch_id: str) -> Path:
    if not _BATCH_ID.fullmatch(batch_id):
        raise HTTPException(status_code=422, detail="批次 ID 格式不合法")
    root = _root()
    path = root / batch_id
    if path.is_symlink() or not path.is_dir():
        raise HTTPException(status_code=404, detail="批次不存在")
    return path


def _safe_filename(name: str | None, *, manifest: bool = False) -> str:
    if (
        not name
        or name in {".", ".."}
        or name != name.strip()
        or "/" in name
        or "\\" in name
        or any(ord(char) < 32 for char in name)
        or Path(name).name != name
    ):
        raise HTTPException(status_code=422, detail="文件名不合法；请上传平铺目录中的文件")
    suffix = Path(name).suffix.lower()
    allowed = {".csv"} if manifest else _ALLOWED_IMAGE_SUFFIXES
    if suffix not in allowed:
        raise HTTPException(
            status_code=422,
            detail="清单只支持 CSV；图片只支持 PNG、JPEG、WEBP",
        )
    return name


async def _read_limited(upload: UploadFile, maximum: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await upload.read(64 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > maximum:
            raise HTTPException(status_code=413, detail="上传文件超过大小限制")
        chunks.append(chunk)
    return b"".join(chunks)


def _write_json_atomic(path: Path, value: dict) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _read_state(batch_dir: Path) -> dict:
    path = batch_dir / "batch_status.json"
    if path.is_symlink():
        raise HTTPException(status_code=409, detail="批次状态文件不能是符号链接")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="批次状态文件缺失或损坏") from exc
    if not isinstance(state, dict) or state.get("batch_id") != batch_dir.name:
        raise HTTPException(status_code=409, detail="批次状态文件结构不合法")
    return state


def _public_state(batch_dir: Path, state: dict) -> dict:
    journal_path = batch_dir / "batch_import_results.json"
    journal_rows: dict = {}
    if journal_path.is_file() and not journal_path.is_symlink():
        try:
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
            if isinstance(journal, dict) and isinstance(journal.get("rows"), dict):
                journal_rows = journal["rows"]
        except (OSError, ValueError):
            journal_rows = {}

    plan = state.get("plan") if isinstance(state.get("plan"), dict) else {}
    sku_ids = plan.get("sku_ids") if isinstance(plan.get("sku_ids"), list) else []
    status = state.get("status", "UNKNOWN")
    current_sku = state.get("current_sku")
    rows = []
    for sku in sku_ids:
        result = journal_rows.get(sku)
        if isinstance(result, dict) and isinstance(result.get("poster_id"), str):
            row_status = "COMPLETED"
        elif status == "FAILED" and current_sku == sku:
            row_status = "FAILED"
        elif status == "INTERRUPTED" and current_sku == sku:
            row_status = "UNKNOWN"
        else:
            row_status = "PENDING"
        rows.append(
            {
                "sku_id": sku,
                "status": row_status,
                "poster_id": result.get("poster_id") if row_status == "COMPLETED" else None,
                "version": result.get("version") if row_status == "COMPLETED" else None,
            }
        )

    return {
        "batch_id": state["batch_id"],
        "status": status,
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
        "processed": min(len(journal_rows), len(sku_ids)),
        "total": len(sku_ids),
        "current_sku": current_sku,
        "error": state.get("error"),
        "plan": {
            "total_skus": plan.get("total_skus", len(sku_ids)),
            "unique_source_files": plan.get("unique_source_files", 0),
            "no_paid_model": True,
            "sku_ids": sku_ids,
            "layout_source": plan.get("layout_source"),
        },
        "rows": rows,
    }


@router.get("")
def list_batches(
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    status: Literal["READY", "RUNNING", "COMPLETED", "FAILED", "INTERRUPTED"] | None = Query(
        default=None
    ),
):
    """Read-only summary of locally staged batches, newest first.

    Never follows symlinks, exposes source paths, or rewrites a stale state
    file. A RUNNING record without a live worker is *displayed* as INTERRUPTED;
    fetching that individual batch performs the existing persisted recovery.
    """
    root = _root()
    if not root.is_dir():
        return {
            "items": [],
            "limit": limit,
            "offset": offset,
            "status": status,
            "has_more": False,
            "skipped_invalid": 0,
        }
    with _ACTIVE_LOCK:
        active = _ACTIVE_BATCHES.copy()
    batches = []
    skipped_invalid = 0
    for folder in root.iterdir():
        if folder.is_symlink() or not _BATCH_ID.fullmatch(folder.name):
            continue
        if not folder.is_dir():
            continue
        try:
            state = _read_state(folder)
        except HTTPException:
            skipped_invalid += 1
            continue
        plan = state.get("plan")
        sku_ids = plan.get("sku_ids") if isinstance(plan, dict) else None
        phase = state.get("status")
        count = state.get("processed")
        created = state.get("created_at")
        updated = state.get("updated_at")
        if (
            not isinstance(phase, str)
            or phase not in {"READY", "RUNNING", "COMPLETED", "FAILED", "INTERRUPTED"}
            or not isinstance(sku_ids, list)
            or not 1 <= len(sku_ids) <= 100
            or type(count) is not int
            or not 0 <= count <= len(sku_ids)
            or not isinstance(created, str)
            or not isinstance(updated, str)
        ):
            skipped_invalid += 1
            continue
        if phase == "RUNNING" and folder.name not in active:
            phase = "INTERRUPTED"
        if status is not None and phase != status:
            continue
        batches.append(
            {
                "batch_id": folder.name,
                "status": phase,
                "created_at": created,
                "updated_at": updated,
                "processed": count,
                "total": len(sku_ids),
            }
        )
    batches.sort(key=lambda item: (item["updated_at"], item["batch_id"]), reverse=True)
    return {
        "items": batches[offset : offset + limit],
        "limit": limit,
        "offset": offset,
        "status": status,
        "has_more": len(batches) > offset + limit,
        "skipped_invalid": skipped_invalid,
    }


@router.post("", status_code=201)
async def create_batch(
    manifest: UploadFile = File(...),
    images: list[UploadFile] = File(...),
    layout_poster_id: str = Form(default=""),
    layout_version: int = Form(default=0),
):
    """Stage and fully preflight a CSV cohort before any poster can be created.

    Optionally copy only square layout fields from one immutable saved version
    into the staged CSV. Every retry consumes that frozen manifest, not the
    potentially newer current source-poster version.
    """
    manifest_name = _safe_filename(manifest.filename, manifest=True)
    del manifest_name  # The server stores it under a fixed safe name.
    if not 1 <= len(images) <= MAX_IMAGE_FILES:
        raise HTTPException(
            status_code=422,
            detail=f"请上传 1–{MAX_IMAGE_FILES} 张 CSV 引用的商品图或 Logo",
        )

    image_names: set[str] = set()
    for image in images:
        name = _safe_filename(image.filename)
        if name.casefold() in image_names:
            raise HTTPException(status_code=422, detail="上传图片文件名重复（忽略大小写）")
        image_names.add(name.casefold())

    manifest_bytes = await _read_limited(manifest, MAX_MANIFEST_BYTES)
    layout_source = None
    if layout_poster_id or layout_version:
        if not layout_poster_id or layout_version < 1:
            raise HTTPException(
                status_code=422, detail="复用版式必须同时指定已保存的海报 ID 和正整数版本"
            )
        try:
            template, layout_source = read_template(layout_poster_id, layout_version)
            layout_source["original_manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
            manifest_bytes = embed_template(manifest_bytes, template)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="模板来源海报或版本不存在") from exc
        except (ValueError, OSError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise HTTPException(status_code=413, detail="应用版式后的 CSV 超过 1 MiB 上限")
    total_bytes = len(manifest_bytes)
    image_payloads: list[tuple[str, bytes]] = []
    for image in images:
        name = _safe_filename(image.filename)
        payload = await _read_limited(image, MAX_IMAGE_BYTES)
        total_bytes += len(payload)
        if total_bytes > MAX_BATCH_BYTES:
            raise HTTPException(status_code=413, detail="批次总上传大小超过 100 MiB")
        image_payloads.append((name, payload))

    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    batch_id = uuid4().hex
    batch_dir = root / batch_id
    batch_dir.mkdir(mode=0o700, exist_ok=False)
    batch = None
    try:
        (batch_dir / "manifest.csv").write_bytes(manifest_bytes)
        for name, payload in image_payloads:
            (batch_dir / name).write_bytes(payload)

        batch = import_module("scripts.real_sku_batch")
        manifest_sha, prepared = await asyncio.to_thread(
            batch.preflight, batch_dir / "manifest.csv"
        )
        referenced = {
            path.name
            for item in prepared
            for path in (item["product"], item["logo"], item.get("cutout"))
            if path is not None
        }
        uploaded = {name for name, _ in image_payloads}
        unused = sorted(uploaded - referenced)
        if unused:
            raise batch.BatchError("上传了未被 CSV 引用的图片：" + "、".join(unused[:5]))

        plan = {
            "manifest_sha256": manifest_sha,
            "total_skus": len(prepared),
            "unique_source_files": len({item["product_sha256"] for item in prepared}),
            "no_paid_model": True,
            "sku_ids": [item["sku_id"] for item in prepared],
            "request_sha256_by_sku": {
                item["sku_id"]: item["request_sha256"] for item in prepared
            },
        }
        if layout_source is not None:
            plan["layout_source"] = layout_source
        now = _now()
        state = {
            "batch_id": batch_id,
            "status": "READY",
            "created_at": now,
            "updated_at": now,
            "processed": 0,
            "current_sku": None,
            "error": None,
            "plan": plan,
        }
        _write_json_atomic(batch_dir / "batch_status.json", state)
        _write_json_atomic(
            batch_dir / "batch_preflight.json",
            {
                "schema_version": "m5g-1",
                "manifest_sha256": manifest_sha,
                "mode": "check",
                **plan,
            },
        )
        return _public_state(batch_dir, state)
    except HTTPException:
        shutil.rmtree(batch_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(batch_dir, ignore_errors=True)
        if batch is not None and isinstance(exc, batch.BatchError):
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if isinstance(exc, (UnicodeDecodeError, OSError, ValueError)):
            raise HTTPException(status_code=422, detail=f"批次预检失败：{exc}") from exc
        raise


def _frozen_request_digests(plan: dict) -> dict[str, str] | None:
    """Return the frozen SKU digest map, or None for legacy staged batches."""
    if "request_sha256_by_sku" not in plan:
        return None
    requests = plan["request_sha256_by_sku"]
    expected = plan.get("sku_ids")
    if (
        not isinstance(expected, list)
        or not 1 <= len(expected) <= 100
        or any(not isinstance(sku, str) or not _BATCH_SKU.fullmatch(sku) for sku in expected)
        or len(set(expected)) != len(expected)
        or not isinstance(requests, dict)
        or set(requests) != set(expected)
        or any(
            not isinstance(value, str) or not _BATCH_SHA.fullmatch(value)
            for value in requests.values()
        )
    ):
        raise ValueError("批次预检 SKU 摘要不合法")
    return requests


def _execute_batch(batch_id: str) -> None:
    try:
        batch_dir = _batch_dir(batch_id)
        initial = _read_state(batch_dir)

        def report(event: dict) -> None:
            latest = _read_state(batch_dir)
            if latest.get("status") not in {"RUNNING", "COMPLETED"}:
                return
            latest["processed"] = event.get("processed", latest.get("processed", 0))
            latest["current_sku"] = event.get("current_sku")
            latest["updated_at"] = _now()
            if event.get("phase") == "COMPLETED":
                latest["status"] = "COMPLETED"
                latest["error"] = None
            _write_json_atomic(batch_dir / "batch_status.json", latest)

        try:
            batch = import_module("scripts.real_sku_batch")
            plan = initial.get("plan", {})
            digest = plan.get("manifest_sha256")
            if not isinstance(digest, str) or not _BATCH_SHA.fullmatch(digest):
                raise batch.BatchError("缺少合法的批次预检清单摘要")
            requests = _frozen_request_digests(plan)
            result = batch.run_batch(
                batch_dir / "manifest.csv",
                batch_dir,
                apply=True,
                progress_callback=report,
                manage_lifespan=False,
                expected_manifest_sha256=digest,
                expected_request_sha256=requests,
            )
            state = _read_state(batch_dir)
            state.update(
                {
                    "status": "COMPLETED",
                    "processed": result["created_or_reused"],
                    "current_sku": None,
                    "error": None,
                    "updated_at": _now(),
                }
            )
            _write_json_atomic(batch_dir / "batch_status.json", state)
        except Exception as exc:
            try:
                state = _read_state(batch_dir)
                state.update(
                    {
                        "status": "FAILED",
                        "error": str(exc).replace(str(batch_dir), "[batch]")[:500],
                        "updated_at": _now(),
                    }
                )
                _write_json_atomic(batch_dir / "batch_status.json", state)
            except Exception:
                logger.error("batch_failure_state_persistence_failed")
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_BATCHES.discard(batch_id)


@router.post("/{batch_id}/apply", status_code=202)
def apply_batch(batch_id: str, background_tasks: BackgroundTasks):
    batch_dir = _batch_dir(batch_id)
    with _ACTIVE_LOCK:
        # Read status under the same lock used when the worker exits. Otherwise
        # a stale RUNNING snapshot could overwrite a just-completed batch.
        state = _read_state(batch_dir)
        if state.get("status") == "COMPLETED":
            return _public_state(batch_dir, state)
        if batch_id in _ACTIVE_BATCHES:
            raise HTTPException(status_code=409, detail="该批次正在执行")
        if _ACTIVE_BATCHES:
            raise HTTPException(status_code=409, detail="一次只允许执行一个本地批次")
        if state.get("status") == "RUNNING":
            state["status"] = "INTERRUPTED"
            state["error"] = "执行进程已不在当前服务中；续跑前会复用已有 SKU 账本"
        if state.get("status") not in {"READY", "FAILED", "INTERRUPTED"}:
            raise HTTPException(status_code=409, detail="当前批次状态不允许启动")
        state.update(
            {
                "status": "RUNNING",
                "processed": state.get("processed", 0),
                "current_sku": None,
                "error": None,
                "updated_at": _now(),
            }
        )
        _write_json_atomic(batch_dir / "batch_status.json", state)
        _ACTIVE_BATCHES.add(batch_id)
    background_tasks.add_task(_execute_batch, batch_id)
    return _public_state(batch_dir, state)


def _verify_review_artifact(poster_id: str, journal_row: dict) -> None:
    try:
        verify_batch_artifact(poster_id, journal_row)
    except BatchArtifactIntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail="已保存的批次海报产物缺失、损坏或与执行凭据不一致；禁止进入整批审核",
        ) from exc


def _validated_review_scope(batch_id: str, state: dict, journal: object) -> dict:
    """Summarize only complete, matching M5g journal records for the review UI."""
    plan = state.get("plan")
    if state.get("status") != "COMPLETED":
        raise HTTPException(status_code=409, detail="当前批次未完成，不能进入整批人工验收")
    if not isinstance(plan, dict) or not isinstance(journal, dict):
        raise HTTPException(status_code=409, detail="批次状态与导入账本不一致")
    expected = plan.get("sku_ids")
    digest = plan.get("manifest_sha256")
    if (
        not isinstance(expected, list)
        or not 1 <= len(expected) <= 100
        or any(not isinstance(sku, str) or not _BATCH_SKU.fullmatch(sku) for sku in expected)
        or len(set(expected)) != len(expected)
        or not isinstance(digest, str)
        or not _BATCH_SHA.fullmatch(digest)
        or journal.get("schema_version") != "m5g-1"
        or journal.get("mode") != "apply"
        or journal.get("completed") is not True
        or journal.get("manifest_sha256") != digest
        or journal.get("expected_sku_ids") != expected
        or type(journal.get("expected_sku_count")) is not int
        or journal["expected_sku_count"] != len(expected)
    ):
        raise HTTPException(status_code=409, detail="批次状态与导入账本不一致")
    rows = journal.get("rows")
    if not isinstance(rows, dict) or set(rows) != set(expected):
        raise HTTPException(status_code=409, detail="完成批次的 SKU 清单不完整")
    try:
        frozen = _frozen_request_digests(plan)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    scoped = []
    poster_ids = set()
    for sku in expected:
        item = rows[sku]
        if not isinstance(item, dict):
            raise HTTPException(status_code=409, detail="批次海报记录格式不合法")
        poster_id = item.get("poster_id")
        if (
            not isinstance(poster_id, str)
            or not _BATCH_ID.fullmatch(poster_id)
            or poster_id in poster_ids
            or type(item.get("version")) is not int
            or item["version"] != 1
            or not isinstance(item.get("product_sha256"), str)
            or not _BATCH_SHA.fullmatch(item["product_sha256"])
            or not isinstance(item.get("request_sha256"), str)
            or not _BATCH_SHA.fullmatch(item["request_sha256"])
        ):
            raise HTTPException(status_code=409, detail="批次海报记录缺失、重复或格式非法")
        if frozen is not None and item["request_sha256"] != frozen[sku]:
            raise HTTPException(status_code=409, detail="批次海报请求与预检摘要不一致")
        _verify_review_artifact(poster_id, item)
        poster_ids.add(poster_id)
        scoped.append({"sku_id": sku, "poster_id": poster_id})
    return {
        "batch_id": batch_id,
        "completed": True,
        "total_skus": len(expected),
        "manifest_sha256": digest,
        "rows": scoped,
        "read_only": True,
        "automatically_approved": False,
    }


@router.get("/{batch_id}/review-scope")
def batch_review_scope(batch_id: str):
    """Read-only handoff to the existing review queue without uploading the journal."""
    batch_dir = _batch_dir(batch_id)
    state = _read_state(batch_dir)
    if state.get("status") != "COMPLETED":
        raise HTTPException(status_code=409, detail="当前批次未完成，不能进入整批人工验收")
    journal_path = batch_dir / "batch_import_results.json"
    if journal_path.is_symlink():
        raise HTTPException(status_code=409, detail="批次账本不能是符号链接")
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise HTTPException(status_code=409, detail="批次账本缺失或损坏") from exc
    return _validated_review_scope(batch_id, state, journal)


@router.get("/{batch_id}")
def get_batch(batch_id: str):
    batch_dir = _batch_dir(batch_id)
    state = _read_state(batch_dir)
    if state.get("status") == "RUNNING":
        with _ACTIVE_LOCK:
            if batch_id not in _ACTIVE_BATCHES:
                # Re-read after the worker-exit lock: a stale RUNNING snapshot
                # must not replace COMPLETED/FAILED written just before exit.
                state = _read_state(batch_dir)
                if state.get("status") == "RUNNING":
                    state.update(
                        {
                            "status": "INTERRUPTED",
                            "error": "服务可能在批次执行期间重启；可安全续跑相同批次",
                            "updated_at": _now(),
                        }
                    )
                    _write_json_atomic(batch_dir / "batch_status.json", state)
    return _public_state(batch_dir, state)
