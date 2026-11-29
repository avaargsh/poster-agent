"""Explicit operator-driven model switch on one GPU; no automatic inference."""

from __future__ import annotations

import argparse
import json
import os
import time

from scripts.deployment_preflight import PROFILE_SERVICES, PreflightError, run_command
from scripts.gpu_capacity import THRESHOLDS, CapacityError, parse_inventory
from scripts.posterctl import OpsError, execute

GPU_VARIABLES = {"generate": "GENERATION_GPU", "edit": "EDIT_GPU", "vision": "VISION_GPU"}


class SwitchError(RuntimeError):
    pass


def read_inventory() -> str:
    return run_command(
        [
            "nvidia-smi",
            "--query-gpu=index,uuid,memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ]
    )


def switch_model(
    profile: str,
    device: str,
    minimum_free_mib: int,
    *,
    env=None,
    inventory=read_inventory,
    operator=execute,
    release_timeout=120,
    wait_timeout=1800,
    clock=time.monotonic,
    sleep=time.sleep,
) -> dict:
    if profile not in PROFILE_SERVICES:
        raise SwitchError("unsupported model profile")
    if type(minimum_free_mib) is not int or not 1 <= minimum_free_mib <= 999999999:
        raise SwitchError("minimum free memory must be a positive integer in MiB")
    if type(release_timeout) is not int or not 1 <= release_timeout <= 3600:
        raise SwitchError("release timeout must be within 1..3600 seconds")
    if type(wait_timeout) is not int or not 1 <= wait_timeout <= 7200:
        raise SwitchError("start timeout must be within 1..7200 seconds")
    try:
        aliases, memory = parse_inventory(inventory())
        uuid = aliases.get(device)
        if uuid is None:
            raise SwitchError("configured GPU unavailable")
        if minimum_free_mib > memory[uuid]["total_mib"]:
            raise SwitchError("requested free memory exceeds GPU total")
        actual_env = dict(os.environ if env is None else env)
        actual_env[GPU_VARIABLES[profile]] = uuid
        threshold = THRESHOLDS[PROFILE_SERVICES[profile]]
        # Validate Docker/config/device before interrupting the running application.
        # The target memory floor is deliberately checked only after stopping.
        actual_env.pop(threshold, None)
        operator("doctor", [profile], env=actual_env, wait_timeout=wait_timeout)
        operator("stop", [], env=actual_env, wait_timeout=wait_timeout)
        deadline = clock() + release_timeout
        while True:
            _, memory = parse_inventory(inventory())
            if uuid not in memory:
                raise SwitchError("selected GPU disappeared after stop")
            free = memory[uuid]["free_mib"]
            if clock() >= deadline:
                raise SwitchError("free memory threshold not observed before timeout")
            if free >= minimum_free_mib:
                break
            sleep(min(2, max(0, deadline - clock())))
        # Recheck the same floor via the normal startup preflight.
        actual_env[threshold] = str(minimum_free_mib)
        operator("start", [profile], env=actual_env, wait_timeout=wait_timeout)
        return {
            "status": "SWITCH_STARTED",
            "profile": profile,
            "gpu_uuid": uuid,
            "observed_free_mib": free,
            "minimum_free_mib": minimum_free_mib,
            "model_memory_fit_verified": False,
            "exclusive_gpu_ownership_verified": False,
            "inference_verified": False,
        }
    except (CapacityError, PreflightError, OpsError) as exc:
        raise SwitchError(str(exc)) from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILE_SERVICES)
    parser.add_argument("--gpu", required=True)
    parser.add_argument("--min-free-mib", required=True, type=int)
    parser.add_argument("--release-timeout", type=int, default=120)
    parser.add_argument("--wait-timeout", type=int, default=1800)
    parser.add_argument("--confirm-stopped-work", action="store_true")
    args = parser.parse_args()
    if not args.confirm_stopped_work:
        parser.error("confirm all active work is finished with --confirm-stopped-work")
    try:
        result = switch_model(
            args.profile,
            args.gpu,
            args.min_free_mib,
            release_timeout=args.release_timeout,
            wait_timeout=args.wait_timeout,
        )
        print(json.dumps(result))
        return 0
    except SwitchError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
