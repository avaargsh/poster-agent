import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseTemplates, requestTemplatePreview } from './templatePreview';

const pin = {
    template_id: 'hero-square-layout2',
    version: 1,
    digest: 'a'.repeat(64),
    width: 1024,
    height: 1024,
};
const input = {
    title: '新品',
    price: '199.90',
    product: new Blob([new Uint8Array([0, 128, 255])]),
};

test('catalog rejects duplicate or malformed pins instead of silently selecting one', () => {
    assert.deepEqual(parseTemplates({ templates: [pin] }), [pin]);
    assert.throws(() => parseTemplates({ templates: [pin, { ...pin, version: 2 }] }));
    assert.throws(() => parseTemplates({ templates: [{ ...pin, digest: 'x' }] }));
});

test('preview sends exact pin and business values to the read-only endpoint', async () => {
    const fake: typeof fetch = async (url, init) => {
        assert.equal(url, '/api/design-templates/hero-square-layout2/preview.svg');
        assert.equal(init?.method, 'POST');
        assert.deepEqual(JSON.parse(String(init?.body)), {
            version: 1,
            digest: pin.digest,
            title: '新品',
            price: '199.90',
            product_base64: 'AID/',
        });
        return new Response('<svg/>', {
            headers: {
                'content-type': 'image/svg+xml; charset=utf-8',
                'x-template-sha256': pin.digest,
            },
        });
    };
    assert.equal(
        await (await requestTemplatePreview(pin, input, new AbortController().signal, fake)).text(),
        '<svg/>',
    );
});

test('preview rejects stale pins, non-SVG response and mismatched receipts', async () => {
    const signal = new AbortController().signal;
    const go = (response: Response) =>
        requestTemplatePreview(pin, input, signal, async () => response);
    await assert.rejects(go(new Response('{}', { status: 409 })), {
        code: 'TEMPLATE_PIN_MISMATCH',
    });
    await assert.rejects(
        go(new Response('<html/>', { headers: { 'content-type': 'text/html' } })),
        { code: 'INVALID_RESPONSE' },
    );
    await assert.rejects(
        go(
            new Response('<svg/>', {
                headers: { 'content-type': 'image/svg+xml', 'x-template-sha256': 'b'.repeat(64) },
            }),
        ),
        { code: 'INVALID_RESPONSE' },
    );
});

test('oversized upload rejected before network access', async () => {
    const product = new Blob([new Uint8Array(8 * 1024 * 1024 + 1)]);
    await assert.rejects(
        requestTemplatePreview(
            pin,
            { ...input, product },
            new AbortController().signal,
            async () => {
                assert.fail('should not send an oversized image');
            },
        ),
        { code: 'ASSET_TOO_LARGE' },
    );
});
