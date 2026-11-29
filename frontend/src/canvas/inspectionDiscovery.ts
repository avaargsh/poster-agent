import type { RepairTransport } from './repairRequests';

type Scope = { document_id: string; revision: number };
export type InspectionKind = 'ocr' | 'visual';
export interface InspectionRun {
    operation_id: string;
    status: string;
    approval_id: string;
    svg_sha256: string;
    png_sha256: string;
    rasterizer: string;
    model_profile_sha256: string | null;
    started_at: string;
    finished_at: string | null;
}
const sha = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const pattern = (kind: InspectionKind) => kind === 'ocr' ? /^ocr_[a-f0-9]{32}$/ : /^vlm_[a-f0-9]{32}$/;
function invalid(): never {
    throw new Error('检测记录列表与当前设计版本不一致。');
}
function object(value: unknown): Record<string, unknown> {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    return value as Record<string, unknown>;
}
function bounded(value: unknown, max: number): string {
    if (typeof value !== 'string' || !value.trim() || value.length > max) invalid();
    return value;
}
function timestamp(value: unknown): string {
    const text = bounded(value, 64);
    if (!/(Z|[+-][0-9]{2}:[0-9]{2})$/.test(text) || !Number.isFinite(Date.parse(text))) invalid();
    return text;
}
function parseRun(value: unknown, kind: InspectionKind): InspectionRun {
    const row = object(value);
    const operation = bounded(row.operation_id, 36);
    const status = bounded(row.status, 16);
    const states = kind === 'ocr' ? ['EXECUTED', 'EXECUTING', 'UNKNOWN', 'FAILED', 'UNAVAILABLE'] :
        ['EXECUTED', 'EXECUTING', 'UNKNOWN'];
    if (!pattern(kind).test(operation) || !states.includes(status) ||
        !sha(row.svg_sha256) || !sha(row.png_sha256) ||
        !(sha(row.model_profile_sha256) || (kind === 'ocr' && row.model_profile_sha256 === null))) invalid();
    const started = timestamp(row.started_at);
    const finished = row.finished_at === null ? null : timestamp(row.finished_at);
    if ((status === 'EXECUTING') !== (finished === null) ||
        (finished !== null && Date.parse(finished) < Date.parse(started))) invalid();
    return {
        operation_id: operation, status, approval_id: bounded(row.approval_id, 128),
        svg_sha256: row.svg_sha256, png_sha256: row.png_sha256,
        rasterizer: bounded(row.rasterizer, 128), model_profile_sha256: row.model_profile_sha256,
        started_at: started, finished_at: finished,
    };
}

export async function listInspections(scope: Scope, kind: InspectionKind, token: string,
    request: RepairTransport, after?: string, signal?: AbortSignal) {
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) ||
        !Number.isSafeInteger(scope.revision) || scope.revision < 1 ||
        !['ocr', 'visual'].includes(kind) || !token.trim() || /[\r\n]/.test(token) ||
        (after !== undefined && !pattern(kind).test(after))) invalid();
    const path = `/api/designs/${scope.document_id}/revisions/${scope.revision}/inspection-runs?kind=${kind}&limit=10` +
        (after ? '&after=' + after : '');
    const row = object(await request<unknown>(path, {
        method: 'GET', headers: { Authorization: `Bearer ${token}` }, cache: 'no-store',
        redirect: 'error', signal,
    }, response => response.json()));
    if (row.schema_version !== 1 || row.document_id !== scope.document_id ||
        row.revision !== scope.revision || row.kind !== kind ||
        !Array.isArray(row.runs) || row.runs.length > 10) invalid();
    const runs = row.runs.map(value => parseRun(value, kind));
    if (runs.some((run, i) => run.operation_id <= (i ? runs[i - 1].operation_id : after ?? ''))) invalid();
    const cursor = row.next_cursor;
    if (cursor !== null && (typeof cursor !== 'string' || runs.length !== 10 ||
        cursor !== runs.at(-1)?.operation_id)) invalid();
    return { runs, next_cursor: cursor };
}

export function matchingOcrRuns(visual: InspectionRun, runs: InspectionRun[]) {
    if (visual.status !== 'EXECUTED' || !visual.model_profile_sha256 ||
        !pattern('visual').test(visual.operation_id)) return [];
    return runs.filter(run => pattern('ocr').test(run.operation_id) && run.status === 'EXECUTED' &&
        !!run.model_profile_sha256 && run.approval_id === visual.approval_id &&
        run.svg_sha256 === visual.svg_sha256 && run.png_sha256 === visual.png_sha256 &&
        run.rasterizer === visual.rasterizer);
}
