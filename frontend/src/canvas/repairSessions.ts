import type { RepairTransport } from './repairRequests';

const docPattern = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const sessionPattern = /^repair_[a-f0-9]{32}$/;
const runPattern = /^vlm_[a-f0-9]{32}$/;
type Run = { revision: number; operation_id: string };

function invalid(): never {
    throw new Error('修复会话或检测记录不一致，请重新读取。');
}
function object(value: unknown): Record<string, unknown> {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    return value as Record<string, unknown>;
}
function integer(value: unknown, min: number, max = Number.MAX_SAFE_INTEGER): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < min || value > max) invalid();
    return value;
}
function identifier(value: unknown, pattern: RegExp): string {
    if (typeof value !== 'string' || !pattern.test(value)) invalid();
    return value;
}
function parseRun(value: unknown): Run {
    const row = object(value);
    return { revision: integer(row.revision, 1), operation_id: identifier(row.operation_id, runPattern) };
}
function parseSummary(value: unknown) {
    const row = object(value);
    const baseline = integer(row.baseline_revision, 1);
    const revision = integer(row.current_revision, baseline);
    const version = integer(row.version, 1, 4);
    const maxRounds = integer(row.max_rounds, 1, 3);
    const remaining = integer(row.remaining_rounds, 0, maxRounds);
    if (revision - baseline !== version - 1 || remaining !== maxRounds - version + 1 ||
        typeof row.current_head !== 'boolean') invalid();
    return { session_id: identifier(row.session_id, sessionPattern), baseline_revision: baseline,
        current_revision: revision, version, max_rounds: maxRounds, remaining_rounds: remaining,
        current_head: row.current_head };
}
export type SessionSummary = ReturnType<typeof parseSummary>;
const trends = ['INCOMPARABLE', 'NO_FINDINGS', 'MIXED', 'IMPROVED', 'REGRESSED', 'UNCHANGED'] as const;
const reasons = ['RUN_NOT_EXECUTED', 'INVALID_REVISION_ORDER', 'SOURCE_CONTEXT_CHANGED',
    'BACKGROUND_TRANSITION_MISMATCH', 'ASSETS_CHANGED', 'SAME_RASTER', 'PRIOR_REVIEW_REQUIRED',
    'ROUND_LIMIT_EXCEEDED', 'ROUND_LIMIT_REACHED'] as const;
function choice<T extends string>(value: unknown, allowed: readonly T[]): T {
    if (typeof value !== 'string' || !allowed.some(item => item === value)) invalid();
    return value as T;
}
function parseReason(value: unknown) {
    return value === null ? null : choice(value, reasons);
}
function parseComparison(value: unknown, doc: string, before: Run, after: Run) {
    const row = object(value);
    if (row.schema_version !== 1 || row.before_operation_id !== before.operation_id ||
        row.after_operation_id !== after.operation_id || row.before_revision !== before.revision ||
        row.after_revision !== after.revision || row.requires_human_review !== true ||
        row.model_execution_attested !== false || row.quality_verified !== false ||
        row.repair_authorized !== false || row.release_ready !== false) invalid();
    const trend = choice(row.trend, trends);
    const reason = parseReason(row.reason);
    if ((trend === 'INCOMPARABLE') !== (reason !== null)) invalid();
    let background_transition = null;
    if (row.background_transition !== undefined) {
        const proof = object(row.background_transition);
        if (proof.document_id !== doc || proof.source_revision !== before.revision ||
            proof.applied_revision !== after.revision) invalid();
        const source = identifier(proof.source_approval_id, /^[A-Za-z0-9_-]{8,128}$/);
        const result = identifier(proof.result_approval_id, /^[A-Za-z0-9_-]{8,128}$/);
        if (source === result) invalid();
        background_transition = {
            operation_id: identifier(proof.operation_id, /^mask_[a-f0-9]{32}$/),
            source_approval_id: source, result_approval_id: result,
            source_png_sha256: identifier(proof.source_png_sha256, /^[a-f0-9]{64}$/),
            result_png_sha256: identifier(proof.result_png_sha256, /^[a-f0-9]{64}$/),
            rasterizer: identifier(proof.rasterizer, /^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$/),
        };
    }
    return { before_revision: before.revision, after_revision: after.revision,
        before_operation_id: before.operation_id, after_operation_id: after.operation_id,
        trend, reason, background_transition };
}

function parseSession(value: unknown, doc: string, id: string) {
    const row = object(value);
    const summary = parseSummary(row);
    if (row.schema_version !== 1 || row.document_id !== doc || summary.session_id !== id ||
        row.requires_human_review !== true || row.repair_authorized !== false ||
        row.quality_verified !== false || row.release_ready !== false ||
        row.model_execution_attested !== false || !Array.isArray(row.runs) ||
        row.runs.length !== summary.version ||
        (row.state !== 'OPEN' && row.state !== 'REVIEW_REQUIRED') ||
        typeof row.next_action !== 'string' ||
        !['REVIEW_FIRST_PROPOSAL', 'REVIEW_NEXT_PROPOSAL', 'REVIEW_AND_STOP', 'MANUAL_REVIEW'].includes(row.next_action)) invalid();
    const runs = row.runs.map(parseRun);
    if (runs.some((run, index) => run.revision !== summary.baseline_revision + index) ||
        new Set(runs.map(run => run.operation_id)).size !== runs.length ||
        (row.state === 'OPEN') !== ['REVIEW_FIRST_PROPOSAL', 'REVIEW_NEXT_PROPOSAL'].includes(row.next_action) ||
        (row.state === 'OPEN' && summary.remaining_rounds === 0)) invalid();
    const comparisons = row.comparisons === undefined ? [] : row.comparisons;
    if (!Array.isArray(comparisons) || (row.comparisons !== undefined &&
        comparisons.length !== runs.length - 1)) invalid();
    const reason = row.reason === undefined ? null : parseReason(row.reason);
    return { ...summary, state: row.state, next_action: row.next_action, runs, reason,
        comparisons: comparisons.map((item, index) => parseComparison(item, doc, runs[index], runs[index + 1])) };
}
export type RepairSession = ReturnType<typeof parseSession>;
function root(doc: string) {
    return `/api/designs/${identifier(doc, docPattern)}/repair-sessions`;
}
async function call(path: string, token: string, request: RepairTransport, signal?: AbortSignal, body?: unknown) {
    if (!token.trim() || /[\r\n]/.test(token)) invalid();
    return request<unknown>(path, {
        method: body === undefined ? 'GET' : 'POST', cache: 'no-store', redirect: 'error', signal,
        headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : {'Content-Type': 'application/json'}) },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    }, response => response.json());
}
export async function listSessions(doc: string, token: string, request: RepairTransport, after?: string, signal?: AbortSignal) {
    const path = root(doc) + '?limit=10' + (after ? '&after=' + identifier(after, sessionPattern) : '');
    const row = object(await call(path, token, request, signal));
    if (row.schema_version !== 1 || row.document_id !== doc || !Array.isArray(row.sessions) ||
        row.sessions.length > 10) invalid();
    const sessions = row.sessions.map(parseSummary);
    if (sessions.some((item, index) => item.session_id <= (index ? sessions[index - 1].session_id : after ?? ''))) invalid();
    const cursor = row.next_cursor === null ? null : identifier(row.next_cursor, sessionPattern);
    if (cursor !== null && (sessions.length !== 10 || cursor !== sessions.at(-1)?.session_id)) invalid();
    return { sessions, next_cursor: cursor };
}
export async function readSession(doc: string, id: string, token: string, request: RepairTransport, signal?: AbortSignal) {
    return parseSession(await call(root(doc) + '/' + identifier(id, sessionPattern), token, request, signal), doc, id);
}
export async function createSession(doc: string, id: string, baseline: Run, maxRounds: number, token: string, request: RepairTransport, signal?: AbortSignal) {
    identifier(id, sessionPattern);
    const run = parseRun(baseline);
    integer(maxRounds, 1, 3);
    const result = parseSession(await call(root(doc), token, request, signal, {
        session_id: id, baseline: run, max_rounds: maxRounds,
    }), doc, id);
    if (result.max_rounds !== maxRounds || result.runs[0].revision !== run.revision ||
        result.runs[0].operation_id !== run.operation_id) invalid();
    return result;
}
export async function appendSession(doc: string, session: RepairSession, next: Run, token: string, request: RepairTransport, signal?: AbortSignal) {
    const run = parseRun(next);
    if (session.state !== 'OPEN' || session.remaining_rounds === 0 ||
        run.revision !== session.current_revision + 1 ||
        session.runs.some(item => item.operation_id === run.operation_id)) invalid();
    const id = identifier(session.session_id, sessionPattern);
    const result = parseSession(await call(root(doc) + '/' + id + '/runs', token, request, signal, {
        expected_version: session.version, run,
    }), doc, id);
    if (result.version <= session.version || result.max_rounds !== session.max_rounds ||
        session.runs.some((item, i) => result.runs[i].operation_id !== item.operation_id ||
            result.runs[i].revision !== item.revision) ||
        result.runs[session.version].operation_id !== run.operation_id ||
        result.runs[session.version].revision !== run.revision) invalid();
    return result;
}
