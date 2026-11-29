"""Docker volume backup command contracts; no daemon required."""

import json
import tarfile
from pathlib import Path

import pytest

from scripts.data_backup import BackupError
from scripts.volume_backup import backup_volume

CID = "a" * 64
VOLUME = "poster-agent_poster-data"


def fake_docker(*, state="exited", running="", volume=VOLUME):
    calls = []

    def run(args):
        calls.append(args)
        if args[1] == "compose":
            return CID + "\n"
        if args[1:3] == ["container", "inspect"]:
            return json.dumps(
                [
                    {
                        "State": {"Status": state},
                        "Mounts": [
                            {"Type": "volume", "Name": volume, "Destination": "/app/data"}
                        ],
                    }
                ]
            )
        if args[1] == "ps":
            return running
        if args[1] == "cp":
            (Path(args[-1]) / "posters.txt").write_text("sample", encoding="utf-8")
            return ""
        raise AssertionError(args)

    return calls, run


def test_stopped_volume_backup(tmp_path):
    calls, run = fake_docker()
    archive = tmp_path / "backup.tar.gz"
    result = backup_volume(archive, run=run)
    assert result["status"] == "BACKUP_CREATED"
    assert result["source_volume"] == VOLUME
    with tarfile.open(archive, "r:gz") as tar:
        assert tar.extractfile("posters.txt").read() == b"sample"
    assert any(args[1] == "cp" for args in calls)


@pytest.mark.parametrize(
    "settings", [{"state": "running"}, {"running": "other"}, {"volume": "unexpected"}]
)
def test_unsafe_volume_backup_is_rejected(tmp_path, settings):
    calls, run = fake_docker(**settings)
    archive = tmp_path / "backup.tar.gz"
    with pytest.raises(BackupError):
        backup_volume(archive, run=run)
    assert not archive.exists()
    assert not any(args[1] == "cp" for args in calls)
