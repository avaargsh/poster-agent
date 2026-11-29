"""Contracts for restoring to a newly allocated, isolated volume."""

import sqlite3
from pathlib import Path

import pytest

from scripts.data_backup import BackupError, create_backup
from scripts.volume_restore import restore_volume


def sample_backup(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    with sqlite3.connect(source / "state.sqlite3") as db:
        db.execute("CREATE TABLE demo (id INTEGER)")
        db.execute("INSERT INTO demo VALUES (7)")
    archive = tmp_path / "backup.tar.gz"
    return archive, create_backup(source, archive)["sha256"]


def fake_docker(*, existing="", fail_import=False):
    calls = []
    labels = {}

    def run(args):
        calls.append(args)
        if args[1:3] == ["volume", "ls"]:
            return existing
        if args[1:3] == ["volume", "create"]:
            key, value = args[args.index("--label") + 1].split("=", 1)
            labels[key] = value
            return args[-1]
        if args[1:3] == ["volume", "inspect"]:
            return labels["poster.recovery.operation"]
        if args[1] == "ps":
            return ""
        if args[1] == "run":
            if fail_import:
                raise BackupError("copy failed")
            mount = next(arg for arg in args if arg.startswith("type=bind,source="))
            source = Path(mount.split(",")[1].split("=", 1)[1])
            assert (source / "state.sqlite3").is_file()
            return ""
        raise AssertionError(args)

    return calls, run


def test_new_volume_restore(tmp_path):
    archive, digest = sample_backup(tmp_path)
    calls, run = fake_docker()
    result = restore_volume(archive, "poster-recovery-demo", digest, run=run)
    assert result["status"] == "VOLUME_RESTORED"
    assert result["volume"] == "poster-recovery-demo"
    assert result["application_recovery_verified"] is False
    assert any("--network=none" in args for args in calls)
    assert not any(args[1:3] == ["volume", "rm"] for args in calls)


@pytest.mark.parametrize("name", ["poster-agent_poster-data", "../escape", "other-volume"])
def test_rejects_unsafe_volume_names(tmp_path, name):
    archive, digest = sample_backup(tmp_path)
    calls, run = fake_docker()
    with pytest.raises(BackupError):
        restore_volume(archive, name, digest, run=run)
    assert not calls


def test_rejects_existing_volume(tmp_path):
    archive, digest = sample_backup(tmp_path)
    calls, run = fake_docker(existing="poster-recovery-demo\n")
    with pytest.raises(BackupError):
        restore_volume(archive, "poster-recovery-demo", digest, run=run)
    assert not any(args[1:3] == ["volume", "create"] for args in calls)


def test_rejects_wrong_digest_before_docker(tmp_path):
    archive, _ = sample_backup(tmp_path)
    calls, run = fake_docker()
    with pytest.raises(BackupError):
        restore_volume(archive, "poster-recovery-demo", "0" * 64, run=run)
    assert not calls


def test_failed_import_preserves_new_volume_for_inspection(tmp_path):
    archive, digest = sample_backup(tmp_path)
    calls, run = fake_docker(fail_import=True)
    with pytest.raises(BackupError, match="inspect"):
        restore_volume(archive, "poster-recovery-demo", digest, run=run)
    assert not any(args[1:3] == ["volume", "rm"] for args in calls)
