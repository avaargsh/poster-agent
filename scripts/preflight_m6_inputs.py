"""Read-only, pre-generation input gate for an operator-owned M6 cohort.

This checks operator declarations and actual local input digests; it does not
attest asset rights, independent SKU identity, runtime, or product quality.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.m6_evidence_io import _read_csv, _read_json
from scripts.m6_registry import MIN_SKUS, REGISTRY_FIELDS, inspect_registry, request_set_sha256


def build_preflight_report(
    manifest_sha: str, prepared: list[dict], registry: Path, *, min_skus: int = MIN_SKUS
) -> dict:
    """Evaluate the registry against the caller's already-validated input snapshot."""
    if type(min_skus) is not int or min_skus < 1:
        raise ValueError("min_skus must be a positive integer")
    _, rows, registry_sha = _read_csv(registry, REGISTRY_FIELDS, "M6 cohort registry")
    by_sku = {item["sku_id"]: item for item in prepared}
    hashes = {sku: item["product_sha256"] for sku, item in by_sku.items()}
    _, errors, warnings = inspect_registry(rows, by_sku, hashes, source_label="当前 M5g 输入")
    if len(by_sku) < min_skus:
        errors.append(f"独立 SKU 数不足：{len(by_sku)}，要求至少 {min_skus}")
    return {
        "schema_version": "m6-input-preflight-1",
        "status": "READY_FOR_LOCAL_BATCH" if not errors else "BLOCKED",
        "scope": "pre_generation_source_and_operator_declarations_only",
        "minimum_skus_required": min_skus,
        "expected_sku_count": len(by_sku),
        "registry_row_count": len(rows),
        "expected_output_count": 2 * len(by_sku),
        "distinct_source_image_sha256_count": len(set(hashes.values())),
        "input_sha256": {"manifest": manifest_sha, "cohort_registry": registry_sha},
        "m5g_request_set_sha256": request_set_sha256(by_sku),
        "provisional_cohort_id": True,
        "authorization_attested": False,
        "independent_sku_identity_attested": False,
        "ocr_inference_performed": False,
        "product_quality_accepted": False,
        "production_ready": False,
        "paid_model_calls": 0,
        "warnings": warnings,
        "errors": errors,
    }


def preflight_sources(manifest: Path, registry: Path, *, min_skus: int = MIN_SKUS) -> dict:
    from scripts.real_sku_batch import preflight

    manifest_sha, prepared = preflight(manifest)
    return build_preflight_report(manifest_sha, prepared, registry, min_skus=min_skus)


def verify_frozen_preflight(
    manifest_sha: str, prepared: list[dict], registry: Path, report: Path
) -> dict:
    """Bind formal batch execution to an unchanged, freshly eligible input set."""
    _, frozen, report_sha = _read_json(report, "M6 input preflight")
    fresh = build_preflight_report(manifest_sha, prepared, registry)
    if fresh["status"] != "READY_FOR_LOCAL_BATCH":
        raise ValueError("当前 M6 输入未通过正式预检；拒绝生成")
    # Canonical JSON also distinguishes bool from int and rejects extra fields.
    if json.dumps(frozen, sort_keys=True) != json.dumps(fresh, sort_keys=True):
        raise ValueError("M6 前置报告与当前冻结输入不一致；拒绝生成")
    return {
        "report_sha256": report_sha,
        "registry_sha256": fresh["input_sha256"]["cohort_registry"],
        "m5g_request_set_sha256": fresh["m5g_request_set_sha256"],
    }


def main() -> int:
    from scripts.validate_m6_cohort import _publish_report, _safe_report_destination

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        destination = _safe_report_destination(args.output, (args.manifest, args.registry))
        report = preflight_sources(args.manifest, args.registry)
        payload = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode()
        _publish_report(destination, payload)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"M6 input preflight rejected: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "READY_FOR_LOCAL_BATCH" else 2


if __name__ == "__main__":
    raise SystemExit(main())
