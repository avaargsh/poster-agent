"""Check explicitly selected, quiesced SQLite databases on private copies."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

MAX_BYTES = 20 * 1024**3
MAX_DATABASES = 64


def _check_database(database: Path) -> None:
    if database.is_symlink() or not database.is_file():
        raise ValueError("database must be an existing regular file")
    with database.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise ValueError("invalid SQLite header")
    sources = [database]
    for suffix in ("-wal", "-journal"):
        sidecar = database.with_name(database.name + suffix)
        if sidecar.is_symlink():
            raise ValueError("database sidecar must not be a symlink")
        if sidecar.exists():
            if not sidecar.is_file():
                raise ValueError("database sidecar must be a regular file")
            sources.append(sidecar)
    if sum(path.stat().st_size for path in sources) > MAX_BYTES:
        raise ValueError("database and sidecars exceed copy limit")
    # SHM is a transient WAL index; SQLite rebuilds it on the private copy.
    with tempfile.TemporaryDirectory(prefix="poster-sqlite-check-") as directory:
        root = Path(directory)
        for source in sources:
            shutil.copyfile(source, root / source.name)
        copied = root / database.name
        with closing(sqlite3.connect(copied)) as connection:
            connection.execute("PRAGMA trusted_schema=OFF")
            result = connection.execute("PRAGMA integrity_check(1)").fetchall()
            if result != [("ok",)]:
                raise ValueError("SQLite integrity check reported errors")


def verify_databases(databases: list[Path]) -> dict:
    """Return an aggregate integrity report, not an application recovery guarantee."""
    if not 1 <= len(databases) <= MAX_DATABASES:
        raise ValueError("select between 1 and 64 databases")
    results = []
    for database in databases:
        try:
            _check_database(database)
            result = {"path": str(database), "status": "OK"}
        except (OSError, ValueError, sqlite3.Error) as exc:
            result = {"path": str(database), "status": "FAILED", "error": type(exc).__name__}
        results.append(result)
    passed = all(result["status"] == "OK" for result in results)
    return {
        "status": "SQLITE_INTEGRITY_OK" if passed else "SQLITE_INTEGRITY_FAILED",
        "databases": results,
        "application_recovery_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("databases", nargs="+", type=Path)
    parser.add_argument("--stopped", action="store_true", help="confirm all writers are stopped")
    args = parser.parse_args()
    if not args.stopped:
        parser.error("stop all writers before verification; --stopped is required")
    try:
        result = verify_databases(args.databases)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result))
    return int(result["status"] != "SQLITE_INTEGRITY_OK")


if __name__ == "__main__":
    raise SystemExit(main())
