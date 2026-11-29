# Explicit pinned public model preparation

This optional CPU-side tool uses the Hugging Face Hub snapshot_download API and the existing local snapshot inspector. It does not change the locked application dependency set. Use a separate Python environment with a compatible huggingface-hub version (e.g. an operator-reviewed 1.24.0) and an existing trusted cache directory.

```bash
# Supply the actual model repository commit SHA, not main or a tag.
# The byte floor is an operator-specified example, not a model size estimate.
uv run --no-project --with 'huggingface-hub==1.24.0' python -m scripts.model_prepare \
  /path/to/hf-home Qwen/Qwen-Image "$MODEL_REVISION" \
  --min-free-bytes 107374182400 --confirm-download
```

The tool validates the full revision, checks local filesystem headroom, passes the exact revision to the public Hugging Face endpoint with token=False, and checks the returned snapshot path and local structure. It never launches model inference, downloads automatically on app startup, or retries at the orchestration layer. The SDK may perform its own retries or return a cached snapshot; the receipt does not prove fresh network transfer. Download can consume substantial storage, bandwidth and time; partial files may remain after failure. Do not run alongside another cache writer. Only trusted public models and trusted cache directories are supported.

The result proves local structural checks, not a complete remote manifest, weight hashes, runtime revision identity, or successful offline loading. This command works on an operator-accessible filesystem; it does not yet populate the Docker named volume automatically or change Compose flags. Do not mount or manipulate Docker's internal volume path directly.

API reference: https://huggingface.co/docs/huggingface_hub/package_reference/file_download

```bash
uv run --locked python -m pytest -q tests/test_model_prepare.py tests/test_model_snapshot.py
```
