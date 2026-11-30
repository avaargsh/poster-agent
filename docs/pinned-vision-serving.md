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

The preferred operator workflow now uses an explicit exported POSTER_VISION_REVISION with posterctl:

```bash
export VISION_MODEL=Qwen/Qwen2.5-VL-7B-Instruct
export POSTER_VISION_REVISION="$MODEL_REVISION"
export VISION_GPU=0
python3 -m scripts.posterctl install --profile vision
python3 -m scripts.posterctl doctor --profile vision
python3 -m scripts.posterctl start --profile vision
# Alternative after all active work is finished:
python3 -m scripts.model_switch vision --gpu 0 --min-free-mib 16000 --confirm-stopped-work
```

The free-memory value is an example only. Run each command only after the preceding command succeeds; explicit install can pull/build images but does not download model weights. With vision selected and the shell pin set, doctor/start validate the exact model snapshot and use the pinned Compose overlay. Start uses --no-build and --pull never. An invalid or empty exported pin is rejected rather than silently falling back. A pin in a .env file alone does not opt in: export it in the shell. When switching to a non-vision profile, the vision pin has no effect; switching back with the same exported pin selects the same revision. Stop/status remain available with a malformed pin. To intentionally return to unpinned serving, stop the services, then unset POSTER_VISION_REVISION. The model switch confirmation is an operator declaration, not automatic workload draining. Stop before changing mode, and repeat the preflight before starting pinned vision. No automatic fallback, no actual model loading or runtime identity attestation in CPU CI. Omni image generation/editing configuration is unchanged; do not assume revision flags have equivalent diffusion semantics.

```bash
uv run --locked python -m pytest -q tests/test_pinned_vision.py
```

## Optional trusted content check

Export the independently retained aggregate digest from the manifest inspection of the exact model and revision:

```bash
export POSTER_VISION_MANIFEST_SHA256="$TRUSTED_MANIFEST_SHA256"
python3 -m scripts.posterctl doctor --profile vision
python3 -m scripts.posterctl start --profile vision
```

When set, the read-only pinned vision preflight hashes the snapshot and requires both a matching digest and an explicitly verified receipt before proceeding. A configured digest without a revision, a malformed digest, a missing file or an unverified/mismatched receipt blocks the operation. Unset the digest to intentionally use structural-only checking; an empty value is not a valid digest. The same shell configuration is forwarded through model_switch, which performs doctor before stopping and start preflight after memory observation. Hashing may therefore read the full weights more than once. Use a trusted, quiesced cache, do not regenerate a trusted baseline to bypass mismatch, and rebuild the local application image to include the manifest-capable inspector before using this option. This is local baseline consistency, not remote authenticity or runtime attestation.
