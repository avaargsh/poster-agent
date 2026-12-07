"""Pure input identity contract tests; no real SKU or model execution."""

import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.m5g_input_identity import mismatched_inputs, read_manifest_snapshot


class ManifestSnapshotTests(unittest.TestCase):
    def test_digest_and_rows_come_from_one_open(self):
        first = b"\xef\xbb\xbfsku_id,product_image,title,price\r\nsku-1,a.png,A,99\r\n"
        second = b"sku_id,product_image,title,price\r\nsku-2,b.png,B,88\r\n"
        path = Mock(spec=Path)
        path.open.side_effect = [io.BytesIO(first), io.BytesIO(second)]
        raw, columns, rows = read_manifest_snapshot(path)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), hashlib.sha256(first).hexdigest())
        self.assertEqual(columns, ["sku_id", "product_image", "title", "price"])
        self.assertEqual(rows[0]["sku_id"], "sku-1")
        path.open.assert_called_once_with("rb")

    def test_empty_and_oversized_manifest_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.csv"
            for raw in (b"", b"sku_id\n" + b"a" * 32):
                path.write_bytes(raw)
                with patch("scripts.m5g_input_identity.MAX_MANIFEST_BYTES", 16):
                    with self.assertRaisesRegex(ValueError, "2 MiB"):
                        read_manifest_snapshot(path)

    def test_invalid_encoding_and_column_count_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.csv"
            for raw in (
                b"sku_id,title\nsku-1,\xff\n",
                b"sku_id,title\nsku-1\n",
                b"sku_id,title\nsku-1,A,extra\n",
                b'sku_id,title\nsku-1,"unterminated\n',
            ):
                with self.subTest(raw=raw):
                    path.write_bytes(raw)
                    with self.assertRaises(ValueError):
                        read_manifest_snapshot(path)


class SourceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.prepared = {
            "product_sha256": "a" * 64,
            "logo_sha256": "b" * 64,
            "cutout_sha256": "c" * 64,
            "request_sha256": "d" * 64,
            "idempotency_key": "relocated-local-path",
        }
        self.recorded = {
            "product_sha256": "a" * 64,
            "logo_sha256": "b" * 64,
            "product_cutout_sha256": "c" * 64,
            "request_sha256": "d" * 64,
            "idempotency_key": "original-local-path",
        }

    def test_matching_input_ignores_path_scoped_idempotency(self):
        self.assertEqual(mismatched_inputs(self.prepared, self.recorded), ())

    def test_each_drift_and_missing_required_digest_detected(self):
        for field in (
            "product_sha256",
            "logo_sha256",
            "product_cutout_sha256",
            "request_sha256",
        ):
            with self.subTest(field=field):
                changed = self.recorded | {field: "e" * 64}
                self.assertEqual(mismatched_inputs(self.prepared, changed), (field,))
                missing = {key: value for key, value in self.recorded.items() if key != field}
                self.assertEqual(mismatched_inputs(self.prepared, missing), (field,))

    def test_optional_absence_remains_compatible_but_unexpected_assets_block(self):
        prepared = self.prepared | {"logo_sha256": None, "cutout_sha256": None}
        recorded = {
            key: value
            for key, value in self.recorded.items()
            if key not in {"logo_sha256", "product_cutout_sha256"}
        }
        self.assertEqual(mismatched_inputs(prepared, recorded), ())
        self.assertEqual(
            mismatched_inputs(prepared, self.recorded),
            ("logo_sha256", "product_cutout_sha256"),
        )

    def test_simultaneous_product_and_request_drift_reported(self):
        changed = self.recorded | {"product_sha256": "e" * 64, "request_sha256": "f" * 64}
        self.assertEqual(
            mismatched_inputs(self.prepared, changed),
            ("product_sha256", "request_sha256"),
        )


if __name__ == "__main__":
    unittest.main()
