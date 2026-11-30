import type { RepairTransport } from './repairRequests';

type Scope = { document_id: string; revision: number };
export type PreparedBackground = Scope & {
    operation_id: string;
    svg_sha256: string;
    png_sha256: string;
    mask_sha256: string;
    rasterizer: string;
};
export type BackgroundReceipt = PreparedBackground & {
    status: string;
    candidate_sha256: string | null;
};
const sha = (value: unknown): value is string =>
    typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const maxImage = 24 * 1024 * 1024;
const maxCandidate = 4 * 1024 * 1024;
function invalid(): never {
    throw new Error('背景修复来源、候选或执行回执不一致，请核对原操作记录。');
}
function root(scope: Scope, id: string, token: string) {
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) ||
        !Number.isSafeInteger(scope.revision) || scope.revision < 1 ||
        !/^mask_[a-f0-9]{32}$/.test(id) || !token.trim() || /[\r\n]/.test(token)) invalid();
    return `/api/designs/${scope.document_id}/revisions/${scope.revision}`;
}
function get(token: string, signal?: AbortSignal): RequestInit {
    return { method: 'GET', headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store', redirect: 'error', signal };
}
function rasterizerValid(value: unknown): value is string {
    return typeof value === 'string' && !!value.trim() && value.length <= 128;
}
async function verifiedPng(response: Response, digest: string, limit: number): Promise<Blob> {
    const type = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase();
    if (type !== 'image/png' || !sha(digest)) invalid();
    const blob = await response.blob();
    if (blob.size < 8 || blob.size > limit) invalid();
    const bytes = await blob.arrayBuffer();
    const magic = [137, 80, 78, 71, 13, 10, 26, 10];
    if (!magic.every((byte, index) => new Uint8Array(bytes)[index] === byte)) invalid();
    const actual = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
        byte => byte.toString(16).padStart(2, '0')).join('');
    if (actual !== digest) invalid();
    return blob;
}
function sourceHeaders(response: Response) {
    const svg = response.headers.get('X-Approved-SVG-SHA256');
    const png = response.headers.get('X-Raster-PNG-SHA256');
    const rasterizer = response.headers.get('X-Design-Rasterizer');
    if (!sha(svg) || !sha(png) || !rasterizerValid(rasterizer)) invalid();
    return { svg_sha256: svg, png_sha256: png, rasterizer };
}

export async function prepareBackground(scope: Scope, id: string, token: string,
    request: RepairTransport, signal?: AbortSignal) {
    const path = root(scope, id, token);
    const source = await request(path + '/approved.png', get(token, signal), async response => {
        const identity = sourceHeaders(response);
        return { identity, original: await verifiedPng(response, identity.png_sha256, maxImage) };
    });
    const query = new URLSearchParams({ svg_sha256: source.identity.svg_sha256,
        png_sha256: source.identity.png_sha256 });
    return request(path + '/background-mask.png?' + query, get(token, signal), async response => {
        const identity = sourceHeaders(response);
        const digest = response.headers.get('X-Mask-SHA256');
        const editable = response.headers.get('X-Mask-Editable-Pixels');
        if (identity.svg_sha256 !== source.identity.svg_sha256 ||
            identity.png_sha256 !== source.identity.png_sha256 ||
            identity.rasterizer !== source.identity.rasterizer || !sha(digest) ||
            response.headers.get('X-Design-Release-Ready') !== 'false' ||
            !editable || !/^[1-9][0-9]*$/.test(editable) ||
            !Number.isSafeInteger(Number(editable))) invalid();
        const mask = await verifiedPng(response, digest, maxImage);
        const prepared: PreparedBackground = { ...scope, operation_id: id,
            ...identity, mask_sha256: digest };
        return { prepared, original: source.original, mask };
    });
}

function validatePrepared(prepared: PreparedBackground) {
    if (!sha(prepared.svg_sha256) || !sha(prepared.png_sha256) ||
        !sha(prepared.mask_sha256) || !rasterizerValid(prepared.rasterizer)) invalid();
}
function parseReceipt(value: unknown, scope: Scope, id: string,
    expected?: PreparedBackground): BackgroundReceipt {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    const row = value as Record<string, unknown>;
    if (row.document_id !== scope.document_id || row.revision !== scope.revision ||
        row.operation_id !== id || !sha(row.svg_sha256) || !sha(row.png_sha256) ||
        !sha(row.mask_sha256) || !rasterizerValid(row.rasterizer) ||
        row.requires_human_review !== true || row.repair_authorized !== false ||
        row.quality_verified !== false || row.model_execution_attested !== false ||
        row.release_ready !== false || typeof row.status !== 'string' ||
        !['EXECUTING', 'EXECUTED', 'UNKNOWN'].includes(row.status) ||
        (row.status === 'EXECUTED' ? !sha(row.candidate_sha256) : row.candidate_sha256 !== null)) invalid();
    if (expected && (row.svg_sha256 !== expected.svg_sha256 ||
        row.png_sha256 !== expected.png_sha256 || row.mask_sha256 !== expected.mask_sha256 ||
        row.rasterizer !== expected.rasterizer)) invalid();
    return { document_id: scope.document_id, revision: scope.revision, operation_id: id,
        svg_sha256: row.svg_sha256, png_sha256: row.png_sha256, mask_sha256: row.mask_sha256,
        rasterizer: row.rasterizer, status: row.status,
        candidate_sha256: row.candidate_sha256 as string | null };
}
export async function submitBackground(prepared: PreparedBackground, prompt: string,
    token: string, request: RepairTransport, signal?: AbortSignal) {
    validatePrepared(prepared);
    const path = root(prepared, prepared.operation_id, token);
    if (!prompt.trim() || Array.from(prompt).length > 2000) invalid();
    const value = await request<unknown>(path + '/background-candidates', {
        ...get(token, signal), method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ operation_id: prepared.operation_id, svg_sha256: prepared.svg_sha256,
            png_sha256: prepared.png_sha256, mask_sha256: prepared.mask_sha256, prompt }),
    }, response => response.json());
    return parseReceipt(value, prepared, prepared.operation_id, prepared);
}

// A lost response is ambiguous: recover by operation ID using GET, never automatic POST.
export async function readBackground(scope: Scope, id: string, token: string,
    request: RepairTransport, signal?: AbortSignal) {
    const path = root(scope, id, token);
    const value = await request<unknown>(path + '/background-candidates/' + id,
        get(token, signal), response => response.json());
    return parseReceipt(value, scope, id);
}

export async function downloadCandidate(receipt: BackgroundReceipt, token: string,
    request: RepairTransport, signal?: AbortSignal) {
    validatePrepared(receipt);
    const path = root(receipt, receipt.operation_id, token);
    const digest = receipt.candidate_sha256;
    if (receipt.status !== 'EXECUTED' || !sha(digest)) invalid();
    return request(path + '/background-candidates/' + receipt.operation_id + '/candidate.png',
        get(token, signal), async response => {
            if (response.headers.get('X-Candidate-SHA256') !== digest ||
                response.headers.get('X-Design-Release-Ready') !== 'false') invalid();
            return verifiedPng(response, digest, maxCandidate);
        });
}
