"""Restore an archive to a new isolated Docker volume, never the live volume."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import uuid
from pathlib import Path

from scripts.data_backup import BackupError, restore_backup
from scripts.volume_backup import docker

IMAGE = "poster-agent-poster"
LABEL = "poster.recovery.operation"
_COPY = """
import os
import shutil
from pathlib import Path

source = Path('/restore-source')
target = Path('/restore-target')
if any(target.iterdir()):
    raise RuntimeError('recovery volume must be empty')
shutil.copytree(source, target, dirs_exist_ok=True)
for path in [*target.rglob('*'), target]:
    os.chown(path, 10001, 10001)
    os.chmod(path, 0o700 if path.is_dir() else 0o600)
"""


def restore_volume(archive: Path, volume: str, sha256: str, *, run=docker) -> dict:
    """Validate archive first; stage data in a new volume without starting the app."""
    if not re.fullmatch(r"poster-recovery-[a-z0-9][a-z0-9-]{0,47}", volume):
        raise BackupError("volume name must use the poster-recovery- prefix")
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise BackupError("trusted lowercase SHA-256 is required")
    with tempfile.TemporaryDirectory(prefix="poster-volume-restore-") as directory:
        source = Path(directory) / "data"
        receipt = restore_backup(archive, source, expected_sha256=sha256)
        if "," in str(source):
            raise BackupError("temporary directory path cannot contain a comma")
        if volume in run(["docker", "volume", "ls", "--quiet"]).splitlines():
            raise BackupError("recovery volume already exists")
        token = uuid.uuid4().hex
        try:
            created = run(["docker", "volume", "create", "--label", f"{LABEL}={token}", volume])
            if created.strip() != volume:
                raise BackupError("unexpected recovery volume identity")
            owner = run(
                [
                    "docker",
                    "volume",
                    "inspect",
                    "--format",
                    '{{index .Labels "poster.recovery.operation"}}',
                    volume,
                ]
            )
            if owner.strip() != token:
                raise BackupError("recovery volume ownership mismatch")
            if run(["docker", "ps", "--all", "--quiet", "--filter", f"volume={volume}"]).strip():
                raise BackupError("recovery volume is already attached")
            run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--pull=never",
                    "--network=none",
                    "--user=0:0",
                    "--entrypoint",
                    "python",
                    "--mount",
                    f"type=bind,source={source},target=/restore-source,readonly",
                    "--mount",
                    f"type=volume,source={volume},target=/restore-target,volume-nocopy",
                    IMAGE,
                    "-c",
                    _COPY,
                ]
            )
        except (BackupError, OSError) as exc:
            raise BackupError(
                "volume recovery failed; inspect the new volume before reuse"
            ) from exc
    return {
        **receipt,
        "status": "VOLUME_RESTORED",
        "volume": volume,
        "application_recovery_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("volume")
    parser.add_argument("--sha256", required=True, help="trusted backup digest")
    args = parser.parse_args()
    try:
        print(json.dumps(restore_volume(args.archive, args.volume, args.sha256)))
        return 0
    except (BackupError, OSError) as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
