# Repair Planner preview (v1)

POST /api/designs/{document_id}/revisions/{revision}/repair-plan-preview
with the same JSON body and export reviewer scope as the
[Visual Critic preview](design-visual-critic-shadow.md). Obtain the SVG and PNG
hashes from the current approved raster first.

The server reuses approved source verification and rasterization, then maps
normalized finding rectangles to visible foreground document node boxes.
This is approximate geometry, not pixel attribution. A minor or major
text_legibility finding with REVIEW_STYLE and exactly one intersecting,
unlocked, unrotated title/subtitle node may draft a 10% font size increase
(capped at 256). Other findings, missing regions, ambiguous intersections,
and protected nodes require manual review. Findings cannot directly specify
edit commands. Multiple findings for one node yield one operation.

The response includes document ID, revision, critic fingerprint, per-finding
candidate node IDs and dispositions, and either a null proposal or an
EditProposalRequest with the exact expected revision. This endpoint does not
persist a proposal, apply edits, contact a model, run OCR or certify quality.
The generated font size is a heuristic, not a guarantee of fit or improved
legibility. Preview and visually inspect the resulting layout.

To continue, explicitly POST the returned proposal object to the existing
/api/designs/{document_id}/proposals endpoint, then use the existing canvas
preview and explicit apply workflow described in
[MCP edit proposals](mcp-edit-proposals.md). A changed revision invalidates the
proposal. Reapproval and OCR/visual checks after application are separate
operations. Price, original price, CTA, product and logo are never modified
by this planner. The response always requires human review and never grants
repair authority, quality verification, model attestation or release readiness.

## Plan from a persisted VLM run

After an explicit shadow operation returns EXECUTED, the named export reviewer
can GET /api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}/repair-plan.
No new inference is performed. The server reads the validated journal and
checks the current approval, document revision, asset and spec digests,
SVG/PNG hashes and rasterizer identity. UNKNOWN or EXECUTING returns
409 VLM_RUN_NOT_EXECUTED; stale sources are rejected. The response identifies
the original operation and model profile, but remains unattested.

If the returned proposal is non-null, explicitly create it, inspect its SVG
preview, and apply it through the existing proposal API. Application creates
a new revision. Reapprove that revision, obtain its approved raster, and
submit a new explicit visual run with a fresh operation ID to inspect it.
Neither the plan nor the second inspection proves improvement; compare
the two sets of findings and review the visual result. The original run
cannot authorize a repair to a later revision.

## Compare before and after observations

GET /api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}/comparison
with query parameters before_revision and before_operation_id. Both journal
records must be visible to the same named export reviewer under the same
policy. No inference or mutation occurs. A historical comparison does not
reapprove the current design.

The comparator requires two EXECUTED runs in increasing revision order, with
the same document, model profile, immutable asset references, SVG renderer
and rasterizer identity, and different PNG hashes. Each historical asset
manifest is verified against its own revision; those revision-scoped hashes
are expected to differ even when the underlying assets remain unchanged. Otherwise it reports INCOMPARABLE with a
reason. Counts are cumulative per category at info-or-higher, minor-or-higher
and major severity. A decrease without any increases is IMPROVED; increases
without decreases are REGRESSED; both directions are MIXED. Equal nonempty
counts are UNCHANGED; two empty sets are NO_FINDINGS. These labels describe
reported observations, not verified quality, matched individual defects,
causal repair effects or a publish decision. Human review remains required.

The advisory next_action is REVIEW_AND_STOP when comparable after findings
are empty, REVIEW_NEXT_PROPOSAL for an improved result with remaining
findings, or MANUAL_REVIEW otherwise. It does not apply edits or invoke models,
and is not a persistent iteration budget or automatic workflow state machine.

## Bounded review progress

POST /api/designs/{document_id}/repair-progress-preview with the same named
export reviewer authorization and an explicit sequence of one to four
visual-run references, each with revision and operation_id. Set max_rounds
to 1–3 (default 3). Revisions must be consecutive, operation IDs unique, and
the last revision must be the current head. The server verifies each
journal record and historical asset manifest before comparing adjacent
observations.

The response includes observed_rounds, remaining_rounds, comparisons and
next_action. REVIEW_FIRST_PROPOSAL and REVIEW_NEXT_PROPOSAL are suggestions
only. REVIEW_AND_STOP requests human review before ending the cycle;
MANUAL_REVIEW stops the suggested sequence on ambiguity, regression,
unchanged observations, a prior review boundary or exhausted round budget.
This is a preview of the supplied history, not a persisted workflow or
enforced global budget. A caller can supply a different valid baseline;
the server neither applies repairs nor launches inference automatically.

## OCR repair review

GET /api/designs/{document_id}/revisions/{revision}/ocr-runs/{operation_id}/repair-review
returns field-level manual review tasks for the current approved revision.
Use the same named export reviewer authorization as OCR comparison-preview.
The endpoint reuses the completed OCR journal, pinned profile, current
approval, raster hashes, text checks and uncalibrated spatial hints. It does
not run OCR again or modify the design.

MISMATCH suggests inspecting text rendering; NO_OBSERVATION suggests checking
visibility; MISSING_IN_DESIGN suggests reviewing whether a required field is
missing. Matched text outside the authoring envelope suggests layout review.
Missing or unsupported geometry instead requests spatial evidence review.
Tasks include the known node ID (or null), field and geometry statuses.
Price and CTA are marked protected business fields. No recognized string is
turned into an edit command, and no proposal is generated. Empty tasks mean
review and stop, not verified quality. Use the existing explicit edit and
reapproval workflow for operator-confirmed changes.

## Unified OCR and visual repair review

GET /api/designs/{document_id}/revisions/{revision}/visual-runs/{operation_id}/unified-repair
with query parameter ocr_operation_id. Both records must be completed,
accessible to the same named export reviewer and bound to the same current
approval, spec, asset manifest, renderer, SVG and PNG hashes. Each existing
reader revalidates its own rasterizer and source. No model is invoked.

The response contains OCR tasks, visual findings, both operation IDs and a
next_action. REVIEW_OCR_FIRST suppresses the visual proposal whenever any
OCR review task remains. Otherwise REVIEW_VISUAL_PROPOSAL exposes the existing
version-bound draft when one exists; MANUAL_REVIEW covers other visual
findings; REVIEW_AND_STOP means no reported tasks/findings, not quality
acceptance. All responses require human review. This is a read-only
orchestration preview, not a persistent session or enforced policy on other
proposal endpoints. Explicit proposal creation, application and reinspection
remain separate.

The additive `visual_observations` field contains the original validated
finding descriptions, categories, severities and regions; `visual_findings`
continues to contain planner dispositions and candidate node IDs. The
`evidence` object carries both model-profile SHA-256 values, OCR comparison
and layout fingerprints, the visual critic fingerprint and rasterizer label.
These are local provenance references, not signed attestations. A combined
report can be replayed from both journals after restart without invoking
models again while the approved source remains current.

Focused tests:
```sh
uv run --locked python -m pytest -q tests/test_design_repair_planner.py tests/test_design_visual_critic.py tests/test_design_vlm_shadow_runs.py tests/test_design_visual_comparison.py tests/test_design_repair_progress.py tests/test_design_ocr_repair_review.py tests/test_design_ocr_run_journal.py
```

Not implemented: autonomous application, layout optimization, mask/image
inpainting, model-based repair and automated re-verification.


## Persistent repair review sessions

The existing design SQLite database now stores a named-reviewer-bound review
session. Create with POST /api/designs/{document_id}/repair-sessions:

```json
{"session_id":"repair_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","baseline":{"revision":1,"operation_id":"vlm_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},"max_rounds":2}
```

GET /api/designs/{document_id}/repair-sessions/{session_id} replays the
persisted chain and its current decision. POST to the same path plus /runs
with {"expected_version":1,"run":{"revision":2,"operation_id":"vlm_cccccccccccccccccccccccccccccccc"}}
to record the next completed visual inspection. Each reference is re-read
from the existing visual journal under the same document, reviewer and
policy, and checked against the historical design snapshot. The baseline
must be the current head; subsequent references must be consecutive and
match the current head at append time. EXECUTING runs are rejected; UNKNOWN
runs stop the chain for manual review.

The version counts stored observations (baseline is version 1). The budget
is immutable per session, from one to three observed revision transitions.
Exact create retries return the latest session; exact append retries return
the latest session without adding another observation. Conflicting retries,
nonconsecutive revisions and attempts to extend a stopped/exhausted session
are rejected. SQLite serializes changes in the existing write transaction.
OPEN means another observation may be recorded; REVIEW_REQUIRED stops the
session. current_head=false identifies a historical review that is not the
current design. A session is not proof that a repair caused a change, nor
a global execution quota: separate sessions can be created. No inference,
proposal application, approval, quality verification or release is granted.
OCR joint review remains a separate endpoint.


Discover sessions with GET /api/designs/{document_id}/repair-sessions
using the same export-reviewer credential. Optional limit (1–20, default
10) and after (the previous next_cursor) page in ascending session ID
order, not chronological order. The response contains only persisted
chain metadata: IDs, revision bounds, version, budget, remaining rounds
and current_head. It does not validate all evidence or recompute decisions;
retrieve an individual session to revalidate the journal and decide
whether another review can be recorded. An empty list means no visible
sessions under the current reviewer policy. Credentials are never returned.


## Discover existing inspection attempts

GET /api/designs/{document_id}/revisions/{revision}/inspection-runs?kind=ocr
(or kind=visual) lists the current named export reviewer's records for
that exact document revision and reviewer policy. Use limit=1..20 (default
10), and after=<next_cursor> for the next page, ordered by operation ID.
The response is a metadata projection of the journal: operation ID, state,
approval ID, SVG/PNG hashes, rasterizer, model profile hash and timestamps.
Historical OCR rows may have a null profile hash. Nonterminal and unknown
attempts are included so an operator can reconcile an interrupted operation.

Listing never executes models and does not establish evidence validity.
Matching approval and raster identifiers help select a pair for unified
review; the individual journal/review endpoints still revalidate the
source and findings. No observations, credentials, policy digests or
authorization claims are returned in the list.


## Approved background mask preview

GET /api/designs/{document_id}/revisions/{revision}/background-mask.png
requires the named export reviewer and the exact svg_sha256 and png_sha256
query parameters from the current approved PNG endpoint. Supported pages
are 512x512 and 1024x1024, consistent with the existing masked editor.
The service removes only the page background and unlocked background node
from the server-generated SVG, rasterizes the remaining foreground with
the same rasterizer, protects every nonzero alpha pixel and a two-pixel
guard band, and returns a single-channel binary PNG (white editable, black
protected). Locked background nodes remain protected. Missing alpha, all
protected, or all editable results are refused. The approval is rechecked
after rasterization.

Response headers include X-Mask-SHA256, X-Mask-Editable-Pixels,
X-Approved-SVG-SHA256, X-Raster-PNG-SHA256 and X-Design-Rasterizer.
The preview makes no model call and never writes assets, applies an edit,
changes approval or authorizes release. Alpha coverage is rasterizer-local,
not a semantic product segmentation guarantee; transparent product regions
may be editable. The existing deterministic mask compositor is required
for actual protected-pixel preservation. Real candidate inference, new
immutable background asset storage and explicit revision application are
separate steps not yet implemented by this endpoint.


## Persistent background repair candidates

Explicitly enable local editing with POSTER_DESIGN_MASKED_REPAIR_ENABLED=1
and provision the Compose edit profile (OMNI_EDIT_MODEL). Obtain the current
approved PNG hashes and the corresponding background-mask.png digest.
A named export reviewer may submit:

```http
POST /api/designs/{document_id}/revisions/{revision}/background-candidates
```

JSON fields: operation_id (mask_ followed by 32 lowercase hexadecimal digits),
svg_sha256, png_sha256, mask_sha256, prompt (1–2000 characters).
The server regenerates the source and mask under the current approval,
admits the operation once, runs the fixed local editing service, checks
protected RGB pixels and revalidates the source before storing the PNG.
Identical requests replay metadata without another model call; conflicting
requests are rejected. A lost response should be reconciled using GET
on the same endpoint followed by /{operation_id}, not a new POST.
GET .../{operation_id}/candidate.png retrieves the separate authenticated
candidate. Restarted in-flight operations become UNKNOWN. The first
version permits at most eight attempts per document (including UNKNOWN),
with each completed PNG capped at 4 MiB; there is no deletion or reset API.
The model name is a local configuration declaration, not a weight attestation.
The source design and its assets remain unchanged; the candidate is not a
layered editable design, a quality decision, or publication approval.

## Explicit application and subsequent review (stacked Canvas candidate)

The Canvas background repair panel uses the existing approval and candidate
journals. With a named reviewer holding both export and repair.apply scopes
and POSTER_DESIGN_BACKGROUND_APPLY_ENABLED=1, explicit confirmation sends
POST .../background-candidates/{operation_id}/apply with candidate_sha256
and confirm=true. The result is a new unapproved revision; foreground
nodes and unrelated asset references are preserved.

If an application response is lost, retain the original source revision,
operation ID and digest. GET the same /apply path with candidate_sha256
as a query parameter under the same reviewer identity. This is read-only
and works without enabling the apply switch; a missing receipt is not proof
of failure. Never issue a new model call or automatic POST on this basis.
Load the current design after recovery rather than replacing a newer head.

### Recover when the browser journal is unavailable

The Canvas stores only document ID, source revision, operation ID and
candidate SHA-256 in tab-scoped sessionStorage, not the reviewer credential.
Reloading the same tab can recover the pending operation; closing the tab,
clearing browser storage or opening another browser is not guaranteed to
preserve that identity. Keep the original operation ID, source revision and
digest in the authorized local operator record when investigating a lost
acknowledgement. Do not store bearer tokens with these identifiers.

If the journal is unavailable but the original identity is known, an
authorized operator can query the existing receipt directly through the
loopback API. Use the original source revision (not the latest revision)
and the same named reviewer under the captured policy. The following is a
request shape, not an instruction to disclose credentials:

```http
GET /api/designs/{document_id}/revisions/{source_revision}/background-candidates/{operation_id}/apply?candidate_sha256={candidate_sha256}
Authorization: Bearer <locally supplied reviewer credential>
```

A successful response identifies both applied_revision and current_revision;
the latter may be newer. Verify document, source revision, operation,
candidate digest and command identity before loading the current design.
An HTTP 404 does not establish that the original mutation failed or cannot
still commit. A denied or malformed response is not a verified receipt.
If any identity component is missing, stop and reconcile with the authorized
operator; do not fabricate a replacement ID, resubmit generation or retry
application automatically. This is a manual recovery procedure, not a
cross-tab synchronization feature, global application lock or quality gate.

For revalidation, explicitly approve the applied revision, run a separate
visual inspection using the same model profile and rasterizer, and append
the next consecutive observation to the existing repair session. The
repository verifies the historical application command and both approvals,
reproduces the original mask and candidate, derives the exact background,
and checks the committed document and all indexed assets. Only a proven
background-only transition may be compared despite a changed asset manifest;
ordinary asset changes retain the ASSETS_CHANGED rule. Invalid evidence
must not consume a round. The comparison reports background_transition
provenance, not authorization, quality attestation or release readiness.

This remains an opt-in local candidate workflow. No automatic approval,
execution, reapplication or publication is permitted. The SQLite writer
and local renderer/model configuration remain trusted operator boundaries.

Focused real-raster acceptance (requires CairoSVG and system fonts):
```sh
uv run --no-sync --with 'CairoSVG>=2.7,<3' python -m pytest -q -rs tests/test_background_repair_session_integration.py
```
The fixture uses deterministic synthetic edit and VLM results; it proves
repository/renderer/session integration, not model quality or GPU inference.
