"""Offline structural and optional content checks for fixed Hugging Face snapshots."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import stat
from pathlib import Path


class SnapshotError(RuntimeError):
    pass


def validate_model_identity(model: str, revision: str) -> tuple[str, str]:
    """Validate one unambiguous public repository identity before deriving cache paths."""
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", model)
        or "--" in model
        or ".." in model
        or any(len(part) > 96 or part.endswith((".", "-")) for part in model.split("/"))
    ):
        raise SnapshotError("invalid namespace/model identifier")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise SnapshotError("revision must be a full lowercase commit SHA")
    return model, revision


def inspect_snapshot(
    cache: Path,
    model: str,
    revision: str,
    *,
    include_manifest: bool = False,
    expected_manifest_sha256: str | None = None,
) -> dict:
    if expected_manifest_sha256 is not None and not re.fullmatch(
        r"[0-9a-f]{64}", expected_manifest_sha256
    ):
        raise SnapshotError("manifest SHA must be a full lowercase SHA256 digest")
    hash_contents = include_manifest or expected_manifest_sha256 is not None
    entries = []
    validate_model_identity(model, revision)
    try:
        root = cache.resolve(strict=True)
        repo = root / "hub" / ("models--" + model.replace("/", "--"))
        snapshot = repo / "snapshots" / revision
        blobs = repo / "blobs"
        for directory in (root / "hub", repo, repo / "snapshots", snapshot):
            if directory.is_symlink() or not directory.is_dir():
                raise SnapshotError("missing or invalid snapshot directory")
        if blobs.is_symlink() or (blobs.exists() and not blobs.is_dir()):
            raise SnapshotError("invalid blob directory")
        count = 0
        size = 0
        has_config = False
        has_weight = False

        def walk_error(error):
            raise error

        for parent, dirs, files in os.walk(snapshot, followlinks=False, onerror=walk_error):
            for name in dirs:
                if (Path(parent) / name).is_symlink():
                    raise SnapshotError("directory symlinks are not supported")
            for name in files:
                entry = Path(parent) / name
                resolved = entry.resolve(strict=True)
                if entry.is_symlink():
                    if not resolved.is_relative_to(blobs) or resolved.parent != blobs:
                        raise SnapshotError("snapshot link must target a repository blob")
                if not stat.S_ISREG(resolved.stat().st_mode):
                    raise SnapshotError("snapshot entry must resolve to a regular file")
                count += 1
                if count > 100000:
                    raise SnapshotError("snapshot file count exceeds inspection limit")
                length = resolved.stat().st_size
                size += length
                if hash_contents:
                    with resolved.open("rb") as stream:
                        before = os.fstat(stream.fileno())
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                        after = os.fstat(stream.fileno())
                    if (
                        before.st_size != length
                        or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns
                        or before.st_ctime_ns != after.st_ctime_ns
                    ):
                        raise SnapshotError("snapshot file changed during hashing")
                    entries.append(
                        {
                            "path": entry.relative_to(snapshot).as_posix(),
                            "size_bytes": length,
                            "sha256": digest,
                        }
                    )
                if entry.parent == snapshot and name in {"config.json", "model_index.json"}:
                    has_config = has_config or length > 0
                if name.endswith(".safetensors") and length > 0:
                    has_weight = True
        if not has_config:
            raise SnapshotError("missing nonempty root model config")
        if not has_weight:
            raise SnapshotError("missing nonempty safetensors weight")
        report = {
            "status": "SNAPSHOT_STRUCTURE_OK",
            "model": model,
            "revision": revision,
            "file_count": count,
            "logical_bytes": size,
            "content_integrity_verified": False,
            "snapshot_completeness_verified": False,
            "model_load_verified": False,
        }
        if hash_contents:
            manifest = {
                "schema": "poster-model-manifest-v1",
                "model": model,
                "revision": revision,
                "files": sorted(entries, key=lambda item: item["path"]),
            }
            canonical = json.dumps(
                manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode()
            digest = hashlib.sha256(canonical).hexdigest()
            if expected_manifest_sha256 is not None:
                if not hmac.compare_digest(digest, expected_manifest_sha256):
                    raise SnapshotError("manifest digest mismatch")
                report["content_integrity_verified"] = True
            report["manifest_sha256"] = digest
            if include_manifest:
                report["manifest"] = manifest
        return report
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, SnapshotError):
            raise
        raise SnapshotError("missing or invalid snapshot file") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("model")
    parser.add_argument("revision")
    parser.add_argument("--manifest", action="store_true")
    parser.add_argument("--expected-manifest-sha256")
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                inspect_snapshot(
                    args.cache,
                    args.model,
                    args.revision,
                    include_manifest=args.manifest,
                    expected_manifest_sha256=args.expected_manifest_sha256,
                )
            )
        )
        return 0
    except SnapshotError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
