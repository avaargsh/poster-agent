# Model cache verification

The model cache capacity inspector uses an existing local application image and a read-only mount of the standard local Docker model-cache volume. It does not download model weights, validate model snapshots, or reserve disk space.

The [Model cache smoke](../.github/workflows/model-cache-smoke.yml) workflow runs on a disposable Linux CPU runner. It builds the app, verifies a missing volume is not created by inspection, creates a synthetic cache, checks real filesystem capacity and minimum-free-byte rejection, then verifies the original sentinel bytes and directory entries are unchanged. Only the disposable test volume is removed.

Run manually via workflow_dispatch, or on relevant pull requests via ready_for_review or ci:cache. A successful run proves the local cache inspection path, not real model download or GPU inference.
