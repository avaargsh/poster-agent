import { CanvasError, validId } from './api';

export interface VersionedCandidateDocument {
    schema_version: 3;
    document_id: string;
    revision: number;
    source: { template_id: string; template_version: number; template_digest: string };
    nodes: Array<{
        node_id: string;
        node_type: string;
        role: string;
        locked: boolean;
        lines?: Array<{ text: string; x: number; y: number }>;
    }>;
}

export interface CandidateRevisionRow {
    revision: number;
    title: string;
    spec_digest: string;
    asset_manifest_digest: string;
    binding_sha256: string;
}

export interface CandidateRevisionPage {
    document_id: string;
    head_revision: number;
    revisions: CandidateRevisionRow[];
    next_cursor: number | null;
}

export interface CandidateCommand {
    command_id: string;
    expected_revision: number;
    actor: 'user';
    operations:
        | [{ op: 'set_text'; node_id: string; text: string }]
        | [{ op: 'restore_revision'; revision: number }];
}

export interface CandidateCommandResult {
    document: VersionedCandidateDocument;
    replayed: boolean;
    binding_sha256: string;
    restored_from: number | null;
}

export interface CandidatePreview {
    blob: Blob;
    digest: string;
    bindingSha256: string;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null && !Array.isArray(value);
const isDigest = (value: unknown): value is string =>
    typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const isInteger = (value: unknown, min: number, max: number): value is number =>
    typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max;
const invalid = () => new CanvasError('INVALID_RESPONSE', 'V3 候选响应无效，请重新载入。');

export function parseCandidatePayload(
    value: unknown,
    expectedId: string,
): VersionedCandidateDocument {
    if (!isRecord(value) || value.candidate_status !== 'persisted_unapproved' ||
        value.release_ready !== false || !isRecord(value.document)) throw invalid();
    const doc = value.document;
    if (doc.schema_version !== 3 || doc.document_id !== expectedId || !validId(expectedId) ||
        !isInteger(doc.revision, 1, 100) || !isRecord(doc.source) ||
        typeof doc.source.template_id !== 'string' ||
        !/^[a-z0-9][a-z0-9-]{0,63}$/.test(doc.source.template_id) ||
        !isInteger(doc.source.template_version, 1, 2147483647) ||
        !isDigest(doc.source.template_digest) || !Array.isArray(doc.nodes) ||
        doc.nodes.length < 1 || doc.nodes.length > 200) throw invalid();
    const ids = new Set<string>();
    const titles = doc.nodes.filter((node: unknown) => isRecord(node) && node.role === 'title');
    if (titles.length !== 1) throw invalid();
    for (const node of doc.nodes) {
        if (!isRecord(node) || typeof node.node_id !== 'string' ||
            !/^[a-z][a-z0-9_-]{0,63}$/.test(node.node_id) || ids.has(node.node_id) ||
            typeof node.node_type !== 'string' || typeof node.role !== 'string' ||
            typeof node.locked !== 'boolean') throw invalid();
        ids.add(node.node_id);
        if (node.role === 'title') {
            if (node.node_type !== 'text' || !Array.isArray(node.lines) ||
                node.lines.length < 1 || node.lines.length > 12 ||
                node.lines.some((line: unknown) =>
                    !isRecord(line) || typeof line.text !== 'string' ||
                    typeof line.x !== 'number' || !Number.isFinite(line.x) ||
                    typeof line.y !== 'number' || !Number.isFinite(line.y)
                )) throw invalid();
        }
    }
    return doc as unknown as VersionedCandidateDocument;
}

export function parseCandidateRevisionPage(
    value: unknown,
    expectedId: string,
): CandidateRevisionPage {
    if (!isRecord(value) || value.document_id !== expectedId ||
        !isInteger(value.head_revision, 1, 100) || !Array.isArray(value.revisions) ||
        value.revisions.length > 50) throw invalid();
    const headRevision = value.head_revision;
    const nextCursor = value.next_cursor;
    if (!(nextCursor === null || isInteger(nextCursor, 1, headRevision))) throw invalid();
    const seen = new Set<number>();
    let previous = headRevision + 1;
    const revisions = value.revisions.map((item: unknown) => {
        if (!isRecord(item) || !isInteger(item.revision, 1, headRevision) ||
            item.revision >= previous || seen.has(item.revision) ||
            typeof item.title !== 'string' || !isDigest(item.spec_digest) ||
            !isDigest(item.asset_manifest_digest) || !isDigest(item.binding_sha256)) throw invalid();
        previous = item.revision;
        seen.add(item.revision);
        return item as unknown as CandidateRevisionRow;
    });
    return {
        document_id: expectedId,
        head_revision: headRevision,
        revisions,
        next_cursor: nextCursor,
    };
}

function titleNode(document: VersionedCandidateDocument) {
    return document.nodes.find((node) => node.role === 'title');
}

export function createTitleEditCommand(
    document: VersionedCandidateDocument,
    title: string,
    commandId: string,
): CandidateCommand {
    const node = titleNode(document);
    const next = title.trim();
    if (!node || node.node_type !== 'text' || node.locked || !next || next.length > 35 ||
        /[\u0000-\u001f\u007f-\u009f]/.test(next) ||
        node.lines?.map((line) => line.text).join('') === next ||
        !/^[A-Za-z0-9_-]{8,128}$/.test(commandId)) {
        throw new CanvasError('INVALID_COMMAND', '标题无效、未变化或图层已锁定。');
    }
    return {
        command_id: commandId,
        expected_revision: document.revision,
        actor: 'user',
        operations: [{ op: 'set_text', node_id: node.node_id, text: next }],
    };
}

export function createRestoreCommand(
    document: VersionedCandidateDocument,
    revision: number,
    commandId: string,
): CandidateCommand {
    if (!isInteger(revision, 1, document.revision - 1) ||
        !/^[A-Za-z0-9_-]{8,128}$/.test(commandId)) {
        throw new CanvasError('INVALID_COMMAND', '只能恢复更早的有效版本。');
    }
    return {
        command_id: commandId,
        expected_revision: document.revision,
        actor: 'user',
        operations: [{ op: 'restore_revision', revision }],
    };
}

export function newCandidateCommandId(): string {
    return `v3_${crypto.randomUUID()}`;
}

export async function readCandidate(
    documentId: string,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<VersionedCandidateDocument> {
    const response = await fetcher(`/api/design-candidates/${encodeURIComponent(documentId)}`, {
        signal,
        cache: 'no-store',
    });
    if (!response.ok) throw new CanvasError('CANDIDATE_UNAVAILABLE', '无法读取 V3 候选。');
    return parseCandidatePayload(await response.json(), documentId);
}

export async function readCandidateRevisionPage(
    documentId: string,
    cursor: number | null,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<CandidateRevisionPage> {
    const query = cursor === null ? '' : `&cursor=${cursor}`;
    const response = await fetcher(
        `/api/design-candidates/${encodeURIComponent(documentId)}/revisions?limit=20${query}`,
        { signal, cache: 'no-store' },
    );
    if (!response.ok) throw new CanvasError('HISTORY_UNAVAILABLE', '无法读取候选历史。');
    return parseCandidateRevisionPage(await response.json(), documentId);
}

export async function readCandidateRevision(
    documentId: string,
    revision: number,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<VersionedCandidateDocument> {
    const response = await fetcher(
        `/api/design-candidates/${encodeURIComponent(documentId)}/revisions/${revision}`,
        { signal, cache: 'no-store' },
    );
    if (!response.ok) throw new CanvasError('REVISION_UNAVAILABLE', '无法读取指定历史版本。');
    return parseCandidatePayload(await response.json(), documentId);
}

export async function readCandidatePreview(
    documentId: string,
    revision: number,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<CandidatePreview> {
    const response = await fetcher(
        `/api/design-candidates/${encodeURIComponent(documentId)}/revisions/${revision}/preview.png`,
        { signal, cache: 'no-store' },
    );
    const pngDigest = response.headers.get('x-preview-png-sha256') ?? '';
    const bindingSha256 = response.headers.get('x-preview-binding-sha256') ?? '';
    if (!response.ok || response.headers.get('cache-control') !== 'no-store' ||
        response.headers.get('content-type')?.split(';', 1)[0] !== 'image/png' ||
        response.headers.get('x-design-revision') !== String(revision) ||
        !isDigest(pngDigest) || !isDigest(bindingSha256) ||
        response.headers.get('x-template-preview-only') !== 'true' ||
        response.headers.get('x-design-release-ready') !== 'false') {
        throw new CanvasError('PREVIEW_UNAVAILABLE', '候选 PNG 凭证校验失败。');
    }
    const blob = await response.blob();
    const bytes = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
    const actual = Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('');
    if (actual !== pngDigest) throw new CanvasError('PREVIEW_DIGEST_MISMATCH', '候选 PNG 摘要不匹配。');
    return { blob, digest: pngDigest, bindingSha256 };
}

export async function postCandidateCommand(
    documentId: string,
    command: CandidateCommand,
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<CandidateCommandResult> {
    const response = await fetcher(
        `/api/design-candidates/${encodeURIComponent(documentId)}/commands`,
        {
            method: 'POST',
            signal,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(command),
        },
    );
    if (!response.ok) {
        throw new CanvasError(
            response.status === 409 ? 'REVISION_CONFLICT' : 'COMMAND_FAILED',
            response.status === 409 ? '候选版本已变化，请刷新后重试。' : '候选编辑未确认，可使用同一命令重试。',
        );
    }
    const value: unknown = await response.json();
    if (!isRecord(value) || value.command_id !== command.command_id ||
        typeof value.replayed !== 'boolean' || !isDigest(value.binding_sha256) ||
        !(value.restored_from === null || isInteger(value.restored_from, 1, 100))) throw invalid();
    const document = parseCandidatePayload(value, documentId);
    const operation = command.operations[0];
    if (document.revision !== command.expected_revision + 1 ||
        (operation.op === 'restore_revision'
            ? value.restored_from !== operation.revision
            : value.restored_from !== null)) {
        throw invalid();
    }
    return {
        document,
        replayed: value.replayed,
        binding_sha256: value.binding_sha256,
        restored_from: value.restored_from,
    };
}

interface CandidateOCRLine {
    text: string;
    score: number;
    bbox: number[] | null;
}

function validOCRBox(value: unknown): value is number[] {
    return Array.isArray(value) && value.length === 4 &&
        value.every(n => isInteger(n, 0, 4096)) &&
        value[0] < value[2] && value[1] < value[3];
}

function validOCRLine(value: unknown): value is CandidateOCRLine {
    return isRecord(value) && Object.keys(value).sort().join(',') === 'bbox,score,text' &&
        typeof value.text === 'string' && Array.from(value.text).length >= 1 &&
        Array.from(value.text).length <= 200 &&
        typeof value.score === 'number' && Number.isFinite(value.score) &&
        value.score >= 0 && value.score <= 1 &&
        (value.bbox === null || validOCRBox(value.bbox));
}

export interface CandidateOCRDiagnostic {
    revision: number;
    field_checks: Array<{ field: string; expected: string; status: 'REGION_MATCH' | 'REVIEW_REQUIRED' | 'OPTIONAL_NOT_PRESENT'; matched_line_indices: number[] }>;
    observations: CandidateOCRLine[];
    unrecognized_count: number;
    diagnostic_sha256: string;
    /** Exact server JSON, preserving the numeric representation for independent digest verification. */
    rawJson: string;
}

export async function diagnoseCandidate(
    documentId: string, revision: number, preview: CandidatePreview, token: string,
    signal: AbortSignal, fetcher: typeof fetch = fetch,
): Promise<CandidateOCRDiagnostic> {
    const query = new URLSearchParams({
        binding_sha256: preview.bindingSha256, png_sha256: preview.digest,
    });
    const response = await fetcher(
        `/api/design-candidates/${encodeURIComponent(documentId)}/revisions/${revision}/ocr-diagnostic?${query}`,
        {method: 'POST', signal, cache: 'no-store', headers: {Authorization: `Bearer ${token}`}},
    );
    if (!response.ok) throw new CanvasError(
        response.status === 409 ? 'REVISION_CONFLICT' : 'OCR_DIAGNOSTIC_FAILED',
        response.status === 409 ? '候选已更新，请刷新后检查。' : '本地 OCR 检查未完成，请核对凭据或模型。',
    );
    const rawJson = await response.text();
    if (rawJson.length > 300_000) throw invalid();
    const value: unknown = JSON.parse(rawJson);
    if (!isRecord(value) || value.schema_version !== 'native-candidate-ocr-diagnostic.v3' ||
        value.document_id !== documentId || value.revision !== revision ||
        value.binding_sha256 !== preview.bindingSha256 || value.png_sha256 !== preview.digest ||
        value.candidate_status !== 'persisted_unapproved' || value.quality_verified !== false ||
        value.release_ready !== false || value.journaled !== false ||
        !isDigest(value.diagnostic_sha256) || !isDigest(value.model_profile_sha256) ||
        !Array.isArray(value.observations) || !Array.isArray(value.unrecognized_zero_confidence_boxes) ||
        value.observations.length + value.unrecognized_zero_confidence_boxes.length > 200 ||
        !value.observations.every(validOCRLine) ||
        !value.unrecognized_zero_confidence_boxes.every(validOCRBox) ||
        !isRecord(value.runtime) || value.runtime.attested !== false ||
        Object.keys(value).sort().join(',') !== [
            'binding_sha256','candidate_status','diagnostic_sha256','document_id','field_checks',
            'journaled','model_profile_sha256','observations','png_sha256','quality_verified',
            'release_ready','revision','runtime','schema_version','unrecognized_zero_confidence_boxes',
        ].sort().join(',') || !Array.isArray(value.field_checks) ||
        value.field_checks.length !== 3 ||
        value.field_checks.some((check: unknown, index: number) => !isRecord(check) ||
            check.field !== ['title','price','cta'][index] || typeof check.expected !== 'string' ||
            !['REGION_MATCH','REVIEW_REQUIRED','OPTIONAL_NOT_PRESENT'].includes(String(check.status)))) throw invalid();
    // The server owns text matching. Preserve the ordered, distinct source
    // observations, allowing multiple only for the authored title.
    const used = new Set<number>();
    for (const check of value.field_checks) {
        const indices = check.matched_line_indices;
        if (Object.keys(check).sort().join(',') !== 'expected,field,matched_line_indices,status' ||
            !Array.isArray(indices) || indices.length > 12) throw invalid();
        if (check.status === 'OPTIONAL_NOT_PRESENT') {
            if (check.field !== 'cta' || check.expected !== '' || indices.length !== 0) throw invalid();
        } else if (check.status === 'REVIEW_REQUIRED') {
            if (indices.length !== 0) throw invalid();
        } else {
            if (indices.length === 0 || (check.field !== 'title' && indices.length !== 1)) throw invalid();
            for (const index of indices) {
                if (!isInteger(index, 0, value.observations.length - 1) || used.has(index) ||
                    value.observations[index].bbox === null || value.observations[index].score < 0.4)
                    throw invalid();
                used.add(index);
            }
        }
    }
    return {revision,field_checks:value.field_checks,observations:value.observations,
        unrecognized_count:value.unrecognized_zero_confidence_boxes.length,
        diagnostic_sha256:value.diagnostic_sha256,rawJson};
}
