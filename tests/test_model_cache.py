"""Cache inspection must never create or modify model data."""

import json

import pytest

from scripts.data_backup import BackupError
from scripts.model_cache import check_cache

VOLUME = "poster-agent_model-cache"


def fake_runtime(*, exists=True, available=1000, driver="local", options=None):
    calls = []

    def run(args):
        calls.append(args)
        if args[1:3] == ["volume", "ls"]:
            return VOLUME + "\n" if exists else ""
        if args[1:3] == ["volume", "inspect"]:
            return json.dumps(
                [{"Name": VOLUME, "Driver": driver, "Options": options, "Scope": "local"}]
            )
        if args[1] == "run":
            return json.dumps({"total_bytes": 2000, "available_bytes": available})
        raise AssertionError(args)

    return calls, run


def test_cache_is_read_only_and_does_not_pull_images():
    calls, run = fake_runtime()
    result = check_cache(run=run)
    assert result["status"] == "CACHE_INSPECTED"
    assert result["available_bytes"] == 1000
    assert result["model_download_fit_verified"] is False
    assert "--read-only" in calls[-1]
    assert "--network=none" in calls[-1]
    assert "--pull=never" in calls[-1]
    assert (
        "type=volume,source=poster-agent_model-cache,target=/cache,readonly,volume-nocopy"
        in calls[-1]
    )


def test_missing_volume_is_not_created():
    calls, run = fake_runtime(exists=False)
    with pytest.raises(BackupError, match="does not exist"):
        check_cache(run=run)
    assert len(calls) == 1


@pytest.mark.parametrize("options", [{"driver": "remote"}, {"options": {"type": "nfs"}}])
def test_nonstandard_volume_is_rejected(options):
    calls, run = fake_runtime(**options)
    with pytest.raises(BackupError, match="local"):
        check_cache(run=run)
    assert not any(args[1] == "run" for args in calls)


def test_threshold_blocks_insufficient_disk():
    _, run = fake_runtime()
    with pytest.raises(BackupError, match="below"):
        check_cache(minimum_free_bytes=1001, run=run)


def test_exact_threshold_passes():
    _, run = fake_runtime()
    assert check_cache(minimum_free_bytes=1000, run=run)["status"] == "MINIMUM_MET"


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_invalid_threshold_rejected_without_docker(value):
    calls, run = fake_runtime()
    with pytest.raises(BackupError, match="positive"):
        check_cache(minimum_free_bytes=value, run=run)
    assert not calls


def test_invalid_probe_result_rejected():
    _, run = fake_runtime(available=2001)
    with pytest.raises(BackupError, match="invalid"):
        check_cache(run=run)
