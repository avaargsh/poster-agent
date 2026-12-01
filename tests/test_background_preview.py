"""Verify a background-only preview against the exact candidate raster."""

import hashlib
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.designs import background_preview
from app.designs.background_mask import BackgroundMask
from app.designs.models import AssetRef, ImageNode
from app.designs.rasterization import RasterArtifact
from app.designs.templates import create_template
from app.mask_composite import MaskError, compose_masked_candidate, read_binary_mask


def _png(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _raster(svg, png):
    return RasterArtifact(png, _sha(svg.encode()), _sha(png), "fixture/1", 1024, 1024)


@pytest.fixture
def scene(monkeypatch):
    document = create_template(title="Demo", price=Decimal("12"), product_asset_id="product")
    assets = {"product": _png(Image.new("RGB", (1, 1), "black"))}
    approved = Image.new("RGB", (1024, 1024), "red")
    approved.putpixel((20, 20), (0, 0, 0))
    candidate = approved.copy()
    candidate.putpixel((0, 0), (0, 0, 255))
    mask = Image.new("L", approved.size, 255)
    mask.putpixel((20, 20), 0)
    source_svg = background_preview.render_svg(document, assets=assets)
    source = _raster(source_svg, _png(approved))
    candidate_png = _png(candidate)
    receipt = {
        "document_id": document.document_id,
        "revision": document.revision,
        "status": "EXECUTED",
        "svg_sha256": source.svg_sha256,
        "png_sha256": source.png_sha256,
        "mask_sha256": _sha(_png(mask)),
        "candidate_sha256": _sha(candidate_png),
        "rasterizer": source.rasterizer,
    }

    def rasterize(svg):
        return source if svg == source_svg else _raster(svg, candidate_png)

    monkeypatch.setattr(background_preview, "rasterize_svg", rasterize)
    monkeypatch.setattr(
        background_preview,
        "render_original_background",
        lambda *args: _raster("background", _png(Image.new("RGB", approved.size, "red"))),
    )
    monkeypatch.setattr(
        background_preview,
        "plan_background_mask",
        lambda *args: BackgroundMask(_png(mask), 1024**2 - 1),
    )
    return document, assets, receipt, candidate_png


def test_preview_preserves_foreground_and_does_not_mutate_input(scene):
    document, assets, receipt, candidate = scene
    before = document.model_dump()
    preview = background_preview.prepare_background_preview(document, assets, receipt, candidate)
    assert preview.document.revision == document.revision
    assert preview.document.nodes[0].role == "background"
    assert preview.document.nodes[1:] == document.nodes
    assert document.model_dump() == before
    assert set(assets) == {"product"}
    assert preview.raster.png == candidate
    assert preview.asset_ref.sha256 == _sha(preview.asset_png)
    with Image.open(BytesIO(preview.asset_png)) as image:
        assert image.getpixel((0, 0)) == (0, 0, 255)
        assert image.getpixel((20, 20)) == (255, 0, 0)


@pytest.mark.parametrize(
    "field,value",
    [
        ("revision", 2),
        ("status", "UNKNOWN"),
        ("svg_sha256", "0" * 64),
        ("png_sha256", "0" * 64),
        ("mask_sha256", "0" * 64),
        ("candidate_sha256", "0" * 64),
        ("rasterizer", "different/2"),
    ],
)
def test_preview_rejects_unbound_receipt(scene, field, value):
    document, assets, receipt, candidate = scene
    with pytest.raises(MaskError):
        background_preview.prepare_background_preview(
            document, assets, {**receipt, field: value}, candidate
        )


def test_preview_rejects_complete_rerender_drift(scene, monkeypatch):
    document, assets, receipt, candidate = scene
    source_svg = background_preview.render_svg(document, assets=assets)
    rasterize = background_preview.rasterize_svg

    def drift(svg):
        if svg == source_svg:
            return rasterize(svg)
        return _raster(svg, _png(Image.new("RGB", (1024, 1024), "green")))

    monkeypatch.setattr(background_preview, "rasterize_svg", drift)
    with pytest.raises(MaskError, match="rerender"):
        background_preview.prepare_background_preview(document, assets, receipt, candidate)


@pytest.mark.parametrize("shared", [False, True])
def test_preview_replaces_only_unreferenced_old_background_asset(scene, monkeypatch, shared):
    document, assets, receipt, candidate = scene
    old_id = "product" if shared else "previous_background"
    if not shared:
        assets[old_id] = _png(Image.new("RGB", (1, 1), "red"))
        document.asset_refs.append(AssetRef(asset_id=old_id))
    document.nodes.insert(
        0,
        ImageNode(
            node_id="old_background",
            role="background",
            x=0,
            y=0,
            width=1024,
            height=1024,
            asset_id=old_id,
        ),
    )
    before = document.model_dump()
    before_assets = dict(assets)
    source_svg = background_preview.render_svg(document, assets=assets)
    approved = Image.new("RGB", (1024, 1024), "red")
    approved.putpixel((20, 20), (0, 0, 0))
    source = _raster(source_svg, _png(approved))
    receipt = {**receipt, "svg_sha256": source.svg_sha256, "png_sha256": source.png_sha256}

    def rasterize(svg):
        return source if svg == source_svg else _raster(svg, candidate)

    monkeypatch.setattr(background_preview, "rasterize_svg", rasterize)
    preview = background_preview.prepare_background_preview(document, assets, receipt, candidate)
    ids = {ref.asset_id for ref in preview.document.asset_refs}
    assert ids == {"product", preview.asset_ref.asset_id}
    assert preview.document.nodes[0].node_id == "old_background"
    assert preview.document.nodes[1:] == document.nodes[1:]
    assert document.model_dump() == before
    assert assets == before_assets


def test_real_cairosvg_preview_preserves_rendered_foreground():
    pytest.importorskip("cairosvg")
    document = create_template(title="Demo", price=Decimal("12"), product_asset_id="product")
    # Keep required price node but avoid a dependency on installed CJK fonts.
    for node in document.nodes:
        if node.node_type == "text":
            node.visible = False
    product = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for x in range(4, 12):
        for y in range(4, 12):
            product.putpixel((x, y), (210, 40, 70, 128))
    assets = {"product": _png(product)}
    svg = background_preview.render_svg(document, assets=assets)
    source = background_preview.rasterize_svg(svg)
    mask = background_preview.plan_background_mask(document, svg, source)
    with Image.open(BytesIO(source.png)) as image:
        approved = image.convert("RGB")
    edited = Image.new("RGB", approved.size, "#2a7d9f")
    binary = read_binary_mask(mask.png, approved.size)
    candidate = compose_masked_candidate(approved, edited, binary)
    candidate_png = _png(candidate)
    receipt = {
        "document_id": document.document_id,
        "revision": document.revision,
        "status": "EXECUTED",
        "svg_sha256": source.svg_sha256,
        "png_sha256": source.png_sha256,
        "mask_sha256": _sha(mask.png),
        "candidate_sha256": _sha(candidate_png),
        "rasterizer": source.rasterizer,
    }
    preview = background_preview.prepare_background_preview(
        document, assets, receipt, candidate_png
    )
    with Image.open(BytesIO(preview.raster.png)) as image:
        assert image.convert("RGB").tobytes() == candidate.tobytes()
    with Image.open(BytesIO(preview.asset_png)) as background:
        assert background.getpixel((0, 0)) == (42, 125, 159)
        assert binary.getpixel((750, 558)) == 0
        assert background.getpixel((750, 558)) == (11, 31, 58)
    assert preview.document.nodes[1:] == document.nodes


def test_real_cairosvg_repeated_background_preview():
    pytest.importorskip("cairosvg")
    document = create_template(title="Demo", price=Decimal("12"), product_asset_id="product")
    for node in document.nodes:
        if node.node_type == "text":
            node.visible = False
    product = Image.new("RGBA", (16, 16), (210, 40, 70, 128))
    assets = {"product": _png(product)}

    def edit(snapshot, asset_bytes, color):
        svg = background_preview.render_svg(snapshot, assets=asset_bytes)
        source = background_preview.rasterize_svg(svg)
        mask = background_preview.plan_background_mask(snapshot, svg, source)
        with Image.open(BytesIO(source.png)) as image:
            original = image.convert("RGB")
        binary = read_binary_mask(mask.png, original.size)
        candidate = compose_masked_candidate(
            original, Image.new("RGB", original.size, color), binary
        )
        candidate_png = _png(candidate)
        receipt = {
            "document_id": snapshot.document_id,
            "revision": snapshot.revision,
            "status": "EXECUTED",
            "svg_sha256": source.svg_sha256,
            "png_sha256": source.png_sha256,
            "mask_sha256": _sha(mask.png),
            "candidate_sha256": _sha(candidate_png),
            "rasterizer": source.rasterizer,
        }
        result = background_preview.prepare_background_preview(
            snapshot, asset_bytes, receipt, candidate_png
        )
        with Image.open(BytesIO(result.raster.png)) as raster:
            assert raster.convert("RGB").tobytes() == candidate.tobytes()
        return result

    first = edit(document, assets, "#2a7d9f")
    first_snapshot = first.document.model_copy(update={"revision": 2})
    first_assets = {**assets, first.asset_ref.asset_id: first.asset_png}
    before = first_snapshot.model_dump()
    second = edit(first_snapshot, first_assets, "#825633")

    assert first.asset_ref.asset_id != second.asset_ref.asset_id
    assert {ref.asset_id for ref in second.document.asset_refs} == {
        "product",
        second.asset_ref.asset_id,
    }
    assert second.document.nodes[0].node_id == first_snapshot.nodes[0].node_id
    assert second.document.nodes[1:] == document.nodes
    assert second.document.revision == first_snapshot.revision
    assert first_snapshot.model_dump() == before
    assert first_assets[first.asset_ref.asset_id] == first.asset_png
    with Image.open(BytesIO(second.asset_png)) as background:
        assert background.getpixel((0, 0)) == (130, 86, 51)
        assert background.getpixel((750, 558)) == (11, 31, 58)


def test_committed_background_transition_rederives_exact_snapshot_and_bytes(scene):
    document, assets, receipt, candidate = scene
    preview = background_preview.prepare_background_preview(document, assets, receipt, candidate)
    committed = preview.document.model_copy(update={"revision": document.revision + 1})
    committed_assets = {**assets, preview.asset_ref.asset_id: preview.asset_png}
    verified = background_preview.verify_committed_background_preview(
        document, assets, committed, committed_assets, receipt, candidate
    )
    assert verified.asset_ref == preview.asset_ref
    assert verified.raster.png_sha256 == preview.raster.png_sha256
    assert committed.nodes[1:] == document.nodes


@pytest.mark.parametrize(
    "mutation",
    [
        "revision",
        "foreground",
        "page",
        "asset_reference",
        "product_bytes",
        "background_bytes",
        "extra_asset",
        "mask",
        "candidate",
    ],
)
def test_committed_background_transition_rejects_unproven_changes(scene, mutation):
    document, assets, receipt, candidate = scene
    preview = background_preview.prepare_background_preview(document, assets, receipt, candidate)
    committed = preview.document.model_copy(update={"revision": document.revision + 1}, deep=True)
    committed_assets = {**assets, preview.asset_ref.asset_id: preview.asset_png}
    receipt = dict(receipt)
    if mutation == "revision":
        committed.revision += 1
    elif mutation == "foreground":
        committed.nodes[1].visible = not committed.nodes[1].visible
    elif mutation == "page":
        committed.page.background = "#ffffff"
    elif mutation == "asset_reference":
        committed.asset_refs.append(AssetRef(asset_id="unrelated"))
    elif mutation == "product_bytes":
        committed_assets["product"] = _png(Image.new("RGB", (1, 1), "green"))
    elif mutation == "background_bytes":
        committed_assets[preview.asset_ref.asset_id] = b"invalid"
    elif mutation == "extra_asset":
        committed_assets["unrelated"] = b"unexpected"
    elif mutation == "mask":
        receipt["mask_sha256"] = "0" * 64
    elif mutation == "candidate":
        candidate = b"tampered"
    with pytest.raises(MaskError):
        background_preview.verify_committed_background_preview(
            document, assets, committed, committed_assets, receipt, candidate
        )
