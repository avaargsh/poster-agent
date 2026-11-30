import type { PreparedBackground } from './backgroundRepair';

export function assertBackgroundIdentity(expected: PreparedBackground, actual: PreparedBackground) {
    const fields = ['document_id', 'revision', 'operation_id', 'svg_sha256', 'png_sha256',
        'mask_sha256', 'rasterizer'] as const;
    if (fields.some(field => expected[field] !== actual[field]))
        throw new Error('恢复记录与原始背景修复来源不一致。');
}

export function mayPrepareBackground(trackedId: string): boolean {
    return trackedId === '';
}

export function trackingKey(scope: Pick<PreparedBackground, 'document_id' | 'revision'>): string {
    return `poster:background-repair:${scope.document_id}:${scope.revision}`;
}
