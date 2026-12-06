import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
    ArrowLeft,
    ExternalLink,
    ImagePlus,
    Layers3,
    LockKeyhole,
    Redo2,
    Undo2,
} from 'lucide-react';
import {
    allowsCanvasOperations,
    assertSameBrand,
    brandAllowsPanel,
    brandCopyEditable,
    CanvasError,
    createDesign,
    editDesign,
    layerName,
    previewUrl,
    readDesign,
    readPreview,
    request,
    validId,
} from './api';
import type { Design, EditRequest, Operation } from './api';
import { Inspector } from './Inspector';
import { Stage } from './Stage';
import { TemplatePreviewPanel } from './TemplatePreviewPanel';
import type { InspectorDraft } from './inspectorDraft';
import { ProposalPanel } from './ProposalPanel';
import type { ProposalView } from './ProposalPanel';
import { applyProposal } from './proposals';
import { DesignLibrary } from './DesignLibrary';
import { ExportPanel } from './ExportPanel';
import { HistoryPanel } from './HistoryPanel';
import type { HistoryView } from './history';
import { AgentPanel } from './AgentPanel';
import { RepairPanel } from './RepairPanel';
import { BackgroundRepairPanel } from './BackgroundRepairPanel';
import { applyBackgroundCandidate, readBackgroundApplication } from './backgroundApply';
import type { BackgroundApplicationIdentity } from './backgroundApply';
import type { BackgroundReceipt } from './backgroundRepair';
import { assertApplicationHead, clearPendingApplication, readPendingApplication, retainPendingApplication } from './backgroundApplicationState';

interface Session {
    design: Design;
    svg: string | null;
}
interface Notice {
    text: string;
    code: string;
}
interface Recent {
    id: string;
    title: string;
}
type CanvasPanel = 'inspector' | 'proposals' | 'export' | 'history' | 'agent' | 'repair' | 'backgroundRepair';
type FailedEdit =
    | { kind: 'command'; id: string; request: EditRequest }
    | { kind: 'proposal'; id: string; proposalId: string };
const RECENT_KEY = 'poster.canvas.recent.v1';

function recentDesigns(): Recent[] {
    try {
        const value: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
        if (!Array.isArray(value)) return [];
        return value
            .flatMap((entry: unknown) => {
                if (
                    typeof entry !== 'object' ||
                    entry === null ||
                    !('id' in entry) ||
                    !('title' in entry)
                )
                    return [];
                if (
                    typeof entry.id !== 'string' ||
                    !validId(entry.id) ||
                    typeof entry.title !== 'string'
                )
                    return [];
                return [{ id: entry.id, title: entry.title.slice(0, 35) }];
            })
            .slice(0, 10);
    } catch {
        return [];
    }
}

function describe(error: unknown): Notice {
    return error instanceof CanvasError
        ? { code: error.code, text: error.message }
        : { code: 'CONNECTION_FAILED', text: '请求结果无法确认，请检查服务后重新载入。' };
}

function setDocumentUrl(id: string) {
    const url = new URL(location.href);
    if (url.searchParams.get('document') !== id) url.searchParams.delete('proposal');
    url.searchParams.set('document', id);
    history.replaceState(null, '', url);
}

export function CanvasApp() {
    const [session, setSession] = useState<Session | null>(null);
    const [selected, setSelected] = useState<string | null>(null);
    const [busy, setBusy] = useState<'load' | 'save' | 'create' | null>(null);
    const [notice, setNotice] = useState<Notice | null>(null);
    const [failedEdit, setFailedEdit] = useState<FailedEdit | null>(null);
    const [recent, setRecent] = useState(recentDesigns);
    const [openId, setOpenId] = useState('');
    const [storageNotice, setStorageNotice] = useState('');
    const [panel, setPanel] = useState<CanvasPanel>(
        () => (new URL(location.href).searchParams.has('proposal') ? 'proposals' : 'inspector'),
    );
    const [proposalView, setProposalView] = useState<ProposalView | null>(null);
    const [historyView, setHistoryView] = useState<HistoryView | null>(null);
    const [inspectorEpoch, setInspectorEpoch] = useState(0);
    const [dirtyNodes, setDirtyNodes] = useState<Record<string, boolean>>({});
    const drafts = useRef(new Map<string, InspectorDraft>());
    const agentDrafts = useRef(new Map<string, string>());
    const active = useRef<Session | null>(null);
    const writing = useRef(false);
    const receipt = useRef<FailedEdit | null>(null);
    const loadSequence = useRef(0);
    const loadController = useRef<AbortController | null>(null);
    const stage = useRef<HTMLElement>(null);
    const revealStage = useRef(false);
    const toolPanel = useRef<HTMLElement>(null);
    const [handoff, setHandoff] = useState<{ target: 'panel' | 'stage' } | null>(null);
    // Explicit tool navigation and preview actions on the stacked layout only.
    // Async refreshes, ordinary saves and direct URLs never request this handoff.
    const requestHandoff = useCallback((target: 'panel' | 'stage') => {
        if (window.matchMedia('(max-width: 780px)').matches) setHandoff({ target });
    }, []);
    useLayoutEffect(() => {
        if (!handoff || !window.matchMedia('(max-width: 780px)').matches) return;
        const target = handoff.target === 'panel' ? toolPanel.current : stage.current;
        target?.focus({ preventScroll: true });
        target?.scrollIntoView({ block: 'start' });
    }, [handoff]);

    function toggleTool(tool: Exclude<CanvasPanel, 'inspector'>) {
        if (!brandAllowsPanel(active.current?.design, tool)) return;
        if (panel === tool) {
            setPanel('inspector');
        } else {
            setPanel(tool);
            requestHandoff('panel');
        }
    }
    function closeTool() {
        setPanel('inspector');
        requestHandoff('panel');
    }
    const previewProposal = useCallback((view: ProposalView | null, reveal = false) => {
        setProposalView(view);
        if (reveal) requestHandoff('stage');
    }, [requestHandoff]);
    const previewHistory = useCallback((view: HistoryView | null, reveal = false) => {
        setHistoryView(view);
        if (reveal) requestHandoff('stage');
    }, [requestHandoff]);

    // Only an explicitly requested, successful preview moves focus. Wait until
    // the loaded design and collapsed creation form have committed to the DOM.
    useLayoutEffect(() => {
        if (busy || !revealStage.current) return;
        revealStage.current = false;
        if (!window.matchMedia('(max-width: 520px)').matches) return;
        stage.current?.focus({ preventScroll: true });
        stage.current?.scrollIntoView({ block: 'start' });
    }, [busy]);
    const markDirty = useCallback((id: string, dirty: boolean) => {
        setDirtyNodes((current) => (current[id] === dirty ? current : { ...current, [id]: dirty }));
    }, []);
    const hasDraft = Object.values(dirtyNodes).some(Boolean);
    const hasDraftRef = useRef(hasDraft);
    hasDraftRef.current = hasDraft;
    const confirmDiscardDraft = useCallback(
        () => !hasDraftRef.current || window.confirm('此操作将放弃当前未保存的属性修改，是否继续？'),
        [],
    );

    function resetDrafts() {
        drafts.current = new Map();
        setDirtyNodes({});
        setInspectorEpoch((value) => value + 1);
    }

    useEffect(() => {
        if (!hasDraft) return;
        const warn = (event: BeforeUnloadEvent) => {
            event.preventDefault();
            event.returnValue = '';
        };
        window.addEventListener('beforeunload', warn);
        return () => window.removeEventListener('beforeunload', warn);
    }, [hasDraft]);

    function record(design: Design) {
        setDocumentUrl(design.document_id);
        const title = design.nodes.find((node) => node.role === 'title');
        const entry = {
            id: design.document_id,
            title:
                title?.node_type === 'text'
                    ? title.lines.map((line) => line.text).join('')
                    : design.document_id,
        };
        const list = [entry, ...recentDesigns().filter((item) => item.id !== entry.id)].slice(
            0,
            10,
        );
        setRecent(list);
        try {
            localStorage.setItem(RECENT_KEY, JSON.stringify(list));
            setStorageNotice('');
        } catch {
            setStorageNotice('最近记录未能写入浏览器，可通过当前网址继续打开设计。');
        }
    }

    function adopt(design: Design, svg: string | null) {
        setProposalView(null);
        setHistoryView(null);
        const sameProject = active.current?.design.document_id === design.document_id;
        const next = { design, svg };
        active.current = next;
        setSession(next);
        setSelected((id) =>
            sameProject && design.nodes.some((node) => node.node_id === id)
                ? id
                : (design.nodes.find((node) => node.role === 'title')?.node_id ??
                  design.nodes[0]?.node_id ??
                  null),
        );
        record(design);
        if (design.brand) {
            const url = new URL(location.href);
            url.searchParams.delete('proposal');
            history.replaceState(null, '', url);
            setPanel(current => brandAllowsPanel(design, current) ? current : 'inspector');
        } else if (!sameProject)
            setPanel((current) =>
                current === 'proposals' && !new URL(location.href).searchParams.has('proposal')
                    ? 'inspector'
                    : current,
            );
    }

    const open = useCallback(async (
        id: string,
        { discardConfirmed = false, reveal = false } = {},
    ) => {
        // All navigation paths (including popstate) share the same guard. Only
        // controls explicitly labelled as discarding the draft may bypass the prompt.
        if (writing.current || (!discardConfirmed && (receipt.current || !confirmDiscardDraft()))) {
            if (active.current) setDocumentUrl(active.current.design.document_id);
            return;
        }
        loadController.current?.abort();
        const controller = new AbortController();
        loadController.current = controller;
        const sequence = ++loadSequence.current;
        setBusy('load');
        setNotice(null);
        try {
            const design = await readDesign(id.trim(), controller.signal);
            if (design.document_id !== id.trim())
                throw new CanvasError('INVALID_RESPONSE', '载入的设计与所选标识不一致。');
            if (active.current?.design.document_id === design.document_id)
                assertSameBrand(active.current.design, design);
            let svg: string | null = null;
            let previewError: Notice | null = null;
            try {
                svg = await readPreview(design, controller.signal);
            } catch (error) {
                previewError = {
                    ...describe(error),
                    code: 'PREVIEW_FAILED',
                    text: '设计已载入，预览加载失败。请重试预览。',
                };
            }
            if (sequence !== loadSequence.current || controller.signal.aborted) return;
            resetDrafts();
            adopt(design, svg);
            receipt.current = null;
            setFailedEdit(null);
            setNotice(previewError);
            revealStage.current = reveal && svg !== null;
        } catch (error) {
            if (sequence === loadSequence.current && !controller.signal.aborted) {
                if (active.current) setDocumentUrl(active.current.design.document_id);
                setNotice(describe(error));
            }
        } finally {
            if (sequence === loadSequence.current) setBusy(null);
        }
    }, [confirmDiscardDraft]);

    useEffect(() => {
        const initial = new URL(location.href).searchParams.get('document');
        if (initial) void open(initial);
        const navigate = () => {
            const id = new URL(location.href).searchParams.get('document');
            if (writing.current) {
                if (active.current) setDocumentUrl(active.current.design.document_id);
                return;
            }
            if (id) void open(id);
        };
        window.addEventListener('popstate', navigate);
        return () => {
            window.removeEventListener('popstate', navigate);
            loadController.current?.abort();
        };
    }, [open]);

    async function create(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (writing.current || receipt.current) return;
        const formElement = event.currentTarget;
        const data = new FormData(formElement);
        const image = data.get('product');
        if (!(image instanceof File) || !image.size || image.size > 8 * 1024 * 1024) {
            setNotice({ code: 'INVALID_IMAGE', text: '请选择大小不超过8 MB的商品图片。' });
            return;
        }
        if (!confirmDiscardDraft()) return;
        if (!String(data.get('cta') ?? '').trim()) data.delete('cta');
        writing.current = true;
        ++loadSequence.current;
        loadController.current?.abort();
        setBusy('create');
        setNotice(null);
        try {
            const design = await createDesign(data);
            resetDrafts();
            adopt(design, null);
            formElement.reset();
            try {
                adopt(design, await readPreview(design));
                revealStage.current = true;
            } catch {
                setNotice({
                    code: 'PREVIEW_FAILED',
                    text: '设计已保存，预览加载失败。请重试预览。',
                });
            }
        } catch (error) {
            setNotice(describe(error));
        } finally {
            writing.current = false;
            setBusy(null);
        }
    }

    async function submit(operations: Operation[]): Promise<boolean> {
        if (!active.current || writing.current || receipt.current) return false;
        const design = active.current.design;
        if (!allowsCanvasOperations(design, operations)) {
            setNotice({ code: 'BRAND_OPERATION_UNSUPPORTED', text: '此品牌设计目前仅允许标题/副标题及历史操作。' });
            return false;
        }
        return write({
            kind: 'command',
            id: design.document_id,
            request: {
                command_id: crypto.randomUUID(),
                expected_revision: design.revision,
                actor: 'user',
                operations,
            },
        });
    }

    async function applySuggestion(proposalId: string): Promise<boolean> {
        if (!active.current || active.current.design.brand || writing.current || receipt.current) return false;
        return write({ kind: 'proposal', id: active.current.design.document_id, proposalId });
    }

    async function write(attempt: FailedEdit): Promise<boolean> {
        if (writing.current || active.current?.design.document_id !== attempt.id) return false;
        const before = active.current.design;
        if (before.brand && (attempt.kind !== 'command' ||
            !allowsCanvasOperations(before, attempt.request.operations))) return false;
        writing.current = true;
        ++loadSequence.current;
        loadController.current?.abort();
        setBusy('save');
        setNotice(null);
        let acknowledged = false;
        try {
            const updated =
                attempt.kind === 'command'
                    ? await editDesign(attempt.id, attempt.request)
                    : await applyProposal(attempt.id, attempt.proposalId);
            assertSameBrand(before, updated);
            acknowledged = true;
            receipt.current = null;
            setFailedEdit(null);
            if (
                attempt.kind === 'proposal' ||
                attempt.request.operations.some((op) => op.op === 'restore_revision')
            )
                resetDrafts();
            adopt(updated, null);
            try {
                adopt(updated, await readPreview(updated));
            } catch {
                setNotice({
                    code: 'PREVIEW_FAILED',
                    text: '修改已保存，预览加载失败。请重试预览。',
                });
            }
            return true;
        } catch (error) {
            const problem = describe(error);
            if (!acknowledged && ['CONNECTION_FAILED', 'INVALID_RESPONSE'].includes(problem.code)) {
                receipt.current = attempt;
                setFailedEdit(attempt);
                setNotice({
                    code: 'RESULT_UNKNOWN',
                    text: '保存结果待确认。可重试原请求，或载入最新版本核对。',
                });
            } else {
                receipt.current = null;
                setFailedEdit(null);
                setNotice(problem);
            }
            return false;
        } finally {
            writing.current = false;
            setBusy(null);
        }
    }

    async function completeBackgroundApplication(
        token: string,
        candidate?: BackgroundReceipt,
    ): Promise<boolean> {
        const snapshot = active.current?.design;
        if (!snapshot || snapshot.brand || writing.current || receipt.current || busy || hasDraft) return false;
        writing.current = true;
        ++loadSequence.current;
        loadController.current?.abort();
        setBusy('save');
        setNotice(null);
        try {
            let identity: BackgroundApplicationIdentity;
            let minimum: number;
            if (candidate) {
                if (
                    candidate.document_id !== snapshot.document_id ||
                    candidate.revision !== snapshot.revision ||
                    candidate.status !== 'EXECUTED' ||
                    typeof candidate.candidate_sha256 !== 'string'
                ) throw new Error('候选与当前设计不一致。');
                identity = {
                    document_id: candidate.document_id, revision: candidate.revision,
                    operation_id: candidate.operation_id, candidate_sha256: candidate.candidate_sha256,
                };
                // Persist before sending the mutation, including across a page reload.
                retainPendingApplication(sessionStorage, identity);
                try {
                    const applied = await applyBackgroundCandidate(candidate, true, token, request);
                    minimum = applied.design.revision;
                } catch (error) {
                    // These explicit server denials precede repository invocation.
                    // Only clear the identity newly retained by this call. Never
                    // clear a previous uncertain attempt or a failed GET recovery.
                    if (error instanceof CanvasError && [
                        'MASK_APPLY_DISABLED',
                        'DESIGN_REVIEWER_FORBIDDEN',
                        'DESIGN_REVIEWER_UNAUTHENTICATED',
                        'VLM_REVIEWER_REQUIRED',
                        'DESIGN_REVIEWER_CONFIG_INVALID',
                    ].includes(error.code)) {
                        clearPendingApplication(sessionStorage, identity);
                        setNotice(describe(error));
                        return false;
                    }
                    throw error;
                }
            } else {
                const pending = readPendingApplication(sessionStorage, snapshot.document_id);
                if (!pending) throw new Error('没有待核对的应用操作。');
                identity = pending;
                const recovered = await readBackgroundApplication(identity, token, request);
                minimum = recovered.currentRevision;
            }
            // A replay or historical receipt must never overwrite a newer head.
            const latest = await readDesign(identity.document_id);
            assertApplicationHead(identity, latest, Math.max(minimum, snapshot.revision));
            let svg: string | null = null;
            try {
                svg = await readPreview(latest);
            } catch {
                setNotice({ code: 'PREVIEW_FAILED', text: '应用已确认，最新版本预览加载失败。请重试预览。' });
            }
            clearPendingApplication(sessionStorage, identity);
            resetDrafts();
            adopt(latest, svg);
            setPanel('inspector');
            return true;
        } catch {
            // The application may have committed. Preserve its identity, do not retry POST.
            setNotice({ code: 'BACKGROUND_APPLICATION_UNCONFIRMED',
                text: '应用结果尚未核对。请在背景局部修复中查询原应用记录，不要重复提交。' });
            return false;
        } finally {
            writing.current = false;
            setBusy(null);
        }
    }

    async function retryPreview() {
        if (!active.current || writing.current) return;
        const snapshot = active.current;
        const sequence = ++loadSequence.current;
        setBusy('load');
        try {
            const svg = await readPreview(snapshot.design);
            if (sequence === loadSequence.current) {
                adopt(snapshot.design, svg);
                setNotice(null);
                revealStage.current = true;
            }
        } catch (error) {
            if (sequence === loadSequence.current)
                setNotice({ ...describe(error), code: 'PREVIEW_FAILED' });
        } finally {
            if (sequence === loadSequence.current) setBusy(null);
        }
    }

    const design = session?.design;
    const displayed = historyView?.design ?? proposalView?.proposal.candidate ?? design;
    const node = design?.nodes.find((item) => item.node_id === selected);
    const writeDisabled = Boolean(busy || failedEdit);
    return (
        <div className="canvas-app">
            <header className="canvas-topbar">
                <a className="canvas-back" href="/" aria-label="返回工作台">
                    <ArrowLeft size={17} />
                    <span>工作台</span>
                </a>
                <div className="canvas-brand">
                    <Layers3 size={22} />
                    <h1>图层画布</h1>
                </div>
                <div className="canvas-save-status" role="status">
                    {busy === 'save'
                        ? '正在保存…'
                        : busy === 'create'
                          ? '正在创建…'
                          : busy === 'load'
                            ? '正在载入…'
                            : failedEdit
                              ? '保存待核对'
                              : design
                                ? historyView
                                    ? `历史预览 · 版本 ${historyView.design.revision} · 当前版本 ${design.revision}`
                                    : proposalView
                                      ? `建议预览 · 基于版本 ${proposalView.proposal.base_revision}`
                                      : `${hasDraft ? '有未保存的属性修改' : '已保存'} · 版本 ${design.revision}`
                                : '准备创作'}
                </div>
                <div className="canvas-history-actions">
                    <button
                        type="button"
                        aria-pressed={panel === 'agent'}
                        disabled={!design || !brandAllowsPanel(design, 'agent') || Boolean(busy)}
                        onClick={() => {
                            toggleTool('agent');
                            setProposalView(null);
                            setHistoryView(null);
                        }}
                    >
                        AI 修改
                    </button>
                    <button
                        type="button"
                        aria-pressed={panel === 'repair'}
                        disabled={!design || !brandAllowsPanel(design, 'repair') || writeDisabled || hasDraft}
                        onClick={() => {
                            toggleTool('repair');
                            setProposalView(null);
                            setHistoryView(null);
                        }}
                    >
                        视觉修复
                    </button>
                    <button
                        type="button"
                        aria-pressed={panel === 'backgroundRepair'}
                        disabled={!design || !brandAllowsPanel(design, 'backgroundRepair') || writeDisabled || hasDraft}
                        onClick={() => {
                            toggleTool('backgroundRepair');
                            setProposalView(null);
                            setHistoryView(null);
                        }}
                    >
                        背景局部修复
                    </button>
                    <button
                        type="button"
                        aria-pressed={panel === 'proposals'}
                        disabled={!design || !brandAllowsPanel(design, 'proposals') || Boolean(busy)}
                        onClick={() => {
                            toggleTool('proposals');
                            setProposalView(null);
                            setHistoryView(null);
                        }}
                    >
                        修改建议
                    </button>
                    <button
                        type="button"
                        aria-pressed={panel === 'export'}
                        disabled={
                            !design ||
                            !session?.svg ||
                            writeDisabled ||
                            hasDraft ||
                            Boolean(proposalView) ||
                            Boolean(historyView)
                        }
                        onClick={() => {
                            toggleTool('export');
                        }}
                    >
                        审核与导出
                    </button>
                    <button
                        type="button"
                        aria-pressed={panel === 'history'}
                        disabled={!design || Boolean(busy)}
                        onClick={() => {
                            toggleTool('history');
                            setProposalView(null);
                            setHistoryView(null);
                        }}
                    >
                        历史版本
                    </button>
                    <button
                        type="button"
                        aria-label="撤销修改"
                        disabled={
                            !design ||
                            writeDisabled ||
                            Boolean(proposalView) ||
                            panel === 'export' ||
                            panel === 'history' ||
                            panel === 'repair'
                        }
                        onClick={() => void submit([{ op: 'undo' }])}
                    >
                        <Undo2 size={17} />
                        <span>撤销</span>
                    </button>
                    <button
                        type="button"
                        aria-label="重做修改"
                        disabled={
                            !design ||
                            writeDisabled ||
                            Boolean(proposalView) ||
                            panel === 'export' ||
                            panel === 'history' ||
                            panel === 'repair'
                        }
                        onClick={() => void submit([{ op: 'redo' }])}
                    >
                        <Redo2 size={17} />
                        <span>重做</span>
                    </button>
                </div>
            </header>
            {notice && (
                <div className="canvas-notice" role="alert">
                    <span>{notice.text}</span>
                    {failedEdit && (
                        <button
                            type="button"
                            disabled={Boolean(busy)}
                            onClick={() => void write(failedEdit)}
                        >
                            重试原保存请求
                        </button>
                    )}
                    {design && (failedEdit || notice.code === 'REVISION_CONFLICT') && (
                        <button
                            type="button"
                            disabled={Boolean(busy)}
                            onClick={() => void open(design.document_id, { discardConfirmed: true })}
                        >
                            放弃草稿并载入最新版本
                        </button>
                    )}
                    {notice.code === 'PREVIEW_FAILED' && (
                        <button
                            type="button"
                            disabled={Boolean(busy)}
                            onClick={() => void retryPreview()}
                        >
                            重试预览
                        </button>
                    )}
                </div>
            )}
            <main className="canvas-layout">
                <aside className="canvas-library" aria-label="设计与图层">
                    <details className="canvas-create" open={!session}>
                        <summary>
                            <ImagePlus size={18} />
                            新建设计
                        </summary>
                        <form onSubmit={(event) => void create(event)}>
                            <fieldset disabled={writeDisabled}>
                                <label className="canvas-upload">
                                    商品图片
                                    <input
                                        aria-label="商品图片"
                                        name="product"
                                        type="file"
                                        accept="image/png,image/jpeg,image/webp"
                                        required
                                    />
                                    <small>PNG、JPG、WebP，最大8 MB</small>
                                </label>
                                <label className="canvas-field">
                                    主标题
                                    <input
                                        name="title"
                                        aria-label="新设计主标题"
                                        maxLength={35}
                                        placeholder="例如，夏日清凉特惠"
                                        required
                                    />
                                </label>
                                <label className="canvas-field">
                                    活动价（元）
                                    <input
                                        name="price"
                                        aria-label="新设计活动价"
                                        inputMode="decimal"
                                        pattern="[0-9]{1,6}(\.[0-9]{1,2})?"
                                        placeholder="99.90"
                                        required
                                    />
                                </label>
                                <label className="canvas-field">
                                    按钮文案（可选）
                                    <input
                                        name="cta"
                                        aria-label="新设计按钮文案"
                                        maxLength={12}
                                        placeholder="例如，立即选购"
                                    />
                                </label>
                                <button className="canvas-primary" type="submit">
                                    创建画布
                                </button>
                            </fieldset>
                        </form>
                    </details>
                    <TemplatePreviewPanel />
                    <details className="canvas-open">
                        <summary>打开已有设计</summary>
                        <form
                            onSubmit={(event) => {
                                event.preventDefault();
                                void open(openId, { reveal: true });
                            }}
                        >
                            <label className="canvas-field">
                                设计 ID
                                <input
                                    aria-label="打开设计 ID"
                                    value={openId}
                                    onChange={(event) => setOpenId(event.target.value)}
                                    required
                                />
                            </label>
                            <button type="submit" disabled={writeDisabled}>
                                打开设计
                            </button>
                        </form>
                        {recent.length > 0 && (
                            <div className="canvas-recent">
                                <h3>最近打开</h3>
                                {recent.map((item) => (
                                    <button
                                        key={item.id}
                                        type="button"
                                        title={item.id}
                                        disabled={writeDisabled}
                                        onClick={() => void open(item.id, { reveal: true })}
                                    >
                                        {item.title}
                                    </button>
                                ))}
                            </div>
                        )}
                    </details>
                    {storageNotice && (
                        <p className="canvas-hint" role="status">
                            {storageNotice}
                        </p>
                    )}
                    <DesignLibrary
                        currentId={design?.document_id ?? null}
                        revision={design?.revision ?? null}
                        disabled={writeDisabled}
                        onOpen={(id) => void open(id, { reveal: true })}
                    />
                    {design && (
                        <section className="canvas-layer-list" aria-label="图层列表">
                            <h2>
                                图层<span>{design.nodes.length}</span>
                            </h2>
                            {[...(displayed?.nodes ?? design.nodes)].reverse().map((item) => (
                                <button
                                    key={item.node_id}
                                    type="button"
                                    className={item.node_id === selected ? 'is-selected' : ''}
                                    aria-pressed={item.node_id === selected}
                                    aria-label={`选择${layerName(item)}图层`}
                                    disabled={Boolean(busy)}
                                    onClick={() => setSelected(item.node_id)}
                                >
                                    <span className="canvas-layer-symbol">
                                        {item.node_type === 'text'
                                            ? 'T'
                                            : item.node_type === 'image'
                                              ? '▧'
                                              : '▭'}
                                    </span>
                                    <span>{layerName(item)}</span>
                                    {(item.locked || (design.brand && !brandCopyEditable(item))) && <LockKeyhole size={14} />}
                                </button>
                            ))}
                        </section>
                    )}
                    {design?.brand && (
                        <section className="canvas-project-info" aria-label="品牌绑定">
                            <strong>品牌绑定 · {design.brand.brand_id} v{design.brand.version}</strong>
                            <p className="canvas-hint">可编辑标题/副标题；布局和品牌保护角色固定。AI 修改、建议和修复暂未开放。</p>
                            <details>
                                <summary>查看品牌规范</summary>
                                <p>背景 {design.brand.palette.background} · 文案 {design.brand.palette.foreground} · 强调 {design.brand.palette.accent}</p>
                                <p>Noto Sans CJK SC · {design.brand.font_weights.join(' / ')}</p>
                                <code style={{ overflowWrap: 'anywhere' }}>{design.brand.digest}</code>
                            </details>
                        </section>
                    )}
                    {design && (
                        <div className="canvas-project-info">
                            <label className="canvas-field">
                                设计 ID
                                <input
                                    aria-label="当前设计 ID"
                                    readOnly
                                    value={design.document_id}
                                />
                            </label>
                            <a href={previewUrl(design)} target="_blank" rel="noreferrer">
                                打开 SVG 预览
                                <ExternalLink size={13} />
                            </a>
                        </div>
                    )}
                </aside>
                {session ? (
                    <Stage
                        stageRef={stage}
                        returnToPanel={panel === 'proposals' || panel === 'history' ? {
                            label: panel === 'proposals' ? '返回修改建议' : '返回历史版本',
                            status: historyView
                                ? `只读历史预览 · 版本 ${historyView.design.revision}`
                                : proposalView
                                  ? `只读建议预览 · 基于版本 ${proposalView.proposal.base_revision}`
                                  : `当前保存版本 ${session.design.revision}`,
                            onReturn: () => requestHandoff('panel'),
                        } : undefined}
                        design={displayed ?? session.design}
                        svg={historyView?.svg ?? proposalView?.svg ?? session.svg}
                        selected={selected}
                        busy={Boolean(busy)}
                        readOnly={Boolean(
                            proposalView || failedEdit || panel === 'export' || panel === 'history' || panel === 'repair',
                        )}
                        onSelect={setSelected}
                        onEdit={submit}
                    />
                ) : (
                    <section className="canvas-empty">
                        <div className="canvas-empty-paper">
                            <ImagePlus size={42} strokeWidth={1} />
                        </div>
                        <h2>从一张商品图开始</h2>
                        <p>上传图片，填写标题和活动价，即可创建可编辑的海报。</p>
                    </section>
                )}
                {design && brandAllowsPanel(design, 'backgroundRepair') && panel === 'backgroundRepair' ? (
                    <BackgroundRepairPanel
                        panelRef={toolPanel}
                        key={`${design.document_id}:${design.revision}`}
                        design={design}
                        disabled={writeDisabled || hasDraft}
                        onClose={closeTool}
                        onApply={(candidate, token) => completeBackgroundApplication(token, candidate)}
                        onRecover={(token) => completeBackgroundApplication(token)}
                    />
                ) : design && brandAllowsPanel(design, 'repair') && panel === 'repair' ? (
                    <RepairPanel
                        panelRef={toolPanel}
                        key={`${design.document_id}:${design.revision}`}
                        design={design}
                        disabled={writeDisabled || hasDraft}
                        onClose={closeTool}
                        onProposal={(id) => {
                            const url = new URL(location.href);
                            url.searchParams.set('proposal', id);
                            history.replaceState(null, '', url);
                            setProposalView(null);
                            setPanel('proposals');
                            requestHandoff('panel');
                        }}
                    />
                ) : design && brandAllowsPanel(design, 'agent') && panel === 'agent' ? (
                    <AgentPanel
                        panelRef={toolPanel}
                        key={design.document_id}
                        design={design}
                        busy={writeDisabled}
                        drafts={agentDrafts.current}
                        onClose={closeTool}
                        onProposal={(id) => {
                            const url = new URL(location.href);
                            url.searchParams.set('proposal', id);
                            history.replaceState(null, '', url);
                            setPanel('proposals');
                            requestHandoff('panel');
                            setProposalView(null);
                        }}
                    />
                ) : design && panel === 'history' ? (
                    <HistoryPanel
                        panelRef={toolPanel}
                        key={`${design.document_id}:${design.revision}`}
                        design={design}
                        busy={writeDisabled}
                        hasDraft={hasDraft}
                        view={historyView}
                        onPreview={previewHistory}
                        onRestore={(revision) => submit([{ op: 'restore_revision', revision }])}
                        onReload={() => void open(design.document_id, { discardConfirmed: true })}
                        onClose={() => {
                            setHistoryView(null);
                            closeTool();
                        }}
                    />
                ) : design && panel === 'export' ? (
                    <ExportPanel
                        panelRef={toolPanel}
                        key={`${design.document_id}:${design.revision}`}
                        design={design}
                        disabled={writeDisabled || hasDraft || !session?.svg}
                        onClose={closeTool}
                    />
                ) : design && brandAllowsPanel(design, 'proposals') && panel === 'proposals' ? (
                    <ProposalPanel
                        panelRef={toolPanel}
                        key={design.document_id}
                        design={design}
                        busy={writeDisabled}
                        hasDraft={hasDraft}
                        onPreview={previewProposal}
                        onApply={applySuggestion}
                        onClose={() => {
                            closeTool();
                            setProposalView(null);
                            const url = new URL(location.href);
                            url.searchParams.delete('proposal');
                            history.replaceState(null, '', url);
                        }}
                    />
                ) : design && node ? (
                    <Inspector
                        panelRef={toolPanel}
                        key={`${design.document_id}:${inspectorEpoch}:${node.node_id}`}
                        design={design}
                        node={node}
                        busy={writeDisabled}
                        onEdit={submit}
                        drafts={drafts.current}
                        onDirtyChange={markDirty}
                    />
                ) : (
                    <aside ref={toolPanel} tabIndex={-1} aria-label="图层属性" className="canvas-inspector canvas-inspector-empty">
                        <h2>图层属性</h2>
                        <p>选择图层后，在此调整内容、位置和外观。</p>
                    </aside>
                )}
            </main>
        </div>
    );
}
