import assert from 'node:assert/strict';
import test from 'node:test';
import { prepareBackground, submitBackground, readBackground, downloadCandidate } from './backgroundRepair';
import type { RepairTransport } from './repairRequests';

const scope = { document_id: 'doc_demo', revision: 2 };
const id = 'mask_' + 'a'.repeat(32);
const png = Uint8Array.from(Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZ1sAAAAASUVORK5CYII=', 'base64'));
const digest = Buffer.from(await crypto.subtle.digest('SHA-256', png)).toString('hex');
const svg = 'b'.repeat(64);
const prepared = { ...scope, operation_id: id, svg_sha256: svg, png_sha256: digest,
    mask_sha256: digest, rasterizer: 'png/1' };
const receipt = { ...prepared, status: 'EXECUTED', candidate_sha256: digest,
    requires_human_review: true, repair_authorized: false, quality_verified: false,
    model_execution_attested: false, release_ready: false };
const root = '/api/designs/doc_demo/revisions/2';
const sourceHeaders = { 'Content-Type': 'image/png', 'X-Approved-SVG-SHA256': svg,
    'X-Raster-PNG-SHA256': digest, 'X-Design-Rasterizer': 'png/1' };

test('prepares approved raster and mask with matching identities and verified bytes', async () => {
    const calls: string[] = [];
    const transport: RepairTransport = async (path, init, read) => {
        calls.push(path);
        assert.equal(init.method, 'GET');
        assert.equal(new Headers(init.headers).get('Authorization'), 'Bearer token');
        return read(new Response(png, { headers: path.endsWith('approved.png') ? sourceHeaders :
            { ...sourceHeaders, 'X-Mask-SHA256': digest, 'X-Design-Release-Ready': 'false',
                'X-Mask-Editable-Pixels': '1' } }));
    };
    const result = await prepareBackground(scope, id, 'token', transport);
    assert.deepEqual(result.prepared, prepared);
    assert.equal(result.original.size, png.length);
    assert.equal(result.mask.size, png.length);
    assert.deepEqual(calls, [root + '/approved.png',
        root + '/background-mask.png?svg_sha256=' + svg + '&png_sha256=' + digest]);
});

test('rejects changed mask bytes before any execution', async () => {
    const transport: RepairTransport = async (path, _init, read) => read(new Response(png, {
        headers: path.endsWith('approved.png') ? sourceHeaders :
            { ...sourceHeaders, 'X-Mask-SHA256': 'c'.repeat(64),
                'X-Design-Release-Ready': 'false', 'X-Mask-Editable-Pixels': '1' },
    }));
    await assert.rejects(prepareBackground(scope, id, 'token', transport));
});

test('submits a bound operation once and recovers the same operation using GET', async () => {
    const calls: { path: string; method?: string; body: unknown }[] = [];
    const transport: RepairTransport = async (path, init, read) => {
        calls.push({ path, method: init.method, body: init.body });
        return read(new Response(JSON.stringify(receipt)));
    };
    assert.equal((await submitBackground(prepared, 'Improve light', 'token', transport)).status, 'EXECUTED');
    assert.equal((await readBackground(scope, id, 'token', transport)).candidate_sha256, digest);
    assert.deepEqual(calls, [
        { path: root + '/background-candidates', method: 'POST',
            body: JSON.stringify({ operation_id: id, svg_sha256: svg, png_sha256: digest,
                mask_sha256: digest, prompt: 'Improve light' }) },
        { path: root + '/background-candidates/' + id, method: 'GET', body: undefined },
    ]);
});

test('rejects unsafe or mismatched receipts and never retries POST', async () => {
    for (const patch of [{ revision: 3 }, { mask_sha256: 'c'.repeat(64) },
        { release_ready: true }, { requires_human_review: false },
        { status: 'UNKNOWN' }, { candidate_sha256: null }]) {
        let calls = 0;
        const transport: RepairTransport = async (_path, _init, read) => {
            calls++;
            return read(new Response(JSON.stringify({ ...receipt, ...patch })));
        };
        await assert.rejects(submitBackground(prepared, 'Improve light', 'token', transport));
        assert.equal(calls, 1);
    }
});

test('downloads only verified executed candidate bytes', async () => {
    const transport: RepairTransport = async (path, init, read) => {
        assert.equal(path, root + '/background-candidates/' + id + '/candidate.png');
        assert.equal(init.method, 'GET');
        return read(new Response(png, { headers: { 'Content-Type': 'image/png',
            'X-Candidate-SHA256': digest, 'X-Design-Release-Ready': 'false' } }));
    };
    assert.equal((await downloadCandidate(receipt, 'token', transport)).size, png.length);
    await assert.rejects(downloadCandidate({ ...receipt, status: 'UNKNOWN', candidate_sha256: null }, 'token', transport));
    await assert.rejects(downloadCandidate({ ...receipt, candidate_sha256: 'c'.repeat(64) }, 'token', transport));
});
