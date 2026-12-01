import assert from 'node:assert/strict';
import test from 'node:test';
import { applyBackgroundCandidate, readBackgroundApplication } from './backgroundApply';
import type { BackgroundReceipt } from './backgroundRepair';
import type { RepairTransport } from './repairRequests';

const receipt: BackgroundReceipt = {
    document_id: 'doc_demo', revision: 2, operation_id: 'mask_' + 'a'.repeat(32),
    svg_sha256: 'b'.repeat(64), png_sha256: 'c'.repeat(64), mask_sha256: 'd'.repeat(64),
    rasterizer: 'png/1', status: 'EXECUTED', candidate_sha256: 'e'.repeat(64),
};
const token = 'synthetic-reviewer-token';
const envelope = {
    document: {
        schema_version: 1, document_id: receipt.document_id, revision: 3,
        page: { width: 1024, height: 1024 }, facts: { price: '12.00' },
        nodes: [{ node_id: 'background', node_type: 'image', role: 'background',
            x: 0, y: 0, width: 1024, height: 1024, rotation: 0, opacity: 1,
            visible: true, locked: false }],
    },
    preview_url: '/api/designs/doc_demo/revisions/3/preview.svg',
    command_id: 'apply_' + receipt.operation_id, replayed: false,
    quality_verified: false, release_ready: false,
};

test('explicit application binds the operation and digest and returns the next unapproved revision', async () => {
    let calls = 0;
    const transport: RepairTransport = async (path, init, read) => {
        calls++;
        assert.equal(path, '/api/designs/doc_demo/revisions/2/background-candidates/' + receipt.operation_id + '/apply');
        assert.equal(init.method, 'POST');
        assert.equal(new Headers(init.headers).get('Authorization'), 'Bearer ' + token);
        assert.equal(init.cache, 'no-store');
        assert.equal(init.redirect, 'error');
        assert.deepEqual(JSON.parse(String(init.body)), { candidate_sha256: receipt.candidate_sha256, confirm: true });
        return read(new Response(JSON.stringify(envelope), { status: 201 }));
    };
    const result = await applyBackgroundCandidate(receipt, true, token, transport);
    assert.equal(result.design.document_id, 'doc_demo');
    assert.equal(result.design.revision, 3);
    assert.equal(result.replayed, false);
    assert.equal(calls, 1);
});

test('no request is dispatched without confirmation, an executed candidate and valid scope', async () => {
    let calls = 0;
    const never: RepairTransport = async () => {
        calls++;
        throw new Error('unexpected request');
    };
    await assert.rejects(applyBackgroundCandidate(receipt, false, token, never));
    for (const patch of [
        { status: 'UNKNOWN' }, { candidate_sha256: null }, { candidate_sha256: 'bad' },
        { operation_id: 'bad' }, { document_id: '../other' }, { revision: 0 },
    ]) await assert.rejects(applyBackgroundCandidate({ ...receipt, ...patch }, true, token, never));
    await assert.rejects(applyBackgroundCandidate(receipt, true, '', never));
    await assert.rejects(applyBackgroundCandidate(receipt, true, 'token\r\nextra', never));
    await assert.rejects(applyBackgroundCandidate({ ...receipt, revision: Number.MAX_SAFE_INTEGER }, true, token, never));
    assert.equal(calls, 0, 'invalid input must not reach the transport');
});

test('rejects mismatched or authority-inflating application receipts', async () => {
    for (const patch of [
        { document: { ...envelope.document, document_id: 'other' } },
        { document: { ...envelope.document, revision: 4 } },
        { command_id: 'wrong' }, { quality_verified: true }, { release_ready: true },
        { replayed: true }, { preview_url: '/other' },
    ]) {
        const transport: RepairTransport = async (_path, _init, read) =>
            read(new Response(JSON.stringify({ ...envelope, ...patch }), { status: 201 }));
        await assert.rejects(applyBackgroundCandidate(receipt, true, token, transport));
    }
});

test('explicit same-operation replay is accepted but lost acknowledgement is not retried automatically', async () => {
    let calls = 0;
    const lost: RepairTransport = async () => { calls++; throw new Error('lost acknowledgement'); };
    await assert.rejects(applyBackgroundCandidate(receipt, true, token, lost), /lost acknowledgement/);
    assert.equal(calls, 1);
    const replay: RepairTransport = async (_path, _init, read) =>
        read(new Response(JSON.stringify({ ...envelope, replayed: true }), { status: 200 }));
    assert.equal((await applyBackgroundCandidate(receipt, true, token, replay)).replayed, true);
});


const identity = {
    document_id: receipt.document_id, revision: receipt.revision,
    operation_id: receipt.operation_id, candidate_sha256: 'e'.repeat(64),
};
const committed = {
    document_id: identity.document_id, source_revision: 2,
    operation_id: identity.operation_id, candidate_sha256: identity.candidate_sha256,
    command_id: 'apply_' + identity.operation_id, applied_revision: 3,
    current_revision: 5, quality_verified: false, release_ready: false,
};

test('lost application acknowledgement can be recovered with GET only, without loading a historical head', async () => {
    const calls: string[] = [];
    const transport: RepairTransport = async (path, init, read) => {
        calls.push(String(init.method));
        assert.equal(path, '/api/designs/doc_demo/revisions/2/background-candidates/' +
            identity.operation_id + '/apply?candidate_sha256=' + identity.candidate_sha256);
        assert.equal(init.body, undefined);
        assert.equal(new Headers(init.headers).get('Authorization'), 'Bearer ' + token);
        assert.equal(init.cache, 'no-store');
        assert.equal(init.redirect, 'error');
        return read(new Response(JSON.stringify(committed), { status: 200 }));
    };
    const result = await readBackgroundApplication(identity, token, transport);
    assert.deepEqual(result, { appliedRevision: 3, currentRevision: 5, commandId: committed.command_id });
    assert.deepEqual(calls, ['GET']);
});

test('recovery rejects unrelated, stale, malformed or authority-inflating receipts', async () => {
    for (const patch of [
        { document_id: 'other' }, { source_revision: 1 }, { operation_id: 'mask_' + 'f'.repeat(32) },
        { candidate_sha256: 'f'.repeat(64) }, { command_id: 'wrong' }, { applied_revision: 4 },
        { current_revision: 2 }, { current_revision: 3.5 }, { current_revision: Number.MAX_SAFE_INTEGER + 1 },
        { quality_verified: true }, { release_ready: true }, { release_ready: undefined },
    ]) {
        const transport: RepairTransport = async (_path, _init, read) =>
            read(new Response(JSON.stringify({ ...committed, ...patch }), { status: 200 }));
        await assert.rejects(readBackgroundApplication(identity, token, transport));
    }
});

test('recovery never dispatches invalid inputs or automatically retries a missing receipt', async () => {
    let calls = 0;
    const missing: RepairTransport = async (_path, init) => {
        calls++;
        assert.equal(init.method, 'GET');
        throw new Error('NOT_FOUND');
    };
    for (const patch of [
        { document_id: '../other' }, { revision: 0 }, { revision: Number.MAX_SAFE_INTEGER },
        { operation_id: 'bad' }, { candidate_sha256: 'bad' },
    ]) await assert.rejects(readBackgroundApplication({ ...identity, ...patch }, token, missing));
    await assert.rejects(readBackgroundApplication(identity, '', missing));
    await assert.rejects(readBackgroundApplication(identity, 'token\r\nextra', missing));
    assert.equal(calls, 0);
    await assert.rejects(readBackgroundApplication(identity, token, missing), /NOT_FOUND/);
    assert.equal(calls, 1);
});
