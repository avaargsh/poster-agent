"""Version-pinned Brand Kit policy for editable design snapshots.

The repository owns persistence and approvals. These helpers validate a bound
snapshot or initialize its styles before the first write; no I/O or pixel claims.
"""

from __future__ import annotations

import json

from .models import (
    BRANDED_SCHEMA_VERSION,
    SCHEMA_VERSION,
    BrandId,
    BrandKit,
    BrandKitBinding,
    BrandLogo,
    BrandPalette,
    BrandPolicy,
    BrandVersion,
    DesignDocument,
    ImageNode,
    RectNode,
    TextNode,
    VersionedDesignDocument,
)

__all__ = [
    "BrandId",
    "BrandKit",
    "BrandKitBinding",
    "BrandLogo",
    "BrandPalette",
    "BrandPolicy",
    "BrandVersion",
    "BrandPolicyError",
    "MAX_BRAND_KIT_BYTES",
    "parse_brand_kit",
    "validate_brand_document",
    "validate_brand_transition",
    "apply_brand_to_new_design",
]

MAX_BRAND_KIT_BYTES = 16 * 1024
_PROTECTED_ROLES = ("product", "price", "original_price", "cta", "logo")


class BrandPolicyError(ValueError):
    """Stable rejection code without embedding customer data or asset bytes."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate Brand Kit field")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("non-JSON Brand Kit constant")


def decode_brand_json(raw: bytes, *, max_bytes: int) -> object:
    """Decode bounded brand configuration without ambiguous JSON fields."""

    if type(raw) is not bytes or not 1 <= len(raw) <= max_bytes:
        raise ValueError("invalid Brand Kit JSON size")
    try:
        return json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_reject_constant
        )
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("invalid Brand Kit JSON") from exc


def parse_brand_kit(raw: bytes) -> BrandKit:
    """Load one bounded UTF-8 config; caller must establish trust independently."""

    return BrandKit.model_validate(decode_brand_json(raw, max_bytes=MAX_BRAND_KIT_BYTES))


def _trusted_kit(kit: BrandKit, pin: BrandKitBinding) -> BrandKit:
    # Pydantic model_copy/model_construct can bypass normal validation.
    checked = BrandKit.model_validate(kit.model_dump(mode="python"))
    expected = BrandKitBinding.model_validate(pin.model_dump(mode="python"))
    if checked.binding != expected:
        raise BrandPolicyError("BRAND_PIN_MISMATCH")
    return checked


SnapshotDocument = DesignDocument | VersionedDesignDocument


def _snapshot(document: SnapshotDocument) -> SnapshotDocument:
    if type(document) not in (DesignDocument, VersionedDesignDocument):
        raise BrandPolicyError("BRAND_DOCUMENT_INVALID")
    return type(document).model_validate(document.model_dump(mode="python"))


def _role_color(role: str, palette: BrandPalette) -> str:
    if role == "background":
        return palette.background
    if role in ("price", "original_price", "decoration"):
        return palette.accent
    return palette.foreground


def _check_document(document: SnapshotDocument, kit: BrandKit) -> None:
    if document.brand_policy is not None and (
        document.brand_policy.pin != kit.binding or document.brand_policy.kit != kit
    ):
        raise BrandPolicyError("BRAND_BINDING_MISMATCH")
    palette = kit.palette
    if document.page.background.lower() != palette.background:
        raise BrandPolicyError("BRAND_COLOR")
    if any(
        font.family != kit.font_family or font.weight not in kit.font_weights
        for font in document.font_refs
    ):
        raise BrandPolicyError("BRAND_FONT")

    roles = {node.role: node for node in document.nodes if node.role in _PROTECTED_ROLES}
    refs = {ref.asset_id: ref for ref in document.asset_refs}
    if "product" not in roles:
        raise BrandPolicyError("BRAND_PRODUCT_REQUIRED")
    for node in roles.values():
        if not node.visible or node.opacity != 1:
            raise BrandPolicyError("BRAND_PROTECTED_VISIBILITY")
        if (
            node.rotation != 0
            or node.x < 0
            or node.y < 0
            or node.x + node.width > document.page.width
            or node.y + node.height > document.page.height
        ):
            raise BrandPolicyError("BRAND_PROTECTED_BOUNDS")
    product = roles["product"]
    if not isinstance(product, ImageNode) or refs[product.asset_id].sha256 is None:
        raise BrandPolicyError("BRAND_ASSET_UNBOUND")

    logo = roles.get("logo")
    if kit.logo is None:
        if logo is not None:
            raise BrandPolicyError("BRAND_LOGO")
    elif (
        not isinstance(logo, ImageNode)
        or logo.asset_id == product.asset_id
        or refs[logo.asset_id].model_dump(mode="python") != kit.logo.model_dump(mode="python")
    ):
        raise BrandPolicyError("BRAND_LOGO")

    allowed_colors = {palette.background, palette.foreground, palette.accent}
    for node in document.nodes:
        if isinstance(node, TextNode):
            if node.font_family != kit.font_family or node.font_weight not in kit.font_weights:
                raise BrandPolicyError("BRAND_FONT")
            expected = _role_color(node.role, palette)
            if node.color.lower() != expected:
                raise BrandPolicyError("BRAND_COLOR")
        elif isinstance(node, RectNode):
            expected = _role_color(node.role, palette)
            if node.fill.lower() != expected or (
                node.stroke is not None and node.stroke.lower() not in allowed_colors
            ):
                raise BrandPolicyError("BRAND_COLOR")
        elif isinstance(node, ImageNode) and node.role == "background":
            # A raster background cannot be proven palette-compliant by its metadata.
            raise BrandPolicyError("BRAND_BACKGROUND_IMAGE")


def validate_brand_document(
    document: SnapshotDocument, *, kit: BrandKit, pin: BrandKitBinding
) -> None:
    """Require structural brand compliance; no I/O, writes or pixel assertions."""

    _check_document(_snapshot(document), _trusted_kit(kit, pin))


def validate_brand_transition(
    before: SnapshotDocument, after: SnapshotDocument, *, kit: BrandKit, pin: BrandKitBinding
) -> None:
    """Require both snapshots to comply and preserve protected roles/asset refs.

    Only ordinary, next-revision transitions under the same trusted kit are
    modeled. Initial application, brand migration and persistence are separate
    future operations, not an implicit exemption or authorization here.
    """

    policy = _trusted_kit(kit, pin)
    old, new = _snapshot(before), _snapshot(after)
    if old.schema_version != new.schema_version or old.brand_policy != new.brand_policy:
        raise BrandPolicyError("BRAND_BINDING_MISMATCH")
    if old.document_id != new.document_id:
        raise BrandPolicyError("BRAND_DOCUMENT_ID")
    if new.revision != old.revision + 1:
        raise BrandPolicyError("BRAND_REVISION")
    if old.source != new.source or (old.page.width, old.page.height) != (
        new.page.width,
        new.page.height,
    ):
        raise BrandPolicyError("BRAND_DOCUMENT_SHAPE")
    _check_document(old, policy)
    _check_document(new, policy)
    if old.facts != new.facts:
        raise BrandPolicyError("BRAND_PROTECTED_FACTS")

    old_roles = {node.role: node for node in old.nodes if node.role in _PROTECTED_ROLES}
    new_roles = {node.role: node for node in new.nodes if node.role in _PROTECTED_ROLES}
    if old_roles != new_roles:
        raise BrandPolicyError("BRAND_PROTECTED_ROLE")
    old_refs = {ref.asset_id: ref for ref in old.asset_refs}
    new_refs = {ref.asset_id: ref for ref in new.asset_refs}
    for node in old_roles.values():
        if isinstance(node, ImageNode) and old_refs[node.asset_id] != new_refs[node.asset_id]:
            raise BrandPolicyError("BRAND_PROTECTED_ASSET")
    # Brand-governed ordinary edits cannot add/remove nodes or change stacking order.
    # This preserves the existing protected-role stacking relation, without
    # claiming pixel-level visibility after changes to other node geometry.
    if [node.node_id for node in old.nodes] != [node.node_id for node in new.nodes]:
        raise BrandPolicyError("BRAND_NODE_ORDER")


def apply_brand_to_new_design(document: DesignDocument, policy: BrandPolicy) -> DesignDocument:
    """Initial server-owned styling, only before the first persistence.

    The existing square template has no logo slot; do not invent one, accept
    a user-supplied asset URL, or imply that a missing logo meets policy.
    """
    checked = BrandPolicy.model_validate(policy.model_dump(mode="python"))
    source = _snapshot(document)
    if source.schema_version != SCHEMA_VERSION or source.revision != 1:
        raise BrandPolicyError("BRAND_INITIAL_ONLY")
    kit = checked.kit
    if kit.logo is not None:
        raise BrandPolicyError("BRAND_LOGO")
    data = source.model_dump(mode="python")
    data["schema_version"] = BRANDED_SCHEMA_VERSION
    data["brand_policy"] = checked.model_dump(mode="python")
    data["page"]["background"] = kit.palette.background
    data["font_refs"] = [
        {"family": kit.font_family, "weight": weight, "source": "system", "style": "normal"}
        for weight in kit.font_weights
    ]
    for node in data["nodes"]:
        if node["node_type"] == "text":
            node["color"] = _role_color(node["role"], kit.palette)
            if node["font_weight"] not in kit.font_weights:
                node["font_weight"] = kit.font_weights[-1]
        elif node["node_type"] == "rect":
            node["fill"] = _role_color(node["role"], kit.palette)
            if node["stroke"] is not None:
                node["stroke"] = kit.palette.accent
    result = DesignDocument.model_validate(data)
    validate_brand_document(result, kit=kit, pin=checked.pin)
    return result
