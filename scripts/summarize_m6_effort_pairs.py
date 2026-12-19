"""Aggregate operator-declared effort from freshly verified M6 snapshot pairs."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from statistics import median

from PIL import Image

from scripts.m6_evidence_io import M6ValidationError, _read_csv
from scripts.prepare_m6_effort_pairs import EFFORT_FIELDS, prepare_effort_pairs
from scripts.validate_m6_cohort import (
    REVIEW_FIELDS,
    _publish_report,
    _safe_report_destination,
    _utc_timestamp,
)

MANUAL_FIELDS = {
    "first_pass_decision",
    "final_decision",
    "review_active_seconds",
    "correction_active_seconds",
    "correction_count",
    "reviewer_alias",
    "evidence_ref",
}
IDENTITY_FIELDS = tuple(field for field in EFFORT_FIELDS if field not in MANUAL_FIELDS)
DECISIONS = {"", "UNVERIFIED", "PASS", "FAIL"}
SECONDS = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,3})?")
COUNT = re.compile(r"[0-9]{1,9}")


def _number(value: str, *, count: bool = False) -> int | float | None:
    if not value:
        return None
    if not (COUNT if count else SECONDS).fullmatch(value):
        raise M6ValidationError("人工耗时/次数必须是非负、有限数字，次数必须为整数")
    return int(value) if count else float(value)


def _review_rows(path, expected_sha):
    _, rows, digest = _read_csv(path, REVIEW_FIELDS, "M6 人工评审快照")
    if digest != expected_sha:
        raise M6ValidationError("人工评审快照在配对后变化")
    return {(row["sku_id"], row["variant_id"]): row for row in rows}


def _check_decision(declared, source, alias):
    if declared not in DECISIONS:
        raise M6ValidationError("人工判断必须为空、UNVERIFIED、PASS 或 FAIL")
    if declared in {"PASS", "FAIL"} and (
        source["overall_accept"] != declared
        or not source["reviewer_alias"]
        or (alias and source["reviewer_alias"] != alias)
        or not _utc_timestamp(source["reviewed_at_utc"])
    ):
        raise M6ValidationError("人工判断、审核员或 UTC 审核时间与对应评审快照不一致")


def summarize_effort_pairs(
    journal: Path, first_reviews: Path, final_reviews: Path, measurements: Path
) -> dict:
    verification, expected_rows = prepare_effort_pairs(journal, first_reviews, final_reviews)
    before = _review_rows(first_reviews, verification["input_sha256"]["first_reviews"])
    after = _review_rows(final_reviews, verification["input_sha256"]["final_reviews"])
    _, rows, digest = _read_csv(measurements, EFFORT_FIELDS, "人工测量登记")
    expected = {(row["sku_id"], row["variant_id"]): row for row in expected_rows}
    recorded = {(row["sku_id"], row["variant_id"]): row for row in rows}
    if set(recorded) != set(expected) or len(recorded) != len(rows):
        raise M6ValidationError("人工测量登记缺失、重复或包含批次之外的 SKU×版式")

    first_count = first_pass = 0
    review_times: list[float] = []
    correction_seconds: list[float] = []
    correction_events: list[int] = []
    for key, row in recorded.items():
        if any(row[field] != expected[key][field] for field in IDENTITY_FIELDS):
            raise M6ValidationError("人工登记的版本、批次或前后摘要与已验证快照不一致")
        alias = row["reviewer_alias"]
        first, final = row["first_pass_decision"], row["final_decision"]
        _check_decision(first, before[key], alias)
        _check_decision(final, after[key], alias)
        review_seconds = _number(row["review_active_seconds"])
        seconds = _number(row["correction_active_seconds"])
        edits = _number(row["correction_count"], count=True)
        first_recorded = (
            first in {"PASS", "FAIL"}
            and review_seconds is not None
            and alias
            and row["evidence_ref"]
        )
        if first_recorded:
            first_count += 1
            first_pass += first == "PASS"
            review_times.append(float(review_seconds))
        if seconds is not None and edits is not None:
            if (seconds == 0) != (edits == 0):
                raise M6ValidationError("零修正次数必须对应零修正耗时，反之亦然")
            if edits == 0 and (
                row["first_output_image_sha256"] != row["final_output_image_sha256"]
                or row["first_spec_sha256"] != row["final_spec_sha256"]
                or (first in {"PASS", "FAIL"} and final in {"PASS", "FAIL"} and first != final)
            ):
                raise M6ValidationError("明确零修正记录不得伴随不同图片、规格或判断")
            if first_recorded and final in {"PASS", "FAIL"}:
                correction_seconds.append(float(seconds))
                correction_events.append(int(edits))
    total = len(expected)
    correction_count = len(correction_seconds)
    return {
        "schema_version": "m6-operator-effort-summary-1",
        "status": "OPERATOR_MEASUREMENTS_ONLY_NOT_ATTESTED",
        "input_sha256": verification["input_sha256"] | {"measurements": digest},
        "expected_output_count": total,
        "minimum_sku_count_met": total >= 40,
        "first_pass": {
            "recorded_count": first_count,
            "missing_count": total - first_count,
            "coverage_fraction": first_count / total,
            "reported_pass_count": first_pass,
            "reported_pass_fraction": first_pass / total if first_count == total else None,
            "reported_median_review_seconds": round(median(review_times), 3)
            if review_times
            else None,
        },
        "correction_effort": {
            "recorded_count": correction_count,
            "missing_count": total - correction_count,
            "coverage_fraction": correction_count / total,
            "reported_total_active_seconds": round(sum(correction_seconds), 3)
            if correction_seconds
            else None,
            "reported_median_active_seconds": round(median(correction_seconds), 3)
            if correction_seconds
            else None,
            "reported_median_correction_count_per_output": median(correction_events)
            if correction_events
            else None,
            "reported_zero_correction_outputs": sum(count == 0 for count in correction_events),
        },
        "first_pass_operator_observations_complete": first_count == total,
        "correction_operator_observations_complete": correction_count == total,
        "real_distinct_skus_verified": False,
        "source_authorizations_verified": False,
        "operator_authenticity_verified": False,
        "timing_attested": False,
        "quality_verified": False,
        "ocr_inference_performed": False,
        "approved_for_publication": False,
        "paid_model_calls": 0,
        "limitations": [
            "Local file consistency and operator declarations only, not proof of human identity or timing.",
            "Active correction times cover recorded rows only; no extrapolation or unique action count.",
            "Shared correction time must not be duplicated across variants.",
            "Not a substitute for real OCR, the final M6 gate, or business acceptance.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize private M6 effort observations")
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--first-reviews", type=Path, required=True)
    parser.add_argument("--final-reviews", type=Path, required=True)
    parser.add_argument("--measurements", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        destination = _safe_report_destination(
            args.output, (args.journal, args.first_reviews, args.final_reviews, args.measurements)
        )
        report = summarize_effort_pairs(
            args.journal, args.first_reviews, args.final_reviews, args.measurements
        )
        payload = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        destination.parent.mkdir(parents=True, exist_ok=True)
        _publish_report(destination, payload)
    except (ValueError, OSError, KeyError, TypeError, Image.DecompressionBombError) as exc:
        parser.exit(2, f"M6 人工测量汇总失败：{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
