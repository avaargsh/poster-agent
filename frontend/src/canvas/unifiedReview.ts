import { parseRepairPlan } from './repairPlan';
import type { RepairScope } from './repairPlan';
import type { RepairTransport } from './repairRequests';

const sha = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const id = (value: unknown): value is string => typeof value === 'string' && /^[a-z][a-z0-9_-]{0,63}$/.test(value);
export const ocrPattern = /^ocr_[a-f0-9]{32}$/;

function invalid(): never {
    throw new Error('联合修复证据不一致，请重新读取。');
}
function object(value: unknown): Record<string, unknown> {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) invalid();
    return value as Record<string, unknown>;
}
function oneOf(value: unknown, values: readonly string[]): string {
    if (typeof value !== 'string' || !values.includes(value)) invalid();
    return value;
}
function bounded(value: unknown, length: number): string {
    if (typeof value !== 'string' || !value.trim() || value.length > length) invalid();
    return value;
}

export function parseUnifiedReview(value: unknown, scope: RepairScope, ocr: string) {
    const row = object(value);
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) ||
        !Number.isSafeInteger(scope.revision) || scope.revision < 1 ||
        !/^vlm_[a-f0-9]{32}$/.test(scope.operation_id) || !ocrPattern.test(ocr) ||
        row.schema_version !== 1 || row.document_id !== scope.document_id ||
        row.revision !== scope.revision || row.visual_operation_id !== scope.operation_id ||
        row.ocr_operation_id !== ocr || row.requires_human_review !== true ||
        row.model_execution_attested !== false || row.quality_verified !== false ||
        row.repair_authorized !== false || row.release_ready !== false ||
        ![row.spec_digest, row.asset_manifest_digest, row.svg_sha256, row.png_sha256].every(sha) ||
        !Array.isArray(row.ocr_tasks) || row.ocr_tasks.length > 3 ||
        !Array.isArray(row.visual_findings) || row.visual_findings.length > 20 ||
        !Array.isArray(row.visual_observations) || row.visual_observations.length > 20) invalid();
    bounded(row.approval_id, 128);
    bounded(row.renderer_version, 128);
    const evidence = object(row.evidence);
    if (![evidence.ocr_model_profile_sha256, evidence.ocr_comparison_fingerprint_sha256,
        evidence.ocr_layout_fingerprint_sha256, evidence.visual_model_profile_sha256,
        evidence.visual_critic_fingerprint_sha256].every(sha)) invalid();
    bounded(evidence.rasterizer, 128);
    const tasks = row.ocr_tasks.map(value => {
        const task = object(value);
        const field = oneOf(task.field, ['title', 'price', 'cta']);
        const fieldStatus = oneOf(task.field_status, ['MATCHED', 'MISMATCH', 'NO_OBSERVATION', 'MISSING_IN_DESIGN']);
        const geometry = oneOf(task.geometry_status, ['NO_VALID_OCR_BOX', 'NO_VISIBLE_TEXT_NODE',
            'UNSUPPORTED_NODE_GEOMETRY', 'OVERLAP_UNCALIBRATED', 'OUTSIDE_DESIGN_NODE']);
        const action = oneOf(task.action, ['REVIEW_TEXT_RENDERING', 'REVIEW_FIELD_VISIBILITY',
            'REVIEW_MISSING_DESIGN_FIELD', 'REVIEW_LAYOUT', 'REVIEW_SPATIAL_EVIDENCE']);
        if ((task.node_id !== null && !id(task.node_id)) ||
            task.protected_business_field !== (field === 'price' || field === 'cta')) invalid();
        return { field, field_status: fieldStatus, geometry_status: geometry, action };
    });
    if (new Set(tasks.map(task => task.field)).size !== tasks.length) invalid();
    const observations = row.visual_observations.map(value => {
        const obs = object(value);
        if (!id(obs.finding_id)) invalid();
        return { finding_id: obs.finding_id,
            category: oneOf(obs.category, ['contrast', 'spacing', 'visual_hierarchy',
                'product_visibility', 'text_legibility', 'brand_style']),
            severity: oneOf(obs.severity, ['info', 'minor', 'major']),
            explanation: bounded(obs.explanation, 400) };
    });
    const ids = new Set(observations.map(obs => obs.finding_id));
    const findings = row.visual_findings.map(value => {
        const finding = object(value);
        if (!id(finding.finding_id) || !ids.has(finding.finding_id) ||
            !Array.isArray(finding.candidate_node_ids) || !finding.candidate_node_ids.every(id) ||
            new Set(finding.candidate_node_ids).size !== finding.candidate_node_ids.length ||
            (finding.disposition !== 'MANUAL_REVIEW' && finding.disposition !== 'PROPOSAL_DRAFTED') ||
            (finding.disposition === 'PROPOSAL_DRAFTED' && finding.candidate_node_ids.length !== 1)) invalid();
        return { finding_id: finding.finding_id, candidate_node_ids: finding.candidate_node_ids,
            disposition: finding.disposition };
    });
    if (ids.size !== observations.length || findings.length !== observations.length ||
        new Set(findings.map(finding => finding.finding_id)).size !== findings.length) invalid();
    const action = tasks.length ? 'REVIEW_OCR_FIRST' : row.proposal !== null ?
        'REVIEW_VISUAL_PROPOSAL' : findings.length ? 'MANUAL_REVIEW' : 'REVIEW_AND_STOP';
    if (row.next_action !== action || (tasks.length > 0 && row.proposal !== null)) invalid();
    // A suppressed visual draft cannot enter the existing save path.
    const plan = tasks.length ? null : parseRepairPlan({
        ...row, source_operation_id: scope.operation_id,
        source_model_profile_sha256: evidence.visual_model_profile_sha256,
        critic_fingerprint_sha256: evidence.visual_critic_fingerprint_sha256, findings,
    }, scope);
    return { tasks, observations, action, plan };
}

export async function readUnifiedReview(scope: RepairScope, ocr: string, token: string,
    request: RepairTransport, signal?: AbortSignal) {
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope.document_id) ||
        !Number.isSafeInteger(scope.revision) || scope.revision < 1 ||
        !/^vlm_[a-f0-9]{32}$/.test(scope.operation_id) || !ocrPattern.test(ocr) ||
        !token.trim() || /[\r\n]/.test(token)) invalid();
    const path = `/api/designs/${scope.document_id}/revisions/${scope.revision}/visual-runs/${scope.operation_id}/unified-repair?ocr_operation_id=${ocr}`;
    const value = await request<unknown>(path, {
        method: 'GET', headers: { Authorization: `Bearer ${token}` },
        signal, cache: 'no-store', redirect: 'error',
    }, response => response.json());
    return parseUnifiedReview(value, scope, ocr);
}
