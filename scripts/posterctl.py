"""Local Linux Poster Agent operator commands; never delete data volumes."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from scripts.data_backup import BackupError
from scripts.deployment_preflight import PROFILE_SERVICES
from scripts.pinned_omni import CONFIG, OmniPinError, resolve_pin
from scripts.pinned_vision import DEFAULT_MODEL, PinnedVisionError, validate_pin
from scripts.volume_backup import backup_volume
from scripts.volume_restore import restore_volume

ROOT = Path(__file__).resolve().parents[1]
ALL_PROFILES = tuple(PROFILE_SERVICES)


class OpsError(RuntimeError):
    pass


def run_command(args, env, *, capture=False):
    try:
        result = subprocess.run(
            args,
            cwd=ROOT,
            env=env,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
            timeout=30 if capture else None,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OpsError("operator command failed; inspect local service status") from exc
    return result.stdout if capture else ""


def compose_prefix(profiles):
    prefix = ["docker", "compose"]
    for profile in profiles:
        prefix.extend(["--profile", profile])
    return prefix


def describe_plan(config, profiles, env, overlays, pinned_profiles):
    """Summarize only non-secret, explicitly selected configuration fields."""
    try:
        services = config["services"]
        selected = {PROFILE_SERVICES[profile] for profile in profiles}
        if set(services) != selected | {"poster"}:
            raise OpsError("resolved Compose configuration does not match selected services")
        details = {}
        devices_seen = set()
        for profile in profiles:
            name = PROFILE_SERVICES[profile]
            devices = services[name]["deploy"]["resources"]["reservations"]["devices"]
            if (
                len(devices) != 1
                or devices[0]["driver"] != "nvidia"
                or len(devices[0]["device_ids"]) != 1
            ):
                raise OpsError("expected exactly one NVIDIA device per selected service")
            device = devices[0]["device_ids"][0]
            if not isinstance(device, str) or not re.fullmatch(
                r"(?:[0-9]+|GPU-[0-9a-fA-F-]+)", device
            ):
                raise OpsError("invalid configured GPU device")
            if device in devices_seen:
                raise OpsError("configured GPU device collision")
            devices_seen.add(device)
            pinned = profile in pinned_profiles
            prefix = "POSTER_VISION" if profile == "vision" else CONFIG[profile][2]
            details[profile] = {
                "service": name,
                "configured_gpu": device,
                "pinned": pinned,
                "revision": env[prefix + "_REVISION"] if pinned else None,
                "manifest_configured": pinned and prefix + "_MANIFEST_SHA256" in env,
            }
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise OpsError("invalid resolved Compose configuration") from exc
    return {
        "status": "CONFIG_PLAN_OK",
        "profiles": details,
        "compose_files": [Path(path).name for path in overlays],
        "gpu_inventory_verified": False,
        "model_load_verified": False,
        "cache_verified": False,
        "services_started": False,
    }


def execute(command, profiles, *, run=run_command, env=None, wait_timeout=1800, infer=False):
    profiles = list(dict.fromkeys(profiles))
    if any(profile not in PROFILE_SERVICES for profile in profiles):
        raise OpsError("unsupported model profile")
    if type(wait_timeout) is not int or not 1 <= wait_timeout <= 7200:
        raise OpsError("wait timeout must be within 1..7200 seconds")
    if command not in {"plan", "doctor", "install", "start", "stop", "status", "smoke"}:
        raise OpsError("unsupported command")
    if command in {"stop", "status"} and profiles:
        raise OpsError("stop/status operate on all project services")
    if command == "smoke" and not profiles:
        raise OpsError("smoke requires at least one model profile")
    if infer and command != "smoke":
        raise OpsError("--infer is only valid with smoke")

    actual_env = dict(os.environ if env is None else env)
    # Override inherited and .env Compose profile/project/file choices.
    actual_env.update(
        {
            "COMPOSE_PROFILES": "",
            "COMPOSE_PROJECT_NAME": "poster-agent",
            "COMPOSE_FILE": str(ROOT / "compose.yaml"),
            "POSTER_IMAGE_PROVIDER": "vllm_omni" if "generate" in profiles else "dashscope",
        }
    )
    # An explicit shell pin opts selected vision into the offline overlay.
    # Stop/status must remain usable even when a pin is missing or invalid.
    vision_pinned = "vision" in profiles and "POSTER_VISION_REVISION" in actual_env
    overlays = [str(ROOT / "compose.yaml")]
    omni_pins = []
    if "vision" in profiles and "POSTER_VISION_MANIFEST_SHA256" in actual_env and not vision_pinned:
        raise OpsError("manifest verification requires an explicit vision revision")
    if vision_pinned:
        try:
            model, revision = validate_pin(
                actual_env.get("VISION_MODEL") or DEFAULT_MODEL,
                actual_env["POSTER_VISION_REVISION"],
            )
        except PinnedVisionError as exc:
            raise OpsError(str(exc)) from exc
        manifest = actual_env.get("POSTER_VISION_MANIFEST_SHA256")
        if manifest is not None and not re.fullmatch(r"[0-9a-f]{64}", manifest):
            raise OpsError("manifest SHA must be a full lowercase SHA256 digest")
        actual_env.update(
            {
                "VISION_MODEL": model,
                "POSTER_VISION_REVISION": revision,
            }
        )
        overlays.append(str(ROOT / "compose.vision-pinned.yaml"))
    for profile in profiles:
        if profile not in CONFIG:
            continue
        try:
            pin = resolve_pin(profile, actual_env)
        except OmniPinError as exc:
            raise OpsError(str(exc)) from exc
        if pin is None:
            continue
        model_key, _, env_prefix = CONFIG[profile]
        actual_env[model_key] = pin.model
        actual_env[env_prefix + "_SNAPSHOT_PATH"] = pin.path
        overlays.append(str(ROOT / f"compose.{profile}-pinned.yaml"))
        omni_pins.append(profile)
    pinned = vision_pinned or bool(omni_pins)
    if pinned:
        actual_env["COMPOSE_FILE"] = os.pathsep.join(overlays)
        actual_env["COMPOSE_PATH_SEPARATOR"] = os.pathsep
    prefix = compose_prefix(profiles)
    all_prefix = compose_prefix(ALL_PROFILES)
    selected = [PROFILE_SERVICES[p] for p in profiles]

    if command == "plan":
        raw = run(prefix + ["config", "--format", "json"], actual_env, capture=True)
        try:
            config = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise OpsError("invalid resolved Compose configuration") from exc
        return describe_plan(
            config,
            profiles,
            actual_env,
            overlays,
            set(omni_pins) | ({"vision"} if vision_pinned else set()),
        )

    if command in {"doctor", "install", "start"}:
        preflight = [sys.executable, "-m", "scripts.deployment_preflight"]
        for profile in profiles:
            preflight.extend(["--profile", profile])
        run(preflight, actual_env)
        if command in {"doctor", "start"}:
            if vision_pinned:
                run([sys.executable, "-m", "scripts.pinned_vision"], actual_env)
            for profile in omni_pins:
                run([sys.executable, "-m", "scripts.pinned_omni", profile], actual_env)
        if command == "doctor":
            return

    if command == "install":
        run(prefix + ["build", "poster"], actual_env)
        if selected:
            run(prefix + ["pull", *selected], actual_env)
    elif command == "start":
        # Do not silently leave an old GPU service active when switching profiles.
        active = set()
        for status in ("running", "restarting", "paused", "removing"):
            output = run(
                all_prefix + ["ps", "--all", "--services", "--status", status],
                actual_env,
                capture=True,
            )
            active.update(output.splitlines())
        if active.intersection(PROFILE_SERVICES.values()) - set(selected):
            raise OpsError("unselected GPU service active; explicitly stop before switching")
        run(
            prefix
            + ["up", "-d"]
            + (["--no-build", "--pull", "never"] if pinned else ["--build"])
            + [
                "--wait",
                "--wait-timeout",
                str(wait_timeout),
                "poster",
                *selected,
            ],
            actual_env,
        )
    elif command == "stop":
        run(all_prefix + ["stop"], actual_env)
    elif command == "status":
        run(all_prefix + ["ps", "-a"], actual_env)
    elif command == "smoke":
        args = prefix + ["exec", "-T", "poster", "python", "-m", "scripts.model_smoke", *profiles]
        if infer:
            args.append("--infer")
        run(args, actual_env)


def execute_data_command(
    command, operands, *, stopped=False, sha256=None, backup=backup_volume, restore=restore_volume
):
    """Delegate to existing backup/recovery implementations without changing live mounts."""
    try:
        if command == "backup":
            if len(operands) != 1 or not stopped or sha256 is not None:
                raise OpsError("backup requires ARCHIVE --stopped")
            return backup(Path(operands[0]))
        if command == "restore":
            if len(operands) != 2 or not sha256 or stopped:
                raise OpsError("restore requires ARCHIVE NEW_VOLUME --sha256 DIGEST")
            return restore(Path(operands[0]), operands[1], sha256)
    except (BackupError, OSError) as exc:
        raise OpsError(str(exc)) from exc
    raise OpsError("unsupported data command")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "plan",
            "doctor",
            "install",
            "start",
            "stop",
            "status",
            "smoke",
            "backup",
            "restore",
        ],
    )
    parser.add_argument("operands", nargs="*")
    parser.add_argument("--stopped", action="store_true")
    parser.add_argument("--sha256")
    parser.add_argument("--profile", action="append", choices=ALL_PROFILES, default=[])
    parser.add_argument("--wait-timeout", type=int, default=1800)
    parser.add_argument("--infer", action="store_true")
    args = parser.parse_args()
    try:
        if not sys.platform.startswith("linux"):
            raise OpsError("native Linux is required")
        if args.command in {"backup", "restore"}:
            if args.profile or args.infer or args.wait_timeout != 1800:
                raise OpsError("model options are not supported for backup/restore")
            print(
                json.dumps(
                    execute_data_command(
                        args.command, args.operands, stopped=args.stopped, sha256=args.sha256
                    )
                )
            )
            return 0
        if args.operands or args.stopped or args.sha256 is not None:
            raise OpsError("data options are only supported for backup/restore")
        result = execute(
            args.command,
            args.profile,
            wait_timeout=args.wait_timeout,
            infer=args.infer,
        )
        if args.command == "plan":
            print(json.dumps(result))
    except OpsError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
