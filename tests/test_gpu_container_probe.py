"""An explicit probe verifies only the selected GPU's container visibility."""

import json

import pytest

from scripts.gpu_container_probe import ProbeError, probe_gpu

UUID = "GPU-1234abcd"
IMAGE_ID = "sha256:" + "a" * 64


def fake_runtime(*, visible=UUID, image_id=IMAGE_ID):
    calls = []

    def run(args):
        calls.append(args)
        if args[0] == "nvidia-smi":
            return f"0, {UUID}, 24000, 20000\n1, GPU-5678abcd, 24000, 16000\n"
        if args[:3] == ["docker", "image", "inspect"]:
            return image_id + "\n"
        if args[:2] == ["docker", "run"]:
            return visible + "\n"
        raise AssertionError(args)

    return calls, run


def test_probe_pins_local_image_and_exact_gpu():
    calls, run = fake_runtime()
    report = probe_gpu("0", "vllm/vllm-omni:v0.32.0", run=run)
    assert report["status"] == "GPU_CONTAINER_VISIBLE"
    assert report["gpu_uuid"] == UUID
    assert report["image_id"] == IMAGE_ID
    assert report["cuda_compute_verified"] is False
    assert report["model_load_verified"] is False
    args = calls[-1]
    assert args[args.index("--gpus") + 1] == "device=" + UUID
    assert "--pull=never" in args
    assert "--network=none" in args
    assert "--read-only" in args
    assert IMAGE_ID in args
    assert "vllm/vllm-omni:v0.32.0" not in args


@pytest.mark.parametrize("visible", ["", "GPU-other", UUID + "\nGPU-other", UUID + "\n" + UUID])
def test_unexpected_container_devices_rejected(visible):
    _, run = fake_runtime(visible=visible)
    with pytest.raises(ProbeError, match="visibility"):
        probe_gpu(UUID, "local-model:tag", run=run)


def test_missing_gpu_never_starts_container():
    calls, run = fake_runtime()
    with pytest.raises(ProbeError, match="unavailable"):
        probe_gpu("9", "local-model:tag", run=run)
    assert len(calls) == 1


def test_bad_local_image_identity_never_runs():
    calls, run = fake_runtime(image_id="not-a-digest")
    with pytest.raises(ProbeError, match="image"):
        probe_gpu("0", "local-model:tag", run=run)
    assert len(calls) == 2


@pytest.mark.parametrize("image", ["", "--all", "example image", "/tmp/image"])
def test_invalid_image_reference_rejected_without_commands(image):
    calls, run = fake_runtime()
    with pytest.raises(ProbeError, match="image"):
        probe_gpu("0", image, run=run)
    assert not calls


def test_cuda_probe_requires_exact_compute_receipt():
    calls, run = fake_runtime(visible=json.dumps({"gpu_uuid": UUID, "sum": 30}))
    report = probe_gpu("0", "local-model:tag", compute=True, run=run)
    assert report["status"] == "GPU_CONTAINER_COMPUTE_OK"
    assert report["cuda_compute_verified"] is True
    assert report["model_load_verified"] is False
    args = calls[-1]
    assert "NVIDIA_DRIVER_CAPABILITIES=compute,utility" in args
    assert args[args.index("--entrypoint") + 1] == "python"
    assert args[-1] == UUID
    assert "--network=none" in args
    assert "--pull=never" in args


@pytest.mark.parametrize(
    "receipt",
    [
        {},
        {"gpu_uuid": "GPU-other", "sum": 30},
        {"gpu_uuid": UUID, "sum": 29},
        {"gpu_uuid": UUID, "sum": 30.0},
        {"gpu_uuid": UUID, "sum": 30, "extra": True},
    ],
)
def test_cuda_probe_rejects_invalid_receipt(receipt):
    _, run = fake_runtime(visible=json.dumps(receipt))
    with pytest.raises(ProbeError, match="compute"):
        probe_gpu(UUID, "local-model:tag", compute=True, run=run)


def test_cuda_probe_rejects_non_json_output():
    _, run = fake_runtime(visible=UUID)
    with pytest.raises(ProbeError, match="compute"):
        probe_gpu(UUID, "local-model:tag", compute=True, run=run)
