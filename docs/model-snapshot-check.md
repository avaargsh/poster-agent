# Fixed model snapshot inspection

Use the offline structural check before attempting GPU startup. It accepts the HF_HOME directory containing hub/models--namespace--model/snapshots and an explicit 40-character lowercase commit SHA. It never resolves a moving branch or downloads weights. All pinned model preparation and serving paths share the same repository identifier validation. Names containing ambiguous cache delimiters (double hyphens), double dots, leading/trailing dots or hyphens, or components longer than 96 characters are rejected before reading or downloading a snapshot.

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

A passing result requires an existing revision directory, nonempty root config.json or model_index.json, at least one nonempty safetensors file, and regular files or file symlinks targeting that repository's blobs. Broken links and directory symlinks are rejected. Logical bytes count each snapshot file (including repeated references), not physical disk usage. This is not a complete remote file manifest, digest verification, cryptographic provenance, model compatibility, or successful offline loading. Use only trusted cache data, with no concurrent cache modifications. Ordinary vLLM vision serving now supports an explicit pinned revision; do not infer runtime identity from this check. See [pinned vision serving](pinned-vision-serving.md).

```bash
uv run --locked python -m pytest -q tests/test_model_snapshot.py
```

## Optional content manifest

Generate a deterministic local manifest and its aggregate SHA256 on a trusted, quiesced cache:

```bash
python3 -m scripts.model_snapshot /path/to/hf-home Qwen/Qwen-Image "$MODEL_REVISION" --manifest
```

The canonical manifest binds the model identifier, revision, schema version and sorted relative file paths, sizes and SHA256 of every present file. Files are hashed incrementally. Normal structural inspection does not hash weights. Store the manifest receipt and digest independently on trusted storage after validating the source. Later, compare against that previously trusted digest:

```bash
python3 -m scripts.model_snapshot /path/to/hf-home Qwen/Qwen-Image "$MODEL_REVISION" --expected-manifest-sha256 "$TRUSTED_MANIFEST_SHA256"
```

A digest mismatch returns BLOCKED and a nonzero exit status. Generating a manifest by itself does not verify integrity. The matching trusted digest proves consistency with that recorded local file set, not completeness against the remote repository, signed provenance, runtime revision, or successful model loading. Large weights require substantial disk read time; avoid concurrent writers and do not use this as a race-proof verification of an untrusted cache. The default serving preflight remains structural-only; content verification is an explicit operator step.
