"""Reconstruct native V3 layers from an exact, freshly recomputed branded preview.

The caller supplies independently trusted catalog, registry and physical face snapshots.
A matching candidate digest is a consistency check, not proof of human review,
persistent identity, rendering equivalence with SVG, or permission to export.
"""

from __future__ import annotations

import hmac
import re
from dataclasses import dataclass
from decimal import Decimal

from .brand_kit import validate_brand_document
from .brand_registry import BrandRegistry
from .errors import DesignError, InvalidCommandError
from .font_profile import FontProfile
from .models import (
    AssetRef,
    BrandKitBinding,
    BusinessFacts,
    DesignNode,
    FontRef,
    ImageNode,
    Page,
    PinnedTemplateSource,
    TextLine,
    TextNode,
    VersionedDesignDocument,
)
from .pinned_template_source import verify_initial_geometry
from .poster_composite import BrandedPosterComposite, compose_branded_template_png
from .slot_binding import inputs_for_product
from .template_catalog import Catalog
from .template_identity import TemplateBinding


class NativeCandidateError(InvalidCommandError):
    code = "NATIVE_CANDIDATE_INVALID"

    @property
    def default_message(self) -> str:
        return "native template candidate could not be reconstructed"


@dataclass(frozen=True)
class NativeTemplateCandidate:
    document: VersionedDesignDocument
    preview: BrandedPosterComposite


def build_native_template_candidate(
    catalog: Catalog,
    pin: TemplateBinding,
    *,
    title: str,
    price: Decimal,
    product: bytes,
    profile: FontProfile,
    registry: BrandRegistry,
    brand_pin: BrandKitBinding,
    expected_preview_sha256: str,
    cta: str | None = None,
) -> NativeTemplateCandidate:
    """Require the exact preview receipt; never accept a caller-supplied node or kit."""

    if (
        type(expected_preview_sha256) is not str
        or re.fullmatch(r"[0-9a-f]{64}", expected_preview_sha256) is None
    ):
        raise NativeCandidateError()
    result = compose_native_template_candidate(
        catalog,
        pin,
        title=title,
        price=price,
        product=product,
        profile=profile,
        registry=registry,
        brand_pin=brand_pin,
        cta=cta,
    )
    if not hmac.compare_digest(expected_preview_sha256, result.preview.receipt_sha256):
        raise NativeCandidateError(
            "preview inputs or render profile changed; regenerate the preview",
            code="PREVIEW_RECEIPT_MISMATCH",
        )
    return result


def compose_native_template_candidate(
    catalog: Catalog,
    pin: TemplateBinding,
    *,
    title: str,
    price: Decimal,
    product: bytes,
    profile: FontProfile,
    registry: BrandRegistry,
    brand_pin: BrandKitBinding,
    cta: str | None = None,
) -> NativeTemplateCandidate:
    """Trusted internal measured projection, never confirmation or approval."""
    if (
        type(catalog) is not Catalog
        or type(registry) is not BrandRegistry
        or type(profile) is not FontProfile
    ):
        raise NativeCandidateError()
    try:
        policy = registry.resolve(brand_pin)
        facts = inputs_for_product(title, price, product, cta)
        preview = compose_branded_template_png(
            catalog, pin, facts, product, profile, kit=policy.kit, brand_pin=policy.pin
        )
    except (ValueError, DesignError) as exc:
        raise NativeCandidateError() from exc

    # Use the very plan that produced the PNG, rather than a second layout pass.
    # Its text raster hash binds the plan, measured glyph ink and colors.
    plan = preview.poster.layout_plan
    record = catalog.resolve(pin)
    palette = policy.kit.palette
    text = {item.slot_id: item for item in plan.text}
    nodes: list[DesignNode] = []
    for slot in record.slots:
        geometry = dict(
            node_id=slot.slot_id,
            x=slot.x,
            y=slot.y,
            width=slot.width,
            height=slot.height,
        )
        if slot.role == "product":
            nodes.append(
                ImageNode(
                    **geometry,
                    role="product",
                    fit="contain",
                    locked=True,
                    asset_id=plan.asset.asset_id,
                )
            )
        elif slot.slot_id in text:
            item = text[slot.slot_id]
            nodes.append(
                TextNode(
                    **geometry,
                    role=item.role,
                    locked=item.role != "title",
                    font_family=profile.family,
                    font_weight=profile.weight,
                    font_size=item.layout.font_size,
                    color=palette.accent if item.role == "price" else palette.foreground,
                    lines=[
                        TextLine(text=line.text, x=line.x, y=line.baseline)
                        for line in item.layout.lines
                    ],
                )
            )
    asset = plan.asset
    document = VersionedDesignDocument(
        schema_version=3,
        # This is a deterministic draft ID, neither the compositing transient
        # ID nor a server-assigned durable document ID.
        document_id="draft_" + preview.receipt_sha256[:56],
        revision=1,
        page=Page(width=record.width, height=record.height, background=palette.background),
        nodes=nodes,
        asset_refs=[
            AssetRef(
                asset_id=asset.asset_id,
                sha256=asset.sha256,
                byte_size=asset.byte_size,
                media_type=asset.media_type,
            )
        ],
        font_refs=[FontRef(family=profile.family, weight=profile.weight)],
        facts=BusinessFacts(price=facts.price),
        source=PinnedTemplateSource.from_binding(record.binding),
        brand_policy=policy,
    )
    verify_initial_geometry(document, document.source, catalog)
    validate_brand_document(document, kit=policy.kit, pin=policy.pin)
    return NativeTemplateCandidate(document=document, preview=preview)
