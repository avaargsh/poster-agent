"""Verify recovered SQLite files without creating or modifying a database."""

import hashlib
import sqlite3
from pathlib import Path

from scripts.sqlite_verify import verify_databases


def make_database(path: Path) -> None:
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE posters (id INTEGER PRIMARY KEY, title TEXT)")
        db.execute("INSERT INTO posters VALUES (1, 'demo')")


def test_valid_database_is_unchanged(tmp_path):
    database = tmp_path / "designs.sqlite3"
    make_database(database)
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    result = verify_databases([database])
    assert result["status"] == "SQLITE_INTEGRITY_OK"
    assert result["databases"][0]["status"] == "OK"
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_corrupt_and_missing_files_fail_without_creation(tmp_path):
    corrupt = tmp_path / "corrupt.sqlite3"
    corrupt.write_bytes(b"not a database")
    missing = tmp_path / "missing.sqlite3"
    result = verify_databases([corrupt, missing])
    assert result["status"] == "SQLITE_INTEGRITY_FAILED"
    assert [row["status"] for row in result["databases"]] == ["FAILED", "FAILED"]
    assert not missing.exists()


def test_empty_database_and_symlink_fail(tmp_path):
    empty = tmp_path / "empty.sqlite3"
    empty.touch()
    database = tmp_path / "designs.sqlite3"
    make_database(database)
    link = tmp_path / "link.sqlite3"
    link.symlink_to(database)
    result = verify_databases([empty, link])
    assert result["status"] == "SQLITE_INTEGRITY_FAILED"
    assert [row["status"] for row in result["databases"]] == ["FAILED", "FAILED"]


def test_wal_database_is_checked_on_private_copy(tmp_path):
    database = tmp_path / "wal.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE posters (id INTEGER PRIMARY KEY)")
        db.commit()
        wal = database.with_name(database.name + "-wal")
        assert wal.exists()
        original = (database.read_bytes(), wal.read_bytes())
        result = verify_databases([database])
        assert result["status"] == "SQLITE_INTEGRITY_OK"
        assert (database.read_bytes(), wal.read_bytes()) == original
