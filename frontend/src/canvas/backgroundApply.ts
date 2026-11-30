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

// Only an explicit user action may call this transport. The server, not the
// browser, enforces named reviewer scopes and the current approved revision.
export async function applyBackgroundCandidate(
    receipt: BackgroundReceipt,
    confirmed: boolean,
    token: string,
    request: RepairTransport,
    signal?: AbortSignal,
): Promise<BackgroundApplication> {
    if (
        confirmed !== true || receipt.status !== 'EXECUTED' ||
        typeof receipt.candidate_sha256 !== 'string' ||
        !/^[a-f0-9]{64}$/.test(receipt.candidate_sha256) ||
        !validId(receipt.document_id) ||
        !Number.isSafeInteger(receipt.revision) || receipt.revision < 1 ||
        receipt.revision >= Number.MAX_SAFE_INTEGER ||
        !/^mask_[a-f0-9]{32}$/.test(receipt.operation_id) ||
        !token.trim() || /[\r\n]/.test(token)
    ) invalid();

    const path = `/api/designs/${receipt.document_id}/revisions/${receipt.revision}/background-candidates/${receipt.operation_id}/apply`;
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
