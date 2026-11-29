import { parseRepairPlan } from './repairPlan';
import type { RepairScope } from './repairPlan';

// Compatible with canvas/api.ts request; the transport owns timeout and error handling.
export type RepairTransport = <T>(
    path: string,
    init: RequestInit,
    read: (response: Response) => Promise<T>,
) => Promise<T>;

export async function readRepairPlan(
    scope: RepairScope,
    token: string,
    request: RepairTransport,
    signal?: AbortSignal,
) {
    if (
        !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) ||
        !Number.isSafeInteger(scope.revision) ||
        scope.revision < 1 ||
        !/^vlm_[a-f0-9]{32}$/.test(scope.operation_id) ||
        !token.trim() || /[\r\n]/.test(token)
    ) throw new Error('检查记录或审核凭据无效。');
    const path = `/api/designs/${scope.document_id}/revisions/${scope.revision}/visual-runs/${scope.operation_id}/repair-plan`;
    const value = await request<unknown>(path, {
        method: 'GET', headers: { Authorization: `Bearer ${token}` }, signal,
        cache: 'no-store', redirect: 'error',
    }, response => response.json());
    return parseRepairPlan(value, scope);
}

// Explicitly saves a pending suggestion, never applies a change to the design.
export async function saveRepairDraft(
    scope: RepairScope,
    plan: unknown,
    request: RepairTransport,
    signal?: AbortSignal,
): Promise<string> {
    const draft = parseRepairPlan(plan, scope).proposal;
    if (!draft) throw new Error('当前检查没有可保存的修复建议。');
    const value = await request<unknown>(`/api/designs/${scope.document_id}/proposals`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(draft), signal, cache: 'no-store', redirect: 'error',
    }, response => response.json());
    if (typeof value !== 'object' || value === null || Array.isArray(value))
        throw new Error('修复建议回执不完整。');
    const row = value as Record<string, unknown>;
    if (
        row.document_id !== scope.document_id || row.request_id !== draft.request_id ||
        row.base_revision !== scope.revision || row.current_revision !== scope.revision ||
        row.status !== 'PENDING' || row.applied_revision !== null ||
        typeof row.proposal_id !== 'string' || !/^prop_[a-f0-9]{32}$/.test(row.proposal_id)
    ) throw new Error('修复建议不再是当前版本的待审提案，请重新核对。');
    return row.proposal_id;
}
