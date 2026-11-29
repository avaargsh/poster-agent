# CPU model preparation container

The optional helper prepares public model weights directly in the existing Compose model cache. It is a separate project, with no application service, published ports, GPU allocation, or automatic restart. Its Hugging Face SDK version is pinned to 1.24.0; transitive dependencies and base-image digest are not locked.

Run from the repository root on a trusted single-user Linux Docker host. Stop all model services and any other cache writer first. The cache volume must already exist and be the standard local volume; the preparation Compose file marks it external and does not create it.

```bash
python3 -m scripts.model_cache
docker compose -f compose.model-prepare.yaml build model-prepare

# Explicitly set the actual immutable revision; the byte floor below is an example.
docker compose -f compose.model-prepare.yaml run --rm --no-deps --pull never \
  model-prepare Qwen/Qwen-Image "$MODEL_REVISION" \
  --min-free-bytes 107374182400 --confirm-download
```

The helper uses the same volume as generation, editing, and vision services. It does not mount application data, pass an HF token, or invoke GPU inference. Its root filesystem is read-only; the cache is intentionally writable. Network access is necessary for an explicit public download. Do not run concurrent preparation or model-serving commands. Initial build downloads the helper dependencies; the actual model download can be large and may leave incomplete files after a failure.

Verify the local snapshot independently using the same helper image with no network and a read-only cache mount:

```bash
docker run --rm --pull=never --network=none --read-only --entrypoint python \
  --mount type=volume,source=poster-agent_model-cache,target=/cache,readonly,volume-nocopy \
  poster-model-prepare:1.24.0 -m scripts.model_snapshot /cache \
  Qwen/Qwen-Image "$MODEL_REVISION"
```

See [model preparation](model-prepare.md) and [cache verification](model-cache-verification.md). CI checks the real helper image, SDK signature, Compose contract, confirmation and capacity rejection, and synthetic snapshot inspection. It does not download any model weights or verify actual model loading. Runtime model Revision/offline serving configuration remains separate.
