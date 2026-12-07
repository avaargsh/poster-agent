# CPU runtime component inventory

Refs #289. Follow-on to digest-pinned CPU builds at 46b88cf9ac7792e3546f68aab5c73d4c09f430d7, run 47790847101 (both targets passed). Capture after normal successful smoke tests from the running selected Compose service before cleanup.

Each target archives exact source/workflow/run/attempt, target, local image configuration ID, OS and architecture, Dockerfile and lock digests, pinned external FROM lines, dpkg package/version/architecture/status rows, and sorted installed Python distribution names and versions from both system and app interpreters. A separate SHA256SUMS binds the four files. The host validates basic nonempty/schema assertions. No container environment, config dump, credentials, model data, or package download URLs are archived. No extra scanner downloads, model calls or GPU work.

This is a **component inventory**, not a complete SPDX/CycloneDX SBOM, signature, vulnerability result, file inventory, transitive provenance or proof of reproducibility. It omits unmanaged binaries, native/file ownership relationships and other components not reported by these package databases. The local image configuration ID is not a registry manifest digest. Later compare actual inventories to dependency locks and generate a standard SBOM and vulnerability scan using a verified tool and advisory database identity. Review findings before release; do not waive unknown or unsupported coverage.

Both CPU targets must pass on the exact new source, with independently verified artifact metadata, SHA256SUMS and package inventory scope. Do not claim acceptance merely because the workflow is registered. No real OCR inference in labeled PR runs. Main and frozen integration remain unchanged.
