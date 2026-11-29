import assert from 'node:assert/strict';
import test from 'node:test';
import { listInspections, matchingOcrRuns } from './inspectionDiscovery';
import type { RepairTransport } from './repairRequests';

const scope = { document_id: 'doc_demo', revision: 1 };
const hash = 'a'.repeat(64);
const run = {
    operation_id: 'ocr_' + 'a'.repeat(32), status: 'EXECUTED',
    approval_id: 'approval-demo', svg_sha256: hash, png_sha256: hash,
    rasterizer: 'png/1', model_profile_sha256: hash,
    started_at: '2026-11-29T12:00:00+00:00', finished_at: '2026-11-29T12:00:01+00:00',
};
const page = { schema_version: 1, ...scope, kind: 'ocr', runs: [run], next_cursor: null };
function transport(value: unknown): RepairTransport {
    return async (path, init, read) => {
        assert.equal(path, '/api/designs/doc_demo/revisions/1/inspection-runs?kind=ocr&limit=10');
        assert.equal(new Headers(init.headers).get('Authorization'), 'Bearer token');
        assert.equal(init.cache, 'no-store');
        return read(new Response(JSON.stringify(value)));
    };
}
test('discovers current revision without interpreting status as acceptance', async () => {
    const found = await listInspections(scope, 'ocr', 'token', transport(page));
    assert.deepEqual(found.runs, [run]);
});
test('rejects foreign revision, kind, invalid hashes and cursor', async () => {
    for (const patch of [
        { revision: 2 }, { kind: 'visual' }, { runs: [{ ...run, png_sha256: 'bad' }] },
        { runs: [{ ...run, operation_id: 'vlm_' + 'a'.repeat(32) }] },
        { next_cursor: run.operation_id },
    ]) await assert.rejects(listInspections(scope, 'ocr', 'token', transport({ ...page, ...patch })));
});
test('only completed records with matching approval, pixels and rasterizer can be paired', () => {
    const visual = { ...run, operation_id: 'vlm_' + 'a'.repeat(32) };
    const variants = [
        run, { ...run, status: 'UNKNOWN' }, { ...run, png_sha256: 'b'.repeat(64) },
        { ...run, approval_id: 'other' }, { ...run, rasterizer: 'png/2' },
        { ...run, model_profile_sha256: null },
    ];
    assert.deepEqual(matchingOcrRuns(visual, variants), [run]);
    assert.deepEqual(matchingOcrRuns({ ...visual, status: 'EXECUTING' }, variants), []);
});
