import { CanvasError } from './api';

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

export async function requestTemplatePreview(
    pin: TemplatePin,
    input: PreviewInput,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<Blob> {
    if (input.product.size > maxProduct) {
        throw new CanvasError('ASSET_TOO_LARGE', '商品图片不能超过 8 MB。');
    }
    const bytes = new Uint8Array(await input.product.arrayBuffer());
    const chunks: string[] = [];
    for (let offset = 0; offset < bytes.length; offset += 32768) {
        chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 32768)));
    }
    signal.throwIfAborted();
    const res = await fetcher(`${catalogUrl}/${encodeURIComponent(pin.template_id)}/preview.svg`, {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            version: pin.version,
            digest: pin.digest,
            title: input.title,
            price: input.price,
            cta: input.cta,
            product_base64: btoa(chunks.join('')),
        }),
    });
    if (res.status === 409) {
        throw new CanvasError('TEMPLATE_PIN_MISMATCH', '模板版本已更新，请刷新目录并重新选择。');
    }
    if (res.status === 413) throw new CanvasError('ASSET_TOO_LARGE', '商品图片不能超过 8 MB。');
    if (!res.ok) {
        throw new CanvasError('PREVIEW_FAILED', '无法生成预览，请检查图片、标题和价格。');
    }
    if (
        res.headers.get('content-type')?.split(';', 1)[0].trim() !== 'image/svg+xml' ||
        res.headers.get('x-template-sha256') !== pin.digest
    ) {
        throw invalidResponse();
    }
    return res.blob();
}
