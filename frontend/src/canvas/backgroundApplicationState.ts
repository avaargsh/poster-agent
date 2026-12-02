import { validId } from './api';
import type { BackgroundApplicationIdentity } from './backgroundApply';
import type { Design } from './api';

type Journal = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function invalid(): never {
    throw new Error('应用记录不一致，请核对原应用操作。');
}

export function applicationTrackingKey(documentId: string): string {
    if (!validId(documentId)) invalid();
    return `poster:background-application:v1:${documentId}`;
}

function checked(value: unknown, documentId: string): BackgroundApplicationIdentity {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    const row = value as Record<string, unknown>;
    if (
        row.document_id !== documentId || !validId(documentId) ||
        typeof row.revision !== 'number' || !Number.isSafeInteger(row.revision) ||
        row.revision < 1 || row.revision >= Number.MAX_SAFE_INTEGER ||
        typeof row.operation_id !== 'string' || !/^mask_[a-f0-9]{32}$/.test(row.operation_id) ||
        typeof row.candidate_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(row.candidate_sha256)
    ) invalid();
    return {
        document_id: documentId, revision: row.revision,
        operation_id: row.operation_id, candidate_sha256: row.candidate_sha256,
    };
}

export function readPendingApplication(store: Journal, documentId: string): BackgroundApplicationIdentity | null {
    const raw = store.getItem(applicationTrackingKey(documentId));
    if (raw === null) return null;
    if (raw.length > 512) invalid();
    const value: unknown = JSON.parse(raw);
    const identity = checked(value, documentId);
    if (Object.keys(value as object).length !== 4) invalid();
    return identity;
}

export function retainPendingApplication(store: Journal, identity: BackgroundApplicationIdentity): void {
    const normalized = checked(identity, identity.document_id);
    if (readPendingApplication(store, normalized.document_id) !== null) invalid();
    store.setItem(applicationTrackingKey(normalized.document_id), JSON.stringify(normalized));
}

export function clearPendingApplication(store: Journal, identity: BackgroundApplicationIdentity): void {
    const normalized = checked(identity, identity.document_id);
    const pending = readPendingApplication(store, normalized.document_id);
    if (pending === null || JSON.stringify(pending) !== JSON.stringify(normalized)) invalid();
    store.removeItem(applicationTrackingKey(normalized.document_id));
}

export function assertApplicationHead(
    identity: BackgroundApplicationIdentity,
    head: Pick<Design, 'document_id' | 'revision'>,
    minimumRevision: number,
): void {
    const scope = checked(identity, identity.document_id);
    if (
        head.document_id !== scope.document_id ||
        !Number.isSafeInteger(minimumRevision) || minimumRevision <= scope.revision ||
        !Number.isSafeInteger(head.revision) || head.revision < minimumRevision
    ) invalid();
}
