# Optional pinned vision serving

Ordinary vLLM vision serving accepts an explicit immutable model and tokenizer revision via the optional Compose overlay. See https://docs.vllm.ai/en/v0.32.0/cli/serve/ and https://huggingface.co/docs/huggingface_hub/en/package_reference/environment_variables .

First prepare the exact public model revision using the model preparation container, and build the CPU application image. Finish all running tasks, stop all existing services using posterctl, and avoid concurrent cache writers or operator commands. Set the actual trusted model identifier and full lowercase commit SHA in the shell (the same values must be used for preparation, preflight and serving).

```bash
export VISION_MODEL=Qwen/Qwen2.5-VL-7B-Instruct
export POSTER_VISION_REVISION="$MODEL_REVISION"
export VISION_GPU=0
python3 -m scripts.posterctl stop
python3 -m scripts.pinned_vision
python3 -m scripts.posterctl doctor --profile vision
docker compose -f compose.yaml -f compose.vision-pinned.yaml --profile vision \
  up -d --no-build --pull never --wait --wait-timeout 1800 poster vision
```

Run each command only after the preceding one succeeds. Preflight validates the full SHA and the exact snapshot in the existing read-only cache; it does not prove weights or tokenizer completeness. The overlay pins both revisions, retains the same API model identifier, clears HF_TOKEN and sets HF_HUB_OFFLINE=1. This blocks Hugging Face Hub HTTP access in compatible libraries; it is not OS-level network isolation. The service still uses host networking. Preload the required images first; no image pull is allowed by the example start command. The app uses its normal local background or explicitly configured cloud provider, not an offline guarantee for all features.

This opt-in direct Compose command is not integrated into posterctl start or model_switch. Those commands use the base Compose file and do not preserve the pin. Stop before changing mode, and repeat the preflight before starting pinned vision. No automatic fallback, no actual model loading or runtime identity attestation in CPU CI. Omni image generation/editing configuration is unchanged; do not assume revision flags have equivalent diffusion semantics.

```bash
uv run --locked python -m pytest -q tests/test_pinned_vision.py
```
