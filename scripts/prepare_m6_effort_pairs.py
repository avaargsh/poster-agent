"""Prepare private first/final M6 identity pairs; do not infer human effort."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

from fastapi import HTTPException
from PIL import Image

from app import storage
from app.batch_artifact_integrity import verify_batch_artifact
from app.channel_export_routes import download_channel_export
from evals.native_batch_scope import load_batch_scope
from scripts.m6_evidence_io import M6ValidationError, _read_csv
from scripts.validate_m6_cohort import (
    MAX_REVIEWED_PNG_BYTES,
    REVIEW_FIELDS,
    VARIANTS,
    _publish_report,
    _safe_report_destination,
)

EFFORT_FIELDS = (
    "cohort_id",
    "sku_id",
    "variant_id",
    "first_source_version",
    "final_source_version",
    "first_output_image_sha256",
    "first_spec_sha256",
    "final_output_image_sha256",
    "final_spec_sha256",
    "first_pass_decision",
    "final_decision",
    "review_active_seconds",
    "correction_active_seconds",
    "correction_count",
    "reviewer_alias",
    "evidence_ref",
)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _snapshot_rows(path: Path, expected: set[tuple[str, str]]):
    path, rows, digest = _read_csv(path, REVIEW_FIELDS, "M6 评审快照")
    by_key = {(row["sku_id"], row["variant_id"]): row for row in rows}
    if set(by_key) != expected or len(rows) != len(expected):
        raise M6ValidationError("评审快照的 SKU×版式缺失、重复或不属于批次")
    return path, by_key, digest


def _check_pair(
    directory: Path, row: dict, *, pid: str, version: int, cohort: str, record: dict
) -> None:
    variant = row["variant_id"]
    expected = {
        "cohort_id": cohort,
        "poster_id": pid,
        "source_version": str(version),
        "source_product_sha256": record["product_sha256"],
        "request_sha256": record["request_sha256"],
    }
    if any(row[key] != value for key, value in expected.items()):
        raise M6ValidationError("评审快照的批次、海报、版本或原始输入身份不一致")
    spec = storage.poster_dir(pid) / "versions" / f"v{version}.json"
    square = storage.version_path(pid, version)
    if spec.is_symlink() or square.is_symlink():
        raise M6ValidationError("版本证据不能是符号链接")
    square_sha = _sha(square.read_bytes())
    spec_sha = _sha(spec.read_bytes())
    if row["spec_sha256"] != spec_sha or (row["source_square_image_sha256"] != square_sha):
        raise M6ValidationError("评审规格或源方图 SHA-256 不匹配")
    # Use only the standard filenames emitted by prepare_m6_review. Never
    # dereference an arbitrary operator-supplied path or URL.
    suffix = "square" if variant == "square" else "native-4x5"
    relative = f"images/{row['sku_id']}-{suffix}.png"
    image = directory / relative
    if (
        row["output_image_path"] != relative
        or image.parent.is_symlink()
        or image.is_symlink()
        or not image.is_file()
    ):
        raise M6ValidationError("评审图片缺失或不是标准本地审核包路径")
    with image.open("rb") as handle:
        raw = handle.read(MAX_REVIEWED_PNG_BYTES + 1)
    if not raw or len(raw) > MAX_REVIEWED_PNG_BYTES or _sha(raw) != row["output_image_sha256"]:
        raise M6ValidationError("评审图片字节与 SHA-256 不一致")
    expected_size = (1024, 1024) if variant == "square" else (1080, 1350)
    with Image.open(io.BytesIO(raw)) as decoded:
        if decoded.format != "PNG" or decoded.size != expected_size:
            raise M6ValidationError("评审输出不是预期尺寸的 PNG")
        decoded.load()
    if variant == "square":
        if _sha(raw) != square_sha:
            raise M6ValidationError("方图快照与存储版本不一致")
    else:
        try:
            response = download_channel_export(pid, version, variant)
        except HTTPException as exc:
            raise M6ValidationError("native 版式无法从相同版本复现") from exc
        if (
            response.status_code != 200
            or response.headers.get("x-source-image-sha256") != square_sha
            or response.headers.get("x-export-mode") != "native_layout"
            or response.headers.get("x-automatically-accepted") != "false"
            or _sha(response.body) != row["output_image_sha256"]
        ):
            raise M6ValidationError("native 快照与指定版本重新导出的字节不一致")
    if _sha(spec.read_bytes()) != spec_sha or _sha(square.read_bytes()) != square_sha:
        raise M6ValidationError("规格或方图在配对期间变化")


def prepare_effort_pairs(journal: Path, first_reviews: Path, final_reviews: Path):
    scope = load_batch_scope(journal)
    raw = journal.read_bytes()
    if _sha(raw) != scope["source_batch_journal_sha256"]:
        raise M6ValidationError("M5g journal 在读取过程中变化")
    records = json.loads(raw)["rows"]
    cohort = "m6-" + scope["source_batch_journal_sha256"][:12]
    expected = {(sku, variant) for sku in records for variant in VARIANTS}
    first, before, first_sha = _snapshot_rows(first_reviews, expected)
    final, after, final_sha = _snapshot_rows(final_reviews, expected)
    if first.parent == final.parent:
        raise M6ValidationError("首轮和终稿必须是独立目录的快照")
    pairs = []
    latest_versions = {}
    for sku in sorted(records):
        record = records[sku]
        pid = record["poster_id"]
        verify_batch_artifact(pid, record)
        latest = storage.view(pid)["version"]
        latest_versions[pid] = latest
        for variant in VARIANTS:
            key = (sku, variant)
            a, b = before[key], after[key]
            _check_pair(first.parent, a, pid=pid, version=1, cohort=cohort, record=record)
            _check_pair(final.parent, b, pid=pid, version=latest, cohort=cohort, record=record)
            pairs.append(
                dict.fromkeys(EFFORT_FIELDS, "")
                | {
                    "cohort_id": cohort,
                    "sku_id": sku,
                    "variant_id": variant,
                    "first_source_version": a["source_version"],
                    "final_source_version": b["source_version"],
                    "first_output_image_sha256": a["output_image_sha256"],
                    "first_spec_sha256": a["spec_sha256"],
                    "final_output_image_sha256": b["output_image_sha256"],
                    "final_spec_sha256": b["spec_sha256"],
                }
            )
    for pid, latest in latest_versions.items():
        if storage.view(pid)["version"] != latest:
            raise M6ValidationError("配对过程中最新版本发生变化；请停止编辑并重新执行")
    return {
        "status": "UNMEASURED_WORKSHEET",
        "expected_output_count": len(expected),
        "paired_output_count": len(pairs),
        "input_sha256": {
            "journal": scope["source_batch_journal_sha256"],
            "first_reviews": first_sha,
            "final_reviews": final_sha,
        },
        "first_pass_quality_measured": False,
        "human_correction_effort_measured": False,
        "ocr_inference_performed": False,
        "approved_for_publication": False,
        "paid_model_calls": 0,
    }, pairs


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare private M6 before/after effort pairs")
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--first-reviews", type=Path, required=True)
    parser.add_argument("--final-reviews", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        destination = _safe_report_destination(
            args.output, (args.journal, args.first_reviews, args.final_reviews)
        )
        report, rows = prepare_effort_pairs(args.journal, args.first_reviews, args.final_reviews)
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=EFFORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
        payload = stream.getvalue().encode("utf-8")
        destination.parent.mkdir(parents=True, exist_ok=True)
        _publish_report(destination, payload)
        report["worksheet_sha256"] = _sha(payload)
    except (ValueError, OSError, KeyError, TypeError, Image.DecompressionBombError) as exc:
        parser.exit(2, f"M6 配对登记失败：{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
