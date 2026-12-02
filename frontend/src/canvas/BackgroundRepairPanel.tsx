import { useEffect, useRef, useState } from 'react';
import type { Ref } from 'react';
import { request } from './api';
import type { Design } from './api';
import { prepareBackground, submitBackground, readBackground, downloadCandidate } from './backgroundRepair';
import type { BackgroundReceipt } from './backgroundRepair';
import type { BackgroundApplicationIdentity } from './backgroundApply';
import { readPendingApplication } from './backgroundApplicationState';
import { assertBackgroundIdentity, mayPrepareBackground, trackingKey } from './backgroundRepairFlow';

type Preview = Awaited<ReturnType<typeof prepareBackground>>;
const validOperation = (id: string) => /^mask_[a-f0-9]{32}$/.test(id);
const longRequest: typeof request = (path, init, read) => request(path, init, read, 300000);

function PngPreview({ blob, label }: { blob: Blob; label: string }) {
    const [url, setUrl] = useState('');
    useEffect(() => {
        const next = URL.createObjectURL(blob);
        setUrl(next);
        return () => URL.revokeObjectURL(next);
    }, [blob]);
    return <figure>
        <figcaption>{label}</figcaption>
        {url && <img src={url} alt={label} width={240} />}
    </figure>;
}

export function BackgroundRepairPanel({ panelRef, design, disabled, onClose, onApply, onRecover }: {
    panelRef: Ref<HTMLElement>;
    design: Design; disabled: boolean; onClose: () => void;
    onApply: (candidate: BackgroundReceipt, token: string) => Promise<boolean>;
    onRecover: (token: string) => Promise<boolean>;
}) {
    const [token, setToken] = useState('');
    const [prompt, setPrompt] = useState('');
    const [tracked, setTracked] = useState('');
    const [lookup, setLookup] = useState('');
    const [preview, setPreview] = useState<Preview | null>(null);
    const [receipt, setReceipt] = useState<BackgroundReceipt | null>(null);
    const [candidate, setCandidate] = useState<Blob | null>(null);
    const [status, setStatus] = useState('');
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const [hydrated, setHydrated] = useState(false);
    const [pending, setPending] = useState<BackgroundApplicationIdentity | null>(null);
    const controller = useRef<AbortController | null>(null);
    const key = trackingKey(design);

    useEffect(() => {
        try {
            const application = readPendingApplication(sessionStorage, design.document_id);
            setPending(application);
            const id = sessionStorage.getItem(key) ?? '';
            if (id && !validOperation(id)) throw new Error('本地操作标识无效。');
            setTracked(id);
            setLookup(id);
            if (id) setStatus('RECOVERY_REQUIRED');
            setHydrated(true);
        } catch {
            setError('无法读取本地操作记录，背景修复已停用，避免重复执行。');
        }
        return () => controller.current?.abort();
    }, [key]);

    async function perform(action: (signal: AbortSignal) => Promise<void>) {
        if (!hydrated || disabled || controller.current) return;
        const current = new AbortController();
        controller.current = current;
        setBusy(true);
        setError('');
        try {
            await action(current.signal);
        } catch (reason) {
            if (!current.signal.aborted)
                setError(reason instanceof Error ? reason.message : '结果待核对。');
        } finally {
            if (controller.current === current) controller.current = null;
            if (!current.signal.aborted) setBusy(false);
        }
    }

    function retain(id: string) {
        const existing = sessionStorage.getItem(key);
        if (existing && existing !== id) throw new Error('已有未核对的背景修复操作。');
        sessionStorage.setItem(key, id);
        setTracked(id);
        setLookup(id);
        setStatus('RECOVERY_REQUIRED');
    }

    function prepare() {
        if (pending || !mayPrepareBackground(tracked)) return;
        setPreview(null);
        setCandidate(null);
        setReceipt(null);
        setStatus('');
        void perform(async signal => {
            const id = 'mask_' + crypto.randomUUID().replaceAll('-', '');
            const result = await prepareBackground(design, id, token, request, signal);
            if (!signal.aborted) setPreview(result);
        });
    }

    async function showCandidate(next: BackgroundReceipt, signal: AbortSignal) {
        if (next.status !== 'EXECUTED') return;
        const png = await downloadCandidate(next, token, request, signal);
        if (!signal.aborted) setCandidate(png);
    }

    function submit() {
        if (pending || !preview || tracked || !prompt.trim()) return;
        const prepared = preview.prepared;
        void perform(async signal => {
            // Persist before network dispatch. A timeout is not permission to send again.
            retain(prepared.operation_id);
            setStatus('SUBMITTED');
            const next = await submitBackground(prepared, prompt, token, longRequest, signal);
            if (signal.aborted) return;
            setReceipt(next);
            setStatus(next.status);
            await showCandidate(next, signal);
        });
    }

    function reconcile() {
        if (pending) return;
        const id = tracked || lookup.trim();
        if (!validOperation(id)) return;
        void perform(async signal => {
            retain(id);
            setPreview(null);
            setCandidate(null);
            setReceipt(null);
            const next = await readBackground(design, id, token, request, signal);
            if (signal.aborted) return;
            setReceipt(next);
            setStatus(next.status);
            // Re-read the approved source and verify it matches the journal before displaying.
            const source = await prepareBackground(design, id, token, request, signal);
            if (signal.aborted) return;
            assertBackgroundIdentity(next, source.prepared);
            setPreview(source);
            await showCandidate(next, signal);
        });
    }

    function applyCandidate() {
        if (pending || !receipt || receipt.status !== 'EXECUTED' || !candidate || !preview ||
            !token.trim() || disabled || controller.current || !hydrated) return;
        if (!window.confirm('确认应用已核对的背景候选？将生成新版本，不继承原审批，也不会自动发布。')) return;
        const verified = receipt;
        void perform(async signal => {
            await onApply(verified, token);
            if (!signal.aborted) setPending(readPendingApplication(sessionStorage, design.document_id));
        });
    }

    function recoverApplication() {
        if (!pending || !token.trim()) return;
        void perform(async signal => {
            await onRecover(token);
            if (!signal.aborted) setPending(readPendingApplication(sessionStorage, design.document_id));
        });
    }

    function release() {
        if (pending || !tracked || controller.current || disabled) return;
        if (!window.confirm('结束本地跟踪不会取消服务端执行。请先核对原操作 ID，避免重复调用。确认结束跟踪？')) return;
        try {
            if (sessionStorage.getItem(key) !== tracked)
                throw new Error('本地操作记录已变化，请重新载入。');
            sessionStorage.removeItem(key);
            setTracked('');
            setLookup('');
            setPreview(null);
            setReceipt(null);
            setCandidate(null);
            setStatus('');
            setError('');
        } catch (reason) {
            setError(reason instanceof Error ? reason.message : '无法清除本地记录。');
        }
    }

    return <aside ref={panelRef} tabIndex={-1} className="canvas-inspector canvas-agent" aria-label="背景局部修复" aria-busy={busy}>
        <div className="canvas-panel-title">
            <h2>背景局部修复</h2>
            <button type="button" disabled={busy} onClick={onClose}>返回属性</button>
        </div>
        <p className="canvas-hint">版本 {design.revision}。白色区域可编辑，黑色区域保留原始像素。生成候选不修改设计；人工确认应用后创建新版本，不继承原审批，也不会自动发布。</p>
        {error && <p role="alert" className="canvas-field-error">{error}</p>}
        <fieldset disabled={busy || disabled || !hydrated}>
            <label className="canvas-field">导出审核凭据
                <input type="password" autoComplete="off" value={token}
                    aria-label="背景修复审核凭据" onChange={event => {
                        setToken(event.target.value);
                        setPreview(null);
                        setReceipt(null);
                        setCandidate(null);
                        setStatus(tracked ? 'RECOVERY_REQUIRED' : '');
                        setError('');
                    }} />
            </label>
            <button type="button" disabled={!token.trim() || !!tracked || !!pending} onClick={prepare}>预览背景 Mask</button>
            <label className="canvas-field">背景修复提示词
                <textarea value={prompt} maxLength={2000} disabled={!!tracked || !!pending}
                    onChange={event => setPrompt(event.target.value)} />
            </label>
            <button type="button" disabled={!preview || !token.trim() || !prompt.trim() || !!tracked || !!pending}
                onClick={submit}>生成修复候选</button>
            <label className="canvas-field">背景修复操作 ID
                <input value={tracked || lookup} maxLength={37} readOnly={!!tracked || !!pending}
                    placeholder="mask_…" onChange={event => setLookup(event.target.value.trim())} />
            </label>
            <button type="button" disabled={!token.trim() || !!pending || !validOperation(tracked || lookup)}
                onClick={reconcile}>查询原修复记录</button>
            {tracked && <button type="button" disabled={!!pending} onClick={release}>结束本地跟踪</button>}
            {candidate && preview && receipt?.status === 'EXECUTED' && !pending &&
                <button type="button" disabled={!token.trim()} onClick={applyCandidate}>确认应用背景候选</button>}
            {pending && <>
                <p className="canvas-hint">应用待核对：原版本 {pending.revision}，操作 {pending.operation_id}。请查询原应用回执，不会重新提交。</p>
                <button type="button" disabled={!token.trim()} onClick={recoverApplication}>查询原应用回执</button>
            </>}
        </fieldset>
        {status && <p role="status" className="canvas-hint">修复状态：{status}。请求中断后仅查询原操作，不自动重试。</p>}
        {receipt && <p className="canvas-hint">候选需要人工审核。{receipt.status === 'EXECUTED' ? '已记录候选摘要。' : '当前无可用候选。'}</p>}
        {preview && <>
            <PngPreview blob={preview.original} label="审批原图" />
            <PngPreview blob={preview.mask} label="背景修复 Mask" />
        </>}
        {candidate && <PngPreview blob={candidate} label="修复候选（未应用）" />}
    </aside>;
}
