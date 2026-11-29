"""Export a quiesced Compose data volume into a private backup archive."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from scripts.data_backup import BackupError, create_backup

ROOT = Path(__file__).resolve().parents[1]
VOLUME = "poster-agent_poster-data"


def docker(args: list[str]) -> str:
    try:
        result = subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True)
        return result.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupError("Docker command failed") from exc


def backup_volume(archive: Path, *, recovery_volume: str | None = None, run=docker) -> dict:
    """Require a stopped existing poster container and no active volume users."""
    if archive.exists() or archive.is_symlink():
        raise BackupError("archive must not exist")
    volume = VOLUME if recovery_volume is None else recovery_volume
    if recovery_volume is None:
        compose = ["docker", "compose", "-p", "poster-agent", "-f", str(ROOT / "compose.yaml")]
        ids = run(compose + ["ps", "--all", "--quiet", "poster"]).split()
    else:
        if not re.fullmatch(r"poster-recovery-[a-z0-9][a-z0-9-]{0,47}", volume):
            raise BackupError("volume name must use the poster-recovery- prefix")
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
        if not re.fullmatch(r"[0-9a-f]{32}", owner.strip()):
            raise BackupError("volume is not labeled as an isolated recovery volume")
        ids = run(
            [
                "docker",
                "ps",
                "--all",
                "--quiet",
                "--filter",
                "label=com.docker.compose.project=poster-agent-recovery",
                "--filter",
                "label=com.docker.compose.service=poster",
            ]
        ).split()
    if len(ids) != 1 or not re.fullmatch(r"[0-9a-f]{12,64}", ids[0]):
        raise BackupError("expected exactly one existing poster container")
    container = ids[0]

    def check_quiesced() -> None:
        try:
            info = json.loads(run(["docker", "container", "inspect", container]))[0]
            if info["State"]["Status"] != "exited":
                raise BackupError("stop poster before exporting the data volume")
            mounts = [mount for mount in info["Mounts"] if mount["Destination"] == "/app/data"]
            if len(mounts) != 1 or (mounts[0]["Type"] != "volume" or mounts[0]["Name"] != volume):
                raise BackupError("unexpected Compose data volume")
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise BackupError("invalid container inspection result") from exc
        if run(["docker", "ps", "--quiet", "--filter", f"volume={volume}"]).strip():
            raise BackupError("another running container uses the data volume")

    check_quiesced()
    # Stop all external writers and serialize operator commands as documented.
    with tempfile.TemporaryDirectory(prefix="poster-export-") as directory:
        source = Path(directory)
        run(["docker", "cp", f"{container}:/app/data/.", str(source)])
        check_quiesced()
        result = create_backup(source, archive)
    return {**result, "source_volume": volume}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--recovery-volume", help="explicit stopped recovery project data volume")
    parser.add_argument("--stopped", action="store_true", help="confirm all writers stopped")
    args = parser.parse_args()
    if not args.stopped:
        parser.error("stop all writers before export; --stopped is required")
    try:
        print(json.dumps(backup_volume(args.archive, recovery_volume=args.recovery_volume)))
        return 0
    except (BackupError, OSError) as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
