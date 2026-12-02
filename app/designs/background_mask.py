"""Conservative raster-derived mask for a candidate, never a design mutation."""

import hashlib
from dataclasses import dataclass
from io import BytesIO
from xml.etree import ElementTree

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from PIL import Image, ImageFilter, ImageOps

from .errors import DesignError
from .models import DesignDocument
from .rasterization import RasterArtifact, rasterize_svg

_NS = "{http://www.w3.org/2000/svg}svg"
_GROUP = "{http://www.w3.org/2000/svg}g"
_RECT = "{http://www.w3.org/2000/svg}rect"


class BackgroundMaskUnavailable(DesignError):
    code = "BACKGROUND_MASK_UNAVAILABLE"

    @property
    def default_message(self) -> str:
        return "background mask has no safely supported editable region"


@dataclass(frozen=True)
class BackgroundMask:
    png: bytes
    editable_pixels: int


def _validated_layers(document: DesignDocument, approved_svg: str):
    """Validate the renderer-shaped SVG against the visible document nodes."""
    try:
        root = fromstring(approved_svg, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ElementTree.ParseError, DefusedXmlException):
        raise BackgroundMaskUnavailable() from None
    if root.tag != _NS:
        raise BackgroundMaskUnavailable()
    nodes = {node.node_id: node for node in document.nodes if node.visible}
    seen = []
    page_count = 0
    for index, child in enumerate(root):
        if child.tag == _RECT and child.get("data-page-background") == "true":
            if index != 0:
                raise BackgroundMaskUnavailable()
            page_count += 1
            continue
        node_id = child.get("data-node-id")
        node = nodes.get(node_id)
        if (
            child.tag != _GROUP
            or node is None
            or node_id in seen
            or child.get("data-role") != node.role
        ):
            raise BackgroundMaskUnavailable()
        seen.append(node_id)
    if page_count != 1 or seen != list(nodes):
        raise BackgroundMaskUnavailable()
    return root, nodes


def _source_size(document: DesignDocument, source: RasterArtifact):
    size = (document.page.width, document.page.height)
    if size not in ((512, 512), (1024, 1024)) or size != (source.width, source.height):
        raise BackgroundMaskUnavailable()
    return size


def render_original_background(
    document: DesignDocument, approved_svg: str, source: RasterArtifact
) -> RasterArtifact:
    """Render page fill and bottom-most editable background; never bake foreground."""
    if (
        hashlib.sha256(approved_svg.encode("utf-8")).hexdigest() != source.svg_sha256
        or hashlib.sha256(source.png).hexdigest() != source.png_sha256
    ):
        raise BackgroundMaskUnavailable()
    size = _source_size(document, source)
    root, nodes = _validated_layers(document, approved_svg)
    if not len(root) or root[0].tag != _RECT or root[0].get("data-page-background") != "true":
        raise BackgroundMaskUnavailable()
    foreground_seen = False
    for child in list(root)[1:]:
        node = nodes[child.get("data-node-id")]
        if node.role == "background":
            if node.locked or foreground_seen:
                raise BackgroundMaskUnavailable()
        else:
            foreground_seen = True
            root.remove(child)
    result = rasterize_svg(ElementTree.tostring(root, encoding="unicode"))
    if result.rasterizer != source.rasterizer or (result.width, result.height) != size:
        raise BackgroundMaskUnavailable()
    with Image.open(BytesIO(result.png)) as image:
        if image.size != size or image.mode not in ("RGB", "RGBA"):
            raise BackgroundMaskUnavailable()
        if image.mode == "RGBA" and image.getchannel("A").getextrema() != (255, 255):
            raise BackgroundMaskUnavailable()
    return result


def plan_background_mask(
    document: DesignDocument, approved_svg: str, source: RasterArtifact
) -> BackgroundMask:
    """Remove only known background elements, render foreground and guard its alpha."""
    size = _source_size(document, source)
    root, nodes = _validated_layers(document, approved_svg)
    for child in list(root):
        if child.tag == _RECT and child.get("data-page-background") == "true":
            root.remove(child)
            continue
        node = nodes[child.get("data-node-id")]
        if node.role == "background" and not node.locked:
            root.remove(child)

    foreground = rasterize_svg(ElementTree.tostring(root, encoding="unicode"))
    if foreground.rasterizer != source.rasterizer or (foreground.width, foreground.height) != size:
        raise BackgroundMaskUnavailable()
    with Image.open(BytesIO(foreground.png)) as image:
        if image.mode != "RGBA" or image.size != size:
            raise BackgroundMaskUnavailable()
        # Any nonzero alpha, including antialiased edges, is protected.
        protected = image.getchannel("A").point(lambda value: 255 if value else 0)
    # Two-pixel guard band around all rendered foreground, including rotated
    # text and strokes. No geometry-box estimate or semantic segmentation.
    mask = ImageOps.invert(protected.filter(ImageFilter.MaxFilter(5)))
    counts = mask.histogram()
    if not counts[0] or not counts[255]:
        raise BackgroundMaskUnavailable()
    stream = BytesIO()
    mask.save(stream, format="PNG", optimize=False)
    return BackgroundMask(stream.getvalue(), counts[255])
