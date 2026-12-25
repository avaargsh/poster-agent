import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { LayoutTemplate } from 'lucide-react';

import { CanvasError, validId } from './api';
import { brandOptionKey, confirmTemplatePreview, loadBrandPreviewCatalog, loadTemplateCatalog, requestConfirmablePreview } from './templatePreview';
import type { BrandPreviewCatalog, ConfirmablePreview, TemplatePin } from './templatePreview';
import { VersionedCandidatePanel } from './VersionedCandidatePanel';

const familyNames: Record<string, string> = {
    hero: '商品主体优先',
    split: '经典分栏',
    offer: '促销价格优先',
};

function templateLabel(pin: TemplatePin): string {
    const family = familyNames[pin.template_id.split('-')[0]] ?? pin.template_id;
    return `${family} · ${pin.width} × ${pin.height}`;
}

function bookmarkedCandidate(): string {
    const ids = new URL(location.href).searchParams.getAll('candidate');
    return ids.length === 1 && validId(ids[0]) ? ids[0] : '';
}

export function TemplatePreviewPanel() {
    const [candidateId, setCandidateId] = useState(bookmarkedCandidate);
    const [candidateInput, setCandidateInput] = useState(candidateId);
    const [candidateError, setCandidateError] = useState('');
    const [open, setOpen] = useState(!!candidateId);
    const [reload, setReload] = useState(0);
    const [catalog, setCatalog] = useState<TemplatePin[] | null>(null);
    const [loading, setLoading] = useState(false);
    const [selected, setSelected] = useState('');
    const [brands, setBrands] = useState<BrandPreviewCatalog | null>(null);
    const [brandLoading, setBrandLoading] = useState(false);
    const [brandFailed, setBrandFailed] = useState(false);
    const [selectedBrand, setSelectedBrand] = useState('');
    const [failure, setFailure] = useState('');
    const [busy, setBusy] = useState(false);
    const [stale, setStale] = useState(false);
    const [preview, setPreview] = useState<ConfirmablePreview | null>(null);
    const [url, setUrl] = useState('');
    const [savedId, setSavedId] = useState('');
    const [saving, setSaving] = useState(false);
    const [controller, setController] = useState<AbortController | null>(null);

    function selectCandidate(id: string) {
        const url = new URL(location.href);
        url.searchParams.set('candidate', id);
        history.replaceState(history.state, '', url);
        setCandidateId(id);
        setCandidateInput(id);
        setCandidateError('');
    }

    function reopenCandidate(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        const id = candidateInput.trim();
        if (!validId(id)) {
            setCandidateError('请输入有效的品牌候选 ID。');
            return;
        }
        if (!busy && !saving) selectCandidate(id);
    }

    useEffect(() => {
        function onNavigate() {
            const id = bookmarkedCandidate();
            setCandidateId(id);
            setCandidateInput(id);
            setCandidateError('');
            if (id) setOpen(true);
        }
        window.addEventListener('popstate', onNavigate);
        return () => window.removeEventListener('popstate', onNavigate);
    }, []);

    useEffect(() => {
        if (!open) return;
        const read = new AbortController();
        setLoading(true);
        setSelected('');
        setSelectedBrand('');
        setBrands(null);
        setBrandLoading(true);
        setBrandFailed(false);
        void loadBrandPreviewCatalog(read.signal).then(
            (result) => {
                if (read.signal.aborted) return;
                setBrands(result);
                setBrandLoading(false);
            },
            () => {
                if (read.signal.aborted) return;
                setBrandFailed(true);
                setBrandLoading(false);
            },
        );
        setFailure('');
        setPreview(null);
        setSavedId('');
        void loadTemplateCatalog(read.signal).then(
            (templates) => {
                if (read.signal.aborted) return;
                setCatalog(templates);
                setLoading(false);
                setStale(false);
            },
            () => {
                if (read.signal.aborted) return;
                setCatalog((old) => old ?? []);
                setLoading(false);
                setStale(true);
                setFailure('无法加载模板目录。');
            },
        );
        return () => read.abort();
    }, [open, reload]);

    useEffect(() => {
        return () => controller?.abort();
    }, [controller]);

    useEffect(() => {
        if (!preview) {
            setUrl('');
            return;
        }
        const next = URL.createObjectURL(preview.blob);
        setUrl(next);
        return () => URL.revokeObjectURL(next);
    }, [preview]);

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (busy || saving || stale || loading) return;
        const pin = catalog?.find((row) => row.template_id === selected);
        if (!pin) return;
        const brand = brands?.entries.find(row => brandOptionKey(row) === selectedBrand);
        if (selectedBrand && (!brand || !brands?.fontFingerprint)) return;
        const data = new FormData(event.currentTarget);
        const product = data.get('product');
        if (!(product instanceof File) || !product.size) return;
        const read = new AbortController();
        setController(read);
        setBusy(true);
        setFailure('');
        setPreview(null);
        setSavedId('');
        try {
            const rendered = await requestConfirmablePreview(
                pin,
                {
                    product,
                    title: String(data.get('title')).trim(),
                    price: String(data.get('price')).trim(),
                    cta: String(data.get('cta') ?? '').trim() || undefined,
                    ...(brand && brands?.fontFingerprint ?
                        { brand: { policy: brand, fontFingerprint: brands.fontFingerprint } } : {}),
                },
                read.signal,
            );
            if (!read.signal.aborted) setPreview(rendered);
        } catch (error) {
            if (read.signal.aborted) return;
            setStale(error instanceof CanvasError && error.code === 'TEMPLATE_PIN_MISMATCH');
            setFailure(error instanceof CanvasError ? error.message : '预览失败，请重试。');
        } finally {
            if (!read.signal.aborted) setBusy(false);
        }
    }

    async function confirm() {
        if (!preview?.confirmation || saving || busy || savedId || stale) return;
        const read = new AbortController();
        setController(read);
        setSaving(true);
        setFailure('');
        try {
            const id = await confirmTemplatePreview(preview, read.signal);
            if (!read.signal.aborted) {
                setSavedId(id);
                selectCandidate(id);
            }
        } catch (error) {
            if (!read.signal.aborted)
                setFailure(error instanceof CanvasError ? error.message : '保存结果未知，可使用同一预览重试。');
        } finally {
            if (!read.signal.aborted) setSaving(false);
        }
    }

    return (
        <details
            className="canvas-open canvas-template-preview"
            open={open}
            onToggle={(event) => {
                const next = event.currentTarget.open;
                if (!next) {
                    controller?.abort();
                    setBusy(false);
                    setPreview(null);
                    setSavedId('');
                    setSaving(false);
                }
                setOpen(next);
            }}
        >
            <summary>
                <LayoutTemplate size={18} aria-hidden="true" />
                模板预览
            </summary>
            <p>先试布局；生成预览不会保存商品图。品牌候选可单独确认保存，不修改当前画布。</p>
            {open && (
                <form onSubmit={reopenCandidate}>
                    <label className="canvas-field">
                        打开品牌候选 ID
                        <input
                            value={candidateInput}
                            maxLength={64}
                            required
                            disabled={busy || saving}
                            onChange={(event) => {
                                setCandidateInput(event.target.value);
                                setCandidateError('');
                            }}
                        />
                    </label>
                    <button type="submit" disabled={busy || saving}>打开品牌候选</button>
                    <small>保存的候选可通过当前地址或 ID 重新打开；切换会放弃未保存草稿，已保存版本不变。</small>
                    {candidateError && <p role="alert">{candidateError}</p>}
                </form>
            )}
            {open && loading && <p role="status">正在加载模板…</p>}
            {failure && <p role="alert">{failure}</p>}
            {!loading && !busy && !saving && (stale || catalog?.length === 0 || brandFailed) && (
                <button type="button" onClick={() => setReload((value) => value + 1)}>
                    刷新模板目录
                </button>
            )}
            {!!catalog?.length && (
                <form
                    onSubmit={(event) => void submit(event)}
                    onChange={() => {
                        setPreview(null);
                        if (!stale) setFailure('');
                    }}
                >
                    <fieldset disabled={busy || saving || stale || loading}>
                        <label className="canvas-field">
                            选择模板
                            <select
                                value={selected}
                                onChange={(event) => setSelected(event.target.value)}
                                required
                            >
                                <option value="">请选择布局与尺寸</option>
                                {catalog.map((pin) => (
                                    <option key={pin.template_id} value={pin.template_id}>
                                        {templateLabel(pin)}
                                    </option>
                                ))}
                            </select>
                        </label>
                        {brandLoading && <p role="status">正在加载可用品牌…</p>}
                        {brandFailed && <p>品牌预览目录暂不可用，仍可试用默认样式。</p>}
                        {!brandLoading && !brandFailed && brands?.entries.length === 0 && (
                            <p>尚无兼容的注册品牌与固定字体，可使用默认模板预览。</p>
                        )}
                        {!!brands?.entries.length && (
                            <label className="canvas-field">
                                选择品牌（可选）
                                <select value={selectedBrand} onChange={event => setSelectedBrand(event.target.value)}>
                                    <option value="">默认样式（SVG）</option>
                                    {brands.entries.map(brand => (
                                        <option key={brandOptionKey(brand)} value={brandOptionKey(brand)}>
                                            {brand.brand_id} v{brand.version}
                                        </option>
                                    ))}
                                </select>
                            </label>
                        )}
                        {selectedBrand && <small>使用固定字体 {brands?.fontWeight} 的测量 PNG 候选；确认前不保存，保存后仍未审批。</small>}
                        <label className="canvas-upload">
                            预览商品图片
                            <input
                                name="product"
                                type="file"
                                accept="image/png,image/jpeg,image/webp"
                                required
                            />
                            <small>PNG、JPG、WebP，最大 8 MB</small>
                        </label>
                        <label className="canvas-field">
                            预览主标题
                            <input name="title" maxLength={35} required />
                        </label>
                        <label className="canvas-field">
                            预览活动价（元）
                            <input
                                name="price"
                                inputMode="decimal"
                                pattern="[0-9]{1,6}(\.[0-9]{1,2})?"
                                required
                            />
                        </label>
                        <label className="canvas-field">
                            预览按钮文案（可选）
                            <input name="cta" maxLength={12} />
                        </label>
                        <button type="submit" className="canvas-primary">
                            生成模板预览
                        </button>
                    </fieldset>
                </form>
            )}
            {busy && <p role="status">正在生成预览…</p>}
            {preview && url && (
                <figure className="canvas-template-image">
                    <img src={url} alt="模板海报预览" />
                    <figcaption>{preview.confirmation ? (savedId ? "品牌 PNG 候选 · 已保存、未审批" : "品牌 PNG 候选 · 未保存、未审批") : "仅预览，未保存到设计库"}</figcaption>
                    {preview.confirmation && !savedId && (
                        <button type="button" disabled={saving || busy || stale} onClick={() => void confirm()}>
                            确认保存此品牌候选
                        </button>
                    )}
                    {saving && <p role="status">正在确认保存并核对原始图片…</p>}
                    {savedId && <p role="status">候选已保存（未审批）：<code>{savedId}</code></p>}
                </figure>
            )}
            {open && candidateId && <VersionedCandidatePanel key={candidateId} documentId={candidateId} />}
        </details>
    );
}
