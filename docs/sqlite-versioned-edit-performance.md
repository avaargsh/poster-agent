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
