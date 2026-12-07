"""Measure real V3 repository paths with synthetic fixtures, not a production SLA."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, local
from time import perf_counter_ns, thread_time_ns

import pytest
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_native_template_candidate import confirmed_case as confirmed_case
from test_design_versioned_edits import batch, edit_counts, title_node

from app.designs import repository as repository_module
from app.designs.commands import SetText
from app.designs.errors import RevisionConflictError
from app.designs.poster_composite import compose_branded_template_png
from app.designs.slot_binding import inputs_for_product
from app.designs.template_catalog import builtin_catalog


def _ms(start):
    return (perf_counter_ns() - start) / 1_000_000


@pytest.mark.parametrize("writers", [1, 2, 4, 8])
@pytest.mark.parametrize("shared", [True, False])
def test_real_versioned_contention(confirmed_case, monkeypatch, writers, shared):
    manager, args, _, _ = confirmed_case
    repo = manager.repository()
    policy = manager.brand_registry().resolve(args["brand_pin"])
    roots = []
    for index in range(1 if shared else writers):
        title = "新品 " + "A" * (index + 1)
        raw = args["product_bytes"]
        facts = inputs_for_product(title, args["price"], raw, args["cta"])
        preview = compose_branded_template_png(
            builtin_catalog(),
            args["template_pin"],
            facts,
            raw,
            args["profile"],
            kit=policy.kit,
            brand_pin=policy.pin,
        )
        roots.append(
            manager.create_confirmed_template_candidate(
                **(args | {"title": title, "expected_preview_sha256": preview.receipt_sha256})
            )
        )
    assert len({root.document_id for root in roots}) == len(roots)
    db_before = manager.db_path.stat().st_size
    state = local()
    original_transaction = repo._write_transaction
    original_compose = repository_module.compose_native_template_candidate
    original_context = repo._versioned_command_context

    @contextmanager
    def measured_transaction():
        start = perf_counter_ns()
        acquired = None
        acquired_cpu = None
        exit_start = None
        try:
            with original_transaction() as connection:
                acquired = perf_counter_ns()
                acquired_cpu = thread_time_ns()
                state.sample["transaction_entry_ms"] = (acquired - start) / 1_000_000
                state.in_write = True
                try:
                    yield connection
                finally:
                    state.sample["transaction_body_ms"] = _ms(acquired)
                    exit_start = perf_counter_ns()
        finally:
            state.in_write = False
            if acquired is not None:
                state.sample["transaction_exit_ms"] = _ms(exit_start)
                state.sample["transaction_ms"] = _ms(acquired)
                state.sample["transaction_cpu_ms"] = (thread_time_ns() - acquired_cpu) / 1_000_000

    def measured_context(*args, **kwargs):
        phase = "write_context" if state.in_write else "read_context"
        start = perf_counter_ns()
        cpu_start = thread_time_ns()
        try:
            return original_context(*args, **kwargs)
        finally:
            state.sample[f"{phase}_ms"] += _ms(start)
            state.sample[f"{phase}_cpu_ms"] += (thread_time_ns() - cpu_start) / 1_000_000

    def measured_compose(*args, **kwargs):
        start = perf_counter_ns()
        try:
            return original_compose(*args, **kwargs)
        finally:
            elapsed = _ms(start)
            state.sample["compose_ms"] += elapsed
            if state.in_write:
                state.sample["compose_in_write_ms"] += elapsed

    ready = Barrier(writers, timeout=20)

    def submit(index):
        root = roots[0 if shared else index]
        request = batch(
            f"contention_{index:03d}",
            1,
            SetText(node_id=title_node(root).node_id, text="新品 XYZ ABC"),
        )
        state.in_write = False
        state.sample = {
            "compose_ms": 0.0,
            "compose_in_write_ms": 0.0,
            "transaction_ms": 0.0,
            "transaction_entry_ms": 0.0,
            "transaction_body_ms": 0.0,
            "transaction_exit_ms": 0.0,
            "transaction_cpu_ms": 0.0,
            "read_context_ms": 0.0,
            "read_context_cpu_ms": 0.0,
            "write_context_ms": 0.0,
            "write_context_cpu_ms": 0.0,
        }
        ready.wait()
        start = perf_counter_ns()
        try:
            result = manager.apply_versioned_commands(
                root.document_id, request, profile=args["profile"]
            )
            assert not result.replayed
            status = "committed"
        except RevisionConflictError:
            status = "conflict"
        return state.sample | {"status": status, "operation_ms": _ms(start)}

    with monkeypatch.context() as patch:
        patch.setattr(repo, "_write_transaction", measured_transaction)
        patch.setattr(repo, "_versioned_command_context", measured_context)
        patch.setattr(repository_module, "compose_native_template_candidate", measured_compose)
        with ThreadPoolExecutor(max_workers=writers) as pool:
            observations = list(pool.map(submit, range(writers)))

    expected = 1 if shared else writers
    assert sum(row["status"] == "committed" for row in observations) == expected
    assert sum(row["status"] == "conflict" for row in observations) == writers - expected
    assert edit_counts(manager) == (expected, expected)
    for root in roots:
        current = repo.get_versioned_revision(root.document_id).document
        assert current.revision == 2
        assert [n for n in current.nodes if n.role != "title"] == [
            n for n in root.nodes if n.role != "title"
        ]
    for row in observations:
        assert 0 <= row["compose_ms"] <= row["operation_ms"]
        assert 0 <= row["transaction_ms"] <= row["operation_ms"]
        assert row["transaction_entry_ms"] >= 0
        assert row["compose_in_write_ms"] == 0
        assert 0 <= row["read_context_ms"] <= row["operation_ms"]
        assert 0 <= row["write_context_ms"] <= row["transaction_body_ms"]
        assert 0 <= row["transaction_body_ms"] <= row["transaction_ms"]
        assert 0 <= row["transaction_exit_ms"] <= row["transaction_ms"]
        for field in ("transaction_cpu_ms", "read_context_cpu_ms", "write_context_cpu_ms"):
            assert row[field] >= 0
        if row["status"] == "committed":
            assert row["compose_ms"] > 0 and row["transaction_ms"] > 0
            assert row["read_context_ms"] > 0 and row["write_context_ms"] > 0
            assert row["transaction_body_ms"] > 0 and row["transaction_exit_ms"] > 0
    report = {
        "scope": "real_repository_synthetic_fixture_one_round_phase_diagnostics",
        "sqlite": sqlite3.sqlite_version,
        "writers": writers,
        "shared_document": shared,
        "db_before_bytes": db_before,
        "db_after_bytes": manager.db_path.stat().st_size,
        "observations": observations,
    }
    print("SQLITE_V3_PROBE " + json.dumps(report, sort_keys=True))
