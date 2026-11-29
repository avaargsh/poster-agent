import type { Design } from './api';
import type { RepairDraft } from './repairPlan';

// Advisory client-side check; the server still owns proposal admission and revision checks.
export function validateDraftForDesign(
    draft: RepairDraft,
    design: Pick<Design, 'revision' | 'nodes'>,
): void {
    if (draft.expected_revision !== design.revision)
        throw new Error('修复建议已过期，请重新读取当前版本的检查记录。');
    for (const operation of draft.operations) {
        const node = design.nodes.find((item) => item.node_id === operation.node_id);
        if (
            !node || node.node_type !== 'text' ||
            (node.role !== 'title' && node.role !== 'subtitle') ||
            !node.visible || node.locked || node.rotation !== 0 ||
            !Number.isFinite(operation.font_size) ||
            operation.font_size <= node.font_size ||
            Math.abs(operation.font_size - Math.min(256, node.font_size * 1.1)) > 0.011
        ) throw new Error('修复建议超出当前标题图层的受限字号调整范围，请人工审核。');
    }
}
