import assert from 'node:assert/strict';
import test from 'node:test';
import { readRepairPlan, saveRepairDraft } from './repairRequests';
import type { RepairTransport } from './repairRequests';

const scope = { document_id: 'doc_example', revision: 3, operation_id: 'vlm_' + 'a'.repeat(32) };
const fingerprint = 'b'.repeat(64);
const draft = {
    request_id: 'repair-' + fingerprint,
    expected_revision: 3,
    summary: 'Review text size',
    operations: [{ op: 'set_style', node_id: 'title', font_size: 44 }],
};
const plan = {
    schema_version: 1,
    document_id: scope.document_id,
    revision: 3,
    source_operation_id: scope.operation_id,
    source_model_profile_sha256: 'c'.repeat(64),
    critic_fingerprint_sha256: fingerprint,
    requires_human_review: true,
    model_execution_attested: false,
    repair_authorized: false,
    quality_verified: false,
    release_ready: false,
    findings: [{ finding_id: 'f1', candidate_node_ids: ['title'], disposition: 'PROPOSAL_DRAFTED' }],
    proposal: draft,
};
const receipt = {
    document_id: scope.document_id,
    proposal_id: 'prop_' + 'd'.repeat(32),
    request_id: draft.request_id,
    base_revision: 3,
    current_revision: 3,
    status: 'PENDING',
    applied_revision: null,
};

function transport(response: unknown) {
    const calls: { path: string; init: RequestInit }[] = [];
    const request: RepairTransport = async (path, init, read) => {
        calls.push({ path, init });
        return read(new Response(JSON.stringify(response)));
    };
    return { calls, request };
}

test('reads the exact journal with bearer header and no mutation', async () => {
    const { request, calls } = transport(plan);
    const signal = new AbortController().signal;
    assert.deepEqual(await readRepairPlan(scope, 'review-token', request, signal), plan);
    assert.deepEqual(calls, [{ path: `/api/designs/doc_example/revisions/3/visual-runs/${scope.operation_id}/repair-plan`, init: { method: 'GET', headers: { Authorization: 'Bearer review-token' }, signal, cache: 'no-store', redirect: 'error' } }]);
});

test('refuses invalid scope or blank credentials before network', async () => {
    const { request, calls } = transport(plan);
    await assert.rejects(readRepairPlan({ ...scope, document_id: '../other' }, 'token', request));
    await assert.rejects(readRepairPlan(scope, ' ', request));
    assert.equal(calls.length, 0);
});

test('saves only the validated draft with fixed request ID; never applies it', async () => {
    const { request, calls } = transport(receipt);
    assert.equal(await saveRepairDraft(scope, plan, request), receipt.proposal_id);
    assert.equal(await saveRepairDraft(scope, plan, request), receipt.proposal_id);
    assert.equal(calls.length, 2);
    for (const call of calls) {
        assert.equal(call.path, '/api/designs/doc_example/proposals');
        assert.equal(call.init.method, 'POST');
        assert.deepEqual(JSON.parse(String(call.init.body)), draft);
        assert.deepEqual(call.init.headers, { 'Content-Type': 'application/json' });
    }
});

test('refuses absent, invalid, or stale plans without POST', async () => {
    const { request, calls } = transport(receipt);
    await assert.rejects(saveRepairDraft(scope, { ...plan, findings: [], proposal: null }, request));
    await assert.rejects(saveRepairDraft({ ...scope, revision: 4 }, plan, request));
    await assert.rejects(saveRepairDraft(scope, { ...plan, repair_authorized: true }, request));
    assert.equal(calls.length, 0);
});

test('does not hand off an unrelated, stale or applied proposal receipt', async () => {
    for (const patch of [{ request_id: 'other' }, { document_id: 'other' }, { base_revision: 4 }, { current_revision: 4 }, { status: 'APPLIED' }, { status: 'STALE' }, { applied_revision: 4 }, { proposal_id: '../other' }]) {
        const { request, calls } = transport({ ...receipt, ...patch });
        await assert.rejects(saveRepairDraft(scope, plan, request));
        assert.equal(calls.length, 1);
    }
});
