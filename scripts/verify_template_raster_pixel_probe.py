"""Verify a hosted synthetic raster pixel-probe ZIP against the pinned replay manifest."""

import argparse
import hashlib
import io
import json
import re
import stat
import zipfile
from pathlib import Path

REFERENCE = "d1893d94cb8cabe69a95ebe6f4410f52345f17fa"
MANIFEST_SHA256 = "e94ece1c9f99b2b505123e410885cc70b875e80c90a0323daab06fb62196bff7"
MANIFEST = Path("docs/examples/template-replay-reference.synthetic.json")
SCOPE = "synthetic_fixed_svg_pixel_probe"
_MAX_BYTES = 64 * 1024


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("oversized evidence file")
    return raw


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json(raw: bytes):
    return json.loads(raw, object_pairs_hook=_unique)


def verify_archive(archive: Path, archive_sha256: str, manifest: Path = MANIFEST) -> dict:
    """Validate records, not actual PNG bytes or independent execution provenance."""
    try:
        historical_raw = _read(manifest)
        if _sha(historical_raw) != MANIFEST_SHA256:
            raise ValueError("pinned replay manifest digest mismatch")
        historical = _json(historical_raw)
        expected = {row["case_id"]: row for row in historical["cases"]}
        blob = _read(archive)
        if _sha(blob) != archive_sha256:
            raise ValueError("archive digest mismatch")
        with zipfile.ZipFile(io.BytesIO(blob)) as zipped:
            entries = zipped.infolist()
            if len(entries) != 1 or entries[0].filename != "probe.json":
                raise ValueError("expected exactly one probe.json archive member")
            entry = entries[0]
            if (
                entry.file_size > _MAX_BYTES
                or stat.S_ISLNK(entry.external_attr >> 16)
                or entry.flag_bits & 1
            ):
                raise ValueError("unsafe or oversized probe.json member")
            with zipped.open(entry) as stream:
                raw = stream.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                raise ValueError("oversized probe.json")
        probe = _json(raw)
        if (
            not isinstance(probe, dict)
            or set(probe) != {"scope", "schema", "source", "cases"}
            or probe["scope"] != SCOPE
            or type(probe["schema"]) is not int
            or probe["schema"] != 1
            or probe["source"] != REFERENCE
        ):
            raise ValueError("invalid probe identity or schema")
        cases = probe["cases"]
        if not isinstance(cases, dict) or cases.keys() != expected.keys():
            raise ValueError("case set differs from pinned six-template manifest")
        results = {}
        for case_id, record in sorted(cases.items()):
            ref = expected[case_id]
            baseline = ref["baseline"]
            if (
                not isinstance(record, dict)
                or set(record) != {"layout", "svg_sha256", "png_sha256", "size", "rgba_sha256"}
                or record["layout"] != ref["template"]
                or record["size"] != [baseline["width"], baseline["height"]]
                or any(type(n) is not int for n in record["size"])
            ):
                raise ValueError(f"{case_id}: unexpected layout, dimensions or record schema")
            for key in ("svg_sha256", "png_sha256", "rgba_sha256"):
                digest = record[key]
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ValueError(f"{case_id}: invalid {key}")
            historical_png = baseline["expected_png_sha256"]
            results[case_id] = {
                **record,
                "historical_png_sha256": historical_png,
                "historical_png_digest_matches": record["png_sha256"] == historical_png,
            }
    except (OSError, KeyError, TypeError, UnicodeError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError("invalid pixel probe evidence") from exc
    matches = sum(row["historical_png_digest_matches"] for row in results.values())
    return {
        "scope": SCOPE,
        "archive_sha256": archive_sha256,
        "probe_json_sha256": _sha(raw),
        "historical_reference": REFERENCE,
        "historical_manifest_sha256": MANIFEST_SHA256,
        "verified_case_records": len(results),
        "historical_png_digest_matches": matches,
        "historical_png_digest_mismatches": len(results) - matches,
        "raw_png_bytes_in_archive": False,
        "historical_rgba_digests_available": False,
        "historical_decoded_pixel_comparison_established": False,
        "execution_attestation": False,
        "cases": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args()
    try:
        report = verify_archive(args.archive, args.archive_sha256, args.manifest)
    except ValueError as exc:
        parser.exit(2, f"pixel probe verification rejected: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
