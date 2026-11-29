"""Offline archive round-trip and safety contracts."""

import io
import tarfile

import pytest

from scripts.data_backup import BackupError, create_backup, restore_backup


def test_roundtrip(tmp_path):
    source = tmp_path / "data"
    source.mkdir()
    (source / "state.sqlite3").write_bytes(b"sample database bytes")
    (source / "assets").mkdir()
    (source / "assets" / "image.png").write_bytes(b"sample image bytes")
    archive = tmp_path / "backup.tar.gz"
    create_backup(source, archive)
    target = tmp_path / "restored"
    restore_backup(archive, target)
    assert (target / "state.sqlite3").read_bytes() == b"sample database bytes"
    assert (target / "assets" / "image.png").read_bytes() == b"sample image bytes"


def test_backup_rejects_symlink(tmp_path):
    source = tmp_path / "data"
    source.mkdir()
    (source / "link").symlink_to("/etc/passwd")
    archive = tmp_path / "backup.tar.gz"
    with pytest.raises(BackupError):
        create_backup(source, archive)
    assert not archive.exists()


def test_never_overwrites_existing_archive_or_destination(tmp_path):
    source = tmp_path / "data"
    source.mkdir()
    archive = tmp_path / "backup.tar.gz"
    archive.write_bytes(b"keep")
    with pytest.raises(BackupError):
        create_backup(source, archive)
    assert archive.read_bytes() == b"keep"
    with pytest.raises(BackupError):
        restore_backup(archive, source)


def test_restore_rejects_traversal(tmp_path):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        entry = tarfile.TarInfo("../escape")
        entry.size = 1
        tar.addfile(entry, io.BytesIO(b"x"))
    destination = tmp_path / "restored"
    with pytest.raises(BackupError):
        restore_backup(archive, destination)
    assert not destination.exists()
    assert not (tmp_path / "escape").exists()


def test_restore_rejects_wrong_expected_digest(tmp_path):
    source = tmp_path / "data"
    source.mkdir()
    (source / "asset").write_bytes(b"sample")
    archive = tmp_path / "backup.tar.gz"
    create_backup(source, archive)
    target = tmp_path / "restored"
    with pytest.raises(BackupError):
        restore_backup(archive, target, expected_sha256="0" * 64)
    assert not target.exists()


def test_restore_accepts_expected_digest(tmp_path):
    source = tmp_path / "data"
    source.mkdir()
    archive = tmp_path / "backup.tar.gz"
    report = create_backup(source, archive)
    target = tmp_path / "restored"
    result = restore_backup(archive, target, expected_sha256=report["sha256"])
    assert result["sha256"] == report["sha256"]
    assert target.is_dir()
