# Model-preparation base image provenance

This digest-only follow-on to #294 leaves the isolated CPU helper's Python
tag, build steps, dependency pins, entry point and Compose unchanged.

- Docker Official Image: `python:3.12-slim-bookworm`.
- Image-index digest: `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`.
- `linux/amd64` image-manifest digest: `sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d`.
- Image config identifies Python `3.12.16`.

Resolved the current tag through the publisher's registry on 2026-12-07 UTC,
verified the index bytes and the selected AMD64 manifest and config against
their SHA-256 digests, then checked that the tag still resolved to that index.
This is tag-resolution evidence, not proof of a historical build, a publisher
signature, ARM64 execution, or a vulnerability scan.

The static test covers external `FROM` references in both Dockerfiles.
A pinned helper container build remains a separate validation step. No
model layers, weights, inference or GPU workloads were run for this change.
The external monitoring and inference references in Compose are separate scope.
