import pytest

from scripts.sqlite_contention_probe import measure


@pytest.mark.parametrize("writers", [1, 2, 4, 8])
@pytest.mark.parametrize("shared", [True, False])
def test_counts_and_persistence(writers, shared):
    report = measure(writers, 2, shared, 0, 1024)
    assert report["scope"] == "synthetic_sqlite_lock_probe_only"
    assert report["attempts"] == writers * 2
    expected = 2 if shared else writers * 2
    assert report["committed"] == report["persisted_revisions"] == expected
    assert report["conflicts"] == writers * 2 - expected
    assert report["busy"] == 0
    assert report["db_bytes"] > 0
    assert len(report["observations"]) == writers * 2
    assert report["lock_wait_ms"]["p99"] >= report["lock_wait_ms"]["p50"] >= 0


@pytest.mark.parametrize(
    "args",
    [
        (0, 2, True, 0, 1024),
        (3, 2, True, 0, 1024),
        (1, 0, True, 0, 1024),
        (1, 2, True, -1, 1024),
        (1, 2, True, 0, 0),
    ],
)
def test_invalid_workload(args):
    with pytest.raises(ValueError):
        measure(*args)
