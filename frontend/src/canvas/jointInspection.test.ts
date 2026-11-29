import assert from 'node:assert/strict';
import test from 'node:test';
import { executeJointInspection } from './jointInspection';
import type { RepairTransport } from './repairRequests';

const scope = { document_id: 'doc_demo', revision: 1 };
const hash = 'a'.repeat(64);
const ocr = 'ocr_' + 'b'.repeat(32);
const visual = 'vlm_' + 'c'.repeat(32);

function fixture(ocrStatus: string, visualStatus = 'EXECUTED', loseResponse = false) {
    const calls: string[] = [];
    const submitted: string[] = [];
    const transport: RepairTransport = async (path, init, read) => {
        calls.push(path);
        if (init.method === 'GET') return read(new Response(null, { headers: {
            'Content-Type': 'image/png', 'X-Approved-SVG-SHA256': hash,
            'X-Raster-PNG-SHA256': hash, 'X-Design-Rasterizer': 'png/1',
        } }));
        const body = JSON.parse(String(init.body));
        const isOcr = path.endsWith('/ocr-runs');
        assert.equal(body.operation_id, isOcr ? ocr : visual);
        assert.equal(body.svg_sha256, hash);
        assert.equal(body.png_sha256, hash);
        if (loseResponse && isOcr) throw new Error('lost response');
        return read(new Response(JSON.stringify({
            ...scope, ...body, rasterizer: 'png/1', status: isOcr ? ocrStatus : visualStatus,
            runtime_attested: false, model_execution_attested: false,
            repair_authorized: false, quality_verified: false, release_ready: false,
        })));
    };
    const run = (signal?: AbortSignal) => executeJointInspection(scope, {ocr, visual}, 'token',
        transport, transport, prepared => submitted.push(prepared.operation_id), () => {}, signal);
    return {run, calls, submitted};
}

test('one approved raster binds both sequential model requests', async () => {
    const f = fixture('EXECUTED');
    const result = await f.run();
    assert.deepEqual(result, {ocr: 'EXECUTED', visual: 'EXECUTED'});
    assert.deepEqual(f.calls.map(path => path.split('/').at(-1)),
        ['approved.png', 'ocr-runs', 'visual-runs']);
    assert.deepEqual(f.submitted, [ocr, visual]);
});

test('nonexecuted OCR stops before VLM and uncertain response never retries', async () => {
    for (const state of ['UNKNOWN', 'EXECUTING', 'FAILED', 'UNAVAILABLE']) {
        const f = fixture(state);
        assert.deepEqual(await f.run(), {ocr: state, visual: 'NOT_SUBMITTED'});
        assert.deepEqual(f.submitted, [ocr]);
        assert.equal(f.calls.length, 2);
    }
    const f = fixture('EXECUTED', 'EXECUTED', true);
    await assert.rejects(f.run());
    assert.deepEqual(f.submitted, [ocr]);
    assert.equal(f.calls.length, 2);
});

test('partial visual failure is reported, not a completed pair', async () => {
    const f = fixture('EXECUTED', 'UNKNOWN');
    assert.deepEqual(await f.run(), {ocr: 'EXECUTED', visual: 'UNKNOWN'});
    assert.deepEqual(f.submitted, [ocr, visual]);
});
