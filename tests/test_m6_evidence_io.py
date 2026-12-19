"""M6 metadata size and integrity checks without the app runtime or models."""

import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.m6_evidence_io import (
    MAX_METADATA_BYTES,
    M6ValidationError,
    _read_csv,
    _read_json,
)


class EvidenceMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_csv_parses_and_hashes_same_utf8_bom_snapshot(self):
        path = self.root / "registry.csv"
        raw = b"\xef\xbb\xbfsku_id,category\r\nsku-01, home \r\n"
        path.write_bytes(raw)
        resolved, rows, digest = _read_csv(path, ("sku_id", "category"), "registry")
        self.assertEqual(resolved, path.resolve())
        self.assertEqual(rows, [{"sku_id": "sku-01", "category": "home"}])
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())

    def test_json_accepts_exact_limit_and_preserves_digest(self):
        path = self.root / "journal.json"
        raw = b'{"rows":{}}'.ljust(MAX_METADATA_BYTES, b" ")
        path.write_bytes(raw)
        _, value, digest = _read_json(path, "journal")
        self.assertEqual(value, {"rows": {}})
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())

    def test_csv_and_json_use_bounded_single_read_even_when_oversized(self):
        path = self.root / "oversized"
        path.touch()
        for reader in (_read_csv, _read_json):
            with self.subTest(reader=reader.__name__):
                stream = io.BytesIO(b"x" * (MAX_METADATA_BYTES + 128))
                with patch.object(stream, "read", wraps=stream.read) as read:
                    with patch.object(Path, "open", return_value=stream) as opened:
                        with self.assertRaisesRegex(M6ValidationError, "超过 2 MB"):
                            if reader is _read_csv:
                                reader(path, ("sku_id",), "fixture")
                            else:
                                reader(path, "fixture")
                        opened.assert_called_once_with("rb")
                        read.assert_called_once_with(MAX_METADATA_BYTES + 1)

    def test_empty_and_nonregular_metadata_are_rejected(self):
        empty = self.root / "empty"
        empty.touch()
        for path in (empty, self.root):
            with self.subTest(path=path):
                with self.assertRaises(M6ValidationError):
                    _read_csv(path, ("sku_id",), "registry")
                with self.assertRaises(M6ValidationError):
                    _read_json(path, "journal")

    def test_csv_rejects_ambiguous_or_invalid_rows(self):
        path = self.root / "registry.csv"
        for raw in (
            b"sku_id,sku_id\n1,2\n",
            b"sku_id\n",
            b"sku_id\n1,extra\n",
            b"sku_id\n\xff\n",
            b'sku_id\n"unterminated\n',
        ):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                with self.assertRaises(M6ValidationError):
                    _read_csv(path, ("sku_id",), "registry")

    def test_json_rejects_duplicate_keys_nonfinite_and_nonobject(self):
        path = self.root / "journal.json"
        for raw in (b'{"rows":{},"rows":[]}', b'{"cost":NaN}', b"[]", b"\xff"):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                with self.assertRaises(M6ValidationError):
                    _read_json(path, "journal")


if __name__ == "__main__":
    unittest.main()
