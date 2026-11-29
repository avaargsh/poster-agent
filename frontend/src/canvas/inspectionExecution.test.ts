import assert from 'node:assert/strict';
import test from 'node:test';
import { prepareInspection, submitInspection, readInspection } from './inspectionExecution';
import type { RepairTransport } from './repairRequests';

const scope = { document_id: 'doc_demo', revision: 1 };
const hash = 'a'.repeat(64);
const id = 'vlm_' + 'b'.repeat(32);
const prepared = { ...scope, kind: 'visual' as const, operation_id: id, svg_sha256: hash,
    png_sha256: hash, rasterizer: 'png/1' };
const receipt = { ...scope, operation_id: id, svg_sha256: hash, png_sha256: hash,
    rasterizer: 'png/1', status: 'EXECUTED', model_execution_attested: false,
    quality_verified: false, repair_authorized: false, release_ready: false };

test('prepares only from approved raster headers and explicit operation identity', async () => {
    const transport: RepairTransport = async (path, init, read) => {
        assert.equal(path, '/api/designs/doc_demo/revisions/1/approved.png');
        assert.equal(init.method, 'GET');
        assert.equal(new Headers(init.headers).get('Authorization'), 'Bearer token');
        return read(new Response(null, { headers: {
            'Content-Type': 'image/png', 'X-Approved-SVG-SHA256': hash,
            'X-Raster-PNG-SHA256': hash, 'X-Design-Rasterizer': 'png/1',
        } }));
    };
    assert.deepEqual(await prepareInspection(scope, 'visual', id, 'token', transport), prepared);
});

test('submits exactly one bound request, then reconciles using GET only', async () => {
    const calls: {path: string; method?: string; body: unknown}[] = [];
    const transport: RepairTransport = async (path, init, read) => {
        calls.push({path, method: init.method, body: init.body});
        return read(new Response(JSON.stringify(receipt)));
    };
    assert.equal((await submitInspection(prepared, 'token', transport)).status, 'EXECUTED');
    assert.equal((await readInspection(prepared, 'token', transport)).status, 'EXECUTED');
    assert.deepEqual(calls, [
        {path: '/api/designs/doc_demo/revisions/1/visual-runs', method: 'POST',
            body: JSON.stringify({operation_id: id, svg_sha256: hash, png_sha256: hash})},
        {path: '/api/designs/doc_demo/revisions/1/visual-runs/' + id, method: 'GET', body: undefined},
    ]);
});

test('rejects mismatched or falsely attested receipts without repeating POST', async () => {
    for (const patch of [{revision: 2}, {png_sha256: 'c'.repeat(64)}, {operation_id: 'vlm_' + 'c'.repeat(32)},
        {release_ready: true}, {model_execution_attested: true}]) {
        let calls = 0;
        const transport: RepairTransport = async (_path, _init, read) => {
            calls++;
            return read(new Response(JSON.stringify({...receipt, ...patch})));
        };
        await assert.rejects(submitInspection(prepared, 'token', transport));
        assert.equal(calls, 1);
    }
});
