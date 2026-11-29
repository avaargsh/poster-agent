"""Conservative raster-derived mask for a candidate, never a design mutation."""

from dataclasses import dataclass
from io import BytesIO
from xml.etree import ElementTree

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


def plan_background_mask(
    document: DesignDocument, approved_svg: str, source: RasterArtifact
) -> BackgroundMask:
    """Remove only known background elements, render foreground and guard its alpha."""
    size = (document.page.width, document.page.height)
    if size not in ((512, 512), (1024, 1024)) or size != (source.width, source.height):
        raise BackgroundMaskUnavailable()
    try:
        root = ElementTree.fromstring(approved_svg)
    except ElementTree.ParseError:
        raise BackgroundMaskUnavailable() from None
    if root.tag != _NS:
        raise BackgroundMaskUnavailable()
    nodes = {node.node_id: node for node in document.nodes if node.visible}
    seen = set()
    page_count = 0
    for child in list(root):
        if child.tag == _RECT and child.get("data-page-background") == "true":
            page_count += 1
            root.remove(child)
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
        seen.add(node_id)
        if node.role == "background" and not node.locked:
            root.remove(child)
    if page_count != 1 or seen != set(nodes):
        raise BackgroundMaskUnavailable()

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
