"""Pre-run/final M6 registry policies, all synthetic input records."""

import unittest

from scripts.m6_registry import REGISTRY_FIELDS, inspect_registry, request_set_sha256


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.prepared = {
            "sku-1": {"logo_sha256": None, "request_sha256": "c" * 64},
            "sku-2": {"logo_sha256": "d" * 64, "request_sha256": "e" * 64},
        }
        self.hashes = {"sku-1": "a" * 64, "sku-2": "b" * 64}
        self.rows = [
            dict.fromkeys(REGISTRY_FIELDS, "")
            | {
                "cohort_id": "private-pending",
                "sku_id": sku,
                "product_category": category,
                "product_family_id": f"fixture-{sku}",
                "variant_or_packaging_condition": "fixture",
                "source_asset_authorization_status": "AUTHORIZED",
                "authorization_evidence_ref": "fixture-only",
                "logo_authorization_status": logo,
                "source_image_sha256": self.hashes[sku],
                "distinct_sku_verified": "YES",
                "duplicate_source_image_reviewed": "YES",
                "reviewer_alias": "fixture-reviewer",
            }
            for sku, category, logo in (
                ("sku-1", "home", "NOT_APPLICABLE"),
                ("sku-2", "care", "AUTHORIZED"),
            )
        ]

    def inspect(self, **kwargs):
        return inspect_registry(self.rows, self.prepared, self.hashes, **kwargs)

    def test_pre_run_accepts_provisional_cohort_and_valid_declarations(self):
        cohort, errors, warnings = self.inspect()
        self.assertEqual(cohort, "private-pending")
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_final_gate_requires_journal_derived_id(self):
        _, errors, _ = self.inspect(expected_cohort_id="m6-" + "a" * 12)
        self.assertTrue(any("journal SHA-256" in error for error in errors))
        for row in self.rows:
            row["cohort_id"] = "m6-" + "a" * 12
        self.assertEqual(self.inspect(expected_cohort_id="m6-" + "a" * 12)[1], [])

    def test_unauthorized_source_or_logo_blocks(self):
        self.rows[0]["source_asset_authorization_status"] = "PENDING"
        self.rows[1]["logo_authorization_status"] = "NOT_APPLICABLE"
        _, errors, _ = self.inspect()
        self.assertTrue(any("素材授权状态不是 AUTHORIZED" in error for error in errors))
        self.assertTrue(any("使用了 Logo" in error for error in errors))

    def test_untested_independence_and_empty_evidence_block(self):
        self.rows[0]["distinct_sku_verified"] = "NO"
        self.rows[0]["duplicate_source_image_reviewed"] = "NO"
        self.rows[1]["authorization_evidence_ref"] = ""
        self.rows[1]["reviewer_alias"] = ""
        _, errors, _ = self.inspect()
        for label in (
            "distinct_sku_verified",
            "duplicate_source_image_reviewed",
            "授权证据引用",
            "reviewer_alias",
        ):
            self.assertTrue(any(label in e for e in errors))

    def test_wrong_hash_and_wrong_sku_coverage_block(self):
        self.rows[0]["source_image_sha256"] = "f" * 64
        self.rows[1]["sku_id"] = "outside"
        _, errors, _ = self.inspect(source_label="当前 M5g 输入")
        self.assertTrue(any("当前 M5g 输入" in error for error in errors))
        self.assertTrue(any("之外的 SKU" in error for error in errors))
        self.assertTrue(any("集合必须" in error for error in errors))

    def test_duplicate_registry_rows_and_cohort_ids_block(self):
        self.rows.append(self.rows[0] | {"cohort_id": "other"})
        _, errors, _ = self.inspect()
        self.assertTrue(any("sku_id 重复" in error for error in errors))
        self.assertTrue(any("非空 cohort_id" in error for error in errors))
        self.assertTrue(any("恰好每个 SKU 一行" in error for error in errors))

    def test_reviewed_repeated_source_remains_warning_not_hidden(self):
        self.hashes["sku-2"] = self.hashes["sku-1"]
        self.rows[1]["source_image_sha256"] = self.hashes["sku-1"]
        self.rows[1]["product_category"] = self.rows[0]["product_category"]
        _, errors, warnings = self.inspect()
        self.assertEqual(errors, [])
        self.assertTrue(any("重复源图" in warning for warning in warnings))
        self.assertTrue(any("一种商品类别" in warning for warning in warnings))

    def test_request_set_commitment_is_order_independent_and_detects_drift(self):
        before = request_set_sha256(self.prepared)
        self.assertEqual(before, request_set_sha256(dict(reversed(self.prepared.items()))))
        self.prepared["sku-2"]["request_sha256"] = "f" * 64
        self.assertNotEqual(before, request_set_sha256(self.prepared))


if __name__ == "__main__":
    unittest.main()
