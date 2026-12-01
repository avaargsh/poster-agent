import { parseDesign, previewUrl, validId } from './api';
import type { Design } from './api';
import type { BackgroundReceipt } from './backgroundRepair';
import type { RepairTransport } from './repairRequests';

export type BackgroundApplication = {
    design: Design;
    commandId: string;
    replayed: boolean;
};

function invalid(): never {
    throw new Error('背景候选应用条件或回执不一致，请核对原操作记录。');
}

export type BackgroundApplicationIdentity = {
    document_id: string;
    revision: number;
    operation_id: string;
    candidate_sha256: string;
};

function applicationPath(identity: BackgroundApplicationIdentity, token: string): string {
    if (
        !validId(identity.document_id) ||
        !Number.isSafeInteger(identity.revision) || identity.revision < 1 ||
        identity.revision >= Number.MAX_SAFE_INTEGER ||
        !/^mask_[a-f0-9]{32}$/.test(identity.operation_id) ||
        !/^[a-f0-9]{64}$/.test(identity.candidate_sha256) ||
        !token.trim() || /[\r\n]/.test(token)
    ) invalid();
    return `/api/designs/${identity.document_id}/revisions/${identity.revision}/background-candidates/${identity.operation_id}/apply`;
}

export type BackgroundApplicationReceipt = {
    appliedRevision: number;
    currentRevision: number;
    commandId: string;
};

// Recover by immutable operation identity. A 404 is not proof that an
// in-flight application will never commit. Never dispatch a POST here.
export async function readBackgroundApplication(
    identity: BackgroundApplicationIdentity,
    token: string,
    request: RepairTransport,
    signal?: AbortSignal,
): Promise<BackgroundApplicationReceipt> {
    const path = applicationPath(identity, token);
    return request(`${path}?candidate_sha256=${identity.candidate_sha256}`, {
        method: 'GET', headers: { Authorization: `Bearer ${token}` },
        signal, cache: 'no-store', redirect: 'error',
    }, async response => {
        const value: unknown = await response.json();
        if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
        const row = value as Record<string, unknown>;
        const applied = identity.revision + 1;
        const commandId = 'apply_' + identity.operation_id;
        if (
            response.status !== 200 ||
            row.document_id !== identity.document_id || row.source_revision !== identity.revision ||
            row.operation_id !== identity.operation_id || row.candidate_sha256 !== identity.candidate_sha256 ||
            row.command_id !== commandId || row.applied_revision !== applied ||
            typeof row.current_revision !== 'number' ||
            !Number.isSafeInteger(row.current_revision) || row.current_revision < applied ||
            row.quality_verified !== false || row.release_ready !== false
        ) invalid();
        return { appliedRevision: applied, currentRevision: row.current_revision, commandId };
    });
}

// Only an explicit user action may call this transport. The server, not the
// browser, enforces named reviewer scopes and the current approved revision.
export async function applyBackgroundCandidate(
    receipt: BackgroundReceipt,
    confirmed: boolean,
    token: string,
    request: RepairTransport,
    signal?: AbortSignal,
): Promise<BackgroundApplication> {
    if (confirmed !== true || receipt.status !== 'EXECUTED' ||
        typeof receipt.candidate_sha256 !== 'string') invalid();
    const path = applicationPath({ ...receipt, candidate_sha256: receipt.candidate_sha256 }, token);
    const commandId = 'apply_' + receipt.operation_id;
    // Deliberately no retry. A lost response does not prove that application
    // failed; the caller must reconcile before another explicit action.
    return request(path, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ candidate_sha256: receipt.candidate_sha256, confirm: true }),
        signal, cache: 'no-store', redirect: 'error',
    }, async response => {
        const value: unknown = await response.json();
        if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
        const row = value as Record<string, unknown>;
        if (
            row.command_id !== commandId ||
            row.quality_verified !== false || row.release_ready !== false ||
            typeof row.replayed !== 'boolean' ||
            response.status !== (row.replayed ? 200 : 201)
        ) invalid();
        const design = parseDesign(value);
        if (
            design.document_id !== receipt.document_id ||
            design.revision !== receipt.revision + 1 ||
            row.preview_url !== previewUrl(design)
        ) invalid();
        return { design, commandId, replayed: row.replayed };
    });
}
