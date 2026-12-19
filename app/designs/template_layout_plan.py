"""Compose verified template assets with pinned font measurement, not render authority."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from PIL import ImageFont

from .font_profile import FontProfile
from .measured_layout import LayoutError, LayoutPolicy, MeasuredLayout, TextBox, _fit_text_with_font
from .slot_binding import AssetReceipt, BindingError, bind_slots
from .template_catalog import Catalog
from .template_identity import TemplateBinding, TemplateInputs


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class SlotLayout:
    role: str
    slot_id: str
    layout: MeasuredLayout


@dataclass(frozen=True)
class TemplateLayoutPlan:
    binding: TemplateBinding
    document_id: str
    asset: AssetReceipt
    font_fingerprint: str
    text: tuple[SlotLayout, ...]
    plan_sha256: str


def _policy(role: str, width: int, height: int) -> LayoutPolicy:
    padding = min(12, width // 12, height // 12)
    if role == "title":
        return LayoutPolicy(18, 60, 4, padding, 6)
    if role == "price":
        return LayoutPolicy(24, 88, 1, padding, 0)
    if role == "cta":
        return LayoutPolicy(16, 34, 1, padding, 0)
    raise PlanError("unsupported text role")


def plan_template_layout(
    catalog: Catalog,
    pin: TemplateBinding,
    inputs: TemplateInputs,
    product: bytes,
    profile: FontProfile,
) -> TemplateLayoutPlan:
    """Plan all text roles or fail closed, without accepting external slot geometry."""
    plan, _ = _plan_template_layout_with_fonts(catalog, pin, inputs, product, profile)
    return plan


def _plan_template_layout_with_fonts(
    catalog: Catalog,
    pin: TemplateBinding,
    inputs: TemplateInputs,
    product: bytes,
    profile: FontProfile,
) -> tuple[TemplateLayoutPlan, tuple[ImageFont.FreeTypeFont, ...]]:
    """Keep selected fonts local to the trusted planning/rasterization call."""
    if type(profile) is not FontProfile:
        raise PlanError("trusted font profile required")
    try:
        bound = bind_slots(catalog, pin, inputs, product)
        layouts = []
        fonts = []
        for slot in bound.slots:
            box = slot.geometry
            if box.role == "product":
                continue
            policy = _policy(box.role, box.width, box.height)
            layout, font = _fit_text_with_font(
                profile, slot.value, TextBox(box.x, box.y, box.width, box.height), policy
            )
            layouts.append(SlotLayout(box.role, box.slot_id, layout))
            fonts.append(font)
    except (BindingError, LayoutError) as exc:
        raise PlanError("template layout cannot be planned") from exc
    payload = {
        "domain": "poster-agent/template-layout-plan/candidate-1",
        "binding": asdict(pin),
        "document_id": bound.document_id,
        "asset": asdict(bound.asset),
        "font_fingerprint": profile.fingerprint,
        "text": [asdict(item) for item in layouts],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    plan = TemplateLayoutPlan(
        pin,
        bound.document_id,
        bound.asset,
        profile.fingerprint,
        tuple(layouts),
        hashlib.sha256(raw.encode()).hexdigest(),
    )
    return plan, tuple(fonts)
