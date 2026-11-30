# Read-only deployment configuration plan

Run from the repository root on Linux with Docker Compose v2 installed. Plan resolves the actual selected Compose configuration using the same pin/overlay selection as doctor and start; it does not contact the GPU inventory, build or pull images, start containers, access model weights, or print the resolved environment.

```bash
# CPU-only application
python3 -m scripts.posterctl plan

# Single GPU, run one profile at a time
export GENERATION_GPU=0 EDIT_GPU=0 VISION_GPU=0
python3 -m scripts.posterctl plan --profile generate
python3 -m scripts.posterctl plan --profile edit
python3 -m scripts.posterctl plan --profile vision

# Three distinct GPUs, simultaneous profiles
export GENERATION_GPU=0 EDIT_GPU=1 VISION_GPU=2
python3 -m scripts.posterctl plan --profile generate --profile edit --profile vision
```

For pinned serving, export the actual 40-character revision variables and optional trusted manifest digests described in [pinned Omni serving](pinned-omni-serving.md) and [pinned vision serving](pinned-vision-serving.md). Do not export empty pin/digest placeholders. Plan reports selected services, configured GPU identifiers, pin status, revision, manifest configuration presence and selected Compose file names. It refuses unexpected enabled services, malformed pins, invalid device strings and duplicate configured device strings. Device aliases (e.g. ordinal 0 and its GPU UUID) may refer to the same GPU; only doctor can resolve the real inventory. Plan is a configuration-only check, not a cache, GPU availability, model loading, or runtime compatibility attestation. It does not print the full Compose JSON, API keys, or environment.

After preparing the selected images and weights, run doctor and then start for the same profile/environment. Use model_switch for explicit single-GPU switching after active work finishes.
