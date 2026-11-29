# Fixed model snapshot inspection

Use the offline structural check before attempting GPU startup. It accepts the HF_HOME directory containing hub/models--namespace--model/snapshots and an explicit 40-character lowercase commit SHA. It never resolves a moving branch or downloads weights.

```bash
python3 -m scripts.model_snapshot /path/to/hf-home Qwen/Qwen-Image "$MODEL_REVISION"
```

For an existing standard local Compose cache and a built application image, a trusted local operator can run the same check in an isolated read-only container:

```bash
# First inspect the existing cache; do not create or replace volumes concurrently.
python3 -m scripts.model_cache
docker run --rm --pull=never --network=none --read-only --user=0:0 \
  --cap-drop=ALL --security-opt=no-new-privileges \
  --mount type=volume,source=poster-agent_model-cache,target=/cache,readonly,volume-nocopy \
  --entrypoint python poster-agent-poster -m scripts.model_snapshot \
  /cache Qwen/Qwen-Image "$MODEL_REVISION"
```

A passing result requires an existing revision directory, nonempty root config.json or model_index.json, at least one nonempty safetensors file, and regular files or file symlinks targeting that repository's blobs. Broken links and directory symlinks are rejected. Logical bytes count each snapshot file (including repeated references), not physical disk usage. This is not a complete remote file manifest, digest verification, cryptographic provenance, model compatibility, or successful offline loading. Use only trusted cache data, with no concurrent cache modifications. The existing Compose model serving configuration does not yet pin this revision; do not infer runtime identity from this check.

```bash
uv run --locked python -m pytest -q tests/test_model_snapshot.py
```
