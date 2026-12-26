import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from scripts.template_edit_receipts import verify_task_receipts


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.task = self.root / "op-1" / "P01" / "A"
        self.task.mkdir(parents=True)
        self.row = {
            "pack_id": "PRV2-fixture",
            "operator_id": "op-1",
            "case_id": "P01",
            "side": "A",
            "attempt_order": "1",
            "outcome": "COMPLETED",
            "elapsed_ms": "1200",
            "edit_actions": "3",
            "start_snapshot_sha256": self.put("start.json", b'{"fixture":true}'),
            "final_png_sha256": self.put("final.png", b"fixture PNG bytes"),
        }
        self.write_trace()

    def put(self, name, content):
        (self.task / name).write_bytes(content)
        return hashlib.sha256(content).hexdigest()

    def write_trace(self, task=None):
        fields = {k: v for k, v in self.row.items() if k != "task_trace_sha256"}
        raw = json.dumps({"schema_version": 1, "task": fields if task is None else task})
        self.row["task_trace_sha256"] = self.put("trace.json", raw.encode())

    def test_matching_files(self):
        verify_task_receipts(self.root, self.row)

    def test_changed_or_missing_files(self):
        (self.task / "start.json").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verify_task_receipts(self.root, self.row)
        (self.task / "start.json").unlink()
        with self.assertRaises(ValueError):
            verify_task_receipts(self.root, self.row)

    def test_trace_with_valid_hash_but_wrong_task(self):
        wrong = {k: v for k, v in self.row.items() if k != "task_trace_sha256"}
        wrong["side"] = "B"
        self.write_trace(wrong)
        with self.assertRaisesRegex(ValueError, "trace task mismatch"):
            verify_task_receipts(self.root, self.row)

    def test_failed_task_without_final_output(self):
        self.row.update(outcome="FAILED", final_png_sha256="")
        (self.task / "final.png").unlink()
        self.write_trace()
        verify_task_receipts(self.root, self.row)

    def test_traversal_and_symlinks_rejected(self):
        with self.assertRaises(ValueError):
            verify_task_receipts(self.root, self.row | {"operator_id": "../escape"})
        target = self.root / "external.json"
        (self.task / "start.json").rename(target)
        (self.task / "start.json").symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify_task_receipts(self.root, self.row)
        (self.task / "start.json").unlink()
        target.rename(self.task / "start.json")
        moved = self.root / "moved"
        self.task.rename(moved)
        self.task.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify_task_receipts(self.root, self.row)

    def test_duplicate_trace_fields_rejected(self):
        self.row["task_trace_sha256"] = self.put(
            "trace.json", b'{"schema_version":1,"schema_version":1,"task":{}}'
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            verify_task_receipts(self.root, self.row)

    def png(self, color, *, animated=False):
        stream = io.BytesIO()
        image = Image.new("RGB", (8, 8), color)
        if animated:
            image.save(
                stream, format="PNG", save_all=True, append_images=[Image.new("RGB", (8, 8))]
            )
        else:
            image.save(stream, format="PNG")
        return stream.getvalue()

    def render_receipts(self):
        start = self.put("start.png", self.png("red"))
        self.row["final_png_sha256"] = self.put("final.png", self.png("blue"))
        self.write_trace()
        return start

    def test_strict_render_receipts_accept_real_static_pngs(self):
        start = self.render_receipts()
        verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)

    def test_strict_start_must_match_committed_side(self):
        start = self.render_receipts()
        self.put("start.png", self.png("green"))
        with self.assertRaisesRegex(ValueError, "digest mismatch: start.png"):
            verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)

    def test_strict_requires_start_png(self):
        start = self.render_receipts()
        (self.task / "start.png").unlink()
        with self.assertRaisesRegex(ValueError, "missing regular receipt: start.png"):
            verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)

    def test_strict_rejects_invalid_png_even_with_correct_digest(self):
        start = self.render_receipts()
        invalid = self.put("start.png", b"not a PNG")
        with self.assertRaisesRegex(ValueError, "invalid PNG receipt: start.png"):
            verify_task_receipts(self.root, self.row, expected_start_png_sha256=invalid)
        self.put("start.png", self.png("red"))
        self.row["final_png_sha256"] = self.put("final.png", b"not a PNG")
        self.write_trace()
        # The old file-only mode intentionally makes no decoding claim.
        verify_task_receipts(self.root, self.row)
        with self.assertRaisesRegex(ValueError, "invalid PNG receipt: final.png"):
            verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)

    def test_strict_rejects_truncated_png(self):
        start = self.render_receipts()
        self.row["final_png_sha256"] = self.put("final.png", self.png("blue")[:45])
        self.write_trace()
        with self.assertRaisesRegex(ValueError, "invalid PNG receipt: final.png"):
            verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)

    def test_strict_refuses_animated_or_oversized_png(self):
        start = self.render_receipts()
        with patch("scripts.template_edit_receipts.MAX_PNG_PIXELS", 63):
            with self.assertRaisesRegex(ValueError, "oversized or animated PNG"):
                verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)
        self.row["final_png_sha256"] = self.put("final.png", self.png("blue", animated=True))
        self.write_trace()
        with self.assertRaisesRegex(ValueError, "oversized or animated PNG"):
            verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)

    def test_strict_failed_task_without_final_is_still_eligible(self):
        start = self.render_receipts()
        self.row.update(outcome="FAILED", final_png_sha256="")
        (self.task / "final.png").unlink()
        self.write_trace()
        verify_task_receipts(self.root, self.row, expected_start_png_sha256=start)
