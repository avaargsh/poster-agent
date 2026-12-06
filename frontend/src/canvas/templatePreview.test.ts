import assert from 'node:assert/strict';
import { test } from 'node:test';
import { confirmTemplatePreview, parseBrandPreviewCatalog, parseTemplates, requestConfirmablePreview, requestTemplatePreview } from './templatePreview';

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

const policy = {
    kit: {
        brand_id: 'synthetic-brand', version: 1,
        palette: { background: '#ffffff', foreground: '#172554', accent: '#991b1b' },
        font_family: 'Noto Sans CJK SC', font_weights: [700], logo: null,
    },
    pin: { brand_id: 'synthetic-brand', version: 1, digest: 'b'.repeat(64) },
};
const font = 'f'.repeat(64);
const catalog = { preview_only: true, entries: [policy], font_fingerprint: font, font_weight: 700 };

test('brand preview options accept exact compatible registry metadata only', () => {
    assert.equal(parseBrandPreviewCatalog(catalog).entries[0].digest, policy.pin.digest);
    assert.throws(() => parseBrandPreviewCatalog({ ...catalog, entries: [policy, policy] }));
    assert.throws(() => parseBrandPreviewCatalog({ ...catalog, font_weight: 400 }));
    assert.throws(() => parseBrandPreviewCatalog({ ...catalog, preview_only: false }));
    assert.throws(() => parseBrandPreviewCatalog({ ...catalog, font_fingerprint: null }));
});

test('brand preview transmits only exact selector and profile pin and refuses wrong receipts', async () => {
    const brand = { policy: parseBrandPreviewCatalog(catalog).entries[0], fontFingerprint: font };
    const signal = new AbortController().signal;
    const headers = {
        'content-type': 'image/png', 'x-template-sha256': pin.digest,
        'x-brand-sha256': policy.pin.digest, 'x-preview-font-fingerprint': font,
        'x-template-preview-only': 'true', 'x-design-release-ready': 'false',
        'x-preview-png-sha256': 'c'.repeat(64),
        'x-preview-candidate-sha256': 'd'.repeat(64),
    };
    const fetcher: typeof fetch = async (url, init) => {
        assert.equal(url, '/api/design-templates/hero-square-layout2/brand-preview.png');
        const payload = JSON.parse(String(init?.body));
        assert.deepEqual(payload.brand, policy.pin);
        assert.equal(payload.font_fingerprint, font);
        assert.equal(payload.kit, undefined);
        return new Response('png', { headers });
    };
    assert.equal((await requestTemplatePreview(pin, { ...input, brand }, signal, fetcher)).type, 'image/png');
    const deltas: Record<string, string>[] = [
        { 'x-brand-sha256': 'c'.repeat(64) },
        { 'x-preview-font-fingerprint': 'a'.repeat(64) },
        { 'x-template-sha256': 'b'.repeat(64) },
        { 'x-design-release-ready': 'true' },
        { 'content-type': 'image/svg+xml' },
    ];
    for (const delta of deltas) {
        await assert.rejects(
            requestTemplatePreview(pin, { ...input, brand }, signal,
                async () => new Response('wrong', { headers: { ...headers, ...delta } })),
            { code: 'INVALID_RESPONSE' },
        );
    }
});


test('explicit confirmation reuses exact captured input and checks persisted PNG', async () => {
    const brand = { policy: parseBrandPreviewCatalog(catalog).entries[0], fontFingerprint: font };
    const signal = new AbortController().signal;
    const digest = 'c'.repeat(64);
    const receipt = 'd'.repeat(64);
    const id = 'doc_' + '1'.repeat(32);
    let captured = '';
    const preview = await requestConfirmablePreview(pin, { ...input, brand }, signal, async (_, init) => {
        captured = String(init?.body);
        return new Response('original-png', { headers: {
            'content-type': 'image/png', 'x-template-sha256': pin.digest,
            'x-brand-sha256': policy.pin.digest, 'x-preview-font-fingerprint': font,
            'x-template-preview-only': 'true', 'x-design-release-ready': 'false',
            'x-preview-png-sha256': digest, 'x-preview-candidate-sha256': receipt,
        } });
    });
    assert.ok(preview.confirmation);
    let calls = 0;
    const fetcher: typeof fetch = async (url, init) => {
        calls++;
        if (calls === 1) {
            assert.equal(url, '/api/design-templates/hero-square-layout2/confirm');
            assert.deepEqual(JSON.parse(String(init?.body)), {
                ...JSON.parse(captured), expected_preview_sha256: receipt,
            });
            return Response.json({
                candidate_status: 'persisted_unapproved', release_ready: false,
                document: {
                    schema_version: 3, document_id: id, revision: 1, brand_policy: policy,
                    page: { width: pin.width, height: pin.height },
                    source: { template_id: pin.template_id, template_version: 1, template_digest: pin.digest },
                },
            }, { status: 201 });
        }
        assert.equal(url, `/api/design-candidates/${id}/revisions/1/preview.png`);
        return new Response('original-png', { headers: {
            'content-type': 'image/png', 'x-design-revision': '1',
            'x-preview-binding-sha256': 'e'.repeat(64), 'x-preview-png-sha256': digest,
            'x-template-preview-only': 'true', 'x-design-release-ready': 'false',
        } });
    };
    assert.equal(await confirmTemplatePreview(preview, signal, fetcher), id);
    assert.equal(calls, 2);
    calls = 0;
    await assert.rejects(confirmTemplatePreview(preview, signal, async (url, init) => {
        if (calls === 0) return fetcher(url, init);
        return new Response('different-png', { headers: {
            'content-type': 'image/png', 'x-design-revision': '1',
            'x-preview-binding-sha256': 'e'.repeat(64), 'x-preview-png-sha256': digest,
            'x-template-preview-only': 'true', 'x-design-release-ready': 'false',
        } });
    }), { code: 'INVALID_RESPONSE' });
});

test('unbranded preview cannot be confirmed', async () => {
    const signal = new AbortController().signal;
    const preview = await requestConfirmablePreview(pin, input, signal, async () =>
        new Response('<svg/>', { headers: {
            'content-type': 'image/svg+xml', 'x-template-sha256': pin.digest,
        } }));
    assert.equal(preview.confirmation, null);
    await assert.rejects(confirmTemplatePreview(preview, signal, async () => {
        assert.fail('unbranded preview must not write');
    }), { code: 'INVALID_RESPONSE' });
});
