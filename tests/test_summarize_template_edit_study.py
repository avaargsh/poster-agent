"""Offline protocol tests; all task records are synthetic test fixtures."""

import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts.summarize_template_blind_review import derive_pack_id
from scripts.summarize_template_edit_study import (
    FIELDS,
    InvalidReview,
    prepare,
    read_tasks,
    report,
)


class TemplateEditStudyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = self.root / "key.json"
        payload = {
            "source_tree": "a" * 40,
            "pack_nonce": "b" * 32,
            "cases": [
                {
                    "case": case,
                    "source_case": f"fixture-{case}",
                    "layout": "fixture-square",
                    "images": {
                        "A": {"pipeline": a, "display_png": "c" * 64},
                        "B": {"pipeline": b, "display_png": "d" * 64},
                    },
                }
                for case, a, b in (
                    ("P01", "baseline", "candidate"),
                    ("P02", "candidate", "baseline"),
                )
            ],
        }
        self.pack_id = payload["pack_id"] = derive_pack_id(payload)
        self.key.write_text(json.dumps(payload))

    def rows(self, operator="op-1"):
        return [
            dict.fromkeys(FIELDS, "")
            | {
                "pack_id": self.pack_id,
                "operator_id": operator,
                "case_id": case,
                "side": side,
                "attempt_order": str(order),
                "outcome": "COMPLETED",
                "elapsed_ms": str(elapsed),
                "edit_actions": str(actions),
                "start_snapshot_sha256": "1" * 64,
                "final_png_sha256": "2" * 64,
                "task_trace_sha256": "3" * 64,
            }
            for case, side, order, elapsed, actions in (
                ("P01", "A", 1, 1200, 3),
                ("P01", "B", 2, 600, 1),
                ("P02", "A", 1, 800, 2),
                ("P02", "B", 2, 1000, 3),
            )
        ]

    def write(self, rows, name="tasks.csv", fields=FIELDS):
        path = self.root / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_blank_template_is_bound_and_does_not_reveal_mapping(self):
        path = self.root / "blank.csv"
        prepare(self.key, "operator-1", path)
        text = path.read_text()
        self.assertNotIn("candidate", text)
        self.assertNotIn("baseline", text)
        self.assertEqual(text.count(self.pack_id), 4)
        with self.assertRaises(InvalidReview):
            read_tasks(self.key, path)
        with self.assertRaises(FileExistsError):
            prepare(self.key, "operator-2", path)

    def test_paired_results_use_true_metrics_and_case_weighting(self):
        first = self.write(self.rows(), "first.csv")
        entries = self.rows("op-2")
        entries[0]["edit_actions"] = "5"
        entries[1]["edit_actions"] = "1"
        # The second operator fails on the candidate for case P02.
        entries[2].update(outcome="FAILED", final_png_sha256="")
        second = self.write(entries, "second.csv")
        output = self.root / "report.json"
        result = report(self.key, [first, second], output)
        self.assertEqual(result["operator_sheets"], 2)
        self.assertEqual(result["pairs"], 4)
        self.assertEqual(result["pair_outcomes"]["both_completed"], 3)
        self.assertEqual(result["pair_outcomes"]["baseline_only"], 1)
        self.assertEqual(result["pipelines"]["candidate"]["FAILED"], 1)
        self.assertEqual(result["attempted_effort"]["candidate"]["attempts"], 4)
        self.assertEqual(result["attempted_effort"]["candidate"]["elapsed_ms_sum"], 2800)
        self.assertEqual(result["paired_effort"]["edit_actions"]["comparable_pairs"], 3)
        # P01 mean -3, P02 mean -1, equal-case mean -2.
        self.assertEqual(result["paired_effort"]["edit_actions"]["case_weighted_delta"], -2.0)
        raw = output.read_text()
        self.assertNotIn("op-1", raw)
        self.assertNotIn("task_trace_sha256", raw)
        self.assertNotIn("3" * 64, raw)
        with self.assertRaises(FileExistsError):
            report(self.key, [first], output)
        self.assertEqual(output.read_text(), raw)

    def test_skip_remains_unmeasured(self):
        rows = self.rows()
        for row in rows:
            for field in FIELDS[4:]:
                row[field] = ""
            row["outcome"] = "SKIP"
        result = report(self.key, [self.write(rows)], self.root / "empty-results.json")
        self.assertEqual(result["pair_outcomes"]["neither_completed"], 2)
        self.assertEqual(result["attempted_effort"]["candidate"]["attempts"], 0)
        self.assertEqual(result["paired_effort"]["elapsed_ms"]["comparable_pairs"], 0)
        self.assertIsNone(result["paired_effort"]["elapsed_ms"]["case_weighted_delta"])

    def test_reject_wrong_pack_duplicate_missing_and_invalid_fields(self):
        mutations = [
            ("pack_id", "another-pack"),
            ("operator_id", "other-operator"),
            ("case_id", "missing-case"),
            ("side", "C"),
            ("attempt_order", "2"),
            ("outcome", ""),
            ("elapsed_ms", "0"),
            ("edit_actions", "-1"),
            ("start_snapshot_sha256", ""),
            ("final_png_sha256", ""),
            ("task_trace_sha256", ""),
            ("outcome", "SKIP"),
        ]
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                rows = self.rows()
                rows[0][field] = value
                with self.assertRaises(InvalidReview):
                    read_tasks(self.key, self.write(rows))
        for rows in (self.rows()[:-1], self.rows() + [self.rows()[0]]):
            with self.assertRaises(InvalidReview):
                read_tasks(self.key, self.write(rows))

    def test_single_attempt_must_be_first(self):
        rows = self.rows()
        for field in FIELDS[4:]:
            rows[0][field] = ""
        rows[0]["outcome"] = "SKIP"
        with self.assertRaises(InvalidReview):
            read_tasks(self.key, self.write(rows))
        rows[1]["attempt_order"] = "1"
        read_tasks(self.key, self.write(rows))

    def test_duplicate_operator_and_invalid_report_leave_no_output(self):
        first = self.write(self.rows(), "first.csv")
        second = self.write(self.rows(), "second.csv")
        output = self.root / "report.json"
        with self.assertRaises(InvalidReview):
            report(self.key, [first, second], output)
        self.assertFalse(output.exists())

    def test_cli_rejects_blank_then_reports_completed_fixture(self):
        blank, output = self.root / "blank.csv", self.root / "report.json"
        cmd = [sys.executable, "-m", "scripts.summarize_template_edit_study"]
        made = subprocess.run(
            [
                *cmd,
                "prepare",
                "--key",
                str(self.key),
                "--operator-id",
                "op-1",
                "--output",
                str(blank),
            ],
            capture_output=True,
            check=False,
        )
        self.assertEqual(made.returncode, 0, made.stderr)
        args = [
            *cmd,
            "report",
            "--key",
            str(self.key),
            "--tasks",
            str(blank),
            "--output",
            str(output),
        ]
        rejected = subprocess.run(args, capture_output=True, check=False)
        self.assertEqual(rejected.returncode, 2)
        self.assertFalse(output.exists())
        self.write(self.rows(), name="blank.csv")
        accepted = subprocess.run(args, capture_output=True, check=False)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(json.loads(output.read_text())["pairs"], 2)

    def test_unbound_key_refused(self):
        key = json.loads(self.key.read_text())
        for name in ("pack_id", "pack_nonce"):
            del key[name]
        self.key.write_text(json.dumps(key))
        output = self.root / "blank.csv"
        with self.assertRaises(InvalidReview):
            prepare(self.key, "op-1", output)
        self.assertFalse(output.exists())

    def test_report_file_mode_rejects_tampered_receipts(self):
        evidence = self.root / "receipts"
        rows = self.rows()
        for row in rows:
            task = evidence / row["operator_id"] / row["case_id"] / row["side"]
            task.mkdir(parents=True)
            for name, field in (
                ("start.json", "start_snapshot_sha256"),
                ("final.png", "final_png_sha256"),
            ):
                data = b"synthetic test fixture"
                (task / name).write_bytes(data)
                row[field] = hashlib.sha256(data).hexdigest()
            trace = {k: v for k, v in row.items() if k != "task_trace_sha256"}
            data = json.dumps({"schema_version": 1, "task": trace}).encode()
            (task / "trace.json").write_bytes(data)
            row["task_trace_sha256"] = hashlib.sha256(data).hexdigest()
        sheet = self.write(rows)
        plain = report(self.key, [sheet], self.root / "syntax.json")
        self.assertEqual(plain["receipt_verification"], "SYNTAX_ONLY")
        verified = report(self.key, [sheet], self.root / "verified.json", evidence_dir=evidence)
        self.assertEqual(verified["receipt_verification"], "FILE_BYTES_AND_TRACE_FIELDS")
        self.assertEqual(verified["verified_attempts"], 4)
        (evidence / "op-1" / "P01" / "A" / "final.png").write_bytes(b"tampered")
        rejected = self.root / "rejected.json"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            report(self.key, [sheet], rejected, evidence_dir=evidence)
        self.assertFalse(rejected.exists())


    def render_study(self):
        """Generate test PNGs and a committed key without running any actual editor."""
        payload = json.loads(self.key.read_text())
        evidence = self.root / "renders"
        rendered = {}
        for case in payload["cases"]:
            for side, color in (("A", "red"), ("B", "blue")):
                stream = io.BytesIO()
                Image.new("RGB", (8, 8), color).save(stream, format="PNG")
                rendered[(case["case"], side)] = stream.getvalue()
                case["images"][side]["display_png"] = hashlib.sha256(stream.getvalue()).hexdigest()
        self.pack_id = payload["pack_id"] = derive_pack_id(payload)
        self.key.write_text(json.dumps(payload))
        rows = self.rows()
        for row in rows:
            task = evidence / row["operator_id"] / row["case_id"] / row["side"]
            task.mkdir(parents=True)
            data = rendered[(row["case_id"], row["side"])]
            (task / "start.png").write_bytes(data)
            for name, field, raw in (
                ("start.json", "start_snapshot_sha256", b'{"fixture":true}'),
                ("final.png", "final_png_sha256", data),
            ):
                (task / name).write_bytes(raw)
                row[field] = hashlib.sha256(raw).hexdigest()
            trace = json.dumps(
                {
                    "schema_version": 1,
                    "task": {k: v for k, v in row.items() if k != "task_trace_sha256"},
                }
            ).encode()
            (task / "trace.json").write_bytes(trace)
            row["task_trace_sha256"] = hashlib.sha256(trace).hexdigest()
        return evidence, self.write(rows)

    def test_render_mode_reports_verified_attempts_without_private_details(self):
        evidence, sheet = self.render_study()
        output = self.root / "renders.json"
        result = report(
            self.key, [sheet], output, evidence_dir=evidence, require_render_receipts=True
        )
        self.assertEqual(result["receipt_verification"], "PACK_BOUND_PNG_BYTES_AND_TRACE_FIELDS")
        self.assertEqual(result["verified_attempts"], 4)
        self.assertNotIn("op-1", output.read_text())
        self.assertNotIn("display_png", output.read_text())

    def test_render_mode_rejects_cross_side_png_and_writes_nothing(self):
        evidence, sheet = self.render_study()
        pair = evidence / "op-1" / "P01"
        (pair / "A" / "start.png").write_bytes((pair / "B" / "start.png").read_bytes())
        output = self.root / "rejected.json"
        with self.assertRaisesRegex(ValueError, "digest mismatch: start.png"):
            report(self.key, [sheet], output, evidence_dir=evidence, require_render_receipts=True)
        self.assertFalse(output.exists())

    def test_render_mode_requires_evidence_dir_even_for_skip_sheet(self):
        rows = self.rows()
        for row in rows:
            for field in FIELDS[4:]:
                row[field] = ""
            row["outcome"] = "SKIP"
        sheet = self.write(rows)
        output = self.root / "missing.json"
        with self.assertRaisesRegex(InvalidReview, "requires --evidence-dir"):
            report(self.key, [sheet], output, require_render_receipts=True)
        self.assertFalse(output.exists())
        evidence = self.root / "receipts"
        evidence.mkdir()
        result = report(
            self.key, [sheet], output, evidence_dir=evidence, require_render_receipts=True
        )
        self.assertEqual(result["receipt_verification"], "NO_ATTEMPTS")
        self.assertEqual(result["verified_attempts"], 0)

    def test_render_mode_cli(self):
        evidence, sheet = self.render_study()
        output = self.root / "strict.json"
        cmd = [
            sys.executable,
            "-m",
            "scripts.summarize_template_edit_study",
            "report",
            "--key",
            str(self.key),
            "--tasks",
            str(sheet),
            "--output",
            str(output),
            "--require-render-receipts",
        ]
        rejected = subprocess.run(cmd, capture_output=True, check=False)
        self.assertEqual(rejected.returncode, 2, rejected.stderr)
        self.assertFalse(output.exists())
        accepted = subprocess.run(
            [*cmd, "--evidence-dir", str(evidence)], capture_output=True, check=False
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(
            json.loads(output.read_text())["receipt_verification"],
            "PACK_BOUND_PNG_BYTES_AND_TRACE_FIELDS",
        )


if __name__ == "__main__":
    unittest.main()
