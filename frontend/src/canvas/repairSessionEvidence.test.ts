import assert from 'node:assert/strict';
import test from 'node:test';
import { readSession } from './repairSessions';

const doc = 'doc_demo';
const id = 'repair_' + 'a'.repeat(32);
const before = { revision: 1, operation_id: 'vlm_' + 'b'.repeat(32) };
const after = { revision: 2, operation_id: 'vlm_' + 'c'.repeat(32) };
const proof = {
    document_id: doc, source_revision: 1, applied_revision: 2,
    operation_id: 'mask_' + 'd'.repeat(32), source_approval_id: 'approval-one',
    result_approval_id: 'approval-two', source_png_sha256: 'a'.repeat(64),
    result_png_sha256: 'b'.repeat(64), rasterizer: 'cairosvg/2.9.1',
};
const comparison = {
    schema_version: 1, before_operation_id: before.operation_id,
    after_operation_id: after.operation_id, before_revision: 1, after_revision: 2,
    trend: 'IMPROVED', reason: null, next_action: 'REVIEW_NEXT_PROPOSAL',
    requires_human_review: true, model_execution_attested: false,
    quality_verified: false, repair_authorized: false, release_ready: false,
    background_transition: proof,
};
const report = {
    schema_version: 1, document_id: doc, session_id: id, baseline_revision: 1,
    current_revision: 2, version: 2, max_rounds: 2, remaining_rounds: 1,
    current_head: true, state: 'OPEN', next_action: 'REVIEW_NEXT_PROPOSAL',
    requires_human_review: true, model_execution_attested: false,
    quality_verified: false, repair_authorized: false, release_ready: false,
    runs: [before, after], comparisons: [comparison], reason: null,
};
async function read(value: unknown) {
    return readSession(doc, id, 'fixture-token', async (_path, _init, parse) =>
        parse(new Response(JSON.stringify(value))));
}

test('preserves bounded advisory comparison and background provenance', async () => {
    const result = await read(report);
    assert.equal(result.comparisons[0].trend, 'IMPROVED');
    assert.equal(result.comparisons[0].background_transition?.operation_id, proof.operation_id);
    assert.equal(result.reason, null);
});

test('retains stopped session reason without implying acceptance', async () => {
    const result = await read({ ...report, state: 'REVIEW_REQUIRED', next_action: 'MANUAL_REVIEW',
        reason: 'SOURCE_CONTEXT_CHANGED', comparisons: [{ ...comparison,
            trend: 'INCOMPARABLE', reason: 'SOURCE_CONTEXT_CHANGED', next_action: 'MANUAL_REVIEW',
            background_transition: undefined }] });
    assert.equal(result.reason, 'SOURCE_CONTEXT_CHANGED');
    assert.equal(result.comparisons[0].trend, 'INCOMPARABLE');
    assert.equal(result.comparisons[0].background_transition, null);
});

test('rejects misbound comparison or authorization claims', async () => {
    for (const change of [
        { before_operation_id: after.operation_id }, { after_revision: 3 },
        { quality_verified: true }, { repair_authorized: true }, { release_ready: true },
        { trend: 'PASS' }, { reason: 'arbitrary text' },
        { background_transition: { ...proof, document_id: 'other' } },
        { background_transition: { ...proof, applied_revision: 3 } },
        { background_transition: { ...proof, result_approval_id: proof.source_approval_id } },
        { background_transition: { ...proof, operation_id: before.operation_id } },
        { background_transition: { ...proof, source_png_sha256: 'invalid' } },
    ]) await assert.rejects(read({ ...report, comparisons: [{ ...comparison, ...change }] }));
    await assert.rejects(read({ ...report, comparisons: [] }));
});

test('preserves legacy session reports without comparison details', async () => {
    const result = await read({ ...report, comparisons: undefined, reason: undefined });
    assert.deepEqual(result.comparisons, []);
    assert.equal(result.reason, null);
});
