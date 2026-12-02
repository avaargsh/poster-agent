import assert from 'node:assert/strict';
import test from 'node:test';
import { submitBackground, readBackground, downloadCandidate } from './backgroundRepair';
import { assertBackgroundIdentity, mayPrepareBackground } from './backgroundRepairFlow';
import type { RepairTransport } from './repairRequests';

test('lost submit acknowledgement recovers the original candidate without a second POST', async () => {
    const scope = { document_id: 'doc_demo', revision: 2 };
    const id = 'mask_' + 'a'.repeat(32);
    const png = Uint8Array.from(Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZ1sAAAAASUVORK5CYII=', 'base64'));
    const digest = Buffer.from(await crypto.subtle.digest('SHA-256', png)).toString('hex');
    const prepared = { ...scope, operation_id: id, svg_sha256: 'b'.repeat(64),
        png_sha256: digest, mask_sha256: digest, rasterizer: 'png/1' };
    const receipt = { ...prepared, status: 'EXECUTED', candidate_sha256: digest,
        requires_human_review: true, repair_authorized: false, quality_verified: false,
        model_execution_attested: false, release_ready: false };
    const root = '/api/designs/doc_demo/revisions/2/background-candidates';
    const calls: string[] = [];
    let committed = false;
    const transport: RepairTransport = async (path, init, read) => {
        calls.push(`${init.method} ${path}`);
        if (init.method === 'POST') {
            assert.equal(committed, false);
            assert.equal(JSON.parse(String(init.body)).operation_id, id);
            committed = true;
            throw new Error('response lost after commit');
        }
        assert.equal(committed, true);
        assert.equal(init.body, undefined);
        if (path.endsWith('/candidate.png')) {
            return read(new Response(png, { headers: { 'Content-Type': 'image/png',
                'X-Candidate-SHA256': digest, 'X-Design-Release-Ready': 'false' } }));
        }
        return read(new Response(JSON.stringify(receipt)));
    };
    await assert.rejects(submitBackground(prepared, 'Improve light', 'token', transport), /response lost/);
    assert.equal(mayPrepareBackground(id), false);
    const recovered = await readBackground(scope, id, 'token', transport);
    assertBackgroundIdentity(recovered, prepared);
    const blob = await downloadCandidate(recovered, 'token', transport);
    assert.deepEqual(new Uint8Array(await blob.arrayBuffer()), png);
    assert.deepEqual(calls, [`POST ${root}`, `GET ${root}/${id}`, `GET ${root}/${id}/candidate.png`]);
});
