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
            document, _svg(document), _raster(Image.new("RGB", (1024, 1024)))
        )
