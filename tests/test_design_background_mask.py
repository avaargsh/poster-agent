import hashlib
from dataclasses import replace
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.designs import background_mask
from app.designs.models import RectNode
from app.designs.rasterization import RasterArtifact
from app.designs.templates import create_template
from app.mask_composite import read_binary_mask


def _document():
    return create_template(title="Test", price=Decimal("12"), product_asset_id="product")


def _svg(document):
    # Minimal renderer-shaped SVG; no untrusted markup accepted by the route.
    groups = "".join(
        f'<g data-node-id="{node.node_id}" data-role="{node.role}"></g>'
        for node in document.nodes
        if node.visible
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024">'
        '<rect data-page-background="true"/>' + groups + "</svg>"
    )


def _raster(image, engine="test/1"):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return RasterArtifact(stream.getvalue(), "a" * 64, "b" * 64, engine, 1024, 1024)


def test_mask_protects_actual_foreground_alpha_and_locked_background(monkeypatch):
    document = _document()
    document.nodes.append(
        RectNode(
            node_id="bg",
            role="background",
            x=0,
            y=0,
            width=1024,
            height=1024,
            fill="#000000",
            locked=True,
        )
    )
    alpha = Image.new("RGBA", (1024, 1024))
    alpha.putpixel((200, 300), (0, 0, 0, 1))

    def rasterize(svg):
        assert "data-page-background" not in svg
        for node in document.nodes:
            assert f'data-node-id="{node.node_id}"' in svg
        return _raster(alpha)

    monkeypatch.setattr(background_mask, "rasterize_svg", rasterize)
    source = _raster(Image.new("RGB", (1024, 1024)))
    result = background_mask.plan_background_mask(document, _svg(document), source)
    mask = read_binary_mask(result.png, (1024, 1024))
    assert mask.getpixel((200, 300)) == 0
    assert mask.getpixel((202, 302)) == 0
    assert mask.getpixel((203, 303)) == 255
    assert result.editable_pixels == 1024**2 - 25


def test_unlocked_background_is_removed_but_non_background_is_retained(monkeypatch):
    document = _document()
    document.nodes.append(
        RectNode(
            node_id="bg",
            role="background",
            x=0,
            y=0,
            width=1024,
            height=1024,
            fill="#000000",
        )
    )
    alpha = Image.new("RGBA", (1024, 1024))
    alpha.putpixel((10, 10), (255, 255, 255, 255))

    def rasterize(svg):
        assert 'data-node-id="bg"' not in svg
        assert 'data-node-id="price"' in svg
        assert 'data-node-id="product"' in svg
        return _raster(alpha)

    monkeypatch.setattr(background_mask, "rasterize_svg", rasterize)
    background_mask.plan_background_mask(document, _svg(document), _raster(alpha))


@pytest.mark.parametrize(
    "mode,fill", [("RGB", 0), ("RGBA", (0, 0, 0, 0)), ("RGBA", (0, 0, 0, 255))]
)
def test_refuses_missing_alpha_or_degenerate_mask(monkeypatch, mode, fill):
    document = _document()
    monkeypatch.setattr(
        background_mask, "rasterize_svg", lambda svg: _raster(Image.new(mode, (1024, 1024), fill))
    )
    with pytest.raises(background_mask.BackgroundMaskUnavailable):
        background_mask.plan_background_mask(
            document, _svg(document), _bound_source(_svg(document))
        )


def _bound_source(svg):
    source = _raster(Image.new("RGB", (1024, 1024)))
    return replace(
        source,
        svg_sha256=hashlib.sha256(svg.encode()).hexdigest(),
        png_sha256=hashlib.sha256(source.png).hexdigest(),
    )


def _background_node(*, locked=False):
    return RectNode(
        node_id="bg",
        role="background",
        x=0,
        y=0,
        width=1024,
        height=1024,
        fill="#123456",
        locked=locked,
    )


def test_original_background_raster_contains_only_background(monkeypatch):
    document = _document()
    document.nodes.insert(0, _background_node())
    result = _raster(Image.new("RGB", (1024, 1024), "#123456"))

    def rasterize(svg):
        assert "data-page-background" in svg
        assert 'data-node-id="bg"' in svg
        assert 'data-node-id="product"' not in svg
        assert 'data-node-id="price"' not in svg
        return result

    monkeypatch.setattr(background_mask, "rasterize_svg", rasterize)
    svg = _svg(document)
    assert background_mask.render_original_background(document, svg, _bound_source(svg)) == result


def test_original_background_supports_page_fill_without_background_node(monkeypatch):
    document = _document()
    result = _raster(Image.new("RGB", (1024, 1024)))

    def rasterize(svg):
        assert "data-page-background" in svg
        assert "data-node-id" not in svg
        return result

    monkeypatch.setattr(background_mask, "rasterize_svg", rasterize)
    svg = _svg(document)
    assert background_mask.render_original_background(document, svg, _bound_source(svg)) == result


@pytest.mark.parametrize("locked,late", [(True, False), (False, True)])
def test_original_background_rejects_unsafe_layer_order_or_lock(monkeypatch, locked, late):
    document = _document()
    document.nodes.insert(len(document.nodes) if late else 0, _background_node(locked=locked))

    def unexpected(svg):
        pytest.fail("unsupported source must not reach rasterizer")

    monkeypatch.setattr(background_mask, "rasterize_svg", unexpected)
    with pytest.raises(background_mask.BackgroundMaskUnavailable):
        svg = _svg(document)
        background_mask.render_original_background(document, svg, _bound_source(svg))


def test_original_background_rejects_transparency_and_engine_drift(monkeypatch):
    document = _document()
    source = _bound_source(_svg(document))
    for result in (
        _raster(Image.new("RGBA", (1024, 1024), (0, 0, 0, 1))),
        _raster(Image.new("RGB", (1024, 1024)), engine="other/2"),
    ):
        monkeypatch.setattr(background_mask, "rasterize_svg", lambda svg: result)
        with pytest.raises(background_mask.BackgroundMaskUnavailable):
            background_mask.render_original_background(document, _svg(document), source)


def test_original_background_rejects_unrecognized_svg_child(monkeypatch):
    document = _document()
    svg = _svg(document).replace("</svg>", "<path/></svg>")

    def unexpected(svg):
        pytest.fail("unrecognized child must not reach rasterizer")

    monkeypatch.setattr(background_mask, "rasterize_svg", unexpected)
    with pytest.raises(background_mask.BackgroundMaskUnavailable):
        background_mask.render_original_background(document, svg, _bound_source(svg))


@pytest.mark.parametrize("field", ["svg_sha256", "png_sha256"])
def test_original_background_rejects_unbound_source_before_render(monkeypatch, field):
    document = _document()
    svg = _svg(document)
    source = replace(_bound_source(svg), **{field: "0" * 64})

    def unexpected(svg):
        pytest.fail("unbound source must not reach rasterizer")

    monkeypatch.setattr(background_mask, "rasterize_svg", unexpected)
    with pytest.raises(background_mask.BackgroundMaskUnavailable):
        background_mask.render_original_background(document, svg, source)


@pytest.mark.parametrize("operation", ["background", "mask"])
@pytest.mark.parametrize("page_first", [True, False])
def test_reordered_svg_groups_are_rejected_before_rasterization(monkeypatch, operation, page_first):
    document = _document()
    document.nodes.insert(0, _background_node())
    if page_first:
        reordered = document.model_copy(deep=True)
        reordered.nodes[1], reordered.nodes[2] = reordered.nodes[2], reordered.nodes[1]
        svg = _svg(reordered)
    else:
        page = '<rect data-page-background="true"/>'
        svg = _svg(document).replace(page, "").replace("</svg>", page + "</svg>")

    def unexpected(svg):
        pytest.fail("reordered foreground must not reach rasterizer")

    monkeypatch.setattr(background_mask, "rasterize_svg", unexpected)
    render = (
        background_mask.render_original_background
        if operation == "background"
        else background_mask.plan_background_mask
    )
    with pytest.raises(background_mask.BackgroundMaskUnavailable):
        render(document, svg, _bound_source(svg))
