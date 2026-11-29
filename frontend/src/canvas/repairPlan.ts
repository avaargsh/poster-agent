export interface RepairScope {
    document_id: string;
    revision: number;
    operation_id: string;
}

export interface RepairFinding {
    finding_id: string;
    candidate_node_ids: string[];
    disposition: 'MANUAL_REVIEW' | 'PROPOSAL_DRAFTED';
}

export interface RepairDraft {
    request_id: string;
    expected_revision: number;
    summary: string;
    operations: { op: 'set_style'; node_id: string; font_size: number }[];
}

const sha = (value: unknown): value is string =>
    typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const id = (value: unknown): value is string =>
    typeof value === 'string' && /^[a-z][a-z0-9_-]{0,63}$/.test(value);
function invalid(): never {
    throw new Error('修复计划与当前检查记录不一致。');
}
function object(value: unknown): Record<string, unknown> {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    return value as Record<string, unknown>;
}

export function parseRepairPlan(value: unknown, scope: RepairScope) {
    const row = object(value);
    if (
        !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) || !Number.isSafeInteger(scope.revision) || scope.revision < 1 ||
        !/^vlm_[a-f0-9]{32}$/.test(scope.operation_id) || row.schema_version !== 1 ||
        row.document_id !== scope.document_id || row.revision !== scope.revision ||
        row.source_operation_id !== scope.operation_id || !sha(row.source_model_profile_sha256) ||
        !sha(row.critic_fingerprint_sha256) || row.requires_human_review !== true ||
        row.model_execution_attested !== false || row.repair_authorized !== false ||
        row.quality_verified !== false || row.release_ready !== false ||
        !Array.isArray(row.findings) || row.findings.length > 20
    ) invalid();
    const findings: RepairFinding[] = row.findings.map((value: unknown) => {
        const finding = object(value);
        const candidates = finding.candidate_node_ids;
        if (!id(finding.finding_id) || !Array.isArray(candidates) || !candidates.every(id) ||
            new Set(candidates).size !== candidates.length ||
            (finding.disposition !== 'MANUAL_REVIEW' && finding.disposition !== 'PROPOSAL_DRAFTED') ||
            (finding.disposition === 'PROPOSAL_DRAFTED' && candidates.length !== 1)) invalid();
        return { finding_id: finding.finding_id, candidate_node_ids: candidates, disposition: finding.disposition };
    });
    if (new Set(findings.map(f => f.finding_id)).size !== findings.length) invalid();
    const drafted = new Set(findings.filter(f => f.disposition === 'PROPOSAL_DRAFTED').map(f => f.candidate_node_ids[0]));
    let proposal: RepairDraft | null = null;
    if (row.proposal !== null) {
        const draft = object(row.proposal);
        if (draft.request_id !== 'repair-' + row.critic_fingerprint_sha256 ||
            draft.expected_revision !== scope.revision || typeof draft.summary !== 'string' ||
            !draft.summary.trim() || draft.summary.length > 500 || !Array.isArray(draft.operations) ||
            draft.operations.length !== drafted.size || drafted.size === 0) invalid();
        const seen = new Set<string>();
        const operations = draft.operations.map((value: unknown) => {
            const op = object(value);
            if (Object.keys(op).length !== 3 || op.op !== 'set_style' || !id(op.node_id) ||
                !drafted.has(op.node_id) || seen.has(op.node_id) || typeof op.font_size !== 'number' ||
                !Number.isFinite(op.font_size) || op.font_size < 8 || op.font_size > 256) invalid();
            seen.add(op.node_id);
            return { op: 'set_style' as const, node_id: op.node_id, font_size: op.font_size };
        });
        proposal = { request_id: draft.request_id, expected_revision: scope.revision, summary: draft.summary, operations };
    } else if (drafted.size) invalid();
    return {
        schema_version: 1, document_id: scope.document_id, revision: scope.revision,
        source_operation_id: scope.operation_id, source_model_profile_sha256: row.source_model_profile_sha256,
        critic_fingerprint_sha256: row.critic_fingerprint_sha256, requires_human_review: true,
        model_execution_attested: false, repair_authorized: false, quality_verified: false,
        release_ready: false, findings, proposal,
    };
}
