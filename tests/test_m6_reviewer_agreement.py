"""Pairwise M6 reviewer agreement: deterministic fixtures only."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from scripts.validate_m6_cohort import REVIEW_FIELDS
from scripts.validate_m6_cohort import SCHEMA as M6_SCHEMA

VARIANTS = ("square", "feed_4x5_native")
SKUS = tuple(f"sku-{index:02d}" for index in range(1, 21))


def _api():
    import importlib

    return importlib.import_module("scripts.compare_m6_reviewers")


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _row(sku: str, variant: str, reviewer: str) -> dict[str, str]:
    row = {
        "cohort_id": "m6-test-cohort",
        "sku_id": sku,
        "poster_id": f"poster-{sku}",
        "source_version": "1",
        "variant_id": variant,
        "output_image_path": f"{sku}-{variant}.png",
        "source_product_sha256": _sha(f"source-{sku}"),
        "request_sha256": _sha(f"request-{sku}"),
        "spec_sha256": _sha(f"spec-{sku}"),
        "output_image_sha256": _sha(f"output-{sku}-{variant}"),
        "source_square_image_sha256": _sha(f"square-{sku}"),
        "reviewer_alias": reviewer,
        "sku_integrity": "PASS",
        "text_legibility": "PASS",
        "title": "PASS",
        "subtitle": "N/A",
        "price": "PASS",
        "original_price": "N/A",
        "price_position": "PASS",
        "original_price_position": "N/A",
        "cta": "PASS",
        "composition": "PASS",
        "overall_accept": "PASS",
        "overall_reason": "",
        "reviewed_at_utc": "2026-12-04T08:00:00Z",
    }
    return row


def _write_reviews(path: Path, rows: list[dict[str, str]]) -> str:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bundle(tmp_path, *, conflict: bool = False):
    rows_a = [_row(sku, variant, "reviewer-a") for sku in SKUS for variant in VARIANTS]
    rows_b = [_row(sku, variant, "reviewer-b") for sku in SKUS for variant in VARIANTS]
    if conflict:
        target = next(
            row
            for row in rows_a
            if row["sku_id"] == "sku-20" and row["variant_id"] == "feed_4x5_native"
        )
        target["price"] = "FAIL"
        target["overall_accept"] = "FAIL"
        target["overall_reason"] = "PRICE_TEXT_MISMATCH"

    a_path = tmp_path / "reviewer_a.csv"
    b_path = tmp_path / "reviewer_b.csv"
    a_sha = _write_reviews(a_path, rows_a)
    _write_reviews(b_path, rows_b)
    counts = {
        variant: {
            label: sum(
                1
                for row in rows_a
                if row["variant_id"] == variant and row["overall_accept"] == label
            )
            for label in ("PASS", "FAIL", "UNVERIFIED")
        }
        for variant in VARIANTS
    }
    validation = {
        "schema_version": M6_SCHEMA,
        "status": "PASS",
        "ocr_capture_consistency": "MATCHED_DECLARED_REAL",
        "ocr_source_binding": "SAME_REVIEW_SNAPSHOT",
        "ocr_runtime_attested": False,
        "real_ocr_quality_verified": False,
        "minimum_skus_required": 20,
        "expected_sku_count": len(SKUS),
        "expected_output_count": len(rows_a),
        "review_row_count": len(rows_a),
        "present_output_count": len(rows_a),
        "missing_output_count": 0,
        "manual_overall_counts": counts,
        "input_sha256": {
            "output_reviews": a_sha,
            "ocr_capture": _sha("ocr-capture"),
        },
    }
    report_path = tmp_path / "m6-validation.json"
    report_path.write_text(json.dumps(validation), encoding="utf-8")
    return report_path, a_path, b_path, rows_a, rows_b


def test_pairwise_report_counts_agreement_and_conflicts_without_adjudicating(tmp_path):
    report, reviewer_a, reviewer_b, _, _ = _bundle(tmp_path, conflict=True)

    api = _api()
    result = api.compare_review_files(report, reviewer_a, reviewer_b)

    assert result["status"] == "PAIRWISE_AGREEMENT_ONLY_NOT_ADJUDICATED"
    assert result["distinct_sku_count"] == 20
    assert result["review_row_count"] == 40
    assert result["minimum_sku_count_met"] is True
    assert result["requires_adjudication"] is True
    assert result["disagreement_output_count"] == 1
    assert result["by_field"]["price"]["exact_agreement_count"] == 39
    assert result["by_field"]["price"]["denominator"] == 40
    assert result["by_field"]["price"]["raw_agreement_fraction"] == 0.975
    assert result["by_field"]["price"]["determinate_decision_conflict_count"] == 1
    assert result["by_overall"]["exact_agreement_count"] == 39
    assert result["by_overall"]["cohen_kappa"] == 0.0
    assert result["reviewer_identity_verified"] is False
    assert result["reviewer_independence_verified"] is False
    assert result["quality_verified"] is False
    assert result["approved_for_publication"] is False
    assert result["model_calls"] == 0
    assert "sku_id" not in json.dumps(result)
    assert "reviewer_alias" not in json.dumps(result)


def test_perfect_constant_labels_report_observed_agreement_and_undefined_kappa(tmp_path):
    report, reviewer_a, reviewer_b, _, _ = _bundle(tmp_path)

    api = _api()
    result = api.compare_review_files(report, reviewer_a, reviewer_b)

    assert result["requires_adjudication"] is False
    assert result["disagreement_output_count"] == 0
    assert result["by_field"]["title"]["raw_agreement_fraction"] == 1.0
    assert result["by_field"]["title"]["cohen_kappa"] is None
    assert result["by_overall"]["cohen_kappa"] is None


def test_rejects_same_reviewer_alias(tmp_path):
    report, reviewer_a, reviewer_b, _, rows_b = _bundle(tmp_path)
    for row in rows_b:
        row["reviewer_alias"] = "reviewer-a"
    _write_reviews(reviewer_b, rows_b)

    api = _api()
    with pytest.raises(api.M6AgreementError, match="审核员代号必须不同"):
        api.compare_review_files(report, reviewer_a, reviewer_b)


def test_rejects_changed_artifact_binding_between_reviewers(tmp_path):
    report, reviewer_a, reviewer_b, _, rows_b = _bundle(tmp_path)
    rows_b[0]["output_image_sha256"] = "0" * 64
    _write_reviews(reviewer_b, rows_b)

    api = _api()
    with pytest.raises(api.M6AgreementError, match="不可变字段"):
        api.compare_review_files(report, reviewer_a, reviewer_b)


def test_rejects_missing_review_row_in_second_snapshot(tmp_path):
    report, reviewer_a, reviewer_b, _, rows_b = _bundle(tmp_path)
    _write_reviews(reviewer_b, rows_b[:-1])

    api = _api()
    with pytest.raises(api.M6AgreementError, match="SKU×版式集合"):
        api.compare_review_files(report, reviewer_a, reviewer_b)


def test_rejects_validation_report_not_bound_to_either_review_csv(tmp_path):
    report, reviewer_a, reviewer_b, _, _ = _bundle(tmp_path)
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["input_sha256"]["output_reviews"] = "0" * 64
    report.write_text(json.dumps(payload), encoding="utf-8")

    api = _api()
    with pytest.raises(api.M6AgreementError, match="M6 PASS 报告必须绑定"):
        api.compare_review_files(report, reviewer_a, reviewer_b)


def test_rejects_non_pass_m6_validation_report(tmp_path):
    report, reviewer_a, reviewer_b, _, _ = _bundle(tmp_path)
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["status"] = "BLOCKED"
    report.write_text(json.dumps(payload), encoding="utf-8")

    api = _api()
    with pytest.raises(api.M6AgreementError, match="M6 元数据证据必须先通过"):
        api.compare_review_files(report, reviewer_a, reviewer_b)


def test_rejects_invalid_reviewer_label(tmp_path):
    report, reviewer_a, reviewer_b, _, rows_b = _bundle(tmp_path)
    rows_b[0]["title"] = "MAYBE"
    _write_reviews(reviewer_b, rows_b)

    api = _api()
    with pytest.raises(api.M6AgreementError, match="标签"):
        api.compare_review_files(report, reviewer_a, reviewer_b)


def test_reports_applicability_agreement_separately_from_applicable_labels(tmp_path):
    report, reviewer_a, reviewer_b, _, rows_b = _bundle(tmp_path)
    rows_b[0]["original_price"] = "PASS"
    _write_reviews(reviewer_b, rows_b)

    api = _api()
    result = api.compare_review_files(report, reviewer_a, reviewer_b)

    metrics = result["by_field"]["original_price"]
    assert metrics["applicability_conflict_count"] == 1
    assert metrics["applicability"]["denominator"] == 40
    assert metrics["applicability"]["exact_agreement_count"] == 39
    assert metrics["applicability"]["raw_agreement_fraction"] == 0.975
    assert metrics["applicable_label_agreement"]["denominator"] == 0
    assert metrics["applicable_label_agreement"]["raw_agreement_fraction"] is None


def test_excludes_joint_na_from_applicable_labels_but_keeps_it_in_applicability(tmp_path):
    report, reviewer_a, reviewer_b, rows_a, rows_b = _bundle(tmp_path)
    rows_a[0]["original_price"] = "N/A"
    rows_b[0]["original_price"] = "N/A"
    rows_a[1]["original_price"] = "PASS"
    rows_b[1]["original_price"] = "PASS"
    rows_a[2]["original_price"] = "FAIL"
    rows_a[2]["overall_accept"] = "FAIL"
    rows_a[2]["overall_reason"] = "ORIGINAL_PRICE_MISMATCH"
    rows_b[2]["original_price"] = "PASS"
    a_sha = _write_reviews(reviewer_a, rows_a)
    _write_reviews(reviewer_b, rows_b)
    validation = json.loads(report.read_text(encoding="utf-8"))
    validation["input_sha256"]["output_reviews"] = a_sha
    verdicts = validation["manual_overall_counts"][rows_a[2]["variant_id"]]
    verdicts["PASS"] -= 1
    verdicts["FAIL"] += 1
    report.write_text(json.dumps(validation), encoding="utf-8")

    api = _api()
    result = api.compare_review_files(report, reviewer_a, reviewer_b)

    metrics = result["by_field"]["original_price"]
    assert metrics["applicability"]["denominator"] == 40
    assert metrics["applicability"]["exact_agreement_count"] == 40
    assert metrics["applicability"]["raw_agreement_fraction"] == 1.0
    assert metrics["applicable_label_agreement"]["denominator"] == 2
    assert metrics["applicable_label_agreement"]["exact_agreement_count"] == 1
    assert metrics["applicable_label_agreement"]["raw_agreement_fraction"] == 0.5
    assert metrics["applicable_label_agreement"]["confusion_matrix"]["FAIL"]["PASS"] == 1
