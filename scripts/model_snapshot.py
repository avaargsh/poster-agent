"""Offline structural checks for fixed Hugging Face cache snapshots."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
from pathlib import Path


class SnapshotError(RuntimeError):
    pass


def inspect_snapshot(cache: Path, model: str, revision: str, *, visit=None) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", model):
        raise SnapshotError("expected namespace/model identifier")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise SnapshotError("revision must be a full lowercase commit SHA")
    try:
        root = cache.resolve(strict=True)
        repo = root / "hub" / ("models--" + model.replace("/", "--"))
        snapshot = repo / "snapshots" / revision
        blobs = repo / "blobs"
        for directory in (root / "hub", repo, repo / "snapshots", snapshot):
            if directory.is_symlink() or not directory.is_dir():
                raise SnapshotError("missing or invalid snapshot directory")
        if blobs.exists() and (blobs.is_symlink() or not blobs.is_dir()):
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
                if visit is not None:
                    visit(entry.relative_to(snapshot).as_posix(), resolved, length)
                if entry.parent == snapshot and name in {"config.json", "model_index.json"}:
                    has_config = has_config or length > 0
                if name.endswith(".safetensors") and length > 0:
                    has_weight = True
        if not has_config:
            raise SnapshotError("missing nonempty root model config")
        if not has_weight:
            raise SnapshotError("missing nonempty safetensors weight")
        return {
            "status": "SNAPSHOT_STRUCTURE_OK",
            "model": model,
            "revision": revision,
            "file_count": count,
            "logical_bytes": size,
            "content_integrity_verified": False,
            "snapshot_completeness_verified": False,
            "model_load_verified": False,
        }
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, SnapshotError):
            raise
        raise SnapshotError("missing or invalid snapshot file") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("model")
    parser.add_argument("revision")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_snapshot(args.cache, args.model, args.revision)))
        return 0
    except SnapshotError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
