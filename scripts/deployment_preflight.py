"""Read-only Linux deployment preflight. No image pull, model load or container start."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

PROFILE_SERVICES = {"generate": "image-generation", "edit": "image-edit", "vision": "vision"}


class PreflightError(RuntimeError):
    pass


def resolve_allocations(services, aliases):
    allocations = {}
    for name, service in services.items():
        try:
            devices = service["deploy"]["resources"]["reservations"]["devices"]
            device = devices[0]
            ids = device["device_ids"]
            if len(devices) != 1 or len(ids) != 1 or device["driver"] != "nvidia":
                raise ValueError
            gpu = aliases.get(str(ids[0]))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise PreflightError(f"{name}: expected exactly one NVIDIA GPU") from exc
        if gpu is None:
            raise PreflightError(f"{name}: configured GPU unavailable")
        if gpu in allocations.values():
            raise PreflightError(f"{name}: GPU collision")
        allocations[name] = gpu
    return allocations


def run_command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=30, check=True)
        return result.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        # Compose output may include expanded credentials: never print stderr/stdout.
        raise PreflightError(f"{args[0]} {args[1]} failed") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append", choices=list(PROFILE_SERVICES), default=[])
    args = parser.parse_args()
    try:
        if not sys.platform.startswith("linux"):
            raise PreflightError("native Linux is required")
        run_command(["docker", "info", "--format", "{{.ServerVersion}}"])
        prefix = ["docker", "compose"]
        for profile in dict.fromkeys(args.profile):
            prefix.extend(["--profile", profile])
        try:
            config = json.loads(run_command(prefix + ["config", "--format", "json"]))
            services = config["services"]
            selected = {PROFILE_SERVICES[p]: services[PROFILE_SERVICES[p]] for p in args.profile}
        except (KeyError, TypeError, ValueError) as exc:
            raise PreflightError("invalid resolved Compose services") from exc
        aliases = {}
        memory = {}
        if selected:
            listing = run_command(
                [
                    "nvidia-smi",
                    "--query-gpu=index,uuid,memory.total,memory.free",
                    "--format=csv,noheader,nounits",
                ]
            )
            for line in listing.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) != 4:
                    raise PreflightError("invalid NVIDIA GPU inventory")
                index, uuid, total, free = parts
                aliases.update({index: uuid, uuid: uuid})
                memory[uuid] = {"total_mib": total, "free_mib": free}
        allocations = resolve_allocations(selected, aliases)
        print(
            json.dumps(
                {
                    "status": "PREFLIGHT_OK",
                    "allocations": allocations,
                    "gpu_memory": {name: memory[uuid] for name, uuid in allocations.items()},
                    "container_gpu_runtime_verified": False,
                    "model_memory_fit_verified": False,
                }
            )
        )
        return 0
    except PreflightError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
