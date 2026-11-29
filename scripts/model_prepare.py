"""Explicit CPU-side preparation of a public, fixed-revision HF model cache."""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

from scripts.model_snapshot import SnapshotError, inspect_snapshot


class PrepareError(RuntimeError):
    pass


def prepare_model(
    cache: Path,
    model: str,
    revision: str,
    *,
    min_free_bytes: int,
    download=None,
) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", model):
        raise PrepareError("expected namespace/model identifier")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise PrepareError("revision must be a full lowercase commit SHA")
    if type(min_free_bytes) is not int or min_free_bytes <= 0:
        raise PrepareError("minimum free bytes must be a positive integer")
    try:
        root = cache.resolve(strict=True)
        hub = root / "hub"
        repo = hub / ("models--" + model.replace("/", "--"))
        if not root.is_dir():
            raise PrepareError("cache must be an existing directory")
        for directory in (hub, repo, repo / "blobs", repo / "snapshots"):
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise PrepareError("invalid cache directory")
        disk = shutil.disk_usage(root)
        if disk.free < min_free_bytes:
            raise PrepareError("available cache bytes below configured free-space floor")
    except OSError as exc:
        raise PrepareError("cache directory unavailable") from exc

    if download is None:
        try:
            from huggingface_hub import snapshot_download
        except ImportError as exc:
            raise PrepareError(
                "install the optional Hugging Face Hub preparation dependency"
            ) from exc
        download = snapshot_download

    expected = repo / "snapshots" / revision
    try:
        returned = download(
            repo_id=model,
            revision=revision,
            cache_dir=str(hub),
            endpoint="https://huggingface.co",
            token=False,
            max_workers=2,
        )
    except Exception as exc:
        raise PrepareError("model download failed; inspect cache before retrying") from exc
    try:
        if Path(returned).absolute() != expected:
            raise PrepareError("unexpected snapshot path returned")
        result = inspect_snapshot(root, model, revision)
    except (SnapshotError, OSError, TypeError) as exc:
        raise PrepareError("downloaded snapshot failed structural inspection") from exc
    return {
        **result,
        "minimum_free_bytes": min_free_bytes,
        "observed_free_bytes_before_download": disk.free,
        "remote_manifest_verified": False,
        "disk_space_reserved": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("model")
    parser.add_argument("revision")
    parser.add_argument("--min-free-bytes", required=True, type=int)
    parser.add_argument("--confirm-download", action="store_true")
    args = parser.parse_args()
    if not args.confirm_download:
        parser.error("explicit --confirm-download required before accessing the network")
    try:
        result = prepare_model(
            args.cache, args.model, args.revision, min_free_bytes=args.min_free_bytes
        )
        print(json.dumps(result))
        return 0
    except PrepareError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
