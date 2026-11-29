import assert from 'node:assert/strict';
import test from 'node:test';
import type { Design, DesignNode } from './api';
import type { RepairDraft } from './repairPlan';
import { validateDraftForDesign } from './repairDraftGuard';

const title: DesignNode = {
    node_id: 'title', node_type: 'text', role: 'title', x: 0, y: 0, width: 200,
    height: 100, rotation: 0, opacity: 1, visible: true, locked: false,
    color: '#000000', font_size: 40, lines: [{ text: 'title', x: 0, y: 40 }],
};
const design: Pick<Design, 'revision' | 'nodes'> = { revision: 3, nodes: [title] };
const draft: RepairDraft = {
    request_id: 'repair-' + 'a'.repeat(64), expected_revision: 3, summary: 'Review',
    operations: [{ op: 'set_style', node_id: 'title', font_size: 44 }],
};

test('accepts the current title size suggestion', () => {
    assert.doesNotThrow(() => validateDraftForDesign(draft, design));
});

test('refuses a stale revision and missing node', () => {
    assert.throws(() => validateDraftForDesign(draft, { ...design, revision: 4 }));
    assert.throws(() => validateDraftForDesign(draft, { ...design, nodes: [] }));
});

test('refuses protected, hidden, rotated and locked nodes', () => {
    for (const patch of [{ role: 'price' }, { role: 'cta' }, { visible: false }, { locked: true }, { rotation: 5 }]) {
        assert.throws(() => validateDraftForDesign(draft, { ...design, nodes: [{ ...title, ...patch }] }));
    }
});

test('refuses an unexpected increase or decrease', () => {
    for (const font_size of [39, 40, 45, 256]) {
        assert.throws(() => validateDraftForDesign({ ...draft, operations: [{ ...draft.operations[0], font_size }] }, design));
    }
});
