import { useEffect, useRef, useState } from 'react';
import { request } from './api';
import type { Design } from './api';
import { readRepairPlan, saveRepairDraft } from './repairRequests';
import { validateDraftForDesign } from './repairDraftGuard';
import { appendSession, createSession, listSessions, readSession, sessionPattern } from './repairSessions';
import type { RepairSession, SessionSummary } from './repairSessions';

type Plan = Awaited<ReturnType<typeof readRepairPlan>>;

export function RepairPanel({
    design,
    disabled,
    onProposal,
    onClose,
}: {
    design: Design;
    disabled: boolean;
    onProposal: (id: string) => void;
    onClose: () => void;
}) {
    const [operationId, setOperationId] = useState('');
    const [token, setToken] = useState('');
    const [plan, setPlan] = useState<Plan | null>(null);
    const [sessionId, setSessionId] = useState('');
    const [session, setSession] = useState<RepairSession | null>(null);
    const [entries, setEntries] = useState<SessionSummary[]>([]);
    const [cursor, setCursor] = useState<string | null>(null);
    const [listed, setListed] = useState(false);
    const [maxRounds, setMaxRounds] = useState(3);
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

    function load() {
        setPlan(null);
        void perform(async (signal) => {
            const next = await readRepairPlan(scope, token, request, signal);
            if (signal.aborted) return;
            if (next.proposal) validateDraftForDesign(next.proposal, design);
            setPlan(next);
        });
    }

    function save() {
        if (!plan?.proposal) return;
        void perform(async (signal) => {
            validateDraftForDesign(plan.proposal!, design);
            const id = await saveRepairDraft(scope, plan, request, signal);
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

    const validRun = /^vlm_[a-f0-9]{32}$/.test(operationId);
    const canAppend = session?.state === 'OPEN' && session.remaining_rounds > 0 &&
        design.revision === session.current_revision + 1 && validRun &&
        !session.runs.some(run => run.operation_id === operationId);

    return (
        <aside className="canvas-inspector canvas-agent" aria-label="视觉修复" aria-busy={busy}>
            <div className="canvas-panel-title">
                <h2>视觉修复</h2>
                <button type="button" disabled={busy} onClick={onClose}>返回属性</button>
            </div>
            <p className="canvas-hint">当前版本 {design.revision}。输入已执行的视觉检查记录，读取受限修复建议；不重新调用模型，不自动应用或发布。</p>
            <p className="canvas-hint">此处仅处理视觉字号建议，OCR 文案与价格仍需独立审核。</p>
            {error && <p role="alert" className="canvas-field-error">{error}</p>}
            <fieldset disabled={busy || disabled}>
                <label className="canvas-field">
                    视觉检查操作 ID
                    <input aria-label="视觉检查操作 ID" value={operationId} maxLength={36}
                        placeholder="vlm_…" onChange={(event) => {
                            setOperationId(event.target.value.trim());
                            setPlan(null);
                            setError('');
                        }} />
                </label>
                <label className="canvas-field">
                    导出审核凭据
                    <input type="password" autoComplete="off" value={token}
                        aria-label="视觉修复审核凭据" onChange={(event) => {
                            setToken(event.target.value);
                            setSession(null);
                            setSessionId('');
                            setEntries([]);
                            setCursor(null);
                            setListed(false);
                            setPlan(null);
                            setError('');
                        }} />
                </label>
                <button type="button" disabled={!/^vlm_[a-f0-9]{32}$/.test(operationId) || !token.trim()}
                    onClick={load}>读取修复计划</button>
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
