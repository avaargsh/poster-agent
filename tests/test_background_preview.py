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
from app.mask_composite import MaskError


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
