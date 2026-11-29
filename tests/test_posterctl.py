"""Operator command contracts; no Docker daemon needed."""

import pytest

from scripts.posterctl import OpsError, execute


def recorder(running=""):
    calls = []

    def run(args, env, *, capture=False):
        calls.append((args, env.copy(), capture))
        return running if capture else ""

    return calls, run


def test_cpu_start_checks_before_launch():
    calls, run = recorder()
    execute("start", [], run=run, env={})
    commands = [call[0] for call in calls]
    assert any("scripts.deployment_preflight" in cmd for cmd in commands[:-1])
    assert commands[-1][-1] == "poster"
    assert "--wait" in commands[-1]
    assert calls[-1][1]["POSTER_IMAGE_PROVIDER"] == "dashscope"


def test_generation_start_enables_omni():
    calls, run = recorder()
    execute("start", ["generate"], run=run, env={"COMPOSE_PROFILES": "edit"})
    assert calls[-1][1]["POSTER_IMAGE_PROVIDER"] == "vllm_omni"
    assert calls[-1][1]["COMPOSE_PROFILES"] == ""
    assert calls[-1][0][-2:] == ["poster", "image-generation"]


def test_other_active_model_requires_explicit_stop():
    calls, run = recorder("image-edit\n")
    with pytest.raises(OpsError, match="stop"):
        execute("start", ["generate"], run=run, env={})
    assert not any("up" in call[0] for call in calls)


def test_failed_preflight_prevents_build_and_start():
    calls = []

    def run(args, env, *, capture=False):
        calls.append(args)
        if "scripts.deployment_preflight" in args:
            raise OpsError("blocked")
        return ""

    with pytest.raises(OpsError):
        execute("start", ["vision"], run=run, env={})
    assert not any("up" in args for args in calls)


def test_stop_preserves_volumes():
    calls, run = recorder()
    execute("stop", [], run=run, env={})
    assert calls[-1][0][-1] == "stop"
    assert "-v" not in calls[-1][0]
    assert "down" not in calls[-1][0]


def test_doctor_never_starts_or_pulls():
    calls, run = recorder()
    execute("doctor", ["edit"], run=run, env={})
    assert len(calls) == 1
    assert "scripts.deployment_preflight" in calls[0][0]


def test_install_does_not_start_services():
    calls, run = recorder()
    execute("install", ["edit"], run=run, env={})
    assert calls[-2][0][-2:] == ["build", "poster"]
    assert calls[-1][0][-2:] == ["pull", "image-edit"]
    assert not any("up" in call[0] for call in calls)


def test_smoke_inference_is_opt_in():
    calls, run = recorder()
    execute("smoke", ["vision"], run=run, env={})
    assert calls[-1][0][-1] == "vision"
    execute("smoke", ["vision"], run=run, env={}, infer=True)
    assert calls[-1][0][-1] == "--infer"
