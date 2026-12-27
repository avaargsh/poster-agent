import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';

import { CanvasError } from './api';
import {
    createRestoreCommand,
    createTitleEditCommand,
    diagnoseCandidate,
    newCandidateCommandId,
    postCandidateCommand,
    readCandidate,
    readCandidatePreview,
    readCandidateRevision,
    readCandidateRevisionPage,
} from './versionedCandidate';
import type {
    CandidateCommand,
    CandidateOCRDiagnostic,
    CandidatePreview,
    CandidateRevisionPage,
    VersionedCandidateDocument,
} from './versionedCandidate';

function titleOf(document: VersionedCandidateDocument): string {
    const node = document.nodes.find((item) => item.role === 'title');
    return node?.lines?.map((line) => line.text).join('') ?? '';
}

export function VersionedCandidatePanel({ documentId }: { documentId: string }) {
    const [document, setDocument] = useState<VersionedCandidateDocument | null>(null);
    const [history, setHistory] = useState<CandidateRevisionPage | null>(null);
    const [preview, setPreview] = useState<CandidatePreview | null>(null);
    const [previewRevision, setPreviewRevision] = useState<number | null>(null);
    const [previewUrl, setPreviewUrl] = useState('');
    const [titleDraft, setTitleDraft] = useState<string | null>(null);
    const [needsRefresh, setNeedsRefresh] = useState(false);
    const savedTitle = document ? titleOf(document) : '';
    const title = titleDraft ?? savedTitle;
    const [pending, setPending] = useState<CandidateCommand | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(true);
    const [reviewToken, setReviewToken] = useState('');
    const [diagnostic, setDiagnostic] = useState<CandidateOCRDiagnostic | null>(null);
    const requestControl = useRef<AbortController | null>(null);
    const pendingRef = useRef<CandidateCommand | null>(null);

    useEffect(() => {
        if (!preview) {
            setPreviewUrl('');
            return;
        }
        const url = URL.createObjectURL(preview.blob);
        setPreviewUrl(url);
        return () => URL.revokeObjectURL(url);
    }, [preview]);

    async function refresh(signal: AbortSignal) {
        const current = await readCandidate(documentId, signal);
        const page = await readCandidateRevisionPage(documentId, null, signal);
        // Current-document and history reads may straddle another client's
        // commit. Do not label an older raster current against a newer head.
        if (page.head_revision !== current.revision)
            throw new Error('候选版本在刷新期间发生变化，请重新刷新。');
        const image = await readCandidatePreview(documentId, current.revision, signal);
        if (signal.aborted) return;
        setDocument(current);
        setHistory(page);
        setPreview(image);
        setPreviewRevision(current.revision);
        setNeedsRefresh(false);
    }

    useEffect(() => {
        const controller = new AbortController();
        requestControl.current = controller;
        setLoading(true);
        setError('');
        setDocument(null);
        setReviewToken('');
        setDiagnostic(null);
        setTitleDraft(null);
        setNeedsRefresh(false);
        setBusy(false);
        setHistory(null);
        setPreview(null);
        setPreviewRevision(null);
        setPending(null);
        pendingRef.current = null;
        void refresh(controller.signal).catch((reason) => {
            if (!controller.signal.aborted)
                setError(reason instanceof Error ? reason.message : '候选无法载入。');
        }).finally(() => {
            if (!controller.signal.aborted) setLoading(false);
        });
        return () => {
            controller.abort();
            requestControl.current?.abort();
        };
    }, [documentId]);

    function startRequest(): AbortController {
        setDiagnostic(null);
        requestControl.current?.abort();
        const controller = new AbortController();
        requestControl.current = controller;
        return controller;
    }

    async function execute(command: CandidateCommand) {
        const controller = startRequest();
        setBusy(true);
        setError('');
        try {
            const result = await postCandidateCommand(
                documentId, command, controller.signal
            );
            const page = await readCandidateRevisionPage(documentId, null, controller.signal);
            if (page.head_revision < result.document.revision)
                throw new Error('暂时无法确认当前候选版本，请重试同一命令。');
            // A receipt confirms an old command, not necessarily the current head.
            const head = page.head_revision === result.document.revision
                ? result.document
                : await readCandidateRevision(documentId, page.head_revision, controller.signal);
            const image = await readCandidatePreview(documentId, head.revision, controller.signal);
            if (controller.signal.aborted) return;
            setDocument(head);
            setHistory(page);
            setPreview(image);
            setPreviewRevision(head.revision);
            if (command.operations[0]?.op === 'set_text') setTitleDraft(null);
            setPending(null);
            pendingRef.current = null;
            setError(result.replayed
                ? head.revision > result.document.revision
                    ? '已确认上次提交，当前显示更新的版本。'
                    : '已确认上次提交的同一命令。'
                : '');
        } catch (reason) {
            if (controller.signal.aborted) return;
            if (reason instanceof CanvasError && reason.code === 'REVISION_CONFLICT') {
                setPending(null);
                pendingRef.current = null;
                setNeedsRefresh(true);
                const keptDraft = titleDraft !== null ? '你的标题草稿已保留。' : '';
                try {
                    await refresh(controller.signal);
                    if (!controller.signal.aborted)
                        setError(`另一个客户端已经保存了新版本。已显示最新版本。${keptDraft}请核对后再操作。`);
                } catch {
                    if (!controller.signal.aborted)
                        setError(`另一个客户端已经保存了新版本，但刷新失败。${keptDraft}请点击「刷新候选」后再操作。`);
                }
                return;
            }
            setError(reason instanceof Error ? reason.message : '编辑结果未知，可重试同一命令。');
        } finally {
            if (!controller.signal.aborted) setBusy(false);
        }
    }

    async function saveTitle(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (!document || busy || loading || needsRefresh) return;
        let command = pendingRef.current;
        if (!command) {
            try {
                command = createTitleEditCommand(
                    document, title, newCandidateCommandId()
                );
            } catch (reason) {
                setError(reason instanceof Error ? reason.message : '标题无效。');
                return;
            }
            pendingRef.current = command;
            setPending(command);
        }
        await execute(command);
    }

    async function restore(revision: number) {
        if (!document || busy || loading || needsRefresh) return;
        let command = pendingRef.current;
        if (!command) {
            try {
                command = createRestoreCommand(
                    document, revision, newCandidateCommandId()
                );
            } catch (reason) {
                setError(reason instanceof Error ? reason.message : '历史版本无效。');
                return;
            }
            pendingRef.current = command;
            setPending(command);
        }
        await execute(command);
    }

    async function showRevision(revision: number) {
        const controller = startRequest();
        setBusy(true);
        setError('');
        try {
            const [snapshot, image] = await Promise.all([
                readCandidateRevision(documentId, revision, controller.signal),
                readCandidatePreview(documentId, revision, controller.signal),
            ]);
            if (!controller.signal.aborted) {
                setPreview(image);
                setPreviewRevision(snapshot.revision);
            }
        } catch (reason) {
            if (!controller.signal.aborted)
                setError(reason instanceof Error ? reason.message : '历史版本无法预览。');
        } finally {
            if (!controller.signal.aborted) setBusy(false);
        }
    }

    async function loadOlder() {
        if (!history?.next_cursor || busy) return;
        const controller = startRequest();
        setBusy(true);
        setError('');
        try {
            const next = await readCandidateRevisionPage(
                documentId, history.next_cursor, controller.signal
            );
            if (!controller.signal.aborted) {
                // A cursor can still resolve after another client commits.
                // Never merge history pages from different observed heads.
                if (next.head_revision !== history.head_revision) {
                    setNeedsRefresh(true);
                    setError('候选版本在浏览历史期间发生变化，请刷新候选后再操作。');
                    return;
                }
                const seen = new Set(history.revisions.map((item) => item.revision));
                setHistory({
                    ...next,
                    revisions: [
                        ...history.revisions,
                        ...next.revisions.filter((item) => !seen.has(item.revision)),
                    ],
                });
            }
        } catch (reason) {
            if (!controller.signal.aborted)
                setError(reason instanceof Error ? reason.message : '更早历史无法载入。');
        } finally {
            if (!controller.signal.aborted) setBusy(false);
        }
    }

    async function runDiagnostic(download = false) {
        if (!document || !preview || previewRevision !== document.revision || busy || needsRefresh ||
            pending !== null || !reviewToken.trim()) return;
        const controller = startRequest();
        setBusy(true);setError('');
        try {
            const result = await diagnoseCandidate(documentId, document.revision, preview,
                reviewToken.trim(), controller.signal);
            if (controller.signal.aborted) return;
            setDiagnostic(result);
            if (download) {
                // Export only the fresh, scope-checked diagnostic from the
                // same existing route; never an approval or protected raster.
                const url = URL.createObjectURL(new Blob([result.rawJson], {type: 'application/json'}));
                const link = window.document.createElement('a');
                link.href = url;
                link.download = `candidate-${documentId}-v${document.revision}-ocr-diagnostic.json`;
                window.document.body.append(link);
                try { link.click(); } finally {
                    link.remove();
                    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
                }
            }
        } catch (reason) {
            if (controller.signal.aborted) return;
            if (reason instanceof CanvasError && reason.code === 'REVISION_CONFLICT') {
                // The prior preview is no longer current. Reuse the canonical
                // refresh path and require a new explicit OCR check.
                setNeedsRefresh(true);
                try {
                    await refresh(controller.signal);
                    if (!controller.signal.aborted)
                        setError('候选已被其他客户端更新。已显示最新版本，请重新检查 OCR。');
                } catch {
                    if (!controller.signal.aborted)
                        setError('候选已更新，但刷新失败。请点击「刷新候选」后再检查 OCR。');
                }
                return;
            }
            setError(reason instanceof Error ? reason.message : 'OCR 检查未确认。');
        } finally {
            if (!controller.signal.aborted) setBusy(false);
        }
    }

    return (
        <section className="canvas-history canvas-v3-candidate" aria-label="V3 候选编辑与历史">
            <div className="canvas-history-heading">
                <h2>已保存的品牌候选</h2>
                {document && <strong>版本 {document.revision}{needsRefresh && " · 待刷新"}</strong>}
            </div>
            <p>候选 ID：<code>{documentId}</code></p>
            <p className="canvas-hint">此候选尚未审批。编辑只生成新的 V3 候选版本，不修改当前 V1/V2 画布。</p>
            {loading && <p role="status">正在校验候选与历史…</p>}
            {error && <p role="alert">{error}</p>}
            {preview && previewUrl && (
                <figure className="canvas-template-image">
                    <img src={previewUrl} alt={`V3 候选版本 ${previewRevision} 的 PNG`} />
                    <figcaption>
                        {needsRefresh
                            ? `待刷新快照 · 版本 ${previewRevision}`
                            : previewRevision === document?.revision
                              ? `当前候选版本 ${previewRevision} · 未审批`
                              : `只读历史预览 · 版本 ${previewRevision}`}
                    </figcaption>
                    <small>PNG SHA-256：{preview.digest}</small>
                </figure>
            )}
            {document && (
                <form onSubmit={(event) => void saveTitle(event)}>
                    <label className="canvas-field">
                        标题文案
                        <input
                            value={title}
                            maxLength={35}
                            required
                            disabled={busy || loading || pending !== null}
                            onChange={(event) => setTitleDraft(event.target.value)}
                        />
                    </label>
                    <button
                        type="submit"
                        className="canvas-primary"
                        disabled={busy || loading || needsRefresh || (!pending && title.trim() === savedTitle)}
                    >
                        {busy ? '正在保存…' : pending ? '重试同一命令' : '保存为新版本'}
                    </button>
                    {titleDraft !== null && title !== savedTitle && (
                        <button type="button" disabled={busy || pending !== null} onClick={() => setTitleDraft(null)}>
                            放弃标题草稿
                        </button>
                    )}
                    {pending && <p role="status">保留原命令 ID；重试不会重复创建版本。</p>}
                </form>
            )}
            {document && preview && previewRevision === document.revision && (
                <section aria-label="V3 当前候选 OCR 检查">
                    <h3>原图文字检查（未审批）</h3>
                    <p className="canvas-hint">真实本地 OCR，检查标题、活动价和 CTA 的候选区域。结果不代表质量或发布审核。</p>
                    <label className="canvas-field">本地审核凭据
                        <input type="password" autoComplete="off" value={reviewToken}
                            disabled={busy} onChange={(event) => {setReviewToken(event.target.value);setDiagnostic(null);}} />
                    </label>
                    <button type="button" disabled={busy || needsRefresh || pending !== null || !reviewToken.trim()}
                        onClick={() => void runDiagnostic()}>检查当前候选 OCR</button>
                    {diagnostic && <div role="status" aria-label="当前 OCR 检查结果">
                        <p>版本 {diagnostic.revision} · 仅区域文字诊断</p>
                        <button type="button" disabled={busy || needsRefresh || pending !== null || !reviewToken.trim()}
                            onClick={() => void runDiagnostic(true)}>重新检查并下载诊断 JSON</button>
                        <ul>{diagnostic.field_checks.map(check => {
                            const lines = check.matched_line_indices.map(index => diagnostic.observations[index]);
                            return <li key={check.field} data-ocr-field={check.field}>
                                {check.field}：{check.expected} · {check.status === 'REGION_MATCH' ? '区域文字匹配' : check.status === 'OPTIONAL_NOT_PRESENT' ? '未设置（可选）' : '需要人工复核'}
                                {lines.length ? lines.map((line, index) => <div key={check.matched_line_indices[index]}>匹配识别行：<span>{line.text}</span> · 模型分数 {line.score.toFixed(3)}</div>)
                                    : check.status !== 'OPTIONAL_NOT_PRESENT' && <div>无已确认匹配行</div>}
                            </li>;
                        })}</ul>
                        <details aria-label="全部 OCR 识别行">
                            <summary>全部 OCR 识别行（{diagnostic.observations.length}）</summary>
                            <p className="canvas-hint">原始识别文本及模型分数，不等于审核通过。</p>
                            <p>未识别区域：{diagnostic.unrecognized_count}</p>
                            <ol>{diagnostic.observations.map((line, index) => (
                                <li key={index} data-line-index={index}>
                                    <span>{line.text}</span> · 模型分数 {line.score.toFixed(3)}
                                    {line.bbox ? <small> · 像素框 [{line.bbox.join(', ')}]</small> : <small> · 无像素框</small>}
                                </li>
                            ))}</ol>
                        </details>
                    </div>}
                </section>
            )}
            <div className="canvas-history-list" aria-busy={busy}>
                {history?.revisions.map((item) => (
                    <div key={item.revision}>
                        <button
                            type="button"
                            disabled={busy}
                            aria-pressed={previewRevision === item.revision}
                            onClick={() => void showRevision(item.revision)}
                        >
                            <strong>版本 {item.revision}{item.revision === document?.revision ? (needsRefresh ? ' · 待刷新' : ' · 当前') : ''}</strong>
                            <span>{item.title}</span>
                        </button>
                        {document && item.revision < document.revision && (
                            <button
                                type="button"
                                disabled={busy || needsRefresh || pending !== null}
                                onClick={() => void restore(item.revision)}
                            >
                                恢复为新版本
                            </button>
                        )}
                    </div>
                ))}
            </div>
            {history?.next_cursor && (
                <button type="button" disabled={busy} onClick={() => void loadOlder()}>
                    更早版本
                </button>
            )}
            <button type="button" disabled={busy} onClick={() => {
                const controller = startRequest();
                setBusy(true);
                setError('');
                // A user-requested refresh must confirm the current head again.
                // Retain only an explicitly stale snapshot if any read fails.
                setNeedsRefresh(true);
                void refresh(controller.signal).catch(() => {
                    if (!controller.signal.aborted)
                        setError('刷新失败，当前候选未确认。请点击「刷新候选」重试。');
                }).finally(() => {
                    if (!controller.signal.aborted) setBusy(false);
                });
            }}>
                刷新候选
            </button>
        </section>
    );
}
