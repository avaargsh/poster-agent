"""Read-only inspection of the existing local model-cache volume."""

from __future__ import annotations

import argparse
import json

from scripts.data_backup import BackupError
from scripts.volume_backup import docker
from scripts.volume_restore import IMAGE

VOLUME = "poster-agent_model-cache"
_PROBE = """
import json
import os
stat = os.statvfs('/cache')
print(json.dumps({
    'total_bytes': stat.f_blocks * stat.f_frsize,
    'available_bytes': stat.f_bavail * stat.f_frsize,
}))
"""


def check_cache(*, minimum_free_bytes: int | None = None, run=docker) -> dict:
    """Observe filesystem headroom, not model weight size or download fit."""
    if minimum_free_bytes is not None and (
        type(minimum_free_bytes) is not int or minimum_free_bytes <= 0
    ):
        raise BackupError("minimum free bytes must be a positive integer")
    names = run(["docker", "volume", "ls", "--quiet"]).splitlines()
    if VOLUME not in names:
        raise BackupError("model cache volume does not exist; no volume created")
    try:
        info = json.loads(run(["docker", "volume", "inspect", VOLUME]))
        if (
            len(info) != 1
            or info[0]["Name"] != VOLUME
            or info[0]["Driver"] != "local"
            or info[0]["Scope"] != "local"
            or info[0]["Options"]
        ):
            raise BackupError("expected standard local model cache volume")
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise BackupError("invalid model cache volume inspection") from exc
    raw = run(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--user=0:0",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint",
            "python",
            "--mount",
            f"type=volume,source={VOLUME},target=/cache,readonly,volume-nocopy",
            IMAGE,
            "-c",
            _PROBE,
        ]
    )
    try:
        data = json.loads(raw)
        total = data["total_bytes"]
        available = data["available_bytes"]
        if type(total) is not int or type(available) is not int:
            raise ValueError
        if not 0 <= available <= total or total <= 0:
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise BackupError("invalid model cache filesystem probe") from exc
    if minimum_free_bytes is not None and available < minimum_free_bytes:
        raise BackupError("available cache filesystem bytes below configured minimum")
    return {
        "status": "MINIMUM_MET" if minimum_free_bytes is not None else "CACHE_INSPECTED",
        "volume": VOLUME,
        "total_bytes": total,
        "available_bytes": available,
        "minimum_free_bytes": minimum_free_bytes,
        "model_download_fit_verified": False,
        "disk_space_reserved": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-free-bytes", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(check_cache(minimum_free_bytes=args.min_free_bytes)))
        return 0
    except (BackupError, OSError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
