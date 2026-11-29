"""Recovery startup checks must not attach the production data volume."""

import pytest

from scripts.data_backup import BackupError
from scripts.recovery_smoke import check_recovered_application


def fake_docker(*, owner="a" * 32, attached=""):
    calls = []

    def run(args):
        calls.append(args)
        if args[1:3] == ["volume", "inspect"]:
            return owner
        if args[1] == "ps":
            return attached
        if args[1] == "run":
            return ""
        raise AssertionError(args)

    return calls, run


def test_isolated_application_check():
    calls, run = fake_docker()
    result = check_recovered_application("poster-recovery-demo", run=run)
    assert result["status"] == "RECOVERY_STARTUP_OK"
    assert result["application_recovery_verified"] is False
    command = calls[-1]
    assert "--network=none" in command
    assert "--pull=never" in command
    assert "--user=10001:10001" in command
    assert "type=volume,source=poster-recovery-demo,target=/restore-source,readonly" in command
    assert "poster-agent_poster-data" not in " ".join(command)


@pytest.mark.parametrize("volume", ["poster-agent_poster-data", "other", "../escape"])
def test_rejects_non_recovery_volume(volume):
    calls, run = fake_docker()
    with pytest.raises(BackupError):
        check_recovered_application(volume, run=run)
    assert not calls


@pytest.mark.parametrize("settings", [{"owner": ""}, {"attached": "container"}])
def test_rejects_unowned_or_attached_volume(settings):
    calls, run = fake_docker(**settings)
    with pytest.raises(BackupError):
        check_recovered_application("poster-recovery-demo", run=run)
    assert not any(args[1] == "run" for args in calls)


def test_failed_container_does_not_report_success():
    def run(args):
        if args[1:3] == ["volume", "inspect"]:
            return "a" * 32
        if args[1] == "ps":
            return ""
        raise BackupError("startup failed")

    with pytest.raises(BackupError, match="startup failed"):
        check_recovered_application("poster-recovery-demo", run=run)
