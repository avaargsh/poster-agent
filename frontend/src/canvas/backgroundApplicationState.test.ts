import assert from 'node:assert/strict';
import test from 'node:test';
import {
    readPendingApplication, retainPendingApplication, clearPendingApplication,
    assertApplicationHead, applicationTrackingKey,
} from './backgroundApplicationState';

function storage() {
    const values = new Map<string, string>();
    return {
        getItem: (key: string) => values.get(key) ?? null,
        setItem: (key: string, value: string) => { values.set(key, value); },
        removeItem: (key: string) => { values.delete(key); },
    };
}
const identity = {
    document_id: 'doc_demo', revision: 2, operation_id: 'mask_' + 'a'.repeat(32),
    candidate_sha256: 'b'.repeat(64),
};

test('application identity survives a reload and a newer document version without storing credentials', () => {
    const store = storage();
    retainPendingApplication(store, { ...identity, token: 'never-store' } as typeof identity);
    assert.deepEqual(readPendingApplication(store, 'doc_demo'), identity);
    assert.equal(store.getItem(applicationTrackingKey('doc_demo')), JSON.stringify(identity));
    assert.equal(readPendingApplication(store, 'other'), null);
});

test('pending application blocks another dispatch and only exact reconciliation clears it', () => {
    const store = storage();
    retainPendingApplication(store, identity);
    assert.throws(() => retainPendingApplication(store, identity));
    assert.throws(() => retainPendingApplication(store, { ...identity, revision: 3 }));
    assert.throws(() => clearPendingApplication(store, { ...identity, candidate_sha256: 'c'.repeat(64) }));
    assert.deepEqual(readPendingApplication(store, 'doc_demo'), identity);
    clearPendingApplication(store, identity);
    assert.equal(readPendingApplication(store, 'doc_demo'), null);
});

test('invalid local journal and stale or unrelated head fail closed', () => {
    const store = storage();
    store.setItem(applicationTrackingKey('doc_demo'), '{"document_id":"other"}');
    assert.throws(() => readPendingApplication(store, 'doc_demo'));
    assert.throws(() => retainPendingApplication(store, identity));
    assert.throws(() => assertApplicationHead(identity, { document_id: 'other', revision: 5 }, 3));
    assert.throws(() => assertApplicationHead(identity, { document_id: 'doc_demo', revision: 3 }, 4));
    assert.throws(() => assertApplicationHead(identity, { document_id: 'doc_demo', revision: 4.5 }, 4));
    assert.doesNotThrow(() => assertApplicationHead(identity, { document_id: 'doc_demo', revision: 5 }, 4));
});


test('an empty tab journal is not proof of the outcome of a previous application', () => {
    const originalTab = storage();
    retainPendingApplication(originalTab, identity);
    const newTab = storage();
    assert.equal(readPendingApplication(newTab, 'doc_demo'), null);
    assert.throws(() => clearPendingApplication(newTab, identity));
    assert.deepEqual(readPendingApplication(originalTab, 'doc_demo'), identity);
});

test('malformed or oversized journal data is preserved and refuses mutation', () => {
    const store = storage();
    const key = applicationTrackingKey('doc_demo');
    const malformed = [
        '{',
        JSON.stringify({ ...identity, token: 'never-store' }),
        'x'.repeat(513),
        JSON.stringify({ ...identity, revision: 0 }),
        JSON.stringify({ ...identity, operation_id: 'wrong' }),
        JSON.stringify({ ...identity, candidate_sha256: 'c' }),
        JSON.stringify({ ...identity, document_id: 'other' }),
    ];
    for (const raw of malformed) {
        store.setItem(key, raw);
        assert.throws(() => readPendingApplication(store, 'doc_demo'));
        assert.throws(() => retainPendingApplication(store, identity));
        assert.throws(() => clearPendingApplication(store, identity));
        assert.equal(store.getItem(key), raw);
    }
});
