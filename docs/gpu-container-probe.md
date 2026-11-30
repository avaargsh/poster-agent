# Explicit GPU container visibility probe

Before loading model weights, verify that the NVIDIA container runtime exposes the expected GPU to an already installed, trusted local image. Finish active work and serialize operator commands on the native Linux Docker host.

```bash
# Example only: use the actual already installed serving image.
python3 -m scripts.gpu_container_probe \
  --gpu 0 --image vllm/vllm-omni:v0.32.0 --confirm-probe
```

The command resolves the host GPU index or UUID from the existing strict inventory parser, inspects the local image ID and runs a temporary container pinned to that image ID and GPU UUID. It overrides the entrypoint with nvidia-smi, requests only NVIDIA utility capability, disables networking and image pulls, uses a read-only root filesystem and does not mount model or application volumes. The probe refuses unexpected visible GPU UUIDs. The existing command runner uses a 30-second timeout; on interruption inspect Docker status and clean up only the specific leftover probe container if necessary. The probe requires an image compatible with the NVIDIA runtime and nvidia-smi injection; failure does not identify the root cause.

A default visibility pass proves only that nvidia-smi observed exactly the requested GPU in the temporary container. It does not execute CUDA computation, verify exclusive ownership, attest the serving process, validate model memory fit, load weights or run inference. Run separately for each actual image and device before proceeding to the normal deployment doctor/start/smoke workflow. No paid GPU is required for mocked unit tests.

```bash
uv run --locked python -m pytest -q tests/test_gpu_container_probe.py
```

## Optional CUDA compute mode

On an otherwise quiescent GPU, with a trusted existing image containing Python and a CUDA-enabled PyTorch build:

```bash
python3 -m scripts.gpu_container_probe \
  --gpu 0 --image vllm/vllm-omni:v0.32.0 --compute --confirm-probe
```

This explicitly enables NVIDIA compute and utility capabilities. The same temporary container verifies the exact GPU UUID via nvidia-smi, removes any inherited CUDA visibility mask before importing PyTorch, requires exactly one available CUDA device, computes the sum of the squares of four integers on cuda:0 (expected 30), synchronizes and validates the returned JSON. The command may allocate a CUDA context and consumes some GPU resources; no model weights, network, or paid API are involved. The existing runner timeout is 30 seconds including startup. A compute pass is a minimal PyTorch CUDA compatibility observation for this image/device, not a throughput benchmark, attention kernel validation, model fit test, or runtime identity attestation. Mocked receipt tests do not establish real CUDA execution.
