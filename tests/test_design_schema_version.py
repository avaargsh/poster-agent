"""Legacy repository must refuse an unsupported SQLite schema before recovery writes."""

from __future__ import annotations

import sqlite3

import pytest

from app.designs.errors import StorageError
from app.designs.repository import DesignRepository


@pytest.mark.parametrize("version", [1, 2, 2147483647, -1])
def test_unknown_schema_version_refuses_without_database_mutation(tmp_path, version):
    db = tmp_path / "designs.sqlite3"
    assets = tmp_path / "assets"
    with sqlite3.connect(db) as connection:
        connection.execute(f"PRAGMA user_version = {version}")
        connection.execute("CREATE TABLE sentinel (value TEXT NOT NULL)")
        connection.execute("INSERT INTO sentinel VALUES ('preserve')")
    before = db.read_bytes()
    with pytest.raises(StorageError):
        DesignRepository(db, assets)
    assert db.read_bytes() == before
    with sqlite3.connect(db) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version
        assert connection.execute("SELECT value FROM sentinel").fetchall() == [("preserve",)]
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        assert tables == [("sentinel",)]


def test_unversioned_legacy_database_can_initialize_and_reopen(tmp_path):
    db = tmp_path / "designs.sqlite3"
    assets = tmp_path / "assets"
    DesignRepository(db, assets)
    with sqlite3.connect(db) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        connection.execute("INSERT INTO designs (document_id, created_at) VALUES ('doc_test', 't')")
    DesignRepository(db, assets)
    with sqlite3.connect(db) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT document_id FROM designs").fetchall() == [("doc_test",)]
