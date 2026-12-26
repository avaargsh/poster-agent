"""Isolated SQLite lock probe; no production repository, renderer, or model calls."""

import argparse
import json
import math
import platform
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _percentiles(values):
    ordered = sorted(values)
    return {
        f"p{p}": ordered[math.ceil(len(ordered) * p / 100) - 1] if ordered else None
        for p in (50, 95, 99)
    }


def measure(writers, rounds, shared, hold_ms, payload_bytes):
    if (
        type(writers) is not int
        or writers not in (1, 2, 4, 8)
        or type(rounds) is not int
        or not 1 <= rounds <= 20
        or type(shared) is not bool
        or type(hold_ms) is not int
        or not 0 <= hold_ms <= 100
        or type(payload_bytes) is not int
        or not 1 <= payload_bytes <= 65536
    ):
        raise ValueError("invalid bounded workload")
    payload = b"x" * payload_bytes
    documents = 1 if shared else writers
    with tempfile.TemporaryDirectory(prefix="poster-lock-probe-") as root:
        path = Path(root) / "probe.sqlite"
        with sqlite3.connect(path) as conn:
            conn.executescript(
                "CREATE TABLE heads (id INTEGER PRIMARY KEY, revision INTEGER);"
                "CREATE TABLE edits (id INTEGER, revision INTEGER, payload BLOB, "
                "PRIMARY KEY(id, revision));"
            )
            conn.executemany("INSERT INTO heads VALUES (?, 0)", [(i,) for i in range(documents)])
        conn.close()
        observations = []

        def attempt(doc, expected, barrier):
            conn = sqlite3.connect(path, timeout=10, isolation_level=None)
            try:
                conn.execute("PRAGMA busy_timeout=10000")
                barrier.wait(timeout=15)
                start = time.perf_counter()
                acquired = None
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    acquired = time.perf_counter()
                    actual = conn.execute(
                        "SELECT revision FROM heads WHERE id=?", (doc,)
                    ).fetchone()[0]
                    if actual != expected:
                        conn.execute("ROLLBACK")
                        status = "conflict"
                    else:
                        time.sleep(hold_ms / 1000)
                        conn.execute(
                            "INSERT INTO edits VALUES (?, ?, ?)", (doc, expected + 1, payload)
                        )
                        conn.execute("UPDATE heads SET revision=? WHERE id=?", (expected + 1, doc))
                        conn.execute("COMMIT")
                        status = "committed"
                except sqlite3.OperationalError as exc:
                    if conn.in_transaction:
                        conn.rollback()
                    if (exc.sqlite_errorcode & 255) not in (
                        sqlite3.SQLITE_BUSY,
                        sqlite3.SQLITE_LOCKED,
                    ):
                        raise
                    status = "busy"
                end = time.perf_counter()
                return {
                    "status": status,
                    "lock_wait_ms": ((acquired or end) - start) * 1000,
                    "transaction_ms": (end - acquired) * 1000 if acquired is not None else None,
                }
            finally:
                conn.close()

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=writers) as pool:
            for _ in range(rounds):
                with sqlite3.connect(path) as conn:
                    heads = dict(conn.execute("SELECT id, revision FROM heads"))
                conn.close()
                barrier = threading.Barrier(writers)
                ids = [0 if shared else i for i in range(writers)]
                futures = [pool.submit(attempt, doc, heads[doc], barrier) for doc in ids]
                observations.extend(f.result() for f in futures)
        elapsed = time.perf_counter() - started
        with sqlite3.connect(path) as conn:
            persisted = conn.execute("SELECT count(*) FROM edits").fetchone()[0]
            revisions = conn.execute("SELECT sum(revision) FROM heads").fetchone()[0]
        conn.close()
        committed = sum(o["status"] == "committed" for o in observations)
        if persisted != committed or revisions != committed:
            raise RuntimeError("persistence accounting mismatch")
        return {
            "scope": "synthetic_sqlite_lock_probe_only",
            "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
            "writers": writers,
            "rounds": rounds,
            "shared_document": shared,
            "simulated_hold_ms": hold_ms,
            "payload_bytes": payload_bytes,
            "attempts": len(observations),
            "committed": committed,
            "conflicts": sum(o["status"] == "conflict" for o in observations),
            "busy": sum(o["status"] == "busy" for o in observations),
            "persisted_revisions": persisted,
            "db_bytes": path.stat().st_size,
            "commits_per_second": committed / elapsed,
            "lock_wait_ms": _percentiles([o["lock_wait_ms"] for o in observations]),
            "transaction_ms": _percentiles(
                [o["transaction_ms"] for o in observations if o["transaction_ms"] is not None]
            ),
            "observations": observations,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--hold-ms", type=int, default=5)
    parser.add_argument("--payload-bytes", type=int, default=65536)
    args = parser.parse_args()
    reports = [
        measure(w, args.rounds, shared, args.hold_ms, args.payload_bytes)
        for shared in (True, False)
        for w in (1, 2, 4, 8)
    ]
    print(json.dumps(reports, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
