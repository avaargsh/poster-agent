# ADR-001 — Single design repository and versioned brand documents

Status: Proposed for review (development authorized 2026-12-03; publication remains HOLD under #227).
Baseline: `30cdb95c2edee26bdcd56a87a4288a3de8e9c4d0`. Roadmap: #238.

## Decision proposed

Keep DesignDocument, DesignRepository, existing content-addressed assets, renderer, command receipts and reviewer gate as the authoritative product paths. Do not deploy the offline candidate stores as a second database or write authority. Preserve legacy V1 JSON, approval digests, replay semantics and renderer profile; isolate any new-family digest domain. New-family operations not explicitly implemented must fail closed.

Use an authoritative document-family discriminator (not an ID prefix or UI lock flag) and per-revision template/brand/layout/renderer bindings linked to the existing revision primary key. Validate all mutation paths including direct commands, proposal apply, undo/redo/restore and background repair under the existing transaction. Protected roles are server policy, not editable lock flags. Preserve request fingerprints and existing reserved command namespaces. New-family proposal confirmation must bind the exact preview digest and base revision before committing. Confirmation does not confer approval or publish permission.

## First increment

This PR only rejects nonzero SQLite user_version before repository initialization DDL or abandoned-run recovery. Legacy databases and fresh databases retain version zero; no marker is written and no migration or new-family document is enabled. DesignManager already holds database and asset ownership locks for its managed lifecycle. The check is not a migration lock, database authentication or protection against unmodified older executables. Version zero is not proof of schema integrity.

## Brand-bound snapshot increment (candidate stacked on #253)

A narrow opt-in V2 creation path in the existing repository binds the complete
trusted BrandPolicy in the snapshot and a document-level immutable-by-application
SQLite anchor. The same transaction records revision 1, asset index, head and
storage user_version 2. Legacy V1 JSON remains byte-identical; existing approval
digests are unchanged, while V2 spec digests bind the complete policy. Version 0
with a nonempty anchor or version 2 without its anchor/revision marker is rejected
before initialization writes. The new implementation can coexist with V1 documents
in the same store. Old executables implementing #239 reject the upgraded marker;
operators must still exclude pre-#239 executables and rehearse backup/restore.

Only trusted internal creation of the fixed square template without a required
logo is implemented. Commands, proposals, history and read/approval paths enforce
the anchor and structural brand policy; background candidate admission/application
is disabled on branded designs. No public brand creation, Canvas V2 support,
catalog/layout/font profile binding, brand migration, or comprehensive migration
approval yet. See [Brand Kit](design-brand-kit-v1.md).

## Subsequent increments

1. Review FontTools license/dependency and platform font profile, regenerate uv.lock with supported uv, test in locked Python 3.12 environment. Do not bundle font files or import third-party templates.
2. Implement a transactional and idempotent migration in the existing repository, with quiescent backup of SQLite and assets, recovery rehearsal, version checks and executable/data compatibility. Old binaries must be excluded operationally; adding a guard does not retroactively change them. Use isolated database and asset paths for new-family testing. Do not create a second production storage authority.
3. Add authoritative revision bindings, fail-closed reads/writes, atomic command and confirmation receipts, and a separate new-family approval digest. Validate protected role policy across all entry points. Keep V1 approval/replay bytes intact; changed or restored revision needs its own approval.
4. Port the candidate template/slot/layout/brand pure logic into this repository. Six original synthetic templates, bounded font/glyph handling and exact product/price facts; no model call needed for deterministic edits. Do not carry approval or render identity between incompatible runtime profiles.
5. Reuse current HTTP/MCP/Canvas and reviewer/export interfaces. Add exact-candidate locked regression, real browser and CPU container acceptance; separate synthetic test outcomes from genuine model quality.

## Acceptance before enabling new-family writes

- Fresh and existing version-zero databases open without changing historical document JSON/approval digests; unknown versions rejected before DDL or recovery.
- Actual legacy database fixture, migration rollback/restart/replay, foreign-key and binding checks, backup/restore, explicit version and deployment fencing.
- Atomic rejection of forbidden operations, missing binding, stale confirmation, idempotency conflict, invalid asset, unsupported history/repair route; no head or receipt mutation on failure.
- Real SVG/PNG, approval identity, protected-pixel tests, original reviewer policy; full locked CI and browser/container tests on exact source and merge candidate.
- Security, ownership, actual OCR/VLM/repair and release gates in #227 remain independently unresolved. No new paid model/GPU, direct main write, merge bypass or formal publication authorization.

## Evidence limits

Prior local 288 design-candidate, 47 migration/recovery and 11 process-ownership tests were isolated experiments in non-lockfile environments; they are not full product CI or a completed migration. The first increment's five focused local tests ran against a transcribed initialization slice with a reduced SQLite schema, not the full repository; hosted tests must import the actual DesignRepository. No schema migration, model inference or quality approval claimed.

## Brand registry increment (candidate stacked on #259)

An optional local operator-owned manifest registers exact BrandPolicy entries
once per service lifespan. Duplicate ID/version and mismatched digest fail the
whole registry, while invalid configuration does not break unrelated V1
storage. A read-only local catalog exposes only structured metadata and marks
public V2 creation disabled. DesignManager selects by the exact typed pin before
opening storage; repository creation and its existing anchor/transaction remain
the only write path. Existing snapshots never consult the mutable operator
configuration again. This is not a cross-deployment immutable publication
history, signed registry, tenant authorization or a Logo asset catalogue.
Public brand-bound creation remains gated on V2 Canvas and template/asset
integration, plus independent review.
