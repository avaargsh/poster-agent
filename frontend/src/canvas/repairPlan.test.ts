import assert from 'node:assert/strict';
import test from 'node:test';
import { parseRepairPlan } from './repairPlan';

const scope = { document_id: 'doc_example', revision: 3, operation_id: 'vlm_' + 'a'.repeat(32) };
const fingerprint = 'b'.repeat(64);
function payload() {
    return {
        schema_version: 1,
        document_id: scope.document_id,
        revision: scope.revision,
        source_operation_id: scope.operation_id,
        source_model_profile_sha256: 'c'.repeat(64),
        critic_fingerprint_sha256: fingerprint,
        requires_human_review: true,
        model_execution_attested: false,
        repair_authorized: false,
        quality_verified: false,
        release_ready: false,
        findings: [{ finding_id: 'f1', candidate_node_ids: ['title'], disposition: 'PROPOSAL_DRAFTED' }],
        proposal: {
            request_id: 'repair-' + fingerprint,
            expected_revision: 3,
            summary: 'Review text size',
            operations: [{ op: 'set_style', node_id: 'title', font_size: 44 }],
        },
    };
}

test('valid plan is bound to its run and retains only a constrained draft', () => {
    assert.deepEqual(parseRepairPlan(payload(), scope), payload());
});

test('manual review without a proposal is valid', () => {
    const body = { ...payload(), findings: [], proposal: null };
    assert.equal(parseRepairPlan(body, scope).proposal, null);
});

test('rejects stale or cross-document and cross-operation plans', () => {
    for (const patch of [{ revision: 4 }, { document_id: 'doc_other' }, { source_operation_id: 'vlm_' + 'd'.repeat(32) }]) {
        assert.throws(() => parseRepairPlan({ ...payload(), ...patch }, scope));
    }
});

test('rejects false authority and unbound proposal identity', () => {
    for (const key of ['model_execution_attested', 'repair_authorized', 'quality_verified', 'release_ready']) {
        assert.throws(() => parseRepairPlan({ ...payload(), [key]: true }, scope));
    }
    const body = payload();
    body.proposal.expected_revision = 4;
    assert.throws(() => parseRepairPlan(body, scope));
});

test('rejects extra or unbound edits and invalid font size', () => {
    for (const operation of [
        { op: 'set_price', node_id: 'title', font_size: 44 },
        { op: 'set_style', node_id: 'title', font_size: 44, color: '#ffffff' },
        { op: 'set_style', node_id: 'price', font_size: 44 },
        { op: 'set_style', node_id: 'title', font_size: 257 },
        { op: 'set_style', node_id: 'title', font_size: 7 },
    ]) {
        const body = payload();
        assert.throws(() => parseRepairPlan({ ...body, proposal: { ...body.proposal, operations: [operation] } }, scope));
    }
});

test('numeric-leading document IDs remain valid under the backend contract', () => {
    const numericScope = { ...scope, document_id: '1doc' };
    const body = { ...payload(), document_id: numericScope.document_id };
    assert.equal(parseRepairPlan(body, numericScope).document_id, '1doc');
});
