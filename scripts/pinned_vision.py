"""Read-only preflight for the optional fixed-revision vision Compose overlay."""

from __future__ import annotations

import argparse
import json
import os
import re

from scripts.data_backup import BackupError
from scripts.model_cache import VOLUME, check_cache
from scripts.volume_backup import docker

DEFAULT_MODEL = "Qwen/Qwen2.5-VL-7B-Instruct"


class PinnedVisionError(ValueError):
    pass


def validate_pin(model: str, revision: str) -> tuple[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", model):
        raise PinnedVisionError("expected namespace/model identifier")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise PinnedVisionError("revision must be a full lowercase commit SHA")
    return model, revision


def check_pin(
    model: str, revision: str, *, expected_manifest_sha256: str | None = None, run=docker
) -> dict:
    model, revision = validate_pin(model, revision)
    if expected_manifest_sha256 is not None and not re.fullmatch(
        r"[0-9a-f]{64}", expected_manifest_sha256
    ):
        raise PinnedVisionError("manifest SHA must be a full lowercase SHA256 digest")
    check_cache(run=run)
    args = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=0:0",
        "--entrypoint",
        "python",
        "--mount",
        f"type=volume,source={VOLUME},target=/cache,readonly,volume-nocopy",
        "poster-agent-poster",
        "-m",
        "scripts.model_snapshot",
        "/cache",
        model,
        revision,
    ]
    if expected_manifest_sha256 is not None:
        args.extend(["--expected-manifest-sha256", expected_manifest_sha256])
    raw = run(args)
    try:
        result = json.loads(raw)
        if (
            result["status"] != "SNAPSHOT_STRUCTURE_OK"
            or result["model"] != model
            or result["revision"] != revision
        ):
            raise PinnedVisionError("snapshot receipt does not match requested pin")
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise PinnedVisionError("invalid snapshot receipt") from exc
    if expected_manifest_sha256 is not None and (
        result.get("content_integrity_verified") is not True
        or result.get("manifest_sha256") != expected_manifest_sha256
    ):
        raise PinnedVisionError("snapshot manifest receipt is not verified")
    return {
        "status": "PINNED_VISION_PREFLIGHT_OK",
        "model": model,
        "revision": revision,
        "snapshot_structure_verified": True,
        "content_integrity_verified": expected_manifest_sha256 is not None,
        "manifest_sha256": expected_manifest_sha256,
        "model_load_verified": False,
        "network_isolation_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(
            json.dumps(
                check_pin(
                    os.getenv("VISION_MODEL") or DEFAULT_MODEL,
                    os.getenv("POSTER_VISION_REVISION", ""),
                    expected_manifest_sha256=os.getenv("POSTER_VISION_MANIFEST_SHA256"),
                )
            )
        )
        return 0
    except (BackupError, PinnedVisionError, OSError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
