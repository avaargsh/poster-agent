"""Read-only SVG previews for authoritative templates, without a stored revision."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from xml.etree.ElementTree import SubElement, tostring

from defusedxml.ElementTree import fromstring

from .models import (
    AssetRef,
    BusinessFacts,
    DesignDocument,
    DesignNode,
    DocumentSource,
    FontRef,
    ImageNode,
    Page,
    PinnedTemplateSource,
    TextLine,
    TextNode,
    VersionedDesignDocument,
)
from .rendering import render_svg
from .slot_binding import BoundInstance, BoundSlot, bind_slots
from .template_catalog import Catalog
from .template_identity import TemplateBinding, TemplateInputs
from .text_layout import split_text_chunks

_SVG = "{http://www.w3.org/2000/svg}"
_ROLES = {"title": (60, "#f8fafc"), "price": (88, "#67e8f9"), "cta": (34, "#f8fafc")}


@dataclass(frozen=True)
class TemplatePreview:
    """Preview bytes and input identity, not a render receipt for approval."""

    document_id: str
    template: TemplateBinding
    width: int
    height: int
    svg: str
    svg_sha256: str


class PreviewLayoutError(ValueError):
    """The requested text cannot be laid out at the preview's minimum size."""


def _text_node(slot: BoundSlot) -> TextNode:
    box = slot.geometry
    limit, color = _ROLES[box.role]
    padding = min(12, box.width // 12, box.height // 12)
    available_x = box.width - 2 * padding
    available_y = box.height - 2 * padding
    for size in range(limit, 7, -1):
        # This is a conservative character-budget heuristic, not font shaping.
        # Explicit slot clipping prevents fallback glyphs affecting other roles.
        capacity = available_x * 10 // (size * 14)
        if capacity <= 0:
            continue
        if box.role != "title" and len(slot.value) > capacity:
            continue
        lines = split_text_chunks(slot.value, capacity)
        line_height = (size * 14 + 9) // 10
        if (
            len(lines) > 12
            or len(lines) * line_height > available_y
            or any(len(line) > capacity for line in lines)
        ):
            continue
        x = box.x + padding
        first_baseline = box.y + (box.height - len(lines) * line_height) // 2 + size
        return TextNode(
            node_id=box.slot_id,
            role=box.role,
            x=box.x,
            y=box.y,
            width=box.width,
            height=box.height,
            font_size=size,
            color=color,
            lines=[
                TextLine(text=line, x=x, y=first_baseline + i * line_height)
                for i, line in enumerate(lines)
            ],
        )
    raise PreviewLayoutError(f"{box.role} does not fit preview slot")


def _renderer_input(bound: BoundInstance) -> DesignDocument:
    # The V1-shaped projection is private to the legacy renderer. Do not expose
    # it as a persisted V1 document or treat the candidate ID as a revision.
    nodes: list[DesignNode] = []
    for slot in bound.slots:
        box = slot.geometry
        if box.role == "product":
            nodes.append(
                ImageNode(
                    node_id=box.slot_id,
                    role="product",
                    x=box.x,
                    y=box.y,
                    width=box.width,
                    height=box.height,
                    asset_id=bound.asset.asset_id,
                    fit="contain",
                )
            )
        else:
            nodes.append(_text_node(slot))
    asset = bound.asset
    return DesignDocument(
        document_id=bound.document_id,
        page=Page(width=bound.template.width, height=bound.template.height, background="#0b1f3a"),
        nodes=nodes,
        asset_refs=[
            AssetRef(
                asset_id=asset.asset_id,
                sha256=asset.sha256,
                byte_size=asset.byte_size,
                media_type=asset.media_type,
            )
        ],
        font_refs=[FontRef(family="Noto Sans CJK SC", weight=700)],
        facts=BusinessFacts(price=bound.price, currency=bound.currency),
        source=DocumentSource(template_id=bound.template.binding.template_id),
    )


def versioned_document_from_bound(bound: BoundInstance) -> VersionedDesignDocument:
    """Build a V3 revision-1 candidate from validated server-owned slot bindings."""
    if type(bound) is not BoundInstance:
        raise ValueError("validated template binding required")
    payload = _renderer_input(bound).model_dump(mode="python")
    payload["schema_version"] = 3
    # The repository assigns the durable identity only after validating the candidate.
    payload["document_id"] = "candidate_pending"
    payload["source"] = PinnedTemplateSource.from_binding(bound.template.binding).model_dump(
        mode="python"
    )
    return VersionedDesignDocument.model_validate(payload)


def _clip_text_slots(svg: str, bound: BoundInstance) -> str:
    # Parse only the server renderer's output, then add bounded rectangles from
    # the same resolved record. No SVG or CSS input is accepted from the caller.
    root = fromstring(svg, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    groups = {group.attrib["data-node-id"]: group for group in root.findall(f"{_SVG}g")}
    defs = SubElement(root, f"{_SVG}defs")
    root.remove(defs)
    root.insert(0, defs)
    for slot in bound.slots:
        box = slot.geometry
        if box.role == "product":
            continue
        clip_id = f"preview-clip-{box.slot_id}"
        clip = SubElement(defs, f"{_SVG}clipPath", id=clip_id, clipPathUnits="userSpaceOnUse")
        SubElement(
            clip,
            f"{_SVG}rect",
            x=str(box.x),
            y=str(box.y),
            width=str(box.width),
            height=str(box.height),
        )
        groups[box.slot_id].set("clip-path", f"url(#{clip_id})")
    return tostring(root, encoding="unicode")


def render_template_preview(
    catalog: Catalog, pin: TemplateBinding, inputs: TemplateInputs, product: bytes
) -> TemplatePreview:
    """Bind server-owned geometry and verified asset bytes, then preview offline."""
    bound = bind_slots(catalog, pin, inputs, product)
    document = _renderer_input(bound)
    rendered = render_svg(
        document, assets={bound.asset.asset_id: product}, normalize_orientation=True
    )
    svg = _clip_text_slots(rendered, bound)
    return TemplatePreview(
        document_id=bound.document_id,
        template=bound.template.binding,
        width=bound.template.width,
        height=bound.template.height,
        svg=svg,
        svg_sha256=hashlib.sha256(svg.encode("utf-8")).hexdigest(),
    )
