"""Formal preflight-to-M5g binding; synthetic assets and no model calls."""

import csv
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from scripts import real_sku_batch as batch
from scripts.m6_registry import REGISTRY_FIELDS
from scripts.preflight_m6_inputs import preflight_sources, verify_final_preflight

MANIFEST_FIELDS = ("sku_id", "product_image", "title", "price")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class FrozenPreflightBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = self.root / "manifest.csv"
        self.registry = self.root / "registry.csv"
        self.report = self.root / "preflight.json"
        self.output = self.root / "batch"
        self.store = self.root / "store"
        env = patch.dict(os.environ, {"POSTER_DATA_DIR": str(self.store)})
        env.start()
        self.addCleanup(env.stop)
        self.rows = []
        self.registry_rows = []
        for index in range(20):
            sku = f"fixture-{index:02d}"
            image = self.root / f"{sku}.png"
            Image.new("RGB", (128, 160), (index * 10, 70, 140)).save(image)
            self.rows.append(
                {"sku_id": sku, "product_image": image.name, "title": "测试商品", "price": "99"}
            )
            self.registry_rows.append(
                dict.fromkeys(REGISTRY_FIELDS, "")
                | {
                    "cohort_id": "fixture-cohort",
                    "sku_id": sku,
                    "product_category": f"fixture-{index % 2}",
                    "product_family_id": f"fixture-{index % 3}",
                    "variant_or_packaging_condition": "fixture",
                    "source_asset_authorization_status": "AUTHORIZED",
                    "authorization_evidence_ref": "test-only",
                    "logo_authorization_status": "NOT_APPLICABLE",
                    "source_image_sha256": sha(image),
                    "distinct_sku_verified": "YES",
                    "duplicate_source_image_reviewed": "YES",
                    "reviewer_alias": "test-only",
                }
            )
        write_csv(self.manifest, MANIFEST_FIELDS, self.rows)
        self.write_registry()
        self.frozen = preflight_sources(self.manifest, self.registry)
        self.assertEqual(self.frozen["status"], "READY_FOR_LOCAL_BATCH")
        self.report.write_text(json.dumps(self.frozen), encoding="utf-8")
        self.gate = {
            "report_sha256": sha(self.report),
            "registry_sha256": sha(self.registry),
            "m5g_request_set_sha256": self.frozen["m5g_request_set_sha256"],
        }

    def write_registry(self):
        write_csv(self.registry, REGISTRY_FIELDS, self.registry_rows)

    def run_gated(self, *, apply=False):
        return batch.run_batch(
            self.manifest,
            self.output,
            apply=apply,
            m6_registry=self.registry,
            m6_preflight_report=self.report,
        )

    def assert_blocked_without_app(self, pattern):
        with patch.object(batch, "TestClient") as client:
            with self.assertRaisesRegex(batch.BatchError, pattern):
                self.run_gated(apply=True)
            client.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.store.exists())

    def test_valid_frozen_report_binds_dry_run_without_generation(self):
        with (
            patch.object(batch, "TestClient") as client,
            patch.object(batch, "preflight", wraps=batch.preflight) as preflight,
        ):
            plan = self.run_gated()
            client.assert_not_called()
            preflight.assert_called_once_with(self.manifest)
        self.assertEqual(plan["m6_preflight"], self.gate)
        self.assertEqual(plan["total_skus"], 20)
        self.assertEqual(json.loads((self.output / "batch_preflight.json").read_text()), plan)
        self.assertFalse((self.output / "batch_import_results.json").exists())
        self.assertFalse(self.store.exists())

    def test_web_and_m6_preflight_both_required_when_supplied(self):
        digest, prepared = batch.preflight(self.manifest)
        frozen = {item["sku_id"]: item["request_sha256"] for item in prepared}
        kwargs = {
            "m6_registry": self.registry,
            "m6_preflight_report": self.report,
            "expected_manifest_sha256": digest,
            "expected_request_sha256": frozen,
        }
        with patch.object(batch, "TestClient") as client:
            for overrides in (
                {"expected_manifest_sha256": "0" * 64},
                {"expected_request_sha256": {}},
            ):
                with self.subTest(overrides=overrides):
                    with self.assertRaisesRegex(batch.BatchError, "预检摘要不一致"):
                        batch.run_batch(
                            self.manifest, self.output, apply=True, **(kwargs | overrides)
                        )
                    self.assertFalse(self.output.exists())
            original = self.report.read_bytes()
            self.report.write_text("{}", encoding="utf-8")
            with self.assertRaises(batch.BatchError):
                batch.run_batch(self.manifest, self.output, apply=True, **kwargs)
            self.assertFalse(self.output.exists())
            self.report.write_bytes(original)
            plan = batch.run_batch(self.manifest, self.output, **kwargs)
            self.assertEqual(plan["m6_preflight"], self.gate)
            self.assertEqual(plan["total_skus"], 20)
            client.assert_not_called()
        self.assertFalse(self.store.exists())

    def test_optional_gate_requires_both_arguments(self):
        for kwargs in (
            {"m6_registry": self.registry},
            {"m6_preflight_report": self.report},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaisesRegex(batch.BatchError, "必须同时提供"):
                    batch.run_batch(self.manifest, self.output, apply=True, **kwargs)
        self.assertFalse(self.output.exists())

    def test_ordinary_technical_plan_keeps_old_contract(self):
        plan = batch.run_batch(self.manifest, self.output)
        self.assertNotIn("m6_preflight", plan)

    def test_forged_report_cannot_change_evidence_flags(self):
        forged = self.frozen | {"authorization_attested": True}
        self.report.write_text(json.dumps(forged), encoding="utf-8")
        self.assert_blocked_without_app("前置报告与当前冻结输入不一致")

    def test_changed_registry_blocks_even_if_still_eligible(self):
        self.registry_rows[0]["notes"] = "changed after report"
        self.write_registry()
        self.assert_blocked_without_app("前置报告与当前冻结输入不一致")

    def test_revoked_operator_declaration_blocks_before_apply(self):
        self.registry_rows[0]["source_asset_authorization_status"] = "PENDING"
        self.write_registry()
        self.assert_blocked_without_app("当前 M6 输入未通过")

    def test_changed_image_and_updated_registry_cannot_reuse_old_report(self):
        image = self.root / self.rows[0]["product_image"]
        Image.new("RGB", (128, 160), (240, 70, 140)).save(image)
        self.registry_rows[0]["source_image_sha256"] = sha(image)
        self.write_registry()
        self.assert_blocked_without_app("前置报告与当前冻结输入不一致")

    def test_blocked_cohort_cannot_be_relabelled_ready(self):
        write_csv(self.manifest, MANIFEST_FIELDS, self.rows[:-1])
        write_csv(self.registry, REGISTRY_FIELDS, self.registry_rows[:-1])
        fabricated = preflight_sources(self.manifest, self.registry) | {
            "status": "READY_FOR_LOCAL_BATCH",
            "errors": [],
        }
        self.report.write_text(json.dumps(fabricated), encoding="utf-8")
        self.assert_blocked_without_app("当前 M6 输入未通过")

    def test_resume_persists_exact_receipt_and_rejects_downgrade(self):
        # Mock only the creation API/storage seam: this tests journal binding,
        # not actual poster generation, image quality, or API integration.
        with (
            patch.object(batch, "TestClient") as client,
            patch.object(batch.storage, "version_path", return_value=self.root / "fixture.png"),
        ):
            post = client.return_value.__enter__.return_value.post
            post.return_value.status_code = 201
            post.return_value.json.side_effect = [
                {"poster_id": f"fixture-poster-{i:02d}"} for i in range(20)
            ]
            result = self.run_gated(apply=True)
            self.assertEqual(post.call_count, 20)
            self.assertEqual(result["m6_preflight"], self.gate)
            journal = self.output / "batch_import_results.json"
            original = journal.read_bytes()
            self.assertEqual(json.loads(original)["m6_preflight"], self.gate)
            post.reset_mock()
            # Same report bytes permit idempotent resume without API calls.
            self.assertEqual(self.run_gated(apply=True)["created_or_reused"], 20)
            post.assert_not_called()
            self.assertEqual(journal.read_bytes(), original)
            with self.assertRaisesRegex(batch.BatchError, "前置报告绑定不一致"):
                batch.run_batch(self.manifest, self.output, apply=True)
            self.report.write_text(json.dumps(self.frozen, indent=2), encoding="utf-8")
            with self.assertRaisesRegex(batch.BatchError, "前置报告绑定不一致"):
                self.run_gated(apply=True)
            client.assert_called()
            post.assert_not_called()
            self.assertEqual(journal.read_bytes(), original)

    def test_existing_technical_journal_cannot_be_reclassified(self):
        self.output.mkdir()
        journal = self.output / "batch_import_results.json"
        journal.write_text(
            json.dumps(
                {
                    "schema_version": "m5g-1",
                    "mode": "apply",
                    "manifest_sha256": sha(self.manifest),
                    "rows": {},
                }
            ),
            encoding="utf-8",
        )
        original = journal.read_bytes()
        with patch.object(batch, "TestClient") as client:
            with self.assertRaisesRegex(batch.BatchError, "前置报告绑定不一致"):
                self.run_gated(apply=True)
            client.assert_not_called()
        self.assertEqual(journal.read_bytes(), original)

    def test_binding_is_published_before_first_creation_request(self):
        journal = self.output / "batch_import_results.json"
        with patch.object(batch, "TestClient") as client:
            post = client.return_value.__enter__.return_value.post

            def interrupted(*args, **kwargs):
                initial = json.loads(journal.read_text())
                self.assertEqual(initial["m6_preflight"], self.gate)
                self.assertEqual(initial["rows"], {})
                self.assertIs(initial["completed"], False)
                raise RuntimeError("synthetic interruption")

            post.side_effect = interrupted
            with self.assertRaisesRegex(RuntimeError, "synthetic interruption"):
                self.run_gated(apply=True)
            post.assert_called_once()
            initial = journal.read_bytes()
            client.reset_mock()
            with self.assertRaisesRegex(batch.BatchError, "前置报告绑定不一致"):
                batch.run_batch(self.manifest, self.output, apply=True)
            client.assert_not_called()
            self.assertEqual(journal.read_bytes(), initial)

    def verify_final(self, journal, *, original_registry=True, original_report=True, rows=None):
        manifest_sha, prepared = batch.preflight(self.manifest)
        if rows is None:
            rows = [
                row | {"cohort_id": "m6-journal-derived"} for row in reversed(self.registry_rows)
            ]
        return verify_final_preflight(
            journal,
            manifest_sha,
            prepared,
            rows,
            self.registry if original_registry else None,
            self.report if original_report else None,
        )

    def test_final_binding_matches_frozen_declarations_regardless_of_row_order(self):
        self.assertEqual(self.verify_final({"m6_preflight": self.gate}), self.gate)

    def test_final_binding_requires_both_original_files(self):
        for registry, report in ((False, True), (True, False), (False, False)):
            with self.subTest(registry=registry, report=report):
                with self.assertRaisesRegex(ValueError, "原登记表"):
                    self.verify_final(
                        {"m6_preflight": self.gate},
                        original_registry=registry,
                        original_report=report,
                    )

    def test_technical_final_validation_cannot_retroactively_bind(self):
        self.assertIsNone(self.verify_final({}, original_registry=False, original_report=False))
        with self.assertRaisesRegex(ValueError, "不可事后追认"):
            self.verify_final({})

    def test_final_binding_rejects_even_eligible_substituted_declarations(self):
        for field, value in (
            ("authorization_evidence_ref", "different-local-reference"),
            ("reviewer_alias", "different-reviewer"),
            ("product_family_id", "different-family"),
            ("notes", "changed note"),
        ):
            with self.subTest(field=field):
                rows = [row | {"cohort_id": "m6-journal-derived"} for row in self.registry_rows]
                rows[0][field] = value
                with self.assertRaisesRegex(ValueError, "除 cohort_id 外"):
                    self.verify_final({"m6_preflight": self.gate}, rows=rows)

    def test_final_binding_rejects_missing_or_duplicate_registry_rows(self):
        for rows in (self.registry_rows[:-1], self.registry_rows + self.registry_rows[:1]):
            with self.subTest(size=len(rows)):
                with self.assertRaisesRegex(ValueError, "除 cohort_id 外"):
                    self.verify_final({"m6_preflight": self.gate}, rows=rows)

    def test_final_binding_rejects_malformed_or_drifted_journal_receipt(self):
        for bad in (
            None,
            {},
            self.gate | {"report_sha256": "0" * 64},
            self.gate | {"registry_sha256": "0" * 64},
            self.gate | {"m5g_request_set_sha256": "0" * 64},
            self.gate | {"attested": True},
        ):
            with self.subTest(receipt=bad):
                with self.assertRaisesRegex(ValueError, "前置绑定摘要"):
                    self.verify_final({"m6_preflight": bad})

    def test_final_binding_rejects_reformatted_report(self):
        self.report.write_text(json.dumps(self.frozen, indent=2), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "前置绑定摘要"):
            self.verify_final({"m6_preflight": self.gate})


if __name__ == "__main__":
    unittest.main()
