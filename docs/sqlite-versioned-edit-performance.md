# V3 edit transaction performance: baseline and optimization contract

Scope: #288, independent follow-on to frozen #287. This is a design proposal, not an implemented optimization or release authorization.

## Observed baseline
Exact source 846a081c9cce3d08ef48ee7761643825164024c5, focused run [47786542681](https://github.com/avaargsh/poster-agent/actions/runs/47786542681), archive 16045315922. One round of synthetic fixture tests: 30 attempts, 19 commits, 11 expected revision conflicts. For eight independent documents, max transaction entry 1332.19 ms and end-to-end 1472.06 ms; committed render share median 53.60%. Entry time includes connection setup, not just SQLite lock wait. Not an SLA. The new opt-in lane collects five fresh fixture rounds (40 scenario records, 150 attempts expected) with separate logs and unchanged test semantics. Use per-scenario distributions and round variation; small tail samples remain exploratory.

## Existing authority
`DesignRepository.apply_versioned_commands` begins an immediate write transaction. The context validates the root candidate, measured preview, asset content, template record and parent-link chain. It looks up command identity before revision CAS, checks revision limit, profile and brand policy, and validates current snapshot. SetText composes a native candidate; RestoreRevision reuses exact historical bytes. Transition and preview validation precede one atomic revision append and head update.

## Proposed narrow change (not yet implemented)
1. For a new SetText only, load a consistent read snapshot using an explicit read transaction, including the root, current binding, catalog, verified asset bytes and command fingerprint. Close the read connection before rendering. Preserve existing replay/conflict/error precedence; RestoreRevision can retain the current path.
2. Compute the candidate from immutable snapshot inputs outside any write transaction. Do not expose a mutable or caller-supplied prepared result.
3. Enter BEGIN IMMEDIATE, reload authoritative context, check committed command identity first (replay identical command, reject mismatched fingerprint), then revalidate expected revision, history limit, profile/brand policy, root and current binding, and asset/catalog identity. If any required input changed, fail closed; never silently rebase the title.
4. Validate title/brand transition, receipt and PNG against the authoritative snapshot, append the revision and advance the head in one transaction. Do not transfer approval, weaken history integrity, or change schema. Ensure prepared work is discarded on conflict and rollback.

## Required tests before change
- Deterministic event/barrier test: while a renderer is paused, another document can commit; verify both edits and protected nodes. Do not assert wall-clock speed.
- Same document competing commands and same-command replay race: exactly one append, identical replay result, stale command rejected; changed fingerprint rejected even if stale. Reject any changed snapshot between preparation and commit, including corrupted root/asset/history. Render failure leaves no durable edit.
- Restore exact PNG, missing font/registry replay, revision limit, restart, rollback on failed head write and disk-full injection. Existing contracts cannot be relaxed to make tests pass.
- Adapt measurement instrumentation to record total compose and compose inside write transaction separately; the current baseline test intentionally asserts compose occurs within the write duration. Preserve the baseline artifact and compare exact revisions in balanced, matched environments with repeated runs. No assumed gain from the current 53.60% share.

No model calls, GPU, customer data, main writes or publication. Independent review and #227 publication HOLD remain in effect.

## Controlled comparison candidate

The separate historical five-round archives show the two-independent-writer P95 regression is concentrated in optimized round 1 (396.70 ms), with rounds 2–5 maxima 197.75, 199.53, 199.88, 205.53 ms versus baseline 257–261 ms. Committed transaction P50 changes from 127.94 to 51.47 ms. Retain every observation; do not discard the first round or attribute the difference to a particular mechanism without matched evidence.

This branch adds an explicitly requested one-runner experiment. Fixed baseline `f2c6584f27ed09d7b043460541c2b5889691f264` and candidate `6ce208a77226ca8444fef41ffb532d2bf9ea42df` have identical uv.lock and pyproject.toml; compare exact bytes again on the runner. Use the candidate's single locked interpreter from both separate working directories, fresh fixture processes, one recorded warmup per source, four serial AB/BA paired rounds. Expected measured observations: 64 scenario records / 240 operations across both versions; warmups recorded separately (16 scenarios / 60 operations). Keep all raw logs and environment/source identity; compare within-round and pooled scenario distributions, not individual thread identities. Warmup records are diagnostics, never silently discarded from an existing historical result.

The existing ci:controlled-benchmark label is additionally restricted to this experiment branch to avoid accidentally executing the unrelated template benchmark after later consolidation. The workflow itself is only a candidate; hosted execution and archive integrity must be verified. This is not an execution attestation, production load test, or release gate.

## Low-concurrency phase diagnostics

Controlled run 47791718670 / artifact 16047028383: round 2, independent 2 writers, candidate operations had (compose, entry, transaction, end-to-end) durations in ms of (62.142, 2.171, 193.452, 288.888) and (61.190, 229.064, 53.089, 377.575). Other measured candidate rounds had transactions near 52–54 ms. A long write transaction and a long transaction entry coexist in that round; the samples do not prove writer identity, causality or a cold-start effect. Compose remains near 61–63 ms. Retain all observations.

The focused five-round probe in this follow-on adds per-thread read-context and write-context wall/CPU durations, transaction body wall duration, exit wall duration, and transaction thread CPU time. Context intervals are nested within body or preparation, not additional independent buckets. Exit includes context-manager commit/rollback and connection cleanup, not pure SQLite COMMIT. Wall vs thread CPU is diagnostic only, not a definitive I/O/scheduler attribution. Assertions bound nested intervals, require both contexts for committed writes, preserve all state/CAS checks and zero compose-in-write. This is test-only instrumentation; it does not change production transaction logic. The controlled A/B lane remains pinned to its original exact sources and historical artifact; the new focused run is a different diagnostic observation, not directly interchangeable with old latency samples.
