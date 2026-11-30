# Optional fixed-snapshot Omni serving candidate

The ordinary vLLM vision pin is unchanged. For generation/edit, the opt-in overlays use an exact local Hugging Face snapshot directory and an unchanged public model alias, rather than assuming diffusion loaders honor the ordinary vLLM revision flags. The upstream Omni implementation supports local model paths; the exact configured image's CLI, alias behavior and actual pipeline loading still need hardware/runtime validation.

```bash
# Prepare the exact revision with the CPU model preparation container first.
export OMNI_GENERATION_MODEL=Qwen/Qwen-Image
export POSTER_GENERATE_REVISION="$GENERATION_REVISION"
# Optional trusted manifest digest:
# export POSTER_GENERATE_MANIFEST_SHA256="$TRUSTED_GENERATION_DIGEST"
export GENERATION_GPU=0

python3 -m scripts.posterctl install --profile generate
python3 -m scripts.posterctl doctor --profile generate
python3 -m scripts.posterctl start --profile generate
```

For edit use OMNI_EDIT_MODEL (default Qwen/Qwen-Image-Edit-2511), POSTER_EDIT_REVISION and optional POSTER_EDIT_MANIFEST_SHA256, EDIT_GPU, and --profile edit. Use actual full commit SHAs. Finish active work before stopping/switching services, and run each command only after the previous one succeeds. A pin must be explicitly exported in the shell. Missing or malformed pins with a configured digest block startup. Unselected pins do not alter other profiles. Install is explicit and may pull/build images. Pinned start uses no-build and pull never; prepare all selected images beforehand. Model switch forwards the same environment.

Posterctl derives the local snapshot path from the validated model and revision, applies only the selected overlay, and calls the existing read-only snapshot/manifest inspector. It does not mount the snapshot directly or copy weights; the HF cache remains shared. HF_HUB_OFFLINE is a library setting, not network isolation. The overlay proposes --served-model-name to retain the existing application API model identifier. The CPU smoke verifies real Compose parsing, but mocks command execution (no GPU inspection, model image pull, startup or inference). A successful CPU smoke is not proof that the configured Omni image supports the proposed command. Do not use this as a production runtime compatibility attestation.

Upstream references: https://docs.vllm.ai/projects/vllm-omni/en/latest/api/vllm_omni/entrypoints/cli/serve/ and https://github.com/vllm-project/vllm-omni/blob/main/vllm_omni/entrypoints/openai/api_server.py .

```bash
uv run --locked python -m pytest -q tests/test_pinned_omni.py tests/test_posterctl.py
```
