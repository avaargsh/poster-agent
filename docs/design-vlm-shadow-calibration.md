# Visual Critic shadow calibration — operator review, v1

This is an **offline read-only quality comparison**, not another VLM run, not a claim that the model genuinely executed, and not a publication gate. It follows the exact journaled shadow slice from PR #29 and accepts pinned Ollama (profile v1) or vLLM (profile v2) evidence, without mixing profiles within one cohort. The tool does not call models, download weights, fetch URLs, modify designs, or create review records.

## Inputs

The operator first freezes one human cohort with exactly one DesignDocument visual operation per SKU. Start from the blank [CSV template](../evals/templates/design_vlm_shadow_labels_v1.csv). Do **not** commit customer data, authorization documents, product images, private paths, or completed human review CSV to GitHub.

Each row binds `sku_id` (a pseudonymous stable SKU identifier), `operation_id`, `document_id`, `revision`, `approval_id`, `svg_sha256`, `png_sha256` and `model_profile_sha256`. The last six category columns are exactly `contrast`, `spacing`, `visual_hierarchy`, `product_visibility`, `text_legibility`, `brand_style`. An operator must fill each with one of `PRESENT`, `ABSENT`, or `UNVERIFIED`:

- `PRESENT`: reviewer reports a defect in this category in the exact approved image
- `ABSENT`: reviewer has inspected the image and does not report a defect in this category
- `UNVERIFIED`: insufficient visual evidence or reviewer did not inspect this category; **never silently counted as ABSENT**

`reviewer_alias` is a local pseudonym, **not** authenticated identity. `source_authorization=DECLARED_AUTHORIZED` is an operator assertion that the source is licensed for this evaluation; the tool cannot verify it. Missing/invalid authorization declarations abort comparison, not treat them as acceptable. Use genuinely distinct, lawfully held SKUs. In addition to distinct SKU and operation strings, every cohort row must bind a distinct `(document_id, revision)` pair and distinct approved PNG and SVG SHA-256 digests. Exact collisions abort the entire cohort, even if different SKU strings or approval IDs were supplied; do not silently remove rows or manufacture new image encodings. Distinct revisions with distinct digests are not exact duplicates, but do not prove distinct SKU provenance. These checks detect exact recorded identity collisions only, not near-duplicate images, altered encodings, or independent product identity.

All source identifiers must match the existing SQLite `design_vlm_runs` row exactly. The script rejects missing operations, duplicate SKU/operation IDs, repeated document revisions or approved image digests, mismatched approved SVG/PNG hashes, mismatched approval/revision, mixed model profile versions, invalid categories, malformed journal JSON, unexpected execution states and absent reviewer labels. It also applies the same state metadata contract as online status/replay: all start timestamps must be bounded, timezone-aware ISO values; `EXECUTING` has no terminal reason or finish time; `EXECUTED` has a bounded, monotonic finish time and no failure reason; and `UNKNOWN` has a bounded, monotonic finish time plus a non-empty reason of at most 128 characters. The evaluator reads the journal reason field rather than inferring state validity from the status label alone. For an `EXECUTED` row, its runtime JSON must have the four local-only base fields (`source`, `execution_evidence`, `attested`, and exactly one provider-specific digest field: `local_model_digest_claim` for `local_ollama` or `operator_deployment_digest` for `local_vllm`) with a syntactically valid SHA-256 digest claim and `attested=false`. Newer rows may also carry the optional `execution_metrics` envelope; the evaluator validates it with the same strict bounded schema as online journal replay. Historical rows with only the four base fields remain readable. Duplicate keys, additional authority flags and malformed metric nesting abort evaluation. For every `EXECUTED` row, reconstruct the pinned schema-v1 Ollama or schema-v2 vLLM profile from the recorded model name and corresponding digest claim using the same profile loader as online execution. Its canonical fingerprint must match the journal and reviewer CSV; any mismatch aborts the entire cohort, even if all digest claims were changed together. This is internal content consistency, not verification of model weights or independent provenance. An `UNKNOWN`/`EXECUTING` row must contain neither findings nor runtime JSON. These checks validate journal structure only, not genuine model execution or independent attestation. The contract matches the online replay guard in PR #39. Never repair a historical journal row by fabricating a digest or attestation field; quarantine the inconsistent row and use a separately authorized new operation when applicable. To prevent output selection bias, write and freeze the intended sample cohort **before** reading metrics; the script cannot independently audit this selection.

## Run

Use the local application database while the application is quiescent or against a consistent SQLite backup. The evaluator issues read-only SQL with `mode=ro` and `PRAGMA query_only=ON`, and never instantiates the writer repository. SQLite may still maintain temporary journal coordination files depending on its journal mode. It prints a JSON report to stdout rather than saving a customer-bearing artifact.

```bash
uv run --locked python -m scripts.evaluate_design_vlm_shadow \
  --db /path/to/local/designs.sqlite3 \
  --labels /path/to/local/shadow_review.csv \
  > /path/to/private/shadow_calibration_report.json
```

The label CSV is opened as a single regular-file descriptor (a symlinked CSV is refused) and the read is capped at **2 MiB plus one sentinel byte** before parsing; no earlier file-size metadata is trusted to enforce the limit. This is a local input-safety control, not a guarantee that a concurrently writable file is frozen. For actual assessment, stage the cohort CSV and image evidence on read-only storage or take a controlled snapshot.

Keep the original CSV private, and retain the CSV SHA-256 and selected SQLite-row digest from the report to detect ordinary replay drift. Those are **content fingerprints**, not signatures or proof that humans looked at images.

## Metrics and denominator

Each SKU contributes at most one operation. Model findings are de-duplicated **by category within one approved image** (not region-level localization). For each category, the report shows true-positive/false-positive/false-negative/true-negative counts, precision, recall, false-positive rate and false-negative rate, plus a separate count of human `UNVERIFIED` labels and non-executed journaled samples. Missing predictions from `UNKNOWN` or `EXECUTING` are **not** interpreted as clean images or false negatives. `None` means the relevant denominator is zero. The `positive_support` (TP + FN) and `negative_support` (FP + TN) fields count only executed, human-verified category labels. `coverage_status` is `NO_EVALUABLE_CASES`, `NO_POSITIVE_EXAMPLES`, `NO_NEGATIVE_EXAMPLES`, or `BOTH_CLASSES_OBSERVED`. Both classes being observed does not imply sufficient sample size or reliable performance. The false-negative rate is FN / (TP + FN), including in the micro aggregate; an undefined rate is null, not zero.

Adapter journal wall elapsed time is summarized as nearest-rank P50/P95 for executed records; it is not isolated VLM compute time, TTFT, GPU utilization, token throughput, or external provider billing. All timings are local operator-side telemetry.

Cost is reported separately. Without an operator-supplied rate, the report uses `LOCAL_COMPUTE_COST_NOT_METERED` and leaves estimates null; it never reports an invented zero. To estimate local resource cost, optionally pass `--resource-hourly-rate-usd 36.00`. The tool multiplies that operator-supplied hourly rate by the sum of `EXECUTED` journal wall elapsed time and reports total/per-operation estimates. This is an explicitly scoped resource estimate, not provider billing or model-only GPU cost; it excludes startup/idle/shared capacity and unresolved `UNKNOWN`/`EXECUTING` attempts, which may still have consumed compute. For safety, the optional hourly-rate input is bounded to 64 characters, USD 0–1,000,000/hour, and nonzero rates of at least `0.000000000001` USD/hour. Smaller positive values and overlong decimals are rejected rather than expanded into unbounded fixed-point report strings. Zero remains valid as an explicit operator estimate, not a measurement of free execution.

At least **20 distinct fully labeled, journal-EXECUTED** SKU operations, and no incomplete samples, are necessary for `OPERATOR_CALIBRATION_ONLY_NOT_ATTESTED`. Smaller, partially reviewed or ambiguous cohorts remain `INSUFFICIENT_OPERATOR_CALIBRATION`. Neither status means production quality is verified. Categories with no positive human examples have undefined recall and cannot be claimed as validated despite 20 SKUs. The report emits `signal_status`: `NO_EXECUTED_MODEL_RUNS_NOT_A_PASS` when no journal operation reached `EXECUTED`; `NO_FINDINGS_NOT_A_PASS` when at least one operation executed but no findings were recorded; or `FINDINGS_RECORDED_REQUIRES_HUMAN_REVIEW` when findings exist. `zero_findings_not_a_pass` is true only for an actual executed zero-finding result. Missing or unresolved execution is never interpreted as a zero-finding model result or a PASS.

Every report has `model_execution_attested=false`, `source_authorizations_verified=false`, `independent_human_review_attested=false`, `quality_verified=false`, `repair_authorized=false`, and `release_ready=false`. The script omits SKU IDs, reviewer aliases, raw observations, texts and filesystem paths from stdout.

## Retained execution telemetry

The `execution_metrics` report summarizes local inference client round-trip time and retained provider-reported durations and token counts (when present) with sample count, missing count, nearest-rank P50/P95 and total. It separates executed records with and without the telemetry envelope and reports the configured output-token-limit distribution. Missing provider counters are excluded from percentile denominators, never replaced with zero. Journal wall time and operator-rate cost estimates remain separate.

These are local/client and provider-reported counters, not independent runtime attestation, GPU utilization, provider billing or quality evidence.

## Reproduce the synthetic checks

```bash
uv run --locked python -m pytest -q tests/test_design_vlm_calibration.py
uv run --locked ruff check app scripts evals tests
uv run --locked ruff format --check app scripts evals tests
```

These are synthetic regression tests only; no actual SKU review, independently verified cohort, human adjudication, genuine Ollama or vLLM inference or model-improvement outcome is established by CI.

Next step: collect a permissioned, frozen and independently adjudicated set of at least 20 distinct SKUs; report category distribution, false positives and coverage; later compare pinned model versions under the same frozen cohort. Issue #28 remains open until such real evidence is obtained. Controlled Repair Planner and post-edit OCR checks are separate work.
