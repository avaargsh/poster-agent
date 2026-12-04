import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { LayoutTemplate } from 'lucide-react';

import { CanvasError } from './api';
import { brandOptionKey, loadBrandPreviewCatalog, loadTemplateCatalog, requestTemplatePreview } from './templatePreview';
import type { BrandPreviewCatalog, TemplatePin } from './templatePreview';

const familyNames: Record<string, string> = {
    hero: '商品主体优先',
    split: '经典分栏',
    offer: '促销价格优先',
};

function templateLabel(pin: TemplatePin): string {
    const family = familyNames[pin.template_id.split('-')[0]] ?? pin.template_id;
    return `${family} · ${pin.width} × ${pin.height}`;
}

export function TemplatePreviewPanel() {
    const [open, setOpen] = useState(false);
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
    const [preview, setPreview] = useState<Blob | null>(null);
    const [url, setUrl] = useState('');
    const [controller, setController] = useState<AbortController | null>(null);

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
        const next = URL.createObjectURL(preview);
        setUrl(next);
        return () => URL.revokeObjectURL(next);
    }, [preview]);

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (busy || stale || loading) return;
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
        try {
            const rendered = await requestTemplatePreview(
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

    return (
        <details
            className="canvas-open canvas-template-preview"
            onToggle={(event) => {
                const next = event.currentTarget.open;
                if (!next) {
                    controller?.abort();
                    setBusy(false);
                    setPreview(null);
                }
                setOpen(next);
            }}
        >
            <summary>
                <LayoutTemplate size={18} aria-hidden="true" />
                模板预览
            </summary>
            <p>先试布局，不会保存商品图，也不会修改当前画布。</p>
            {open && loading && <p role="status">正在加载模板…</p>}
            {failure && <p role="alert">{failure}</p>}
            {!loading && !busy && (stale || catalog?.length === 0 || brandFailed) && (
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
                    <fieldset disabled={busy || stale || loading}>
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
                        {selectedBrand && <small>使用固定字体 {brands?.fontWeight} 的测量 PNG 候选；不保存、不审批。</small>}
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
                    <figcaption>{selectedBrand ? "品牌 PNG 候选 · 未保存、未审批" : "仅预览，未保存到设计库"}</figcaption>
                </figure>
            )}
        </details>
    );
}
