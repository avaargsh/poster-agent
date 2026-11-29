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
    return { ...summary, state: row.state, next_action: row.next_action, runs };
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
