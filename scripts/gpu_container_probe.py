"""Explicit NVIDIA container visibility and optional CUDA compute probe."""

from __future__ import annotations

import argparse
import json
import re

from scripts.deployment_preflight import PreflightError, run_command
from scripts.gpu_capacity import CapacityError, parse_inventory

_CUDA_PROBE = """
import json
import os
import subprocess
import sys

uuid = sys.argv[1]
visible = subprocess.check_output(
    ["nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader,nounits"],
    text=True, timeout=10,
).splitlines()
if visible != [uuid]:
    raise RuntimeError("unexpected GPU visibility")
os.environ.pop("CUDA_VISIBLE_DEVICES", None)
import torch
if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
    raise RuntimeError("expected exactly one CUDA device")
x = torch.tensor([1, 2, 3, 4], device="cuda:0", dtype=torch.int32)
value = x.square().sum().item()
torch.cuda.synchronize()
if value != 30:
    raise RuntimeError("unexpected CUDA result")
print(json.dumps({"gpu_uuid": uuid, "sum": value}))
"""


class ProbeError(RuntimeError):
    pass


def probe_gpu(device: str, image: str, *, compute: bool = False, run=run_command) -> dict:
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
        capabilities = "compute,utility" if compute else "utility"
        args = [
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
            f"NVIDIA_DRIVER_CAPABILITIES={capabilities}",
        ]
        if compute:
            args.extend(["--entrypoint", "python", image_id, "-c", _CUDA_PROBE, uuid])
        else:
            args.extend(
                [
                    "--entrypoint",
                    "nvidia-smi",
                    image_id,
                    "--query-gpu=uuid",
                    "--format=csv,noheader,nounits",
                ]
            )
        visible = run(args)
        if compute:
            try:
                receipt = json.loads(visible)
            except (ValueError, TypeError) as exc:
                raise ProbeError("invalid CUDA compute receipt") from exc
            if (
                not isinstance(receipt, dict)
                or set(receipt) != {"gpu_uuid", "sum"}
                or receipt["gpu_uuid"] != uuid
                or type(receipt["sum"]) is not int
                or receipt["sum"] != 30
            ):
                raise ProbeError("unexpected CUDA compute receipt")
        elif visible.splitlines() != [uuid]:
            raise ProbeError("unexpected NVIDIA container device visibility")
    except (PreflightError, CapacityError) as exc:
        raise ProbeError("GPU container probe failed") from exc
    return {
        "status": "GPU_CONTAINER_COMPUTE_OK" if compute else "GPU_CONTAINER_VISIBLE",
        "gpu_uuid": uuid,
        "image_id": image_id,
        "container_gpu_visibility_verified": True,
        "cuda_compute_verified": compute,
        "exclusive_gpu_ownership_verified": False,
        "model_load_verified": False,
        "inference_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--compute", action="store_true", help="run a tiny CUDA tensor calculation")
    parser.add_argument("--confirm-probe", action="store_true")
    args = parser.parse_args()
    if not args.confirm_probe:
        parser.error("--confirm-probe is required to start the temporary GPU container")
    try:
        print(json.dumps(probe_gpu(args.gpu, args.image, compute=args.compute)))
        return 0
    except ProbeError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
