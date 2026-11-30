import assert from 'node:assert/strict';
import test from 'node:test';
import { assertBackgroundIdentity, mayPrepareBackground, trackingKey } from './backgroundRepairFlow';

const source = { document_id: 'doc_demo', revision: 2, operation_id: 'mask_' + 'a'.repeat(32),
    svg_sha256: 'b'.repeat(64), png_sha256: 'c'.repeat(64), mask_sha256: 'd'.repeat(64),
    rasterizer: 'png/1' };

test('recovery compares all original source and operation identity fields', () => {
    assert.doesNotThrow(() => assertBackgroundIdentity(source, { ...source }));
    for (const patch of [{ revision: 3 }, { document_id: 'other' },
        { operation_id: 'mask_' + 'f'.repeat(32) }, { svg_sha256: 'e'.repeat(64) },
        { png_sha256: 'e'.repeat(64) }, { mask_sha256: 'e'.repeat(64) },
        { rasterizer: 'png/2' }]) {
        assert.throws(() => assertBackgroundIdentity(source, { ...source, ...patch }));
    }
});

test('ambiguous and executing operations block new preparation until explicitly released', () => {
    assert.equal(mayPrepareBackground(''), true);
    assert.equal(mayPrepareBackground('SUBMITTED'), false);
    assert.equal(mayPrepareBackground('EXECUTING'), false);
    assert.equal(mayPrepareBackground('UNKNOWN'), false);
    assert.equal(mayPrepareBackground('EXECUTED'), false);
});

test('tracking keys isolate document revisions and store no reviewer credential', () => {
    assert.notEqual(trackingKey(source), trackingKey({ ...source, revision: 3 }));
    assert.notEqual(trackingKey(source), trackingKey({ ...source, document_id: 'other' }));
    assert.equal(trackingKey(source), 'poster:background-repair:doc_demo:2');
});
