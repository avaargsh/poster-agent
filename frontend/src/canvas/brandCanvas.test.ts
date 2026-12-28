import assert from 'node:assert/strict';
import test from 'node:test';
import {
    allowsCanvasOperations,
    assertSameBrand,
    brandAllowsPanel,
    brandCopyEditable,
    CanvasError,
    parseDesign,
} from './api';
import type { Operation } from './api';

function response() {
    const base = {
        x: 10, y: 10, width: 120, height: 60, rotation: 0, opacity: 1,
        visible: true, locked: false,
    };
    return { document: {
        schema_version: 2,
        document_id: 'doc_brand',
        revision: 3,
        page: { width: 1024, height: 1024 },
        facts: { price: '19.90' },
        brand_policy: {
            kit: {
                brand_id: 'synthetic-summer', version: 1,
                palette: { background: '#0b1f3a', foreground: '#f8fafc', accent: '#67e8f9' },
                font_family: 'Noto Sans CJK SC', font_weights: [400, 700],
                logo: null as object | null,
            },
            pin: { brand_id: 'synthetic-summer', version: 1, digest: 'a'.repeat(64) },
        },
        nodes: [
            ...['title', 'subtitle', 'price', 'cta'].map(role => ({
                ...base, node_id: role, role, node_type: 'text', color: '#f8fafc',
                font_size: 18, lines: [{ text: role, x: 10, y: 20 }],
            })),
            { ...base, node_id: 'product', role: 'product', node_type: 'image' },
        ],
    } };
}

function legacy() {
    const { brand_policy: _, ...doc } = response().document;
    return { document: { ...doc, schema_version: 1 } };
}

test('V2 projection preserves server-owned exact brand identity and visible palette', () => {
    const design = parseDesign(response());
    assert.deepEqual(design.brand, {
        brand_id: 'synthetic-summer',
        version: 1,
        digest: 'a'.repeat(64),
        palette: { background: '#0b1f3a', foreground: '#f8fafc', accent: '#67e8f9' },
        font_weights: [400, 700],
        has_logo: false,
    });
    assert.equal(design.facts.price, '19.90');
    assert.equal(parseDesign(legacy()).brand, undefined);
});

test('V2 parsing fails closed for missing, incompatible or inconsistent brand metadata', () => {
    const mutate: ((r: ReturnType<typeof response>) => void)[] = [
        r => { Reflect.deleteProperty(r.document, 'brand_policy'); },
        r => r.document.brand_policy.pin.digest = 'not-a-digest',
        r => r.document.brand_policy.pin.brand_id = 'wrong-brand',
        r => r.document.brand_policy.pin.version = 2,
        r => r.document.brand_policy.kit.version = 0,
        r => r.document.brand_policy.kit.palette.accent = 'url(evil)',
        r => r.document.brand_policy.kit.font_weights = [700, 700],
        r => r.document.brand_policy.kit.font_family = 'unknown',
        r => r.document.brand_policy.kit.logo = {},
        r => { Object.assign(r.document.brand_policy.kit, { extra: true }); },
        r => r.document.schema_version = 1,
        r => r.document.schema_version = 3,
    ];
    for (const edit of mutate) {
        const r = response();
        edit(r);
        assert.throws(() => parseDesign(r), CanvasError);
    }
});

test('branded Canvas authorizes only visible unlocked editorial copy and history operations', () => {
    const r = response();
    r.document.nodes[1].locked = true;
    const design = parseDesign(r);
    const allowed: Operation[] = [
        { op: 'set_text', node_id: 'title', text: 'New title' },
        { op: 'undo' }, { op: 'redo' }, { op: 'restore_revision', revision: 1 },
    ];
    for (const op of allowed) assert.equal(allowsCanvasOperations(design, [op]), true);
    const rejected: Operation[] = [
        { op: 'set_text', node_id: 'subtitle', text: 'Locked' },
        { op: 'set_text', node_id: 'price', text: '0.00' },
        { op: 'set_text', node_id: 'cta', text: 'New action' },
        { op: 'set_text', node_id: 'missing', text: 'Unknown' },
        { op: 'set_price', price: '9.90', source_text: 'price' },
        { op: 'set_style', node_id: 'title', color: '#ff0000' },
        { op: 'transform_node', node_id: 'title', x: 20 },
        { op: 'transform_node', node_id: 'product', x: 20 },
        { op: 'set_node_lock', node_id: 'price', locked: false },
        { op: 'reorder_node', node_id: 'title', index: 2 },
    ];
    for (const op of rejected) assert.equal(allowsCanvasOperations(design, [op]), false);
    assert.equal(allowsCanvasOperations(design, [allowed[0], allowed[1]]), false);
    assert.equal(allowsCanvasOperations(design, []), false);
    assert.equal(brandCopyEditable(design.nodes[0]), true);
    assert.equal(brandCopyEditable({ ...design.nodes[0], visible: false }), false);
    assert.equal(allowsCanvasOperations(parseDesign(legacy()), rejected), true);
});

test('unsupported brand tools are closed while history and approval remain reachable', () => {
    const branded = parseDesign(response());
    for (const panel of ['inspector', 'history', 'export'])
        assert.equal(brandAllowsPanel(branded, panel), true);
    for (const panel of ['agent', 'repair', 'backgroundRepair', 'proposals'])
        assert.equal(brandAllowsPanel(branded, panel), false);
    assert.equal(brandAllowsPanel(parseDesign(legacy()), 'agent'), true);
});

test('brand identity cannot disappear or change during a revision acknowledgement', () => {
    const current = parseDesign(response());
    const next = response();
    next.document.revision = 4;
    assert.doesNotThrow(() => assertSameBrand(current, parseDesign(next)));
    next.document.brand_policy.pin.digest = 'b'.repeat(64);
    assert.throws(() => assertSameBrand(current, parseDesign(next)), CanvasError);
    assert.throws(() => assertSameBrand(current, parseDesign(legacy())), CanvasError);
    next.document.brand_policy.pin.digest = 'a'.repeat(64);
    next.document.brand_policy.kit.palette.accent = '#abcdef';
    assert.throws(() => assertSameBrand(current, parseDesign(next)), CanvasError);
});
