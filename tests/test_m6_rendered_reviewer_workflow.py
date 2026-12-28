"""Synthetic M6 workflow rehearsal; never claims real OCR or reviewer identity."""

from __future__ import annotations

import csv
import json

import pytest
from PIL import Image
from test_m6_cohort_validation import (
    NATIVE_MANIFEST_FIELDS,
    _bundle,
    _mock_ocr_evidence,
    _sha,
    _write_csv,
)

from scripts.prepare_m6_review import prepare_package
from scripts.summarize_m6_operator_quality import summarize_operator_quality
from scripts.validate_m6_cohort import REVIEW_FIELDS, validate_bundle


@pytest.fixture(scope="module")
def paired_reviews(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("synthetic-m6-joint")
    with pytest.MonkeyPatch.context() as monkeypatch:
        return _prepare_reviews(tmp_path, monkeypatch)


def _prepare_reviews(tmp_path, monkeypatch):
    cohort = _bundle(tmp_path, monkeypatch, count=20)
    # Replace flat native-image test doubles with the real production package,
    # preserving its exported PNG byte identities in native acceptance.
    package = tmp_path / "rendered-package"
    prepare_package(cohort["journal"], package, apply=True)
    generated_reviews = package / "m6_output_reviews.csv"
    with generated_reviews.open(encoding="utf-8", newline="") as handle:
        generated = list(csv.DictReader(handle))
    assert len(generated) == 40
    native_digests = {}
    for row in generated:
        image = package / row["output_image_path"]
        assert image.is_file() and _sha(image) == row["output_image_sha256"]
        if row["variant_id"] == "feed_4x5_native":
            assert row["source_square_image_sha256"] != row["output_image_sha256"]
            native_digests[row["sku_id"]] = row["output_image_sha256"]
        row["reviewed_at_utc"] = "2026-12-04T04:28:00Z"
        for field, value in row.items():
            if value == "UNVERIFIED":
                row[field] = "PASS"
        row["overall_reason"] = ""
    assert len(set(native_digests.values())) == 20
    for native in cohort["native_manifest_rows"]:
        native["native_image_sha256"] = native_digests[native["sku_id"]]
    _write_csv(cohort["native_manifest"], NATIVE_MANIFEST_FIELDS, cohort["native_manifest_rows"])
    cohort["readiness_data"]["native_trial_manifest_sha256"] = _sha(cohort["native_manifest"])
    cohort["readiness"].write_text(json.dumps(cohort["readiness_data"]), encoding="utf-8")
    cohort["review_rows"] = generated
    cohort["reviews"] = generated_reviews
    ocr_evidence, _ = _mock_ocr_evidence(cohort, tmp_path)
    # Reviewer sheets are beside the source sheet; the path binding stays identical.

    reports = {}

    def validate(reviews):
        return validate_bundle(
            cohort["manifest"],
            cohort["registry"],
            cohort["journal"],
            reviews,
            cohort["native_manifest"],
            cohort["readiness"],
            require_ocr_evidence=True,
            ocr_evidence=ocr_evidence,
            ocr_source_reviews=cohort["reviews"],
            min_skus=20,
        )

    reviews_a = package / "reviewer-a.csv"
    reviews_b = package / "reviewer-b.csv"
    for alias, path in (("fixture-a", reviews_a), ("fixture-b", reviews_b)):
        rows = [{**row, "reviewer_alias": alias} for row in cohort["review_rows"]]
        if alias == "fixture-b":
            rows[-1].update(price="FAIL", overall_accept="FAIL", overall_reason="fixture")
        _write_csv(path, REVIEW_FIELDS, rows)
        reports[alias] = validate(path)
        assert reports[alias]["status"] == "PASS", reports[alias]["errors"]
        summary = summarize_operator_quality(reports[alias], path)
        assert summary["overall"]["denominator"] == 40
        assert summary["overall"]["FAIL"] == (1 if alias == "fixture-b" else 0)
        assert summary["by_field"]["original_price"]["applicable_denominator"] == 0
        assert summary["by_field"]["original_price_position"]["applicable_denominator"] == 0
        assert summary["ocr_runtime_attested"] is False

    # Simulate a real stale/tampered PNG after both sheets were completed.
    native_row = next(row for row in reversed(generated) if row["variant_id"] == "feed_4x5_native")
    changed_image = package / native_row["output_image_path"]
    initial_png = changed_image.read_bytes()
    with Image.open(changed_image) as image:
        changed = image.convert("RGBA")
    pixel = changed.getpixel((0, 0))
    changed.putpixel((0, 0), (pixel[0] ^ 1, *pixel[1:]))
    changed.save(changed_image, format="PNG")
    for path in (reviews_a, reviews_b):
        blocked = validate(path)
        assert blocked["status"] == "BLOCKED"
        assert blocked["expected_output_count"] == 40
        assert any("output_image_sha256 与实际文件不一致" in err for err in blocked["errors"])
    changed_image.write_bytes(initial_png)
    return tmp_path, reviews_a, reviews_b, reports


def test_validation_and_summaries_share_the_same_frozen_applicability(paired_reviews):
    _, _, _, reports = paired_reviews
    assert all(report["present_output_count"] == 40 for report in reports.values())


def test_agreement_consumes_either_actual_validation_report(paired_reviews):
    from scripts.compare_m6_reviewers import compare_review_files

    tmp_path, reviews_a, reviews_b, reports = paired_reviews
    for alias in reports:
        report_path = tmp_path / f"{alias}-report.json"
        report_path.write_text(json.dumps(reports[alias]), encoding="utf-8")
        result = compare_review_files(report_path, reviews_a, reviews_b)
        assert result["review_row_count"] == 40
        assert result["disagreement_output_count"] == 1
        assert result["by_field"]["price"]["exact_agreement_count"] == 39
        assert result["requires_adjudication"] is True
        assert result["quality_verified"] is False
        serialized = json.dumps(result)
        assert all(label not in serialized for label in ("fixture-a", "fixture-b", "sku-20"))
        assert result["approved_for_publication"] is False
