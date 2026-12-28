"""Synthetic metadata only: no images, OCR, user data or model execution."""

import csv
import hashlib
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from scripts.summarize_m6_operator_quality import OperatorQualityError, summarize_operator_quality
from scripts.validate_m6_cohort import FIELD_LABELS, REVIEW_FIELDS, VARIANTS


class OperatorSummaryBindingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.reviews = Path(temp.name) / "private-reviewed.csv"
        self.report = self.fixture(count=20)

    def fixture(self, *, count):
        rows = [
            dict.fromkeys(REVIEW_FIELDS, "")
            | dict.fromkeys(FIELD_LABELS, "PASS")
            | {
                "sku_id": f"private-fixture-{index:02d}",
                "variant_id": variant,
                "overall_accept": "PASS",
                "reviewer_alias": "private-operator",
            }
            for index in range(count)
            for variant in VARIANTS
        ]
        with self.reviews.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return {
            "schema_version": "m6-validation-1",
            "status": "PASS",
            "ocr_capture_consistency": "MATCHED_DECLARED_REAL",
            "ocr_source_binding": "SAME_REVIEW_SNAPSHOT",
            "ocr_runtime_attested": False,
            "real_ocr_quality_verified": False,
            "expected_sku_count": count,
            "expected_output_count": len(rows),
            "review_row_count": len(rows),
            "present_output_count": len(rows),
            "missing_output_count": 0,
            "manual_overall_counts": {
                variant: {"PASS": count, "FAIL": 0, "UNVERIFIED": 0} for variant in VARIANTS
            },
            "m5g_input_identity": "MATCHED",
            "matched_m5g_input_count": count,
            "m5g_request_set_sha256": "3" * 64,
            "m6_preflight_binding": "MATCHED_FROZEN_INPUTS",
            "input_sha256": {
                "output_reviews": hashlib.sha256(self.reviews.read_bytes()).hexdigest(),
                "ocr_capture": "a" * 64,
                "m6_preflight_registry": "1" * 64,
                "m6_input_preflight": "2" * 64,
            },
        }

    def technical_report(self):
        report = deepcopy(self.report)
        report["m6_preflight_binding"] = "NOT_RECORDED"
        del report["input_sha256"]["m6_preflight_registry"]
        del report["input_sha256"]["m6_input_preflight"]
        return report

    def test_formal_binding_and_three_digests_survive_anonymization(self):
        summary = summarize_operator_quality(self.report, self.reviews)
        self.assertEqual(summary["m6_preflight_binding"], "MATCHED_FROZEN_INPUTS")
        self.assertEqual(summary["sku_count"], 20)
        self.assertEqual(summary["overall"]["denominator"], 40)
        for field, digest in (
            ("m6_preflight_registry", "1" * 64),
            ("m6_input_preflight", "2" * 64),
            ("m5g_request_set", "3" * 64),
        ):
            self.assertEqual(summary["input_sha256"][field], digest)
        self.assertFalse(summary["first_pass_quality_measured"])
        self.assertFalse(summary["human_correction_effort_measured"])
        self.assertFalse(summary["source_authorizations_verified"])
        self.assertFalse(summary["approved_for_publication"])
        self.assertFalse(summary["ocr_runtime_attested"])
        self.assertNotIn("private-", json.dumps(summary))

    def test_technical_and_legacy_reports_remain_explicitly_unbound(self):
        report = self.technical_report()
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    del report["m6_preflight_binding"]
                summary = summarize_operator_quality(report, self.reviews)
                self.assertEqual(summary["m6_preflight_binding"], "NOT_RECORDED")
                self.assertNotIn("m6_preflight_registry", summary["input_sha256"])
                self.assertNotIn("m5g_request_set", summary["input_sha256"])
                self.assertFalse(summary["human_correction_effort_measured"])

    def test_invalid_binding_state_cannot_be_hidden_by_pass(self):
        for value in ("BLOCKED", "UNKNOWN", None, True, []):
            with self.subTest(value=value):
                report = self.technical_report() | {"m6_preflight_binding": value}
                with self.assertRaisesRegex(OperatorQualityError, "前置绑定状态"):
                    summarize_operator_quality(report, self.reviews)

    def test_unbound_report_cannot_export_orphan_formal_digest(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                report = deepcopy(self.report)
                report["m6_preflight_binding"] = "NOT_RECORDED"
                if legacy:
                    del report["m6_preflight_binding"]
                with self.assertRaisesRegex(OperatorQualityError, "前置绑定状态"):
                    summarize_operator_quality(report, self.reviews)

    def test_formal_report_requires_all_three_valid_digests(self):
        for field in ("m6_preflight_registry", "m6_input_preflight", "m5g_request_set_sha256"):
            for invalid in (None, "f" * 63, True, "G" * 64):
                with self.subTest(field=field, invalid=invalid):
                    report = deepcopy(self.report)
                    location = (
                        report if field == "m5g_request_set_sha256" else report["input_sha256"]
                    )
                    if invalid is None:
                        del location[field]
                    else:
                        location[field] = invalid
                    with self.assertRaisesRegex(OperatorQualityError, "摘要或 SKU 覆盖"):
                        summarize_operator_quality(report, self.reviews)

    def test_formal_report_requires_full_m5g_input_coverage(self):
        for field, value in (
            ("m5g_input_identity", "BLOCKED"),
            ("matched_m5g_input_count", 19),
        ):
            with self.subTest(field=field):
                with self.assertRaisesRegex(OperatorQualityError, "摘要或 SKU 覆盖"):
                    summarize_operator_quality(self.report | {field: value}, self.reviews)

    def test_formal_binding_requires_minimum_cohort_size(self):
        report = self.fixture(count=19)
        with self.assertRaisesRegex(OperatorQualityError, "摘要或 SKU 覆盖"):
            summarize_operator_quality(report, self.reviews)


if __name__ == "__main__":
    unittest.main()
