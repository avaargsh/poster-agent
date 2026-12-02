"""Reject non-renderer XML declarations before raster or mask processing."""

from decimal import Decimal

import pytest

from app.designs import background_mask, rasterization
from app.designs.templates import create_template


def test_raster_rejects_document_type_before_conversion(monkeypatch):
    def unexpected_conversion(*args):
        pytest.fail("unsupported XML declaration reached raster engine")

    monkeypatch.setattr(rasterization, "_convert_svg_to_png", unexpected_conversion)
    svg = (
        '<!DOCTYPE svg>'
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"/>'
    )
    with pytest.raises(rasterization.RasterInvalid):
        rasterization.rasterize_svg(svg)


def test_background_layer_validation_rejects_document_type():
    document = create_template(title="Test", price=Decimal("12"), product_asset_id="product")
    groups = "".join(
        f'<g data-node-id="{node.node_id}" data-role="{node.role}"/>'
        for node in document.nodes
        if node.visible
    )
    svg = (
        '<!DOCTYPE svg>'
        '<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024">'
        '<rect data-page-background="true"/>' + groups + '</svg>'
    )
    with pytest.raises(background_mask.BackgroundMaskUnavailable):
        background_mask._validated_layers(document, svg)
