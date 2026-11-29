"""Boot the local application on a disposable copy of an isolated recovery volume."""

from __future__ import annotations

import argparse
import json
import re

from scripts.data_backup import BackupError
from scripts.volume_backup import docker
from scripts.volume_restore import IMAGE

_SMOKE = """
import os
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

source = Path('/restore-source')
target = Path('/app/data')
if any(target.iterdir()):
    raise RuntimeError('disposable application directory is not empty')
for path in source.rglob('*'):
    mode = path.lstat().st_mode
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
        raise RuntimeError('unsupported recovery filesystem object')
shutil.copytree(source, target, dirs_exist_ok=True)
if os.getuid() != 10001:
    raise RuntimeError('unexpected application UID')
process = subprocess.Popen(
    [sys.executable, '-m', 'app.run_local', '--port', '8000'],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('application exited during recovery startup')
        try:
            with opener.open('http://127.0.0.1:8000/health', timeout=2) as response:
                if response.status == 200:
                    break
        except (OSError, urllib.error.URLError):
            time.sleep(0.5)
    else:
        raise RuntimeError('application recovery health timed out')
    with opener.open('http://127.0.0.1:8000/', timeout=5) as response:
        if response.status != 200 or not response.read(4096):
            raise RuntimeError('application page check failed')
finally:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
"""


def check_recovered_application(volume: str, *, run=docker) -> dict:
    """Check startup on a disposable copy; never change the recovery or live volume."""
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
    if run(["docker", "ps", "--all", "--quiet", "--filter", f"volume={volume}"]).strip():
        raise BackupError("recovery volume is already attached")
    run(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--user=10001:10001",
            "--entrypoint",
            "python",
            "--mount",
            f"type=volume,source={volume},target=/restore-source,readonly",
            IMAGE,
            "-c",
            _SMOKE,
        ]
    )
    return {
        "status": "RECOVERY_STARTUP_OK",
        "volume": volume,
        "health_checked": True,
        "home_page_checked": True,
        "application_recovery_verified": False,
        "live_volume_switched": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume")
    args = parser.parse_args()
    try:
        print(json.dumps(check_recovered_application(args.volume)))
        return 0
    except (BackupError, OSError) as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
