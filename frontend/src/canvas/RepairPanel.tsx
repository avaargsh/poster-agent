import { useEffect, useRef, useState } from 'react';
import type { Ref } from 'react';
import { request } from './api';
import type { Design } from './api';
import { readRepairPlan, saveRepairDraft } from './repairRequests';
import { validateDraftForDesign } from './repairDraftGuard';
import { appendSession, createSession, listSessions, readSession, sessionPattern } from './repairSessions';
import type { RepairSession, SessionSummary } from './repairSessions';
import { ocrPattern, readUnifiedReview } from './unifiedReview';
import { listInspections, matchingOcrRuns } from './inspectionDiscovery';
import type { InspectionKind, InspectionRun } from './inspectionDiscovery';
import { prepareInspection, submitInspection, readInspection } from './inspectionExecution';
import type { PreparedInspection } from './inspectionExecution';
import { executeJointInspection } from './jointInspection';

type Plan = Awaited<ReturnType<typeof readRepairPlan>>;
const trendLabels = {
    INCOMPARABLE: '不可比较', NO_FINDINGS: '未报告发现', MIXED: '有改善也有退化',
    IMPROVED: '观察结果改善', REGRESSED: '观察结果退化', UNCHANGED: '观察结果未变',
} as const;
const reasonLabels = {
    RUN_NOT_EXECUTED: '检测未确认执行', INVALID_REVISION_ORDER: '版本顺序不正确',
    SOURCE_CONTEXT_CHANGED: '模型或渲染环境已变化', BACKGROUND_TRANSITION_MISMATCH: '背景变更证据不匹配',
    ASSETS_CHANGED: '资产变化未经证明', SAME_RASTER: '栅格没有变化',
    PRIOR_REVIEW_REQUIRED: '先前轮次需要人工复核', ROUND_LIMIT_EXCEEDED: '已超过轮次预算',
    ROUND_LIMIT_REACHED: '已达到轮次上限',
} as const;

export function RepairPanel({
    panelRef,
    design,
    disabled,
    onProposal,
    onClose,
}: {
    panelRef: Ref<HTMLElement>;
    design: Design;
    disabled: boolean;
    onProposal: (id: string) => void;
    onClose: () => void;
}) {
    const [operationId, setOperationId] = useState('');
    const [token, setToken] = useState('');
    const [ocrId, setOcrId] = useState('');
    const [visualRuns, setVisualRuns] = useState<InspectionRun[]>([]);
    const [ocrRuns, setOcrRuns] = useState<InspectionRun[]>([]);
    const [visualCursor, setVisualCursor] = useState<string | null>(null);
    const [ocrCursor, setOcrCursor] = useState<string | null>(null);
    const [inspectionsListed, setInspectionsListed] = useState(false);
    const [joint, setJoint] = useState<Awaited<ReturnType<typeof readUnifiedReview>> | null>(null);
    const [plan, setPlan] = useState<Plan | null>(null);
    const [sessionId, setSessionId] = useState('');
    const [session, setSession] = useState<RepairSession | null>(null);
    const [entries, setEntries] = useState<SessionSummary[]>([]);
    const [cursor, setCursor] = useState<string | null>(null);
    const [listed, setListed] = useState(false);
    const [maxRounds, setMaxRounds] = useState(3);
    const [pendingInspection, setPendingInspection] = useState<PreparedInspection | null>(null);
    const [inspectionStatus, setInspectionStatus] = useState('');
    const [jointOcrForPending, setJointOcrForPending] = useState('');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const controller = useRef<AbortController | null>(null);
    const scope = {
        document_id: design.document_id,
        revision: design.revision,
        operation_id: operationId,
    };

    useEffect(() => {
        return () => controller.current?.abort();
    }, []);

    async function perform(action: (signal: AbortSignal) => Promise<void>) {
        if (controller.current || disabled) return;
        const current = new AbortController();
        controller.current = current;
        setBusy(true);
        setError('');
        try {
            await action(current.signal);
        } catch (reason) {
            if (!current.signal.aborted)
                setError(reason instanceof Error ? reason.message : '请求结果待核对。');
        } finally {
            if (controller.current === current) controller.current = null;
            if (!current.signal.aborted) setBusy(false);
        }
    }

    function selectVisual(id: string) {
        setOperationId(id);
        setOcrId('');
        setPlan(null);
        setJoint(null);
        setError('');
    }

    function selectOcr(id: string) {
        setOcrId(id);
        setPlan(null);
        setJoint(null);
        setError('');
    }

    function recordInspection(prepared: PreparedInspection, status: string) {
        setInspectionStatus(status);
        if (status !== 'EXECUTING') {
            setPendingInspection(null);
            setJointOcrForPending('');
            if (status === 'EXECUTED') {
                if (prepared.kind === 'visual') {
                    selectVisual(prepared.operation_id);
                    if (jointOcrForPending) setOcrId(jointOcrForPending);
                } else selectOcr(prepared.operation_id);
            }
        }
    }

    function executeInspection(kind: InspectionKind) {
        if (pendingInspection || controller.current || disabled) return;
        setJointOcrForPending('');
        setPlan(null);
        setJoint(null);
        setInspectionStatus('');
        void perform(async (signal) => {
            const id = (kind === 'ocr' ? 'ocr_' : 'vlm_') + crypto.randomUUID().replaceAll('-', '');
            const prepared = await prepareInspection(scope, kind, id, token, request, signal);
            if (signal.aborted) return;
            setPendingInspection(prepared);
            setInspectionStatus('SUBMITTED');
            const receipt = await submitInspection(prepared, token,
                (path, init, read) => request(path, init, read, 180000), signal);
            if (!signal.aborted) recordInspection(prepared, receipt.status);
        });
    }

    function executeBoth() {
        if (pendingInspection || controller.current || disabled) return;
        setOperationId('');
        setOcrId('');
        setPlan(null);
        setJoint(null);
        setInspectionStatus('');
        setJointOcrForPending('');
        void perform(async (signal) => {
            const ids = {
                ocr: 'ocr_' + crypto.randomUUID().replaceAll('-', ''),
                visual: 'vlm_' + crypto.randomUUID().replaceAll('-', ''),
            };
            await executeJointInspection(scope, ids, token, request,
                (path, init, read) => request(path, init, read, 180000),
                prepared => {
                    setPendingInspection(prepared);
                    setJointOcrForPending(prepared.kind === 'visual' ? ids.ocr : '');
                    setInspectionStatus(prepared.kind === 'ocr' ? 'OCR_SUBMITTED' : 'VLM_SUBMITTED');
                },
                (prepared, status) => {
                    setInspectionStatus((prepared.kind === 'ocr' ? 'OCR_' : 'VLM_') + status);
                    if (status !== 'EXECUTING') {
                        setPendingInspection(null);
                        setJointOcrForPending('');
                    }
                    if (status === 'EXECUTED') {
                        if (prepared.kind === 'ocr') setOcrId(ids.ocr);
                        else {
                            setOperationId(ids.visual);
                            setOcrId(ids.ocr);
                        }
                    }
                }, signal);
        });
    }

    function reconcileInspection() {
        if (!pendingInspection) return;
        const prepared = pendingInspection;
        void perform(async (signal) => {
            const receipt = await readInspection(prepared, token, request, signal);
            if (!signal.aborted) recordInspection(prepared, receipt.status);
        });
    }

    function discoverInspections() {
        setVisualRuns([]);
        setOcrRuns([]);
        setVisualCursor(null);
        setOcrCursor(null);
        setInspectionsListed(false);
        setPlan(null);
        setJoint(null);
        void perform(async (signal) => {
            const visual = await listInspections(scope, 'visual', token, request, undefined, signal);
            const ocr = await listInspections(scope, 'ocr', token, request, undefined, signal);
            if (signal.aborted) return;
            setVisualRuns(visual.runs);
            setOcrRuns(ocr.runs);
            setVisualCursor(visual.next_cursor);
            setOcrCursor(ocr.next_cursor);
            setInspectionsListed(true);
        });
    }

    function moreInspections(kind: InspectionKind, after: string) {
        void perform(async (signal) => {
            const page = await listInspections(scope, kind, token, request, after, signal);
            if (signal.aborted) return;
            if (kind === 'visual') {
                setVisualRuns(previous => [...previous, ...page.runs].slice(-100));
                setVisualCursor(page.next_cursor);
            } else {
                setOcrRuns(previous => [...previous, ...page.runs].slice(-100));
                setOcrCursor(page.next_cursor);
            }
        });
    }

    function load() {
        setPlan(null);
        setJoint(null);
        void perform(async (signal) => {
            const review = ocrId ? await readUnifiedReview(scope, ocrId, token, request, signal) : null;
            const next = ocrId ? review?.plan ?? null : await readRepairPlan(scope, token, request, signal);
            if (signal.aborted) return;
            if (next?.proposal) validateDraftForDesign(next.proposal, design);
            setJoint(review);
            setPlan(next);
        });
    }

    function save() {
        if (!plan?.proposal) return;
        void perform(async (signal) => {
            const refreshed = ocrId ? await readUnifiedReview(scope, ocrId, token, request, signal) : null;
            const current = ocrId ? refreshed?.plan : plan;
            if (!current?.proposal || JSON.stringify(current.proposal) !== JSON.stringify(plan.proposal))
                throw new Error('修复建议已变化，请重新读取联合检查。');
            validateDraftForDesign(current.proposal, design);
            const id = await saveRepairDraft(scope, current, request, signal);
            if (!signal.aborted) onProposal(id);
        });
    }

    function discover(after?: string) {
        void perform(async (signal) => {
            const page = await listSessions(design.document_id, token, request, after, signal);
            if (signal.aborted) return;
            setEntries(page.sessions);
            setCursor(page.next_cursor);
            setListed(true);
        });
    }

    function open(id: string) {
        setSessionId(id);
        setSession(null);
        void perform(async (signal) => {
            const next = await readSession(design.document_id, id, token, request, signal);
            if (!signal.aborted) setSession(next);
        });
    }

    function start() {
        void perform(async (signal) => {
            const next = await createSession(design.document_id, sessionId, {
                revision: design.revision, operation_id: operationId,
            }, maxRounds, token, request, signal);
            if (!signal.aborted) setSession(next);
        });
    }

    function append() {
        if (!session) return;
        void perform(async (signal) => {
            const next = await appendSession(design.document_id, session, {
                revision: design.revision, operation_id: operationId,
            }, token, request, signal);
            if (!signal.aborted) setSession(next);
        });
    }

    const selectedVisual = visualRuns.find(run => run.operation_id === operationId);
    const matchedOcr = selectedVisual ? matchingOcrRuns(selectedVisual, ocrRuns) : [];
    const validRun = /^vlm_[a-f0-9]{32}$/.test(operationId);
    const canAppend = session?.state === 'OPEN' && session.remaining_rounds > 0 &&
        design.revision === session.current_revision + 1 && validRun &&
        !session.runs.some(run => run.operation_id === operationId);

    return (
        <aside ref={panelRef} tabIndex={-1} className="canvas-inspector canvas-agent" aria-label="视觉修复" aria-busy={busy}>
            <div className="canvas-panel-title">
                <h2>视觉修复</h2>
                <button type="button" disabled={busy} onClick={onClose}>返回属性</button>
            </div>
            <p className="canvas-hint">当前版本 {design.revision}。可执行已审批版本的本地检测，或查询已有检测记录；不会自动修改或发布海报。</p>
            <p className="canvas-hint">可选填入同版本 OCR 检查记录，优先人工核对文字、价格和 CTA；仅允许保存受限字号建议。</p>
            {error && <p role="alert" className="canvas-field-error">{error}</p>}
            <fieldset disabled={busy || disabled}>
                <label className="canvas-field">
                    视觉检查操作 ID
                    <input aria-label="视觉检查操作 ID" value={operationId} maxLength={36}
                        placeholder="vlm_…" onChange={(event) => {
                            selectVisual(event.target.value.trim());
                        }} />
                </label>
                <label className="canvas-field">
                    OCR 检查操作 ID（可选）
                    <input aria-label="OCR 检查操作 ID" value={ocrId} maxLength={36}
                        placeholder="ocr_…" onChange={event => {
                            selectOcr(event.target.value.trim());
                        }} />
                </label>
                <label className="canvas-field">
                    导出审核凭据
                    <input type="password" autoComplete="off" value={token}
                        aria-label="视觉修复审核凭据" disabled={!!pendingInspection} onChange={(event) => {
                            setToken(event.target.value);
                            setOperationId('');
                            setOcrId('');
                            setVisualRuns([]);
                            setOcrRuns([]);
                            setVisualCursor(null);
                            setOcrCursor(null);
                            setInspectionsListed(false);
                            setJoint(null);
                            setSession(null);
                            setSessionId('');
                            setEntries([]);
                            setCursor(null);
                            setListed(false);
                            setPlan(null);
                            setError('');
                        }} />
                </label>
                <h3>执行当前版本检测</h3>
                <p className="canvas-hint">需要当前版本已审批，且本地模型已启用。执行只记录检测证据，不代表质量通过。</p>
                <button type="button" disabled={!token.trim() || !!pendingInspection}
                    onClick={() => executeInspection('ocr')}>执行 OCR 检测</button>
                <button type="button" disabled={!token.trim() || !!pendingInspection}
                    onClick={() => executeInspection('visual')}>执行 VLM 检测</button>
                <button type="button" disabled={!token.trim() || !!pendingInspection}
                    onClick={executeBoth}>一键联合检测（OCR + VLM）</button>
                <p className="canvas-hint">先执行 OCR，再执行同源视觉检测。未确认完成时停止，不自动重试或继续；核对原记录后可单独执行剩余检测。</p>
                {inspectionStatus && <p className="canvas-hint" role="status">检测状态：{inspectionStatus}</p>}
                {pendingInspection && (
                    <>
                        <p className="canvas-hint">操作 ID：{pendingInspection.operation_id}。请求中断时只查询此记录，不自动重新执行。</p>
                        <button type="button" disabled={!token.trim()} onClick={reconcileInspection}>核对原检测状态</button>
                        <button type="button" onClick={() => {
                            if (window.confirm('结束本地跟踪不会取消服务端执行。请先核对检测历史，避免重复调用模型。确认结束跟踪？')) {
                                setPendingInspection(null);
                                setJointOcrForPending('');
                                setInspectionStatus('TRACKING_ENDED');
                            }
                        }}>结束本地跟踪</button>
                    </>
                )}
                <button type="button" disabled={!token.trim()} onClick={discoverInspections}>查询当前版本检测记录</button>
                {inspectionsListed && (
                    <>
                        <p className="canvas-hint">仅可选择已完成的视觉记录和同一审批、SVG、PNG、渲染器的 OCR 记录。列表不是验收证明。</p>
                        <h3>视觉检测记录</h3>
                        {visualRuns.length === 0 && <p className="canvas-hint">暂无视觉检测记录。</p>}
                        <ul className="canvas-proposal-changes">
                            {visualRuns.map(run => <li key={run.operation_id}>
                                <button type="button" disabled={run.status !== 'EXECUTED'}
                                    aria-pressed={operationId === run.operation_id} onClick={() => selectVisual(run.operation_id)}>
                                    {run.started_at} · {run.status} · {run.operation_id}
                                </button>
                            </li>)}
                        </ul>
                        {visualCursor && <button type="button" onClick={() => moreInspections('visual', visualCursor)}>更多视觉记录</button>}
                        <h3>同源 OCR 检测</h3>
                        {matchedOcr.length === 0 && <p className="canvas-hint">当前已加载记录中暂无匹配项。</p>}
                        <ul className="canvas-proposal-changes">
                            {matchedOcr.map(run => <li key={run.operation_id}>
                                <button type="button" aria-pressed={ocrId === run.operation_id} onClick={() => selectOcr(run.operation_id)}>
                                    {run.started_at} · {run.operation_id}
                                </button>
                            </li>)}
                        </ul>
                        {ocrCursor && <button type="button" onClick={() => moreInspections('ocr', ocrCursor)}>更多 OCR 记录</button>}
                        <button type="button" onClick={() => selectOcr('')}>仅视觉修复</button>
                    </>
                )}
                <button type="button" disabled={!validRun || !token.trim() || (!!ocrId && !ocrPattern.test(ocrId))}
                    onClick={load}>{ocrId ? '读取联合修复计划' : '读取修复计划'}</button>
                {joint && (
                    <>
                        <h3>联合检测结果</h3>
                        <p className="canvas-hint">{joint.tasks.length ? 'OCR 需优先人工复核，已暂停字号提案。' : '未报告 OCR 待核对任务，不代表质量通过。'}</p>
                        <ul className="canvas-proposal-changes">
                            {joint.tasks.map(task => <li key={task.field}>{task.field} · {task.field_status} · {task.action}</li>)}
                            {joint.observations.map(obs => <li key={obs.finding_id}>{obs.category} · {obs.severity} · {obs.explanation}</li>)}
                        </ul>
                    </>
                )}
                <h3>修复会话</h3>
                <p className="canvas-hint">保存检测历史和轮次预算；打开已有会话后可追加当前版本的复验记录。不会自动修改设计。</p>
                <button type="button" disabled={!token.trim()} onClick={() => discover()}>
                    查询历史会话
                </button>
                {listed && entries.length === 0 && <p className="canvas-hint">暂无可见会话。</p>}
                {entries.length > 0 && (
                    <ul className="canvas-proposal-changes">
                        {entries.map(item => (
                            <li key={item.session_id}>
                                <button type="button" onClick={() => open(item.session_id)}>
                                    {item.session_id} · 版本 {item.current_revision} · 剩余 {item.remaining_rounds} 轮
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
                {cursor && <button type="button" onClick={() => discover(cursor)}>下一页</button>}
                <label className="canvas-field">
                    会话 ID
                    <input value={sessionId} aria-label="修复会话 ID" maxLength={39}
                        onChange={event => { setSessionId(event.target.value.trim()); setSession(null); }} />
                </label>
                <button type="button" onClick={() => {
                    setSessionId('repair_' + crypto.randomUUID().replaceAll('-', ''));
                    setSession(null);
                }}>生成新会话 ID</button>
                <button type="button" disabled={!sessionPattern.test(sessionId) || !token.trim()}
                    onClick={() => open(sessionId)}>读取会话</button>
                <label className="canvas-field">
                    最大修复轮次
                    <select value={maxRounds} onChange={event => setMaxRounds(Number(event.target.value))}>
                        {[1, 2, 3].map(value => <option key={value} value={value}>{value}</option>)}
                    </select>
                </label>
                <button type="button" disabled={!!session || !sessionPattern.test(sessionId) || !validRun || !token.trim()}
                    onClick={start}>创建会话</button>
                {session && (
                    <>
                        <p className="canvas-hint">
                            版本 {session.baseline_revision} → {session.current_revision} ·
                            剩余 {session.remaining_rounds}/{session.max_rounds} 轮 ·
                            {session.state === 'OPEN' ? '可继续记录' : '需要人工复核'}
                        </p>
                        {!session.current_head && <p className="canvas-hint">该记录不是服务端当前版本。</p>}
                        {session.reason && <p className="canvas-hint">复核原因：{reasonLabels[session.reason]}</p>}
                        {session.comparisons.length > 0 && (
                            <>
                                <h3>复验观察趋势</h3>
                                <p className="canvas-hint">仅比较模型报告的发现数量，不代表质量通过或允许发布。</p>
                                <ul className="canvas-proposal-changes">
                                    {session.comparisons.map(item => (
                                        <li key={item.after_operation_id}>
                                            <p>版本 {item.before_revision} → {item.after_revision} · {trendLabels[item.trend]}</p>
                                            {item.reason && <p className="canvas-hint">{reasonLabels[item.reason]}</p>}
                                            {item.background_transition && (
                                                <details>
                                                    <summary>已记录的背景变更证据</summary>
                                                    <p className="canvas-hint" style={{ overflowWrap: 'anywhere' }}>
                                                        操作：{item.background_transition.operation_id}<br />
                                                        原审批：{item.background_transition.source_approval_id}<br />
                                                        新审批：{item.background_transition.result_approval_id}<br />
                                                        原图 SHA-256：{item.background_transition.source_png_sha256}<br />
                                                        新图 SHA-256：{item.background_transition.result_png_sha256}<br />
                                                        渲染器：{item.background_transition.rasterizer}
                                                    </p>
                                                </details>
                                            )}
                                        </li>
                                    ))}
                                </ul>
                            </>
                        )}
                        <ul className="canvas-proposal-changes">
                            {session.runs.map(run => <li key={run.operation_id}>版本 {run.revision} · {run.operation_id}</li>)}
                        </ul>
                        <button type="button" disabled={!canAppend || !token.trim()} onClick={append}>
                            追加当前版本复验
                        </button>
                        <p className="canvas-hint">提交中断时先重新读取会话。历史和剩余轮次不代表质量已通过。</p>
                    </>
                )}
                {plan && (
                    <>
                        <h3>检查发现</h3>
                        {plan.findings.length === 0 && <p className="canvas-hint">未报告发现，不代表质量通过。</p>}
                        <ul className="canvas-proposal-changes">
                            {plan.findings.map((finding) => (
                                <li key={finding.finding_id}>
                                    {finding.finding_id} · {finding.disposition === 'PROPOSAL_DRAFTED' ? '有字号建议' : '人工审核'}
                                    {finding.candidate_node_ids.length > 0 && (
                                        <span> · {finding.candidate_node_ids.join('、')}</span>
                                    )}
                                </li>
                            ))}
                        </ul>
                        {plan.proposal ? (
                            <>
                                <h3>待审字号建议</h3>
                                <ul className="canvas-proposal-changes">
                                    {plan.proposal.operations.map((op) => (
                                        <li key={op.node_id}>{op.node_id} → {op.font_size}</li>
                                    ))}
                                </ul>
                                <button type="button" className="canvas-primary canvas-save" onClick={save}>
                                    保存建议并进入预览
                                </button>
                                <p className="canvas-hint">保存不等于应用。提交中断时可重新读取并保存同一记录，核对已有提案。</p>
                            </>
                        ) : <p className="canvas-hint">当前没有可保存的修复建议，请人工审核。</p>}
                    </>
                )}
            </fieldset>
            {busy && <p role="status" className="canvas-hint">正在处理…</p>}
            {disabled && <p className="canvas-hint">请先处理未保存修改或待核对操作。</p>}
        </aside>
    );
}
