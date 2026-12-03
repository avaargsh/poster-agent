"""Version-pinned Brand Kit policy for editable design snapshots.

This module is a read-only validation boundary. It does not bind a brand to
a stored document, authorize mutations, approve exports or verify raster pixels.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .models import (
    MAX_ASSET_BYTES,
    AssetId,
    DesignDocument,
    HexColor,
    ImageNode,
    RectNode,
    Sha256,
    TextNode,
)

MAX_BRAND_KIT_BYTES = 16 * 1024
BrandId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
BrandVersion = Annotated[int, Field(ge=1, le=2**31 - 1, strict=True)]
_PROTECTED_ROLES = ("product", "price", "original_price", "cta", "logo")


class BrandPolicyError(ValueError):
    """Stable rejection code without embedding customer data or asset bytes."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class BrandPalette(_FrozenModel):
    background: HexColor
    foreground: HexColor
    accent: HexColor

    @field_validator("background", "foreground", "accent")
    @classmethod
    def canonical_color(cls, color: str) -> str:
        return color.lower()


class BrandLogo(_FrozenModel):
    """A required, content-addressed logo binding, not an uploaded file."""

    asset_id: AssetId
    sha256: Sha256
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    byte_size: Annotated[int, Field(ge=1, le=MAX_ASSET_BYTES, strict=True)]


class BrandKitBinding(_FrozenModel):
    brand_id: BrandId
    version: BrandVersion
    digest: Sha256


class BrandKit(_FrozenModel):
    brand_id: BrandId
    version: BrandVersion
    palette: BrandPalette
    font_family: Literal["Noto Sans CJK SC"]
    font_weights: Annotated[tuple[Literal[400, 700], ...], Field(min_length=1, max_length=2)]
    logo: BrandLogo | None

    @field_validator("font_weights", mode="before")
    @classmethod
    def canonical_weights(cls, value: object) -> tuple[int, ...]:
        if not isinstance(value, (list, tuple)) or any(type(weight) is not int for weight in value):
            raise ValueError("font_weights must contain integers")
        if len(value) != len(set(value)):
            raise ValueError("duplicate font weights")
        return tuple(sorted(value))

    @property
    def binding(self) -> BrandKitBinding:
        payload = {
            "domain": "poster-agent/brand-kit/v1",
            "kit": self.model_dump(mode="json"),
        }
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        return BrandKitBinding(
            brand_id=self.brand_id,
            version=self.version,
            digest=hashlib.sha256(canonical).hexdigest(),
        )


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate Brand Kit field")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("non-JSON Brand Kit constant")


def parse_brand_kit(raw: bytes) -> BrandKit:
    """Load one bounded UTF-8 config; caller must establish trust independently."""

    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_BRAND_KIT_BYTES:
        raise ValueError("invalid Brand Kit JSON size")
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_reject_constant
        )
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("invalid Brand Kit JSON") from exc
    return BrandKit.model_validate(value)


def _trusted_kit(kit: BrandKit, pin: BrandKitBinding) -> BrandKit:
    # Pydantic model_copy/model_construct can bypass normal validation.
    checked = BrandKit.model_validate(kit.model_dump(mode="python"))
    expected = BrandKitBinding.model_validate(pin.model_dump(mode="python"))
    if checked.binding != expected:
        raise BrandPolicyError("BRAND_PIN_MISMATCH")
    return checked


def _snapshot(document: DesignDocument) -> DesignDocument:
    return DesignDocument.model_validate(document.model_dump(mode="python"))


def _check_document(document: DesignDocument, kit: BrandKit) -> None:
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
            expected = (
                palette.accent if node.role in ("price", "original_price") else palette.foreground
            )
            if node.color.lower() != expected:
                raise BrandPolicyError("BRAND_COLOR")
        elif isinstance(node, RectNode):
            expected = palette.background if node.role == "background" else palette.accent
            if node.fill.lower() != expected or (
                node.stroke is not None and node.stroke.lower() not in allowed_colors
            ):
                raise BrandPolicyError("BRAND_COLOR")
        elif isinstance(node, ImageNode) and node.role == "background":
            # A raster background cannot be proven palette-compliant by its metadata.
            raise BrandPolicyError("BRAND_BACKGROUND_IMAGE")


def validate_brand_document(
    document: DesignDocument, *, kit: BrandKit, pin: BrandKitBinding
) -> None:
    """Require structural brand compliance; no I/O, writes or pixel assertions."""

    _check_document(_snapshot(document), _trusted_kit(kit, pin))


def validate_brand_transition(
    before: DesignDocument, after: DesignDocument, *, kit: BrandKit, pin: BrandKitBinding
) -> None:
    """Require both snapshots to comply and preserve protected roles/asset refs.

    Only ordinary, next-revision transitions under the same trusted kit are
    modeled. Initial application, brand migration and persistence are separate
    future operations, not an implicit exemption or authorization here.
    """

    policy = _trusted_kit(kit, pin)
    old, new = _snapshot(before), _snapshot(after)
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
