"""Concurrency contract for future V3 render-outside-write optimization."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

import pytest

from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_native_template_candidate import confirmed_case as confirmed_case
from test_design_versioned_edits import batch, edit_counts, title_node

from app.designs import repository as repository_module
from app.designs.commands import SetText
from app.designs.errors import IdempotencyConflictError, RevisionConflictError
from app.designs.poster_composite import compose_branded_template_png
from app.designs.slot_binding import inputs_for_product
from app.designs.template_catalog import builtin_catalog


def test_paused_render_does_not_block_independent_document_commit(confirmed_case, monkeypatch):
    manager, args, _, _ = confirmed_case
    first = manager.create_confirmed_template_candidate(**args)
    raw = args["product_bytes"]
    policy = manager.brand_registry().resolve(args["brand_pin"])
    second_title = "新品 A" if title_node(first).plain_text != "新品 A" else "新品 AA"
    facts = inputs_for_product(second_title, args["price"], raw, args["cta"])
    preview = compose_branded_template_png(
        builtin_catalog(),
        args["template_pin"],
        facts,
        raw,
        args["profile"],
        kit=policy.kit,
        brand_pin=policy.pin,
    )
    second = manager.create_confirmed_template_candidate(
        **(args | {"title": second_title, "expected_preview_sha256": preview.receipt_sha256})
    )
    assert first.document_id != second.document_id
    entered, release = Event(), Event()
    compose = repository_module.compose_native_template_candidate

    def paused_compose(*args, **kwargs):
        if kwargs["title"] == "新品 XYZ ABC":
            entered.set()
            assert release.wait(timeout=20), "test did not release renderer"
        return compose(*args, **kwargs)

    monkeypatch.setattr(repository_module, "compose_native_template_candidate", paused_compose)
    first_command = batch(
        "isolation_first",
        1,
        SetText(node_id=title_node(first).node_id, text="新品 XYZ ABC"),
    )
    second_command = batch(
        "isolation_second",
        1,
        SetText(node_id=title_node(second).node_id, text="新品 XYZ"),
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(
            manager.apply_versioned_commands,
            first.document_id,
            first_command,
            profile=args["profile"],
        )
        try:
            assert entered.wait(timeout=15), "first edit did not reach rendering"
            # A nonblocking lock probe detects the old critical section without
            # asserting a speed threshold or waiting for SQLite's busy timeout.
            with sqlite3.connect(manager.db_path, timeout=0, isolation_level=None) as probe:
                probe.execute("BEGIN IMMEDIATE")
                probe.execute("ROLLBACK")
            completed = manager.apply_versioned_commands(
                second.document_id, second_command, profile=args["profile"]
            )
            assert completed.revision.document.revision == 2
            assert not completed.replayed
            assert edit_counts(manager) == (1, 1)
            assert not pending.done()
        finally:
            release.set()
        result = pending.result(timeout=20)
    assert not result.replayed
    assert edit_counts(manager) == (2, 2)
    for root in (first, second):
        persisted = manager.repository().get_versioned_revision(root.document_id).document
        assert persisted.revision == 2
        assert [n for n in persisted.nodes if n.role != "title"] == [
            n for n in root.nodes if n.role != "title"
        ]


@pytest.mark.parametrize("same_command", [True, False])
def test_prepared_render_rechecks_replay_and_revision(confirmed_case, monkeypatch, same_command):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    entered, release = Event(), Event()
    first_call = Lock()
    compose = repository_module.compose_native_template_candidate

    def paused_once(*args, **kwargs):
        if first_call.acquire(blocking=False):
            entered.set()
            assert release.wait(timeout=20), "test did not release renderer"
        return compose(*args, **kwargs)

    monkeypatch.setattr(repository_module, "compose_native_template_candidate", paused_once)
    original = batch(
        "race_original",
        1,
        SetText(node_id=title_node(root).node_id, text="新品 XYZ ABC"),
    )
    competing = (
        original
        if same_command
        else batch("race_other", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ"))
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(
            manager.apply_versioned_commands,
            root.document_id,
            original,
            profile=args["profile"],
        )
        try:
            assert entered.wait(timeout=15)
            winner = manager.apply_versioned_commands(
                root.document_id, competing, profile=args["profile"]
            )
            assert not winner.replayed
            assert edit_counts(manager) == (1, 1)
        finally:
            release.set()
        if same_command:
            replay = pending.result(timeout=20)
            assert replay.replayed and replay.revision == winner.revision
        else:
            with pytest.raises(RevisionConflictError):
                pending.result(timeout=20)
    different = batch(
        competing.command_id,
        1,
        SetText(node_id=title_node(root).node_id, text="新品 AA"),
    )
    with pytest.raises(IdempotencyConflictError):
        manager.apply_versioned_commands(root.document_id, different, profile=args["profile"])
    assert edit_counts(manager) == (1, 1)
    assert manager.repository().get_versioned_revision(root.document_id) == winner.revision
