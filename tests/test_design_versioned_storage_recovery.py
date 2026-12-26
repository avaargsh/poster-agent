"""Real SQLite history, stopped backup/restore, and disk-full regression."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager

import pytest
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_native_template_candidate import confirmed_case as confirmed_case
from test_design_versioned_edits import batch, edit_counts, title_node

from app.designs.commands import RestoreRevision, SetText
from app.designs.errors import StorageError
from app.designs.service import DesignManager
from scripts.data_backup import create_backup, restore_backup


def _snapshot(manager):
    with closing(sqlite3.connect(manager.db_path)) as db:
        count = db.execute("PRAGMA page_count").fetchone()[0]
        size = db.execute("PRAGMA page_size").fetchone()[0]
        freelist = db.execute("PRAGMA freelist_count").fetchone()[0]
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        preview = db.execute(
            "SELECT coalesce(sum(length(png)),0) FROM design_versioned_candidate_previews"
        ).fetchone()[0]
        edits = db.execute(
            "SELECT coalesce(sum(length(png)),0) FROM design_versioned_edits"
        ).fetchone()[0]
    return dict(
        db_bytes=manager.db_path.stat().st_size,
        wal_bytes=manager.db_path.with_name(manager.db_path.name + "-wal").stat().st_size
        if manager.db_path.with_name(manager.db_path.name + "-wal").exists()
        else 0,
        asset_bytes=sum(p.stat().st_size for p in manager.asset_dir.rglob("*") if p.is_file()),
        pages=count,
        page_bytes=size,
        free_pages=freelist,
        journal_mode=mode,
        png_bytes=preview + edits,
    )


def test_storage_growth_and_backup_restore(confirmed_case, tmp_path, tmp_path_factory):
    manager, args, _, registry = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    repo = manager.repository()
    digests = {
        1: hashlib.sha256(repo.read_versioned_candidate_preview(root.document_id).png).hexdigest()
    }
    snapshots = [dict(revision=1, **_snapshot(manager))]
    commands = []
    for rev in range(2, 31):
        i = rev - 2
        title = "新品 " + "ABCXYZ"[i // 6] + "ABCXYZ"[i % 6]
        request = batch(
            f"storage_probe_{rev:03d}",
            rev - 1,
            SetText(node_id=title_node(root).node_id, text=title),
        )
        started = time.perf_counter()
        edited = manager.apply_versioned_commands(
            root.document_id, request, profile=args["profile"]
        ).revision
        elapsed = (time.perf_counter() - started) * 1000
        assert edited.document.revision == rev
        digests[rev] = hashlib.sha256(edited.preview.png).hexdigest()
        commands.append(request)
        if rev in (5, 10, 20, 30):
            snapshots.append(dict(revision=rev, operation_ms=elapsed, **_snapshot(manager)))
    restored = manager.apply_versioned_commands(
        root.document_id,
        batch("storage_restore_001", 30, RestoreRevision(revision=1)),
        profile=args["profile"],
    ).revision
    assert restored.document.revision == 31
    digests[31] = hashlib.sha256(restored.preview.png).hexdigest()
    assert digests[31] == digests[1]
    snapshots.append(dict(revision=31, **_snapshot(manager)))
    assert edit_counts(manager) == (30, 1)
    manager.close()
    # Back up the complete stopped fixture data directory, not just the DB.
    recovery_dir = tmp_path_factory.mktemp("v3-history-backup")
    archive = recovery_dir / "history.tar.gz"
    report = create_backup(tmp_path, archive)
    destination = recovery_dir / "restored"
    restore_backup(archive, destination, expected_sha256=report["sha256"])
    backup = destination / manager.db_path.name
    backup_bytes = backup.stat().st_size
    assert backup_bytes == snapshots[-1]["db_bytes"]
    with closing(sqlite3.connect(backup)) as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assets = destination / manager.asset_dir.name
    reopened = DesignManager(backup, assets, brand_registry=registry)
    try:
        for rev, digest in digests.items():
            item = reopened.repository().get_versioned_revision(root.document_id, rev)
            assert hashlib.sha256(item.preview.png).hexdigest() == digest
        replay = reopened.apply_versioned_commands(
            root.document_id, commands[0], profile=args["profile"]
        )
        assert replay.replayed and replay.revision.document.revision == 2
        assert (
            reopened.repository().get_versioned_revision(root.document_id).document.revision == 31
        )
        assert edit_counts(reopened) == (30, 1)
        # Recovery can progress independently without changing the original history.
        new_edit = reopened.apply_versioned_commands(
            root.document_id,
            batch(
                "storage_recovered_001",
                31,
                SetText(node_id=title_node(root).node_id, text="新品 XYZ XYZ"),
            ),
            profile=args["profile"],
        )
        assert new_edit.revision.document.revision == 32
        assert edit_counts(reopened) == (31, 1)
    finally:
        reopened.close()
    original = DesignManager(manager.db_path, manager.asset_dir, brand_registry=registry)
    try:
        assert (
            original.repository().get_versioned_revision(root.document_id).document.revision == 31
        )
        assert edit_counts(original) == (30, 1)
    finally:
        original.close()
    print(
        "V3_STORAGE_PROBE "
        + json.dumps(
            dict(
                snapshots=snapshots,
                verified_history=len(digests),
                backup_bytes=backup_bytes,
                archive_bytes=archive.stat().st_size,
            ),
            sort_keys=True,
        )
    )


def test_disk_full_does_not_advance_head_and_retry_is_safe(confirmed_case, monkeypatch):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    repo = manager.repository()
    before = repo.get_versioned_revision(root.document_id)
    request = batch(
        "storage_disk_full_001", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ ABC")
    )
    real = repo._connect
    full = []

    @contextmanager
    def bounded_connection():
        with real() as conn:
            pages = conn.execute("PRAGMA page_count").fetchone()[0]
            assert conn.execute(f"PRAGMA max_page_count={pages}").fetchone()[0] == pages
            try:
                yield conn
            except sqlite3.Error as exc:
                full.append(exc.sqlite_errorcode)
                raise

    with monkeypatch.context() as patch:
        patch.setattr(repo, "_connect", bounded_connection)
        with pytest.raises(StorageError):
            manager.apply_versioned_commands(root.document_id, request, profile=args["profile"])
    assert full == [sqlite3.SQLITE_FULL], full
    assert repo.get_versioned_revision(root.document_id) == before
    assert edit_counts(manager) == (0, 0)
    result = manager.apply_versioned_commands(root.document_id, request, profile=args["profile"])
    assert not result.replayed and result.revision.document.revision == 2
    assert manager.apply_versioned_commands(
        root.document_id, request, profile=args["profile"]
    ).replayed
    assert edit_counts(manager) == (1, 1)
    print("V3_STORAGE_FULL_PROBE SQLITE_FULL; rollback and exact retry PASS")
