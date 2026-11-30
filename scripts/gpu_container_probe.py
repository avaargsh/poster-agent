"""Explicit NVIDIA container visibility probe; never pull images or load weights."""

from __future__ import annotations

import argparse
import json
import re

from scripts.deployment_preflight import PreflightError, run_command
from scripts.gpu_capacity import CapacityError, parse_inventory


class ProbeError(RuntimeError):
    pass


def probe_gpu(device: str, image: str, *, run=run_command) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,511}", image):
        raise ProbeError("invalid local image reference")
    try:
        aliases, _ = parse_inventory(
            run(
                [
                    "nvidia-smi",
                    "--query-gpu=index,uuid,memory.total,memory.free",
                    "--format=csv,noheader,nounits",
                ]
            )
        )
        uuid = aliases.get(device)
        if uuid is None:
            raise ProbeError("configured GPU unavailable")
        image_id = run(["docker", "image", "inspect", "--format", "{{.Id}}", image]).strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
            raise ProbeError("invalid local image identity")
        visible = run(
            [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--gpus",
                f"device={uuid}",
                "--env",
                "NVIDIA_DRIVER_CAPABILITIES=utility",
                "--entrypoint",
                "nvidia-smi",
                image_id,
                "--query-gpu=uuid",
                "--format=csv,noheader,nounits",
            ]
        )
        if visible.splitlines() != [uuid]:
            raise ProbeError("unexpected NVIDIA container device visibility")
    except (PreflightError, CapacityError) as exc:
        raise ProbeError("GPU container probe failed") from exc
    return {
        "status": "GPU_CONTAINER_VISIBLE",
        "gpu_uuid": uuid,
        "image_id": image_id,
        "container_gpu_visibility_verified": True,
        "cuda_compute_verified": False,
        "exclusive_gpu_ownership_verified": False,
        "model_load_verified": False,
        "inference_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--confirm-probe", action="store_true")
    args = parser.parse_args()
    if not args.confirm_probe:
        parser.error("--confirm-probe is required to start the temporary GPU container")
    try:
        print(json.dumps(probe_gpu(args.gpu, args.image)))
        return 0
    except ProbeError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
