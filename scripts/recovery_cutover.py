"""Explicit CPU recovery cutover without changing the original Compose project."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

from scripts.data_backup import BackupError
from scripts.volume_backup import ROOT, docker
from scripts.volume_restore import IMAGE

PROJECT = "poster-agent-recovery"


def cutover(action: str, volume: str, *, run=docker) -> dict:
    if action not in {"start", "stop"}:
        raise BackupError("unsupported recovery action")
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
    existing = run(
        [
            "docker",
            "ps",
            "--all",
            "--quiet",
            "--filter",
            f"label=com.docker.compose.project={PROJECT}",
            "--filter",
            "label=com.docker.compose.service=poster",
        ]
    ).split()
    if len(existing) > 1:
        raise BackupError("unexpected recovery project container count")
    if existing:
        try:
            info = json.loads(run(["docker", "container", "inspect", existing[0]]))[0]
            mounts = [mount for mount in info["Mounts"] if mount["Destination"] == "/app/data"]
            if len(mounts) != 1 or mounts[0]["Type"] != "volume" or mounts[0]["Name"] != volume:
                raise BackupError("recovery project uses a different data volume")
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise BackupError("invalid recovery container inspection") from exc
    if action == "start":
        original = run(
            [
                "docker",
                "ps",
                "--quiet",
                "--filter",
                "label=com.docker.compose.project=poster-agent",
                "--filter",
                "label=com.docker.compose.service=poster",
            ]
        )
        if original.strip():
            raise BackupError("stop the original poster application first")
        attached = run(["docker", "ps", "--all", "--quiet", "--filter", f"volume={volume}"]).split()
        if set(attached) - set(existing):
            raise BackupError("recovery volume is attached to another container")
    elif not existing:
        raise BackupError("recovery project has no matching application container")

    # Generate a standalone Compose definition: never inherit GPU profiles or credentials.
    config = {
        "services": {
            "poster": {
                "image": IMAGE,
                "network_mode": "host",
                "restart": "no",
                "environment": {"POSTER_IMAGE_PROVIDER": "dashscope"},
                "volumes": ["recovered-data:/app/data"],
                "healthcheck": {
                    "test": [
                        "CMD",
                        "python",
                        "-c",
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=5)",
                    ],
                    "interval": "5s",
                    "timeout": "10s",
                    "retries": 12,
                },
            }
        },
        "volumes": {"recovered-data": {"external": True, "name": volume}},
    }
    with tempfile.TemporaryDirectory(prefix="poster-cutover-") as directory:
        file = Path(directory) / "compose.json"
        file.write_text(json.dumps(config), encoding="utf-8")
        prefix = [
            "docker",
            "compose",
            "--project-directory",
            str(ROOT),
            "-p",
            PROJECT,
            "-f",
            str(file),
        ]
        if action == "start":
            run(
                prefix
                + [
                    "up",
                    "-d",
                    "--no-build",
                    "--pull",
                    "never",
                    "--wait",
                    "--wait-timeout",
                    "180",
                    "poster",
                ]
            )
        else:
            run(prefix + ["stop", "poster"])
    return {
        "status": "RECOVERY_APP_STARTED" if action == "start" else "RECOVERY_APP_STOPPED",
        "project": PROJECT,
        "volume": volume,
        "original_volume_changed": False,
        "application_recovery_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop"])
    parser.add_argument("volume")
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args()
    if not args.confirm:
        parser.error("explicit --confirm is required")
    try:
        print(json.dumps(cutover(args.action, args.volume)))
        return 0
    except (BackupError, OSError) as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
