import assert from 'node:assert/strict';
import test from 'node:test';
import { appendSession, createSession, listSessions, readSession } from './repairSessions';
import type { RepairTransport } from './repairRequests';

const doc = 'doc_demo';
const id = 'repair_' + 'a'.repeat(32);
const cursor = 'repair_' + '0'.repeat(32);
const op = 'vlm_' + 'b'.repeat(32);
const summary = {
    session_id: id, baseline_revision: 1, current_revision: 1,
    version: 1, max_rounds: 2, remaining_rounds: 2, current_head: true,
};
const report = {
    ...summary, schema_version: 1, document_id: doc, state: 'OPEN',
    next_action: 'REVIEW_FIRST_PROPOSAL', requires_human_review: true,
    repair_authorized: false, quality_verified: false, release_ready: false,
    model_execution_attested: false,
    runs: [{ revision: 1, operation_id: op }],
};

function transport(value: unknown, calls: { path: string; init: RequestInit }[]): RepairTransport {
    return async (path, init, read) => {
        calls.push({ path, init });
        return read(new Response(JSON.stringify(value)));
    };
}

test('discovers only matching document and passes cursor without storing credentials', async () => {
    const calls: { path: string; init: RequestInit }[] = [];
    const result = await listSessions(doc, 'token', transport({
        schema_version: 1, document_id: doc, sessions: [summary], next_cursor: null,
    }, calls), cursor);
    assert.equal(result.sessions[0].session_id, id);
    assert.equal(calls[0].path, '/api/designs/doc_demo/repair-sessions?limit=10&after=' + cursor);
    assert.equal(calls[0].init.cache, 'no-store');
    assert.equal(new Headers(calls[0].init.headers).get('Authorization'), 'Bearer token');
});

test('rejects cross-document, invalid budget and authority claims', async () => {
    for (const change of [
        { document_id: 'other' }, { remaining_rounds: 99 }, { repair_authorized: true },
        { session_id: 'repair_' + 'c'.repeat(32) }, { version: 2 },
    ]) {
        await assert.rejects(readSession(doc, id, 'token', transport({ ...report, ...change }, [])));
    }
});

test('create keeps explicit id and baseline; append binds next revision and expected version', async () => {
    const calls: { path: string; init: RequestInit }[] = [];
    await createSession(doc, id, { revision: 1, operation_id: op }, 2, 'token', transport(report, calls));
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), {
        session_id: id, baseline: { revision: 1, operation_id: op }, max_rounds: 2,
    });
    const next = { revision: 2, operation_id: 'vlm_' + 'c'.repeat(32) };
    const advanced = { ...report, version: 2, current_revision: 2, remaining_rounds: 1,
        next_action: 'REVIEW_NEXT_PROPOSAL', runs: [...report.runs, next] };
    const opened = await readSession(doc, id, 'token', transport(report, []));
    await appendSession(doc, opened, next, 'token', transport(advanced, calls));
    assert.deepEqual(JSON.parse(String(calls[1].init.body)), { expected_version: 1, run: next });
    await assert.rejects(appendSession(doc, opened, { ...next, revision: 3 }, 'token', transport(advanced, [])));
});
