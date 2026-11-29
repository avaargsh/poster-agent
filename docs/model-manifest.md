# Local model snapshot SHA256 manifest

The manifest command compares a fixed-revision cache snapshot to an independently retained baseline. It reuses the structural inspector's path and blob-link validation, hashes each logical file with streaming SHA256, and records a sorted file list with lengths and hashes.

```bash
# Create a baseline only after verifying the model source independently.
# Use a new file outside the cache; avoid overwriting a previously trusted baseline.
(set -o noclobber; python3 -m scripts.model_manifest build /path/to/hf-home \
  Qwen/Qwen-Image "$MODEL_REVISION" > ./model-manifest.json)
# Later, compare the same immutable revision against the retained baseline.
python3 -m scripts.model_manifest verify /path/to/hf-home \
  Qwen/Qwen-Image "$MODEL_REVISION" --manifest ./model-manifest.json
```

Build writes JSON to stdout and never writes the snapshot. Retain the baseline separately, protect it against unauthorized modification, and check the build exit code before trusting the file. A failure may leave a redirected file containing an error receipt; do not reuse it as a baseline. Verify requires exact equality of schema, model, revision, file paths, lengths and SHA256 values. Missing, extra or changed files are rejected. Invalid structures and escaping links are rejected by the existing inspector. The input manifest is bounded to 64 MiB.

Hashing large weights can require substantial CPU I/O. Only trusted local, quiesced caches are supported; stop concurrent writers. The manifest is not an upstream signed manifest, proof of full remote file coverage, model weight authenticity, or runtime attestation. It detects changes relative to the retained baseline only. Do not regenerate a baseline merely to make a failed check pass. Automatic startup integration is intentionally not included.

```bash
uv run --locked python -m pytest -q tests/test_model_manifest.py tests/test_model_snapshot.py
```
