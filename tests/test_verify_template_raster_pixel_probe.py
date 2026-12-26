"""Exercise the independent ZIP verifier without invoking a renderer."""

import hashlib
import json
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

from scripts.verify_template_raster_pixel_probe import (
    MANIFEST,
    REFERENCE,
    SCOPE,
    verify_archive,
)


class TestPixelProbeArchive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.archive = Path(self.temp.name) / "probe.zip"
        historical = json.loads(MANIFEST.read_text())
        self.probe = {
            "scope": SCOPE,
            "schema": 1,
            "source": REFERENCE,
            "cases": {
                row["case_id"]: {
                    "layout": row["template"],
                    "svg_sha256": "a" * 64,
                    "png_sha256": row["baseline"]["expected_png_sha256"],
                    "rgba_sha256": "b" * 64,
                    "size": [row["baseline"]["width"], row["baseline"]["height"]],
                }
                for row in historical["cases"]
            },
        }

    def write_archive(self, raw=None, extra=None):
        with zipfile.ZipFile(self.archive, "w") as zipped:
            zipped.writestr("probe.json", raw or json.dumps(self.probe))
            if extra is not None:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    zipped.writestr(extra, "{}")
        return hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def verify(self):
        return verify_archive(self.archive, self.write_archive())

    def test_all_six_recorded_png_digests_match(self):
        report = self.verify()
        self.assertEqual(report["verified_case_records"], 6)
        self.assertEqual(report["historical_png_digest_matches"], 6)
        self.assertFalse(report["raw_png_bytes_in_archive"])
        self.assertFalse(report["historical_decoded_pixel_comparison_established"])
        self.assertFalse(report["execution_attestation"])

    def test_byte_digest_difference_is_diagnostic_not_pixel_verdict(self):
        self.probe["cases"]["brief-01-A"]["png_sha256"] = "c" * 64
        report = self.verify()
        self.assertEqual(report["historical_png_digest_mismatches"], 1)
        self.assertFalse(report["cases"]["brief-01-A"]["historical_png_digest_matches"])
        self.assertFalse(report["historical_decoded_pixel_comparison_established"])

    def test_archive_sha_mismatch(self):
        self.write_archive()
        with self.assertRaisesRegex(ValueError, "archive digest mismatch"):
            verify_archive(self.archive, "0" * 64)

    def test_manifest_sha_mismatch(self):
        manifest = Path(self.temp.name) / "manifest.json"
        manifest.write_text("{}")
        with self.assertRaisesRegex(ValueError, "manifest digest mismatch"):
            verify_archive(self.archive, self.write_archive(), manifest)

    def test_extra_or_duplicate_archive_entries(self):
        for extra in ("../probe.json", "probe.json", "extra.json"):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "exactly one"):
                verify_archive(self.archive, self.write_archive(extra=extra))

    def test_duplicate_json_key(self):
        raw = json.dumps(self.probe).replace('"schema": 1', '"schema": 2, "schema": 1')
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            verify_archive(self.archive, self.write_archive(raw=raw))

    def test_wrong_source(self):
        self.probe["source"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "identity or schema"):
            self.verify()

    def test_boolean_schema(self):
        self.probe["schema"] = True
        with self.assertRaisesRegex(ValueError, "identity or schema"):
            self.verify()

    def test_wrong_case_set_even_with_six_rows(self):
        rows = self.probe["cases"]
        rows["unrelated-case"] = rows.pop("brief-01-A")
        with self.assertRaisesRegex(ValueError, "case set"):
            self.verify()

    def test_wrong_layout_or_dimensions(self):
        record = self.probe["cases"]["brief-01-A"]
        for key, value in (("layout", "other"), ("size", [1080, 1350]), ("size", [1024.0, 1024])):
            with self.subTest(key=key, value=value):
                original = record[key]
                record[key] = value
                with self.assertRaisesRegex(ValueError, "layout, dimensions"):
                    self.verify()
                record[key] = original

    def test_invalid_digest(self):
        self.probe["cases"]["brief-01-A"]["rgba_sha256"] = "not-a-hash"
        with self.assertRaisesRegex(ValueError, "invalid rgba_sha256"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
