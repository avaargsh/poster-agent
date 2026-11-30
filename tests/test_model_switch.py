"""Single-GPU switch ordering without Docker or NVIDIA hardware."""

import pytest

from scripts import model_switch
from scripts.model_switch import SwitchError, switch_model


def fake_runtime(*, readings, fail_stop=False):
    calls = []
    inventory = iter(readings)

    def read():
        return next(inventory)

    def execute(command, profiles, *, env, wait_timeout):
        calls.append((command, profiles, env.copy(), wait_timeout))
        if command == "stop" and fail_stop:
            raise SwitchError("stop failed")

    return calls, read, execute


def test_switch_pins_uuid_and_waits_for_free_memory():
    calls, read, execute = fake_runtime(
        readings=["0, GPU-abc, 24000, 1000", "0, GPU-abc, 24000, 16000"]
    )
    report = switch_model("edit", "0", 16000, env={}, inventory=read, operator=execute)
    assert [call[0] for call in calls] == ["doctor", "stop", "start"]
    assert calls[-1][1] == ["edit"]
    assert calls[-1][2]["EDIT_GPU"] == "GPU-abc"
    assert calls[-1][2]["POSTER_EDIT_MIN_FREE_MIB"] == "16000"
    assert "POSTER_EDIT_MIN_FREE_MIB" not in calls[0][2]
    assert report["status"] == "SWITCH_STARTED"
    assert report["model_memory_fit_verified"] is False


def test_invalid_device_does_not_stop_application():
    calls, read, execute = fake_runtime(readings=["0, GPU-abc, 24000, 1000"])
    with pytest.raises(SwitchError, match="unavailable"):
        switch_model("vision", "1", 16000, env={}, inventory=read, operator=execute)
    assert not calls


def test_unreachable_floor_does_not_stop_application():
    calls, read, execute = fake_runtime(readings=["0, GPU-abc, 24000, 1000"])
    with pytest.raises(SwitchError, match="total"):
        switch_model("vision", "0", 25000, env={}, inventory=read, operator=execute)
    assert not calls


def test_stop_failure_never_starts_target():
    calls, read, execute = fake_runtime(readings=["0, GPU-abc, 24000, 1000"], fail_stop=True)
    with pytest.raises(SwitchError, match="stop failed"):
        switch_model("vision", "0", 16000, env={}, inventory=read, operator=execute)
    assert [call[0] for call in calls] == ["doctor", "stop"]


def test_lost_device_never_starts_target():
    calls, read, execute = fake_runtime(
        readings=["0, GPU-abc, 24000, 1000", "0, GPU-def, 24000, 24000"]
    )
    with pytest.raises(SwitchError, match="disappeared"):
        switch_model("vision", "0", 16000, env={}, inventory=read, operator=execute)
    assert [call[0] for call in calls] == ["doctor", "stop"]


def test_release_timeout_never_starts_target():
    calls, read, execute = fake_runtime(
        readings=["0, GPU-abc, 24000, 1000", "0, GPU-abc, 24000, 1000"]
    )
    ticks = iter([0.0, 10.0])
    with pytest.raises(SwitchError, match="free memory"):
        switch_model(
            "vision",
            "0",
            16000,
            env={},
            inventory=read,
            operator=execute,
            release_timeout=1,
            clock=lambda: next(ticks),
        )
    assert [call[0] for call in calls] == ["doctor", "stop"]


def test_switch_polls_until_threshold_is_reached():
    calls, read, execute = fake_runtime(
        readings=[
            "0, GPU-abc, 24000, 1000",
            "0, GPU-abc, 24000, 8000",
            "0, GPU-abc, 24000, 16000",
        ]
    )
    delays = []
    report = switch_model(
        "generate",
        "0",
        16000,
        env={},
        inventory=read,
        operator=execute,
        clock=lambda: 0.0,
        sleep=delays.append,
    )
    assert delays == [2]
    assert calls[-1][1] == ["generate"]
    assert report["observed_free_mib"] == 16000


def test_switch_requires_explicit_confirmation(monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["model_switch", "vision", "--gpu", "0", "--min-free-mib", "16000"],
    )

    def unexpected(*args, **kwargs):
        pytest.fail("switch called without explicit operator confirmation")

    monkeypatch.setattr(model_switch, "switch_model", unexpected)
    with pytest.raises(SystemExit) as exc:
        model_switch.main()
    assert exc.value.code == 2


def test_switch_carries_vision_revision_through_doctor_and_start():
    calls, read, execute = fake_runtime(
        readings=["0, GPU-abc, 24000, 1000", "0, GPU-abc, 24000, 16000"]
    )
    revision = "a" * 40
    switch_model(
        "vision",
        "0",
        16000,
        env={"POSTER_VISION_REVISION": revision},
        inventory=read,
        operator=execute,
    )
    assert calls[0][2]["POSTER_VISION_REVISION"] == revision
    assert calls[-1][2]["POSTER_VISION_REVISION"] == revision
