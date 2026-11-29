"""Offline SHA256 comparison against an independently retained local manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from scripts.model_snapshot import SnapshotError, inspect_snapshot

SCHEMA = "poster-model-manifest-v1"
MAX_MANIFEST_BYTES = 64 * 1024 * 1024


class ManifestError(ValueError):
    pass


def build_manifest(cache: Path, model: str, revision: str) -> dict:
    files = []

    def visit(name: str, resolved: Path, length: int) -> None:
        with resolved.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if resolved.stat().st_size != length:
            raise ManifestError("snapshot size changed during hashing")
        files.append({"path": name, "bytes": length, "sha256": digest})

    try:
        inspect_snapshot(cache, model, revision, visit=visit)
    except (SnapshotError, OSError) as exc:
        raise ManifestError("snapshot inspection failed") from exc
    return {
        "schema": SCHEMA,
        "model": model,
        "revision": revision,
        "files": sorted(files, key=lambda entry: entry["path"]),
    }


def verify_manifest(cache: Path, model: str, revision: str, expected: dict) -> dict:
    if (
        not isinstance(expected, dict)
        or expected.get("schema") != SCHEMA
        or expected.get("model") != model
        or expected.get("revision") != revision
    ):
        raise ManifestError("manifest identity mismatch")
    actual = build_manifest(cache, model, revision)
    # Exact comparison includes the entire logical file set, sizes and hashes.
    if actual != expected:
        raise ManifestError("snapshot manifest mismatch")
    return {
        "status": "MANIFEST_MATCH",
        "model": model,
        "revision": revision,
        "file_count": len(actual["files"]),
        "logical_bytes": sum(entry["bytes"] for entry in actual["files"]),
        "local_baseline_match": True,
        "remote_provenance_verified": False,
        "remote_completeness_verified": False,
        "model_load_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "verify"])
    parser.add_argument("cache", type=Path)
    parser.add_argument("model")
    parser.add_argument("revision")
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "build":
            if args.manifest is not None:
                parser.error("build writes to stdout; --manifest is only for verify")
            result = build_manifest(args.cache, args.model, args.revision)
        else:
            if args.manifest is None:
                parser.error("verify requires --manifest")
            with args.manifest.open("rb") as stream:
                raw = stream.read(MAX_MANIFEST_BYTES + 1)
            if len(raw) > MAX_MANIFEST_BYTES:
                raise ManifestError("manifest exceeds input limit")
            result = verify_manifest(args.cache, args.model, args.revision, json.loads(raw))
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except (ManifestError, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
