# V3 edit transaction performance and local storage contract

Scope: #288 and integration #287. Synthetic CPU-only evidence, not a production SLA or publication authorization.

## Implemented transaction boundary

#298 brought the `SetText` isolation change into #287. The repository reads a consistent snapshot and closes the read connection before rendering. Under `BEGIN IMMEDIATE`, it revalidates command identity (before revision CAS), revision limit, brand/profile, root and current snapshot, asset bytes and catalog record. If the snapshot changed, the prepared result is discarded. RestoreRevision retains exact historical PNG bytes. Transition/receipt validation and revision append/head update remain atomic. No approval is transferred, schema is unchanged, and history is not silently pruned.

The earlier baseline ([run 47786542681](https://github.com/avaargsh/poster-agent/actions/runs/47786542681), source `846a081c`, artifact 16045315922) reported 30 attempts, 19 commits and 11 expected CAS conflicts; 8 independent documents had max transaction entry 1332.19 ms and operation 1472.06 ms. This single round is not used as a causal comparison.

## Controlled AB/BA experiment (2026-12-08)

[Run 47936538974](https://github.com/avaargsh/poster-agent/actions/runs/47936538974), job 147038578690 succeeded; artifact 16112672382, SHA-256 `331a0668ba2a92803344e2078fe30345b5c219e3beff36438dad1b893bc2436d`. Exact A `f2c6584`, B `6ce208a`, harness `f2e36cf`; Python 3.12.16, SQLite 3.54.1. Warmup A/B excluded (16 records), four alternating AB/BA pairs (64 measured records). Each arm: 120 attempts, 76 commits, 44 expected CAS conflicts, zero busy failures. Values below are pooled linear-interpolated quantiles in ms, all operation attempts; transaction median is committed attempts only. S/I = same/independent documents; entry includes connection setup.

| Scenario | n/arm | Operation P50 A→B | P95 | P99 | Entry P95 | Committed txn P50 |
|---|---:|---:|---:|---:|---:|---:|
| S1 | 4 | 136.9 → 168.1 | 140.1 → 169.3 | 140.5 → 169.5 | 0.3 → 0.2 | 136.5 → 62.5 |
| S2 | 8 | 175.8 → 206.2 | 214.4 → 231.5 | 215.2 → 231.9 | 179.3 → 80.8 | 138.1 → 63.1 |
| S4 | 16 | 238.6 → 304.2 | 365.0 → 375.1 | 365.1 → 402.4 | 329.5 → 145.9 | 139.6 → 76.9 |
| S8 | 32 | 414.5 → 510.1 | 764.3 → 740.5 | 764.9 → 767.7 | 730.7 → 379.8 | 136.9 → 102.2 |
| I1 | 4 | 138.2 → 168.5 | 140.2 → 168.8 | 140.5 → 168.8 | 0.1 → 0.2 | 137.9 → 66.6 |
| I2 | 8 | 227.0 → 217.7 | 319.4 → 263.0 | 319.4 → 263.4 | 179.2 → 78.7 | 137.2 → 66.8 |
| I4 | 16 | 392.2 → 333.4 | 669.4 → 455.1 | 669.8 → 484.4 | 530.1 → 196.8 | 137.2 → 66.9 |
| I8 | 32 | 770.5 → 647.9 | 1468.4 → 1037.6 | 1469.7 → 1067.5 | 1332.4 → 631.3 | 136.9 → 66.3 |

Independent 8 writers: operation P95 -29.3%, entry P95 -52.6%, committed transaction median -51.5%. Independent 1 writer operation P95 +20.4%; same-document P95 +20.9%, +8.0%, +2.8%, -3.1% for 1/2/4/8. No universal speedup, no SLA, no security/release waiver. Small sample tails are descriptive only; measured per-operation durations do not establish wall-clock batch throughput. Candidate is already in #298/#287. Diagnostic #295 was closed unmerged; its branch is retained.


## Storage growth and stopped recovery

Reproduce using the same locked environment:

```sh
uv run --locked python -m pytest -q -s tests/test_design_versioned_storage_recovery.py
```

Local Linux x86_64, Python 3.12.16, SQLite 3.53.1, repository implementation at `a844c8b`, with the new synthetic regression. One small deterministic template fixture: initial revision, 29 title edits, then restore revision 1 as revision 31. The probe captures file sizes at committed boundaries (not transient rollback-journal high water):

| Revision | DB bytes | Stored PNG bytes | External asset bytes | WAL bytes |
|---:|---:|---:|---:|---:|
| 1 | 241664 | 9005 | 80 | 0 |
| 5 | 290816 | 45005 | 80 | 0 |
| 10 | 360448 | 90005 | 80 | 0 |
| 20 | 491520 | 180005 | 80 | 0 |
| 30 | 618496 | 270005 | 80 | 0 |
| 31 | 630784 | 279010 | 80 | 0 |

SQLite reported DELETE journal mode and 4096-byte pages; 389120 additional DB bytes over 30 appends. Zero WAL at these boundaries does not imply zero transient disk usage. The small synthetic PNGs are not representative of real-product image sizes. The existing 100-revision cap (including the root) and 24 MiB/PNG upper bound allow up to 2.34 GiB of PNG payload per document, excluding metadata, DB/index overhead, assets and transient space. They do not cap the number of documents or total volume bytes.

Stopped data directory backup uses the existing SHA-256-checked `scripts.data_backup` archive/restore to a new directory; the regression checks SQLite integrity, every historical PNG digest, original title command replay without head advancement, and isolation of subsequent recovery writes. See [data backup](data-backup.md) for the operator workflow; archive all business data, not only SQLite. Keep the original data until the recovered copy has been independently verified.

A real SQLite `SQLITE_FULL` is induced using a connection-local `max_page_count` limit in an isolated fixture (not by filling an actual disk). A failed edit must leave the prior revision and edit/head tables unchanged; removing the limit allows the same command to append once and replay. This establishes the tested V3 DB-write failure boundary, not arbitrary filesystem/host crash recovery.

## Remaining operational limits

- Preserve the root, receipts and all committed revisions; do not silently delete history to admit new writes. Existing revision and preview-size guards remain.
- Operators should monitor free disk space and stop writes before exhausting it; keep digest-verified stopped backups on independent storage. No volume-wide quota, predicted real-image capacity or automatic reclamation is implemented.
- Transaction shortening is supported by the isolated deterministic render-barrier and CAS/replay/restore tests. Further changes to quota/admission, job throughput instrumentation or retention policy require a new measured workload, explicit contract and regression evidence. No threshold inferred from this small fixture.
- Local single-worker only; no paid models, GPU, customer data, main writes or publication. Independent review and #227 HOLD remain in effect.
