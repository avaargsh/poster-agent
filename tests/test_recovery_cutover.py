"""Explicit recovery cutover contracts without a Docker daemon."""

import json

import pytest

from scripts.data_backup import BackupError
from scripts.recovery_cutover import cutover


def fake_docker(*, original="", attached="", owner="a" * 32, existing=""):
    calls = []

    def run(args):
        calls.append(args)
        if args[1:3] == ["volume", "inspect"]:
            return owner
        if args[1] == "ps":
            if "label=com.docker.compose.project=poster-agent" in args:
                return original
            if "label=com.docker.compose.project=poster-agent-recovery" in args:
                return existing
            return attached
        if args[1:3] == ["container", "inspect"]:
            return json.dumps(
                [
                    {
                        "State": {"Status": "exited"},
                        "Mounts": [
                            {
                                "Type": "volume",
                                "Name": "poster-recovery-demo",
                                "Destination": "/app/data",
                            }
                        ],
                    }
                ]
            )
        if args[1] == "compose":
            return ""
        raise AssertionError(args)

    return calls, run


def test_cutover_launches_only_recovery_project():
    calls, run = fake_docker()
    result = cutover("start", "poster-recovery-demo", run=run)
    assert result["status"] == "RECOVERY_APP_STARTED"
    assert result["original_volume_changed"] is False
    assert "poster-agent-recovery" in calls[-1]
    assert "--no-build" in calls[-1]
    assert calls[-1][-1] == "poster"


@pytest.mark.parametrize(
    "options", [{"original": "running"}, {"attached": "other"}, {"owner": ""}]
)
def test_cutover_rejects_unsafe_state(options):
    calls, run = fake_docker(**options)
    with pytest.raises(BackupError):
        cutover("start", "poster-recovery-demo", run=run)
    assert not any(args[1] == "compose" for args in calls)


def test_rollback_stop_does_not_delete_volume():
    calls, run = fake_docker(existing="a" * 64, attached="a" * 64)
    result = cutover("stop", "poster-recovery-demo", run=run)
    assert result["status"] == "RECOVERY_APP_STOPPED"
    assert calls[-1][-2:] == ["stop", "poster"]
    assert not any("down" in args or "rm" in args for args in calls)


def test_live_volume_name_is_rejected():
    calls, run = fake_docker()
    with pytest.raises(BackupError):
        cutover("start", "poster-agent_poster-data", run=run)
    assert not calls
