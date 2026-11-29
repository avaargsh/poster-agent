import assert from 'node:assert/strict';
import test from 'node:test';
import { parseUnifiedReview } from './unifiedReview';

const scope = { document_id: 'doc_demo', revision: 1, operation_id: 'vlm_' + 'a'.repeat(32) };
const ocr = 'ocr_' + 'b'.repeat(32);
const hash = 'c'.repeat(64);
const finding = { finding_id: 'text-1', candidate_node_ids: ['title'], disposition: 'PROPOSAL_DRAFTED' };
const observation = { finding_id: 'text-1', category: 'text_legibility', severity: 'minor', explanation: 'Small title' };
const task = { field: 'price', node_id: 'price', field_status: 'MISMATCH', geometry_status: 'NO_VALID_OCR_BOX', action: 'REVIEW_TEXT_RENDERING', protected_business_field: true };
const draft = { request_id: 'repair-' + hash, expected_revision: 1, summary: 'Review', operations: [{ op: 'set_style', node_id: 'title', font_size: 44 }] };
const report = {
    schema_version: 1, document_id: scope.document_id, revision: 1,
    visual_operation_id: scope.operation_id, ocr_operation_id: ocr,
    approval_id: 'approval-test', renderer_version: 'svg/1', spec_digest: hash,
    asset_manifest_digest: hash, svg_sha256: hash, png_sha256: hash,
    requires_human_review: true, model_execution_attested: false,
    quality_verified: false, repair_authorized: false, release_ready: false,
    evidence: {
        ocr_model_profile_sha256: hash, ocr_comparison_fingerprint_sha256: hash,
        ocr_layout_fingerprint_sha256: hash, visual_model_profile_sha256: hash,
        visual_critic_fingerprint_sha256: hash, rasterizer: 'png/1',
    },
    ocr_tasks: [task], visual_findings: [finding], visual_observations: [observation],
    next_action: 'REVIEW_OCR_FIRST', proposal: null,
};

test('OCR-first preserves observations and suppresses the draft', () => {
    const result = parseUnifiedReview(report, scope, ocr);
    assert.equal(result.plan, null);
    assert.equal(result.tasks[0].field, 'price');
    assert.equal(result.observations[0].explanation, 'Small title');
});

test('clean OCR permits only the existing bounded repair draft', () => {
    const result = parseUnifiedReview({ ...report, ocr_tasks: [], next_action: 'REVIEW_VISUAL_PROPOSAL', proposal: draft }, scope, ocr);
    assert.deepEqual(result.plan?.proposal, draft);
});

test('rejects inconsistent scope, authority, priority and malformed provenance', () => {
    for (const patch of [
        { revision: 2 }, { ocr_operation_id: 'ocr_' + 'd'.repeat(32) },
        { release_ready: true }, { proposal: draft }, { next_action: 'REVIEW_VISUAL_PROPOSAL' },
        { evidence: { ...report.evidence, visual_critic_fingerprint_sha256: 'bad' } },
        { visual_observations: [] },
    ]) assert.throws(() => parseUnifiedReview({ ...report, ...patch }, scope, ocr));
});
