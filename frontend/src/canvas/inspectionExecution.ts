import type { InspectionKind } from './inspectionDiscovery';
import type { RepairTransport } from './repairRequests';

type Scope = { document_id: string; revision: number };
export type PreparedInspection = Scope & {
    kind: InspectionKind;
    operation_id: string;
    svg_sha256: string;
    png_sha256: string;
    rasterizer: string;
};
const sha = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
function invalid(): never {
    throw new Error('检测来源或执行回执不一致，请核对原操作记录。');
}
function root(scope: Scope, kind: InspectionKind, id: string, token: string) {
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) ||
        !Number.isSafeInteger(scope.revision) || scope.revision < 1 ||
        !['ocr', 'visual'].includes(kind) ||
        !(kind === 'ocr' ? /^ocr_[a-f0-9]{32}$/ : /^vlm_[a-f0-9]{32}$/).test(id) ||
        !token.trim() || /[\r\n]/.test(token)) invalid();
    return `/api/designs/${scope.document_id}/revisions/${scope.revision}`;
}
function headers(token: string) {
    return { Authorization: `Bearer ${token}` };
}
function bounded(value: unknown): value is string {
    return typeof value === 'string' && !!value.trim() && value.length <= 128;
}
export async function prepareInspection(scope: Scope, kind: InspectionKind, operationId: string,
    token: string, request: RepairTransport, signal?: AbortSignal): Promise<PreparedInspection> {
    const path = root(scope, kind, operationId, token);
    return request(path + '/approved.png', {
        method: 'GET', headers: headers(token), cache: 'no-store', redirect: 'error', signal,
    }, async response => {
        const svg = response.headers.get('X-Approved-SVG-SHA256');
        const png = response.headers.get('X-Raster-PNG-SHA256');
        const rasterizer = response.headers.get('X-Design-Rasterizer');
        const type = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase();
        await response.body?.cancel();
        if (type !== 'image/png' || !sha(svg) || !sha(png) || !bounded(rasterizer)) invalid();
        return { document_id: scope.document_id, revision: scope.revision, kind,
            operation_id: operationId, svg_sha256: svg, png_sha256: png, rasterizer };
    });
}
function parseReceipt(value: unknown, prepared: PreparedInspection) {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    const row = value as Record<string, unknown>;
    const states = prepared.kind === 'ocr' ? ['EXECUTED', 'EXECUTING', 'UNKNOWN', 'FAILED', 'UNAVAILABLE'] :
        ['EXECUTED', 'EXECUTING', 'UNKNOWN'];
    if (row.document_id !== prepared.document_id || row.revision !== prepared.revision ||
        row.operation_id !== prepared.operation_id || row.svg_sha256 !== prepared.svg_sha256 ||
        row.png_sha256 !== prepared.png_sha256 || row.rasterizer !== prepared.rasterizer ||
        row.quality_verified !== false || row.release_ready !== false ||
        (prepared.kind === 'ocr' ? row.runtime_attested !== false :
            row.model_execution_attested !== false || row.repair_authorized !== false) ||
        typeof row.status !== 'string' || !states.includes(row.status)) invalid();
    return { status: row.status, operation_id: prepared.operation_id };
}
function runPath(prepared: PreparedInspection, token: string) {
    if (!sha(prepared.svg_sha256) || !sha(prepared.png_sha256) || !bounded(prepared.rasterizer)) invalid();
    return root(prepared, prepared.kind, prepared.operation_id, token) +
        (prepared.kind === 'ocr' ? '/ocr-runs' : '/visual-runs');
}
export async function submitInspection(prepared: PreparedInspection, token: string,
    request: RepairTransport, signal?: AbortSignal) {
    const value = await request<unknown>(runPath(prepared, token), {
        method: 'POST', headers: { ...headers(token), 'Content-Type': 'application/json' },
        body: JSON.stringify({ operation_id: prepared.operation_id,
            svg_sha256: prepared.svg_sha256, png_sha256: prepared.png_sha256 }),
        cache: 'no-store', redirect: 'error', signal,
    }, response => response.json());
    return parseReceipt(value, prepared);
}
export async function readInspection(prepared: PreparedInspection, token: string,
    request: RepairTransport, signal?: AbortSignal) {
    const value = await request<unknown>(runPath(prepared, token) + '/' + prepared.operation_id, {
        method: 'GET', headers: headers(token), cache: 'no-store', redirect: 'error', signal,
    }, response => response.json());
    return parseReceipt(value, prepared);
}
