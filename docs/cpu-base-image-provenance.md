# CPU base image digest provenance

Scope: #289, independent follow-on to #292 at `ac92d2ce987c104b55be03e16749527c6ce895c0`. Pin the exact two external image references used by the existing main Dockerfile, without changing version tags, build steps, or internal stages.

| Image tag | Digest observed in both successful builds |
| --- | --- |
| ghcr.io/astral-sh/uv:0.13.10 | sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f |
| docker.io/library/python:3.12.16-slim-trixie | sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 |

Evidence: [default CPU build](https://github.com/avaargsh/poster-agent/actions/runs/47788158653/job/146523441731) at 2026-12-07 09:20 UTC and [OCR CPU build](https://github.com/avaargsh/poster-agent/actions/runs/47788158653/job/146523441226) at 09:17 UTC. Both BuildKit logs explicitly report the same FROM and resolve digest for each image. The source tag resolution was observed in successful builds; this is not an independently verified registry index/platform manifest or publisher signature. Rebuild both CPU targets with exact digest references before accepting the candidate. Do not infer ARM64 compatibility, reproducibility of apt packages, or absence of vulnerabilities.

Refresh policy: resolve the intended upstream tag against the publisher registry, inspect platform manifests and upstream provenance, record the new digest and reason (including security updates), then rerun both CPU gates and relevant regression tests. No automatic mutable fallback on resolution failure. Do not pin an unverified digest from a different image or architecture.

Remaining scope: model-preparation Dockerfile and external Compose image references, registry/platform provenance, OS package update and snapshot policy, SBOM and vulnerability audit. Real OCR model invocation, GPU workloads, release, and main writes are not authorized by this change.
