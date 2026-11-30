"""Operator command contracts; no Docker daemon needed."""

import pytest

from scripts.posterctl import OpsError, execute, execute_data_command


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


def test_backup_requires_explicit_stopped_confirmation(tmp_path):
    calls = []
    with pytest.raises(OpsError, match="stopped"):
        execute_data_command(
            "backup", [str(tmp_path / "backup.tar.gz")], backup=lambda *a: calls.append(a)
        )
    assert not calls


def test_backup_delegates_to_volume_backup(tmp_path):
    archive = tmp_path / "backup.tar.gz"
    result = execute_data_command(
        "backup", [str(archive)], stopped=True, backup=lambda path: {"archive": path}
    )
    assert result == {"archive": archive}


def test_restore_requires_trusted_digest(tmp_path):
    calls = []
    with pytest.raises(OpsError, match="sha256"):
        execute_data_command(
            "restore",
            [str(tmp_path / "backup.tar.gz"), "poster-recovery-demo"],
            restore=lambda *a: calls.append(a),
        )
    assert not calls


def test_restore_delegates_without_switching_live_volume(tmp_path):
    archive = tmp_path / "backup.tar.gz"
    result = execute_data_command(
        "restore",
        [str(archive), "poster-recovery-demo"],
        sha256="a" * 64,
        restore=lambda path, volume, sha: {"path": path, "volume": volume, "sha256": sha},
    )
    assert result == {"path": archive, "volume": "poster-recovery-demo", "sha256": "a" * 64}


def test_pinned_vision_start_preserves_revision_and_disables_pull():
    calls, run = recorder()
    revision = "a" * 40
    execute("start", ["vision"], run=run, env={"POSTER_VISION_REVISION": revision})
    commands = [call[0] for call in calls]
    assert any("scripts.pinned_vision" in cmd for cmd in commands[:-1])
    assert calls[-1][1]["POSTER_VISION_REVISION"] == revision
    assert calls[-1][1]["COMPOSE_FILE"].endswith("compose.vision-pinned.yaml")
    assert "--no-build" in commands[-1]
    assert commands[-1][commands[-1].index("--pull") + 1] == "never"


def test_pinned_vision_rejects_moving_revision_before_commands():
    calls, run = recorder()
    with pytest.raises(OpsError, match="revision"):
        execute("start", ["vision"], run=run, env={"POSTER_VISION_REVISION": "main"})
    assert not calls


def test_pinned_vision_does_not_change_edit_profile():
    calls, run = recorder()
    execute("start", ["edit"], run=run, env={"POSTER_VISION_REVISION": "a" * 40})
    assert calls[-1][1]["COMPOSE_FILE"].endswith("compose.yaml")
    assert "--build" in calls[-1][0]


def test_pinned_snapshot_failure_prevents_start():
    calls = []

    def run(args, env, *, capture=False):
        calls.append(args)
        if "scripts.pinned_vision" in args:
            raise OpsError("snapshot missing")
        return ""

    with pytest.raises(OpsError, match="snapshot missing"):
        execute("start", ["vision"], run=run, env={"POSTER_VISION_REVISION": "a" * 40})
    assert not any("up" in args for args in calls)


def test_pinned_install_still_allows_explicit_image_preparation():
    calls, run = recorder()
    execute("install", ["vision"], run=run, env={"POSTER_VISION_REVISION": "a" * 40})
    assert not any("scripts.pinned_vision" in args for args, _, _ in calls)
    assert calls[-1][0][-2:] == ["pull", "vision"]


def test_pinned_stop_remains_available_with_invalid_revision():
    calls, run = recorder()
    execute("stop", [], run=run, env={"POSTER_VISION_REVISION": "main"})
    assert calls[-1][0][-1] == "stop"
    assert calls[-1][1]["COMPOSE_FILE"].endswith("compose.yaml")


def test_manifest_without_revision_never_starts_vision():
    calls, run = recorder()
    with pytest.raises(OpsError, match="revision"):
        execute(
            "start",
            ["vision"],
            run=run,
            env={"POSTER_VISION_MANIFEST_SHA256": "c" * 64},
        )
    assert not calls


def test_manifest_passes_to_pinned_preflight():
    calls, run = recorder()
    execute(
        "start",
        ["vision"],
        run=run,
        env={"POSTER_VISION_REVISION": "a" * 40, "POSTER_VISION_MANIFEST_SHA256": "c" * 64},
    )
    preflight = next(call for call in calls if "scripts.pinned_vision" in call[0])
    assert preflight[1]["POSTER_VISION_MANIFEST_SHA256"] == "c" * 64


@pytest.mark.parametrize(
    "profile,prefix,model",
    [
        ("generate", "POSTER_GENERATE", "Qwen/Qwen-Image"),
        ("edit", "POSTER_EDIT", "Qwen/Qwen-Image-Edit-2511"),
    ],
)
def test_omni_pinned_start_uses_preflight_and_local_snapshot(profile, prefix, model):
    calls, run = recorder()
    execute("start", [profile], run=run, env={prefix + "_REVISION": "a" * 40})
    assert any(args[-2:] == ["scripts.pinned_omni", profile] for args, _, _ in calls)
    args, env, _ = calls[-1]
    assert env["COMPOSE_FILE"].endswith(f"compose.{profile}-pinned.yaml")
    assert env[prefix + "_SNAPSHOT_PATH"].endswith("/snapshots/" + "a" * 40)
    assert "--no-build" in args
    assert args[args.index("--pull") + 1] == "never"
    model_key = "OMNI_GENERATION_MODEL" if profile == "generate" else "OMNI_EDIT_MODEL"
    assert env[model_key] == model


def test_omni_pin_failure_prevents_start():
    calls = []

    def run(args, env, *, capture=False):
        calls.append(args)
        if "scripts.pinned_omni" in args:
            raise OpsError("snapshot missing")
        return ""

    with pytest.raises(OpsError, match="snapshot missing"):
        execute("start", ["edit"], run=run, env={"POSTER_EDIT_REVISION": "a" * 40})
    assert not any("up" in args for args in calls)


def test_mixed_pins_select_each_overlay():
    calls, run = recorder()
    execute(
        "start",
        ["generate", "vision"],
        run=run,
        env={"POSTER_GENERATE_REVISION": "a" * 40, "POSTER_VISION_REVISION": "b" * 40},
    )
    assert "compose.vision-pinned.yaml" in calls[-1][1]["COMPOSE_FILE"]
    assert "compose.generate-pinned.yaml" in calls[-1][1]["COMPOSE_FILE"]
    assert any("scripts.pinned_vision" in args for args, _, _ in calls)
    assert any("scripts.pinned_omni" in args for args, _, _ in calls)
