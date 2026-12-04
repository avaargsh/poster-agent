"""Pairwise M6 reviewer agreement without merging or adjudicating labels."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from scripts.validate_m6_cohort import (
    _IMMUTABLE_REVIEW_COLUMNS,
    FIELD_LABELS,
    REVIEW_FIELDS,
    VARIANTS,
    _publish_report,
    _read_csv,
    _read_json,
    _safe_report_destination,
    _utc_timestamp,
)
from scripts.validate_m6_cohort import SCHEMA as M6_SCHEMA

SCHEMA = "m6-reviewer-agreement-1"
MINIMUM_SKUS = 20
LABELS = ("PASS", "FAIL", "UNVERIFIED")
FIELD_STATES = (*LABELS, "N/A")


class M6AgreementError(ValueError):
    """The two review snapshots cannot be compared safely."""


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _agreement(pairs: list[tuple[str, str]], categories: tuple[str, ...]) -> dict:
    """Return nominal Cohen agreement; kappa is undefined when expected agreement is 1."""
    matrix = {left: {right: 0 for right in categories} for left in categories}
    for left, right in pairs:
        if left not in matrix or right not in matrix:
            raise M6AgreementError("比较中出现未定义的标签状态")
        matrix[left][right] += 1

    denominator = len(pairs)
    exact = sum(left == right for left, right in pairs)
    observed = exact / denominator if denominator else None
    row_totals = {label: sum(matrix[label].values()) for label in categories}
    column_totals = {label: sum(matrix[row][label] for row in categories) for label in categories}
    expected = (
        sum(row_totals[label] * column_totals[label] for label in categories)
        / (denominator * denominator)
        if denominator
        else None
    )
    kappa = (
        None
        if expected is None or math.isclose(expected, 1.0, rel_tol=0.0, abs_tol=1e-12)
        else round((observed - expected) / (1.0 - expected), 6)
    )
    return {
        "denominator": denominator,
        "exact_agreement_count": exact,
        "raw_agreement_fraction": round(observed, 6) if observed is not None else None,
        "expected_agreement_fraction": round(expected, 6) if expected is not None else None,
        "cohen_kappa": kappa,
        "confusion_matrix": matrix,
    }


def _agreement_metrics(pairs: list[tuple[str, str]], categories: tuple[str, ...]) -> dict[str, Any]:
    nominal = _agreement(pairs, categories)
    determinate = [
        (left, right)
        for left, right in pairs
        if left in {"PASS", "FAIL"} and right in {"PASS", "FAIL"}
    ]
    binary = _agreement(determinate, ("PASS", "FAIL"))
    metrics: dict[str, Any] = {
        **nominal,
        "determinate_decision_denominator": binary["denominator"],
        "determinate_decision_agreement_count": binary["exact_agreement_count"],
        "determinate_decision_agreement_fraction": binary["raw_agreement_fraction"],
        "determinate_decision_cohen_kappa": binary["cohen_kappa"],
        "determinate_decision_conflict_count": (
            binary["denominator"] - binary["exact_agreement_count"]
        ),
        "unverified_pair_count": sum(
            left == "UNVERIFIED" or right == "UNVERIFIED" for left, right in pairs
        ),
        "applicability_conflict_count": sum(
            (left == "N/A") != (right == "N/A") for left, right in pairs
        ),
    }
    if "N/A" in categories:
        applicability_pairs = [
            (
                "N/A" if left == "N/A" else "APPLICABLE",
                "N/A" if right == "N/A" else "APPLICABLE",
            )
            for left, right in pairs
        ]
        applicable_label_pairs = [
            (left, right) for left, right in pairs if left != "N/A" and right != "N/A"
        ]
        metrics["applicability"] = _agreement(
            applicability_pairs, ("APPLICABLE", "N/A")
        )
        metrics["applicable_label_agreement"] = _agreement(
            applicable_label_pairs, LABELS
        )
    return metrics


def _reviewer_snapshot(
    rows: list[dict[str, str]], label: str
) -> tuple[str, str, set[str], dict[tuple[str, str, str], dict[str, str]]]:
    if not rows:
        raise M6AgreementError(f"{label} 审核 CSV 为空")

    aliases = {row["reviewer_alias"] for row in rows}
    if len(aliases) != 1 or not next(iter(aliases), ""):
        raise M6AgreementError(f"{label} 必须使用一个非空审核员代号")
    alias = next(iter(aliases))

    cohorts = {row["cohort_id"] for row in rows}
    if len(cohorts) != 1 or not next(iter(cohorts), ""):
        raise M6AgreementError(f"{label} 必须且只能包含一个非空 cohort_id")
    cohort_id = next(iter(cohorts))

    indexed: dict[tuple[str, str, str], dict[str, str]] = {}
    for row in rows:
        key = (row["cohort_id"], row["sku_id"], row["variant_id"])
        if not all(key):
            raise M6AgreementError(f"{label} 存在空 cohort/SKU/版式键")
        if row["variant_id"] not in VARIANTS:
            raise M6AgreementError(f"{label} 存在非法 SKU×版式")
        if key in indexed:
            raise M6AgreementError(f"{label} 存在重复 SKU×版式")
        for field in FIELD_LABELS:
            if row[field] not in FIELD_STATES:
                raise M6AgreementError(f"{label} 字段 {field} 的标签无效")
        if row["overall_accept"] not in LABELS:
            raise M6AgreementError(f"{label} overall_accept 标签无效")
        if row["overall_accept"] in {"FAIL", "UNVERIFIED"} and not row["overall_reason"]:
            raise M6AgreementError(f"{label} overall FAIL/UNVERIFIED 缺少理由")
        if not _utc_timestamp(row["reviewed_at_utc"]):
            raise M6AgreementError(f"{label} reviewed_at_utc 不是带 UTC 时区的 ISO 8601 时间")
        field_values = [row[field] for field in FIELD_LABELS if row[field] != "N/A"]
        if row["overall_accept"] == "PASS" and any(value != "PASS" for value in field_values):
            raise M6AgreementError(f"{label} overall PASS 与字段 FAIL/UNVERIFIED 冲突")
        indexed[key] = row

    sku_ids = {key[1] for key in indexed}
    for sku_id in sku_ids:
        variants = {key[2] for key in indexed if key[1] == sku_id}
        if variants != set(VARIANTS):
            raise M6AgreementError(f"{label} SKU×版式集合不完整")

    return alias, cohort_id, sku_ids, indexed


def _validated_m6_source(
    report: dict[str, Any],
    reviewer_a_sha: str,
    reviewer_b_sha: str,
    reviewer_a_rows: list[dict[str, str]],
    reviewer_b_rows: list[dict[str, str]],
    sku_count: int,
) -> list[dict[str, str]]:
    if not isinstance(report, dict) or report.get("schema_version") != M6_SCHEMA:
        raise M6AgreementError("M6 验证报告 schema 不匹配")
    if report.get("status") != "PASS":
        raise M6AgreementError("M6 元数据证据必须先通过")
    if report.get("ocr_capture_consistency") != "MATCHED_DECLARED_REAL":
        raise M6AgreementError("M6 报告没有匹配冻结审核表的 OCR 采集声明")
    if report.get("ocr_source_binding") not in {
        "SAME_REVIEW_SNAPSHOT",
        "MATCHED_IMMUTABLE_FIELDS",
    }:
        raise M6AgreementError("M6 报告的 OCR 来源绑定状态不合法")
    if report.get("ocr_runtime_attested") is not False:
        raise M6AgreementError("不接受声称 OCR runtime 已独立证明的 M6 元数据报告")
    if report.get("real_ocr_quality_verified") is not False:
        raise M6AgreementError("M6 元数据报告不得声称真实 OCR 质量已验证")

    hashes = report.get("input_sha256")
    if not isinstance(hashes, dict) or not _is_sha256(hashes.get("ocr_capture")):
        raise M6AgreementError("M6 报告缺少有效 OCR 采集摘要")
    if report["ocr_source_binding"] == "MATCHED_IMMUTABLE_FIELDS" and not _is_sha256(
        hashes.get("ocr_source_reviews")
    ):
        raise M6AgreementError("M6 双快照报告缺少原始 OCR 审核表摘要")

    bound_sha = hashes.get("output_reviews")
    matches_a = bound_sha == reviewer_a_sha
    matches_b = bound_sha == reviewer_b_sha
    if matches_a == matches_b:
        raise M6AgreementError("M6 PASS 报告必须绑定且仅绑定其中一份审核 CSV")
    source_rows = reviewer_a_rows if matches_a else reviewer_b_rows

    minimum = report.get("minimum_skus_required")
    expected_skus = report.get("expected_sku_count")
    if (
        type(minimum) is not int
        or minimum < MINIMUM_SKUS
        or type(expected_skus) is not int
        or expected_skus < minimum
        or expected_skus != sku_count
    ):
        raise M6AgreementError("M6 PASS 报告未证明至少 20 个完整独立 SKU 的批次范围")

    expected_rows = len(source_rows)
    if (
        report.get("expected_output_count") != expected_rows
        or report.get("review_row_count") != expected_rows
        or report.get("present_output_count") != expected_rows
        or report.get("missing_output_count") != 0
        or expected_rows != sku_count * len(VARIANTS)
    ):
        raise M6AgreementError("M6 PASS 报告的输出分母与审核快照不一致")

    reported_counts = report.get("manual_overall_counts")
    if not isinstance(reported_counts, dict):
        raise M6AgreementError("M6 PASS 报告缺少按版式统计的人工总体标签")
    for variant in VARIANTS:
        observed = {
            label: sum(
                row["variant_id"] == variant and row["overall_accept"] == label
                for row in source_rows
            )
            for label in LABELS
        }
        if reported_counts.get(variant) != observed:
            raise M6AgreementError("M6 PASS 报告人工总体标签计数与绑定 CSV 不一致")

    return source_rows


def compare_review_files(
    validation_report_path: Path,
    reviewer_a_path: Path,
    reviewer_b_path: Path,
) -> dict[str, Any]:
    """Compare two independent M6 worksheets; never create a consensus worksheet."""
    _report_path, validation, validation_sha = _read_json(
        Path(validation_report_path), "M6 验证报告"
    )
    _a_path, rows_a, sha_a = _read_csv(Path(reviewer_a_path), REVIEW_FIELDS, "审核员 A")
    _b_path, rows_b, sha_b = _read_csv(Path(reviewer_b_path), REVIEW_FIELDS, "审核员 B")

    alias_a, cohort_a, sku_a, indexed_a = _reviewer_snapshot(rows_a, "审核员 A")
    alias_b, cohort_b, sku_b, indexed_b = _reviewer_snapshot(rows_b, "审核员 B")
    if alias_a == alias_b:
        raise M6AgreementError("两份审核 CSV 的审核员代号必须不同")
    if cohort_a != cohort_b or sku_a != sku_b or set(indexed_a) != set(indexed_b):
        raise M6AgreementError("两份审核 CSV 的 cohort 或 SKU×版式集合不一致")

    ordered_keys = sorted(indexed_a)
    for key in ordered_keys:
        left = indexed_a[key]
        right = indexed_b[key]
        for field in _IMMUTABLE_REVIEW_COLUMNS:
            if left[field] != right[field]:
                raise M6AgreementError(
                    f"SKU×版式不可变字段 {field} 不一致；两份审核必须绑定同一输出版本与图片"
                )

    _validated_m6_source(validation, sha_a, sha_b, rows_a, rows_b, len(sku_a))

    by_field: dict[str, dict[str, Any]] = {}
    disagreement_by_field: dict[str, int] = {}
    fields = (*FIELD_LABELS, "overall_accept")
    for field in FIELD_LABELS:
        pairs = [(indexed_a[key][field], indexed_b[key][field]) for key in ordered_keys]
        by_field[field] = _agreement_metrics(pairs, FIELD_STATES)
        disagreement_by_field[field] = sum(left != right for left, right in pairs)

    overall_pairs = [
        (indexed_a[key]["overall_accept"], indexed_b[key]["overall_accept"]) for key in ordered_keys
    ]
    by_overall = _agreement_metrics(overall_pairs, LABELS)
    disagreement_by_field["overall_accept"] = sum(left != right for left, right in overall_pairs)

    disagreement_output_count = sum(
        any(indexed_a[key][field] != indexed_b[key][field] for field in fields)
        for key in ordered_keys
    )
    total_disagreement_cells = sum(disagreement_by_field.values())
    minimum = validation["minimum_skus_required"]

    return {
        "schema_version": SCHEMA,
        "status": "PAIRWISE_AGREEMENT_ONLY_NOT_ADJUDICATED",
        "scope": "pairwise comparison of separate operator review snapshots",
        "source_m6_validation_status": "PASS",
        "input_sha256": {
            "validation_report": validation_sha,
            "reviewer_a": sha_a,
            "reviewer_b": sha_b,
        },
        "distinct_sku_count": len(sku_a),
        "review_row_count": len(ordered_keys),
        "variant_count": len(VARIANTS),
        "minimum_skus_required": minimum,
        "minimum_sku_count_met": len(sku_a) >= minimum,
        "reviewer_labels_distinct": True,
        "reviewer_identity_verified": False,
        "reviewer_independence_verified": False,
        "by_field": by_field,
        "by_overall": by_overall,
        "disagreement_by_field": disagreement_by_field,
        "disagreement_output_count": disagreement_output_count,
        "total_disagreement_cells": total_disagreement_cells,
        "requires_adjudication": total_disagreement_cells > 0,
        "adjudication_included": False,
        "real_distinct_skus_verified": False,
        "source_authorizations_verified": False,
        "ocr_runtime_attested": False,
        "real_ocr_quality_verified": False,
        "quality_verified": False,
        "approved_for_publication": False,
        "model_calls": 0,
        "limitations": [
            "Reviewer aliases are self-reported labels and do not authenticate reviewer identity.",
            "Separate CSVs and distinct aliases do not prove that reviewers were blinded or independent.",
            "Agreement measures annotation consistency, not correctness, product quality, or OCR accuracy.",
            "UNVERIFIED and N/A are retained as explicit comparison states; they are not PASS.",
            "Disagreements require separate human adjudication; this report never merges or rewrites labels.",
            "The M6 PASS source is local metadata and declared-evidence consistency, not independent OCR attestation.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare two M6 review worksheets without merging reviewer labels"
    )
    parser.add_argument("--validation-report", type=Path, required=True)
    parser.add_argument("--reviewer-a", type=Path, required=True)
    parser.add_argument("--reviewer-b", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        destination = _safe_report_destination(
            args.output,
            (args.validation_report, args.reviewer_a, args.reviewer_b),
        )
        result = compare_review_files(
            args.validation_report,
            args.reviewer_a,
            args.reviewer_b,
        )
        payload = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        destination.parent.mkdir(parents=True, exist_ok=True)
        _publish_report(destination, payload)
    except (M6AgreementError, OSError, ValueError) as exc:
        parser.exit(2, f"M6 双人审核一致性分析失败：{exc}\n")

    print(
        json.dumps(
            {
                "status": result["status"],
                "distinct_sku_count": result["distinct_sku_count"],
                "review_row_count": result["review_row_count"],
                "disagreement_output_count": result["disagreement_output_count"],
                "report_sha256": hashlib.sha256(payload).hexdigest(),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
