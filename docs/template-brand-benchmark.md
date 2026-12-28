# Template + Brand Kit benchmark v1

## Purpose

This is the P0 synthetic benchmark from issue #238. It compares:

- **Fixed-template baseline:** the existing `create_template` → Brand Kit application and validation → constrained SVG rendering → CairoSVG PNG rasterization path.
- **Template + Brand candidate:** trusted six-template slot binding → pinned-font text measurement/rasterization → brand-bound Pillow PNG composition.

The candidate cases are evenly distributed over three original layout families and two native sizes:

- Hero: square and portrait
- Split: square and portrait
- Offer: square and portrait

The fixed-template baseline remains the existing `square-promo-v1`. The candidate receives the selected version-pinned template for each variant.

## Dataset

- 30 deterministic synthetic briefs.
- Two copy variants per brief (A/B), 60 paired cases total.
- 10 candidate cases per built-in template.
- Generated flat-color product PNGs; no customer assets or external media.
- The dataset SHA-256 is included in the JSON report.

## Metrics

| Metric | Definition |
|---|---|
| Slot validity | Required title, product, price and CTA fields bind to the template/document |
| Text overflow | Legacy text metrics checked against node bounds; candidate composition must pass its measured ink-bound guard |
| Brand compliance | Exact selected Brand Kit pin and structural policy validation |
| Protected invariants | Price remains bound to the brief and the exact synthetic product pixels/digest remain bound |
| Render success | Output validates and, in the full CLI, a PNG is produced |
| P50/P95 | Local CPU wall-clock time for the measured pipeline scope |
| Model calls | Explicitly zero |

The unit-test path does not install the optional CairoSVG extra, so it measures the baseline SVG path and the candidate PNG path. The full CLI requires the raster extra and produces PNGs for both paths.

## Reproduction

Use the same pinned Noto face and synthetic Brand Kit used by the real-browser acceptance:

```bash
export POSTER_DESIGN_BRAND_REGISTRY_FILE=docs/examples/brand-registry.synthetic.json
export POSTER_TEMPLATE_PREVIEW_FONT_FILE=/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc
export POSTER_TEMPLATE_PREVIEW_FONT_SHA256="$(sha256sum "$POSTER_TEMPLATE_PREVIEW_FONT_FILE" | cut -d ' ' -f1)"
export POSTER_TEMPLATE_PREVIEW_FONT_INDEX=2
export POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT=700

uv sync --locked --extra mcp --extra raster
uv run --no-sync python -m scripts.run_template_brand_benchmark \
  --output-dir data/eval_runs/template_brand_benchmark
```

The command writes:

- `template_brand_benchmark_summary.json`
- `template_brand_benchmark_cases.csv`

Run the dedicated CPU job by applying `ci:benchmark` to a pull request from a branch in this repository, or by dispatching `CI` with `level=full` on the selected branch. Reapply the label explicitly after changes. The label does not run on a push or on pull-request synchronization and does not start the ordinary Quick jobs. The job uploads JSON, CSV and `run_identity.txt` as the `template-brand-benchmark` artifact (3-day retention). The identity record includes the exact checkout and source commits, lockfile, font and registry SHA-256 values, Python version and raster library versions. The runner records the installed font hash; it does not pin the Ubuntu package version across runs. Quick CI does not execute this full raster job. The CLI exits nonzero if either pipeline does not produce a valid PNG for every case, retaining both reports for diagnosis. Passing this render gate does not establish product quality or authorize release.

Before rendering, the benchmark rejects explicitly empty datasets, duplicate case IDs, briefs without exactly one A and one B variant, unbalanced template counts and unresolved template pins.

## Interpretation limits

This benchmark is an engineering contract and deterministic rendering comparison, not a marketing-quality study.

- It uses synthetic briefs and generated product images only.
- It performs no OCR/VLM inference and makes no external model calls.
- The legacy SVG/CairoSVG and candidate Pillow renderers are different implementations. Latency is therefore end-to-end pipeline timing, not a controlled renderer-only speed comparison.
- The local font fingerprint binds the measurement face; it does not establish universal browser/Cairo/Pillow pixel parity.
- Manual correction steps are **not measured** and remain null. They require a human task study with recorded operator actions.
- Real OCR/VLM accuracy, customer acceptance, conversion lift, production P50/P95 and deployment readiness remain unknown.
- Passing this benchmark does not create an approval, release authorization or production-quality claim.

Do not report synthetic benchmark rates as customer accuracy or commercial performance.

## Paired analysis

The summary includes overall and candidate-template cohort transitions for each engineering check. Both-pass, both-fail, improved, regressed and unknown counts partition each cohort. Delta in percentage points is (improved minus regressed) divided by comparable cases, multiplied by 100; it is null when no pairs are comparable. Unknown text measurement is not treated as a pass. SVG-only baseline runs exclude render-success comparisons. The case CSV lists failed and unverified checks for each pipeline; these are diagnostic contract outcomes, not inferred root causes. Template cohorts describe the cases assigned to each candidate layout, not controlled layout-only experiments.

## Independent challenge dataset (v1)

Run the same command with `--dataset challenge` to collect a separate diagnostic report under the output directory's `challenge/` child. The existing regression dataset and strict render-success gate are unchanged. Challenge inputs consist of 30 briefs / 60 cases, with five cohorts (long CJK, wide Latin, mixed copy, price/CTA bounds, and extreme flat-color product aspect ratios), each crossed with six templates and two variants. There are 12 cases per cohort and 10 per template; both variants of each challenge brief use the same candidate template. These are valid-boundary inputs, not customer images. The challenge mode records failures as outcomes rather than asserting all cases render successfully; a successful diagnostic collection does not certify quality. Product-center and source digest checks do not establish complete product visibility or pixel fidelity. The challenge has its own dataset ID and digest; do not pool its rates with the regression suite.

## CPU profiling

Use `--profile` to perform a separate instrumented repeat after the ordinary benchmark. The optional JSON records the 30 highest self-time and cumulative-time functions, call counts and repeatability against non-latency case results. It is not a stage-exclusive time breakdown: cumulative times overlap, and instrumentation and warmed caches affect the repeat. Ordinary P50/P95 do not include this repeat. Explicit Full CI collects the profile for the challenge only and fails if non-latency case results diverge. No model calls or production rendering changes.

## Optional human visual comparison

The technical benchmark is not a human quality score. Use the separate visual review pack (same input per pair, standardized display size, shuffled A/B) and collect sheets independently before revealing the method. Keep the private reveal key separate from the images and do not reuse one pack's key for another pack.

After collecting one UTF-8 CSV per reviewer, privately run:

```bash
python -m scripts.summarize_template_blind_review --key private-key.json \
  --review reviewer-1.csv --review reviewer-2.csv --output private-summary.json
```

The tool strictly verifies case IDs, score ranges and A/B assignments. Leave the entire scoring section blank and choose `SKIP` for unreviewable cases; `TIE` is a preference, not a skip. Estimated edits may be blank; they are compared only when both sides have an estimate. Results show preference counts and paired differences, with aggregate deltas weighting eligible cases equally rather than pooling all ballots as independent samples. Scores are descriptive only. Free-text notes are not exported. Output is local and will not overwrite an existing report. Never commit completed rating sheets or reveal keys.

## Cross-version output equivalence

Extract the before and after benchmark artifacts and run:

```bash
uv run --no-sync python -m evals.template_brand_compare before/challenge after/challenge
```

The comparator checks reported dataset and brand/font identities, timing scopes, unique case coverage and all recorded non-latency case fields (including PNG hashes). It ignores only the two latency columns and rejects missing, duplicate or changed case records. A pass establishes equivalence of the recorded outputs, not comparable timing conditions, artifact authenticity, or general production correctness. Verify the artifact digests, environment and repeated timing protocol independently before claiming a speedup. Full profiling also prints the bounded function summary to its log for diagnosis.

### Review-pack binding

New score sheets carry a `pack_id` on every row. It commits to the case IDs,
displayed PNG hashes, hidden A/B method mapping and source tree using a nonce
held only in the private reveal key. A missing or mismatched pack ID is not
silently accepted. This prevents accidentally applying a different pack's key;
it does not prove which images a reviewer opened. Keep the original pack and
key together for version tracking.

For a previously issued, unnumbered CSV, manually verify its pack first and
then add `--allow-legacy-unbound`. Do not paste unverified old scores into a
new numbered sheet. A bound sheet always requires its matching key.

## Observed editing effort (separate paired study)

Do not use the visual ballot's `edits_needed` estimates as observed correction
steps. Use the same committed review pack for a separate local task study.
An organizer keeps the reveal key and privately prepares one sheet per
pseudonymous operator (use different tokens, not real names):

```bash
python -m scripts.summarize_template_edit_study prepare \
  --key private-key.json --operator-id op-01 --output tasks-op-01.csv
```

For each case, reconstruct the two exact editable starting snapshots from the
same synthetic brief, brand and template pins. Verify the starting render
against the review-pack image before timing; if it cannot be reconstructed,
record `SKIP` rather than presenting it as a comparable task. Keep model
providers disabled. Balance A-first and B-first across cases and operators;
the editing interface may reveal the method, so this is not a blinded
interaction study.

Use the same acceptance rubric for both sides (readable title, correct
price/CTA, protected product and compliant brand). Predefine a time limit.
Start the timer at task display and stop at completion or failure. Count every
intentional editing action, including rejected edits, undo and retry; count
neither navigation nor the final review click. Record elapsed milliseconds,
not estimates. Mark `COMPLETED` only after separate human review of the
resulting PNG against the rubric, `FAILED` for an attempted but unfinished
or rejected result, and `SKIP` for an unattempted task. For each attempted
side retain the initial snapshot, trace (including action count, timer and
review outcome), and final PNG if produced; enter their SHA-256 values.
A completed task must have a final PNG digest. Skips have no measurements or
receipts. The sheet requires explicit outcomes for both sides of every case
and consecutive attempt order within each case.

After completing the sheets, privately run:

```bash
python -m scripts.summarize_template_edit_study report \
  --key private-key.json --tasks tasks-op-01.csv --tasks tasks-op-02.csv \
  --output private-edit-summary.json
```

The CLI refuses unbound/cross-pack sheets, missing/duplicate tasks, duplicate
operator tokens, invalid outcomes and receipts, and existing output files.
It reports completion/failure/skip denominators and attempted cost totals
(including failures); paired candidate-minus-baseline effort deltas use only
both-completed pairs and weight each comparable case equally. Empty comparable
sets yield null, not zero. Keep task traces, source/final snapshots, completed
sheets and reveal keys private. Digests are locally recorded claims, not proof
of actual interactions or independent review; verify their bytes and review
outcomes separately. No actual human results, OCR/VLM quality, approval or
production readiness are asserted by the collector or its synthetic tests.

### Optional receipt-byte verification

For each attempted task, keep private files under
`<evidence-dir>/<operator_id>/<case_id>/<side>/`: `start.json`,
`trace.json`, and `final.png` (required for COMPLETED, optional for FAILED).
The trace JSON must have integer `schema_version: 1` and a `task` object
containing every normalized CSV field except `task_trace_sha256`, with string
values. Other private trace fields may be retained. Hash the trace file only
after writing it; this avoids a self-referential digest.

```bash
python -m scripts.summarize_template_edit_study report \\
  --key private-key.json --tasks tasks-op-01.csv \\
  --evidence-dir private-receipts --output verified-edit-summary.json
```

Without the option, reports explicitly say `SYNTAX_ONLY`. With it, all
attempted rows must match actual file bytes and trace task metadata before any
report is written; an all-skip study says `NO_ATTEMPTS`. The report records
`verified_attempts` but no operator identifiers or private paths. Files are
bounded and symlinks refused. Use a private directory that is not being
modified concurrently; this is not a hostile filesystem sandbox. This checks
byte consistency and row binding, not valid PNG decoding, snapshot semantics,
trace event truth, identity of a human, or independent quality acceptance.
Keep these separate gates open.

### Strict pack-bound rendered receipts (PA-PERF-05H)

For every attempted side, retain an additional `start.png` in the same
private task directory. Independently render the initial editable snapshot
and apply the exact review-pack display normalization; the resulting bytes
must equal the corresponding concealed A/B display PNG committed in the
private key. Retain the native final PNG as before. A copied review image
alone is not evidence of reconstructing the initial editable snapshot.

```bash
uv run --locked python -m scripts.summarize_template_edit_study report \
  --key private-key.json --tasks tasks-op-01.csv --tasks tasks-op-02.csv \
  --evidence-dir private-receipts --require-render-receipts \
  --output strict-edit-summary.json
```

The opt-in flag requires the evidence directory. It validates all existing
receipt hashes and trace fields, requires the pack-bound `start.png`,
and checks PNG structure and full pixel decoding (single frame, at most
16 Mi pixels) for every attempted starting image and every recorded final
image. A failed attempt without a final image is still eligible; a
skipped task requires no image. A successful nonempty report uses
`PACK_BOUND_PNG_BYTES_AND_TRACE_FIELDS`; an all-skip report remains
`NO_ATTEMPTS`. A missing, swapped, corrupt, animated or oversized PNG
rejects the entire report without writing an output. Existing syntax-only
and byte/trace-only modes retain their original verification levels.

PNG identity and decodability are engineering prerequisites, not evidence
that the snapshot caused the render, an actual human performed the
recorded edits, or the final content met the rubric. Keep a distinct
reviewer, real edit traces and source reconstruction evidence; do not
substitute synthetic fixtures for actual operators. For authorized real
SKU trials, follow the separate [M6 cohort protocol](m6-real-sku-review-rubric.md)
rather than treating these synthetic template studies as real OCR/VLM or
commercial quality acceptance.

### Historical synthetic replay file-identity check

The checked-in `docs/examples/template-replay-reference.synthetic.json` pins six
regression cases (one per candidate layout) from historical CPU archive
[16026481521](https://github.com/avaargsh/poster-agent/actions/runs/47742458336/artifacts/16026481521).
The twelve hashes were independently cross-checked against the archived CSV.
The manifest is historical evidence, not a new render, a human review pack,
or a production baseline.

After independently reconstructing and rendering persisted initial designs
under the recorded environment, save the actual PNG files in a private
directory as `<case_id>/baseline.png` and `<case_id>/candidate.png`.

```bash
uv run --no-sync python -m scripts.verify_template_replay \
  --reference docs/examples/template-replay-reference.synthetic.json \
  --reference-sha256 e94ece1c9f99b2b505123e410885cc70b875e80c90a0323daab06fb62196bff7 \
  --render-dir /path/to/private/reconstructed-renders
```

Use an independently recorded manifest pin, not a hash derived from a possibly
modified manifest at verification time. Success establishes twelve matching PNG
file identities and decoded dimensions, not render execution provenance,
editable snapshot identity, human work, or release readiness. Missing images
or mismatched bytes remain unverified; never substitute fixture images or
change expected hashes to force a pass. The archive contains digests, not PNGs.

For hosted historical replay, apply `ci:template-replay`. If that label event
produces no workflow record, keep the opt-in label and explicitly reapply
`ci:benchmark`. That existing trigger runs the ordinary CPU benchmark and the
separate historical replay job. Remove `ci:template-replay` after the specialist
run is recorded so later ordinary benchmarks do not request historical replay.
Do not interpret a missing or skipped job as a passing historical replay.

### Durable synthetic benchmark reference (PA-PERF-04)

`docs/examples/template-benchmark-reference.synthetic.json` records the
historical CPU archive 16026481521 (source d1893d9). The independently
recorded manifest SHA-256 is
`01ff51b44c19d1fe6002c7910aa0bba92d0e5cae6e45f9e0b4d591db9b60bda6`.
This reference remains available after the three-day Actions artifact
retention period. It contains only synthetic evidence commitments, not
original images, customer data, or human-study material.

For each cohort, parse the CSV into a mapping keyed by unique case ID,
retaining every original string field except the two `*_latency_ms`
fields. Parse the summary JSON and remove only the two pipelines'
`render.latency_ms` objects. Compute SHA-256 over each resulting object
serialized with Python `json.dumps(sort_keys=True, separators=(",", ":"),
ensure_ascii=False)` and UTF-8. Validate the dataset identity, all 60
case rows per cohort, successful renders, PNG digest syntax, model-call
count zero, profile repeat consistency, and nearest-rank P50/P95
recomputed from CSV before comparing these commitments. Require the
recorded lock/font/brand and runtime version identity to match; record
the candidate checkout and source separately. These are full
non-latency content commitments, not merely aggregate success counts.

The historical timings are observations, not hard performance budgets.
A reference mismatch requires explicit investigation and review, not
automatically refreshing the expected digest. Changes to the rendering
contract or environment require a separately reviewed new reference.
A compact manifest does not replace the independently preserved original
archive, actual PNG reconstruction, or execution provenance.

The CPU benchmark job runs the reference verifier after both cohorts and
before archiving evidence. It pins Python 3.12.16 and the manifest SHA-256
above, and binds the report to the actual checkout and requested source.
The original six-file `template-brand-benchmark` artifact is still uploaded
on failure for diagnosis. The separate `template-benchmark-reference-report`
artifact is emitted only after a successful verification; a failed gate
must fail the job and must not publish a verified summary.

Run the equivalent check on a trusted local benchmark directory:

```bash
uv run --no-sync python -m scripts.verify_template_benchmark_reference \
  --reference docs/examples/template-benchmark-reference.synthetic.json \
  --reference-sha256 01ff51b44c19d1fe6002c7910aa0bba92d0e5cae6e45f9e0b4d591db9b60bda6 \
  --benchmark-dir "$BENCHMARK_DIR" \
  --source "$SOURCE_HEAD" --checkout "$CHECKOUT_SHA"
```

This is a synthetic consistency gate, not a hard timing budget or a claim
of production readiness. A skipped job or missing report is not a pass.

### Independent controlled CPU artifact gate (PA-PERF-05D)

The separate `ci:controlled-benchmark` label requests a serial CPU pilot on a
single hosted runner: two distinct exact source checkouts, one locked
dependency environment, one warmup per side, then two rounds in reference /
candidate and candidate / reference order. The warmups prime host caches,
not resident Python processes. The measured latency is the six-template
candidate rendering path on the two revisions, not the legacy SVG pipeline
versus Pillow and not end-to-end production latency.

The first hosted pilot [run 47783515393](https://github.com/avaargsh/poster-agent/actions/runs/47783515393)
used reference `d1893d94cb8cabe69a95ebe6f4410f52345f17fa`, candidate
`2a79ddbd44ac351850984b042cb4a493590c3786` and workflow merge checkout
`e7621ca10dacf1deffb5ee29f125394230331529`. Its original
[ZIP 16043637630](https://github.com/avaargsh/poster-agent/actions/runs/47783515393/artifacts/16043637630)
has the independently verified SHA-256
`39d9d38ab74eea2e24c07b41598f3c538130368df2f314291fefc2d018820c3a`.

Verify a downloaded ZIP independently using the digest and exact source,
workflow checkout, run ID and attempt obtained from the hosted run:

```bash
uv run --no-sync python -m scripts.verify_controlled_template_benchmark \
  --archive /path/to/original.zip \
  --archive-sha256 39d9d38ab74eea2e24c07b41598f3c538130368df2f314291fefc2d018820c3a \
  --candidate 2a79ddbd44ac351850984b042cb4a493590c3786 \
  --checkout e7621ca10dacf1deffb5ee29f125394230331529 \
  --run-id 47783515393 --attempt 1 --rounds 2
```

The verifier rejects incomplete or additional archive members, invalid or
duplicate JSON/CSV data, identity mismatch, warmup drift, and changed
per-observation reports or aggregate statistics. It independently checks
all six observations against the historical manifest, including the two
warmups, and recomputes the four measured observations' paired statistics
from raw CSV data. A failure exits nonzero without emitting a success
report. For runs with the newer raster diagnostic lane, add
`--require-raster-identity` for the presence check, or
`--require-complete-raster-record` to require structured successful
diagnostics: both Regular/Bold font records, consistent family/style match
flags, file identities and face indices, and recorded Cairo, Fontconfig,
FreeType, Pixman and libpng16 library identities. The report distinguishes
`not_recorded`, `collection_error`, `incomplete` and `complete`. A valid
fallback is reported explicitly rather than inferred to be an exact match.
Completeness means that the recorded fields are present and well-formed;
it is not independent font, glyph, library or execution attestation. The
first pilot predates that record and is rejected by the strict option.

The first pilot passed independent verification: 720 case observations
(including warmups), 1440 recorded PNG hash fields, 240 measured paired
latency ratios (120 per cohort), and zero model calls in the benchmark
summaries. Candidate/reference paired latency ratios (nearest rank):

| Cohort | P50 | P95 | Pair count |
| --- | ---: | ---: | ---: |
| Regression | 0.8654 | 0.8998 | 120 |
| Challenge | 0.7164 | 0.9060 | 120 |

These are observations on this exact historical pilot, not a causal
speedup estimate or a release budget. The archive contains records of image
hashes, not PNG bytes. Additional runners and repetitions, and independent
native raster provenance, remain unverified. Real OCR/VLM quality, human
correction effort, customer data, and production readiness remain outside
the evidence boundary. Do not interpret the pilot as a release decision.

### Repeatability and native raster record (PA-PERF-05E)

A second hosted pilot
[run 47784728117](https://github.com/avaargsh/poster-agent/actions/runs/47784728117)
passed on source `373392d8666bbf0fcfa17bf23ceec51c3e59173a` and workflow
checkout `08d526f3d6110c2900ff0b5286bd34e68caa8f13`. The original
[ZIP 16042694851](https://github.com/avaargsh/poster-agent/actions/runs/47784728117/artifacts/16042694851)
was independently verified with SHA-256
`f12fb58a67f6a1067eb19b554623cef7f3ca8995d81dd7fb2ef3753151d84273`,
the same pinned historical reference, and `--require-complete-raster-record`.
It matched all 1440 recorded image hash fields, with zero model calls.

The two source SHAs are distinct. Their Git compare shows only workflow,
diagnostic/orchestration, verifier, test, and documentation changes; the
rendering implementation, benchmark case runner, dataset, lockfile, and
historical manifest were unchanged. Neither run proves a shared host
across runs: runner CPU models recorded in the archives differ.

| Run | Recorded CPU model (4 vCPU each) | Regression P50 / P95 | Challenge P50 / P95 |
| --- | --- | ---: | ---: |
| 47783515393 | AMD EPYC 9V74 | 0.8654 / 0.8998 | 0.7164 / 0.9060 |
| 47784728117 | AMD EPYC 7763 | 0.8705 / 0.8977 | 0.9097 / 1.0684 |

Both runs have 120 measured pairs per cohort. Regression shows a similar
observed ratio across the two runners. Challenge is **not a stable gain**:
the second pilot's second (candidate-first) round P50 was 1.0278, and its
aggregate P95 was 1.0684. Do not pool these observations as independent
samples or attribute the difference to CPU model/order; host load and
other differences are not isolated.

The second ZIP records Noto Sans CJK SC Regular and Bold exact Fontconfig
matches at face index 2, with the Bold file hash matching the historical
preview-font pin. It records Cairo 1.18.4, CairoSVG 2.9.1, and digests for
Cairo, Fontconfig, FreeType, Pixman and libpng16. The complete-record
validation is structural; no independent native or glyph identity
attestation is implied. The first ZIP has no comparable native record.

Performance remains observational and is not a release gate. Both
archives contain hash records, not actual PNG bytes. Before claiming
robust latency improvement, use more balanced repetitions on controlled
hardware with comparable native records. Human correction, visual quality,
actual OCR/VLM inference and production readiness remain unverified.

### Challenge tail decomposition (PA-PERF-05F)

Use the independent verifier's optional `--analyze-challenge-tail` flag to
derive additional per-round statistics from the same digest-pinned ZIP.
It pairs by case ID and preserves cohort, template and variant metadata.
The default verifier contract is unchanged. The fixed-template SVG lane
is reported separately as context, not a correction factor or a
controlled negative experiment.

Both original archives were independently reverified and analyzed without
new rendering or model calls. The 60 paired cases per measured round give
the following nearest-rank ratios (candidate revision / historical
revision), with the number of pairs strictly above 1:

| Run | Order | Six-template P50 / P95 | Slower pairs | Fixed SVG P50 / P95 | Slower pairs |
| --- | --- | ---: | ---: | ---: | ---: |
| 47783515393 | reference first | 0.7234 / 0.9095 | 0 / 60 | 0.8198 / 1.0741 | 8 / 60 |
| 47783515393 | candidate first | 0.7125 / 0.8987 | 0 / 60 | 0.8103 / 1.0788 | 9 / 60 |
| 47784728117 | reference first | 0.8731 / 0.9140 | 0 / 60 | 1.0096 / 1.0495 | 49 / 60 |
| 47784728117 | candidate first | 1.0278 / 1.0895 | 50 / 60 | 1.2700 / 1.3035 | 60 / 60 |

The last round has slower pairs in all six candidate templates and both
variants. Counts by Challenge cohort are asset ratio 12/12, long CJK
3/12, mixed copy 12/12, price/CTA 11/12 and wide Latin 12/12. The largest
candidate ratio is `challenge-wide_latin-02-A` (hero-square-layout2),
121.870 to 159.387 ms (1.3078); the corresponding fixed SVG ratio is
1.2654. The simultaneous broad fixed SVG slowdown suggests investigating
round/host effects as well as the candidate renderer, not immediately
optimizing a single template. It is not proof that host load caused
the change, and dividing one lane's ratio by the other cannot establish
a corrected speedup. Avoid claiming robust tail improvement until
additional controlled execution evidence isolates these effects.

The separate post-timing historical SVG/PNG/decoded RGBA probe is a
diagnostic, not part of the latency samples or a substitute for the
existing strict historical hash gate, human visual rating or model
quality acceptance.

### Independent pixel-probe archive check (PA-PERF-05G)

Download the separate `template-raster-pixel-probe-<run>-<attempt>` ZIP,
obtain its SHA-256 from the Actions artifact record, and run from the
repository root:

```bash
python -m scripts.verify_template_raster_pixel_probe \
  --archive <downloaded-probe.zip> \
  --archive-sha256 <artifact-sha256>
```

The independent verifier binds the archive digest, exact one-member ZIP,
pinned historical source, six exact regression case IDs, template IDs, and
baseline dimensions to the immutable replay manifest. It rejects malformed
or duplicate records and reports historical PNG digest matches and
mismatches without treating a changed PNG digest as a pixel failure. The
probe ZIP contains digest records only: the expected historical PNG byte
digests are available, but no historical decoded RGBA digests or actual PNG
bytes are available in these records. Thus an unmatched PNG digest alone
cannot establish whether encoding or decoded pixels changed. Compare two
actual probe records with the existing probe's `--compare` mode only after
validating their provenance and case records. Associate the downloaded
archive with its actual Actions run and attempt externally; the probe
report is not a CI execution attestation or a visual-quality gate.

Hosted [run 47786740669](https://github.com/avaargsh/poster-agent/actions/runs/47786740669)
(attempt 1, source `c0d6678accb9160e581f9b2338288ad8de78377a`,
workflow checkout `08a5bf70a3e9dfcb52d807008ce2498acfa09730`) completed
successfully. Independently downloaded and verified:

- [Pixel-probe ZIP 16044947105](https://github.com/avaargsh/poster-agent/actions/runs/47786740669/artifacts/16044947105),
  SHA-256 `7c427f7cc7eb0bbf9fb0d465ccfde677fd4d9f7adf7f09a5bb9af23695d7c97d`:
  all six baseline PNG digest records matched the historical manifest;
  each also matched all six corresponding regression benchmark records
  from this run (36 cross-record comparisons).
- [Controlled ZIP 16044769465](https://github.com/avaargsh/poster-agent/actions/runs/47786740669/artifacts/16044769465),
  SHA-256 `3ad5f3ddbda31758c0f01469b1d9e3e9c5091379b25a8e789d4900a836a698de`:
  57 archive members, six verified observations (including two warmups),
  1440 historical PNG digest fields matched, complete structured native
  raster record, and zero model calls.

The third pilot recorded an Intel Xeon Platinum 8573C runner:

| Run | Regression P50 / P95 | Challenge P50 / P95 | Measured pairs per cohort |
| --- | ---: | ---: | ---: |
| 47786740669 | 0.9083 / 0.9305 | 0.8269 / 0.9404 | 120 |

Challenge candidate ratios above 1 occurred in 0/60 reference-first
and 1/60 candidate-first pairs. The corresponding fixed SVG counts
were 8/60 and 10/60. This is an additional observation on a distinct
runner, not an isolation of the earlier tail regression or a stable
performance guarantee. The independent probe check matched recorded
encoded PNG digests but did not obtain PNG bytes or historical RGBA
digests. No real OCR/VLM, human correction, visual-review, or production
readiness gate changes as a result.
