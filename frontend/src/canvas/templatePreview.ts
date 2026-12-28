import { CanvasError, parseBrandPolicy, validId } from './api';
import type { BrandBindingView } from './api';

export interface TemplatePin {
    template_id: string;
    version: number;
    digest: string;
    width: number;
    height: number;
}
interface PreviewInput {
    product: Blob;
    title: string;
    price: string;
    cta?: string;
    brand?: { policy: BrandBindingView; fontFingerprint: string };
}

export interface BrandPreviewCatalog {
    entries: BrandBindingView[];
    fontFingerprint: string | null;
    fontWeight: number | null;
}

export function brandOptionKey(brand: BrandBindingView): string {
    return `${brand.brand_id}@${brand.version}:${brand.digest}`;
}

const catalogUrl = '/api/design-templates';
const maxProduct = 8 * 1024 * 1024;
const invalidResponse = () => new CanvasError('INVALID_RESPONSE', '模板预览响应无效，请重试。');
const isRecord = (v: unknown): v is Record<string, unknown> =>
    typeof v === 'object' && v !== null && !Array.isArray(v);
const integer = (v: unknown, min: number, max: number): v is number =>
    typeof v === 'number' && Number.isInteger(v) && v >= min && v <= max;

export function parseTemplates(data: unknown): TemplatePin[] {
    if (!isRecord(data) || !Array.isArray(data.templates) || data.templates.length > 256) {
        throw invalidResponse();
    }
    const ids = new Set<string>();
    return data.templates.map((row: unknown) => {
        if (!isRecord(row)) throw invalidResponse();
        const { template_id, version, digest, width, height } = row;
        if (
            typeof template_id !== 'string' ||
            !/^[a-z0-9][a-z0-9-]{0,63}$/.test(template_id) ||
            ids.has(template_id) ||
            !integer(version, 1, 2147483647) ||
            typeof digest !== 'string' ||
            !/^[0-9a-f]{64}$/.test(digest) ||
            !integer(width, 64, 4096) ||
            !integer(height, 64, 4096)
        ) {
            throw invalidResponse();
        }
        ids.add(template_id);
        return { template_id, version, digest, width, height };
    });
}

export async function loadTemplateCatalog(signal: AbortSignal): Promise<TemplatePin[]> {
    const res = await fetch(catalogUrl, { signal });
    if (!res.ok) throw new CanvasError('CATALOG_UNAVAILABLE', '无法加载模板，请重试。');
    return parseTemplates(await res.json());
}

export function parseBrandPreviewCatalog(data: unknown): BrandPreviewCatalog {
    if (!isRecord(data) || data.preview_only !== true ||
        !Array.isArray(data.entries) || data.entries.length > 64) throw invalidResponse();
    const { font_fingerprint: fontFingerprint, font_weight: fontWeight } = data;
    if (fontFingerprint === null && fontWeight === null && data.entries.length === 0)
        return { entries: [], fontFingerprint, fontWeight };
    if (typeof fontFingerprint !== 'string' || !/^[0-9a-f]{64}$/.test(fontFingerprint) ||
        (fontWeight !== 400 && fontWeight !== 700)) throw invalidResponse();
    const entries = data.entries.map(parseBrandPolicy);
    const identities = new Set<string>();
    for (const brand of entries) {
        const identity = `${brand.brand_id}@${brand.version}`;
        if (identities.has(identity) || brand.has_logo || !brand.font_weights.includes(fontWeight))
            throw invalidResponse();
        identities.add(identity);
    }
    return { entries, fontFingerprint, fontWeight };
}

export async function loadBrandPreviewCatalog(signal: AbortSignal): Promise<BrandPreviewCatalog> {
    const res = await fetch(`${catalogUrl}/brand-preview`, { signal });
    if (!res.ok) throw new CanvasError('CATALOG_UNAVAILABLE', '品牌预览目录暂不可用。');
    return parseBrandPreviewCatalog(await res.json());
}

export async function requestConfirmablePreview(
    pin: TemplatePin,
    input: PreviewInput,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<ConfirmablePreview> {
    if (input.product.size > maxProduct) {
        throw new CanvasError('ASSET_TOO_LARGE', '商品图片不能超过 8 MB。');
    }
    const bytes = new Uint8Array(await input.product.arrayBuffer());
    const chunks: string[] = [];
    for (let offset = 0; offset < bytes.length; offset += 32768) {
        chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 32768)));
    }
    signal.throwIfAborted();
    const brand = input.brand;
    const suffix = brand ? 'brand-preview.png' : 'preview.svg';
    const payload = {
            version: pin.version,
            digest: pin.digest,
            title: input.title,
            price: input.price,
            cta: input.cta,
            product_base64: btoa(chunks.join('')),
            ...(brand ? {
                brand: {
                    brand_id: brand.policy.brand_id,
                    version: brand.policy.version,
                    digest: brand.policy.digest,
                },
                font_fingerprint: brand.fontFingerprint,
            } : {}),
    };
    const res = await fetcher(`${catalogUrl}/${encodeURIComponent(pin.template_id)}/${suffix}`, {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    });
    if (res.status === 409) {
        throw new CanvasError('TEMPLATE_PIN_MISMATCH', brand ? '模板、品牌或字体版本已变更，请刷新目录并重新选择。' : '模板版本已更新，请刷新目录并重新选择。');
    }
    if (res.status === 413) throw new CanvasError('ASSET_TOO_LARGE', '商品图片不能超过 8 MB。');
    if (!res.ok) {
        throw new CanvasError('PREVIEW_FAILED', brand ? '品牌预览失败，请检查字体覆盖、文案、图片或品牌约束。未自动改用默认样式。' : '无法生成预览，请检查图片、标题和价格。');
    }
    if (
        res.headers.get('content-type')?.split(';', 1)[0].trim() !== (brand ? 'image/png' : 'image/svg+xml') ||
        res.headers.get('x-template-sha256') !== pin.digest
    ) {
        throw invalidResponse();
    }
    if (brand && (
        res.headers.get('x-brand-sha256') !== brand.policy.digest ||
        res.headers.get('x-preview-font-fingerprint') !== brand.fontFingerprint ||
        res.headers.get('x-template-preview-only') !== 'true' ||
        res.headers.get('x-design-release-ready') !== 'false' ||
        !/^[0-9a-f]{64}$/.test(res.headers.get('x-preview-png-sha256') ?? '') ||
        !/^[0-9a-f]{64}$/.test(res.headers.get('x-preview-candidate-sha256') ?? '')
    )) throw invalidResponse();
    const blob = await res.blob();
    return {
        blob,
        confirmation: brand ? Object.freeze({
            pin: Object.freeze({ ...pin }),
            brandKey: brandOptionKey(brand.policy),
            pngDigest: res.headers.get('x-preview-png-sha256')!,
            body: JSON.stringify({ ...payload, expected_preview_sha256: res.headers.get('x-preview-candidate-sha256') }),
        }) : null,
    };
}


export interface ConfirmablePreview {
    readonly blob: Blob;
    readonly confirmation: Readonly<{
        pin: Readonly<TemplatePin>;
        brandKey: string;
        pngDigest: string;
        body: string;
    }> | null;
}

export async function requestTemplatePreview(
    pin: TemplatePin,
    input: PreviewInput,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<Blob> {
    return (await requestConfirmablePreview(pin, input, signal, fetcher)).blob;
}

export async function confirmTemplatePreview(
    preview: ConfirmablePreview,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<string> {
    const receipt = preview.confirmation;
    if (!receipt || preview.blob.type !== 'image/png') throw invalidResponse();
    signal.throwIfAborted();
    const res = await fetcher(`${catalogUrl}/${encodeURIComponent(receipt.pin.template_id)}/confirm`, {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: receipt.body,
    });
    if (res.status !== 201) {
        throw new CanvasError('CONFIRM_FAILED', '保存未确认，请核对输入或使用同一预览重试。');
    }
    const value: unknown = await res.json();
    if (!isRecord(value) || value.candidate_status !== 'persisted_unapproved' ||
        value.release_ready !== false || !isRecord(value.document)) throw invalidResponse();
    const doc = value.document;
    const id = doc.document_id;
    const pin = receipt.pin;
    if (doc.schema_version !== 3 || doc.revision !== 1 || typeof id !== 'string' ||
        !validId(id) || !id.startsWith('doc_') || id.startsWith('doc_v2_') ||
        !isRecord(doc.source) || doc.source.template_id !== pin.template_id ||
        doc.source.template_version !== pin.version || doc.source.template_digest !== pin.digest ||
        !isRecord(doc.page) || doc.page.width !== pin.width || doc.page.height !== pin.height ||
        brandOptionKey(parseBrandPolicy(doc.brand_policy)) !== receipt.brandKey) throw invalidResponse();
    const saved = await fetcher(`/api/design-candidates/${id}/revisions/1/preview.png`, { signal });
    if (!saved.ok || saved.headers.get('content-type') !== 'image/png' ||
        saved.headers.get('x-design-revision') !== '1' ||
        saved.headers.get('x-preview-png-sha256') !== receipt.pngDigest ||
        !/^[0-9a-f]{64}$/.test(saved.headers.get('x-preview-binding-sha256') ?? '') ||
        saved.headers.get('x-template-preview-only') !== 'true' ||
        saved.headers.get('x-design-release-ready') !== 'false') throw invalidResponse();
    const bytes = new Uint8Array(await saved.arrayBuffer());
    const original = new Uint8Array(await preview.blob.arrayBuffer());
    if (bytes.length !== original.length || bytes.some((byte, index) => byte !== original[index]))
        throw invalidResponse();
    signal.throwIfAborted();
    return id;
}
