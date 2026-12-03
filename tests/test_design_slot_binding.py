"""Bind real product bytes to exact server-resolved template slots."""

from __future__ import annotations

import hashlib
import json
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.designs.slot_binding import BindingError, bind_slots
from app.designs.template_catalog import Catalog, builtin_catalog
from app.designs.template_identity import TemplateBinding, TemplateInputs, document_identity


def image_bytes(fmt="PNG", size=(12, 10)):
    buffer = BytesIO()
    Image.new("RGB", size, (12, 34, 56)).save(buffer, format=fmt)
    return buffer.getvalue()


def inputs(raw, **changes):
    return replace(
        TemplateInputs(
            "新品", Decimal("129.00"), "product", hashlib.sha256(raw).hexdigest(), "立即选购"
        ),
        **changes,
    )


def bind(raw=None, **changes):
    raw = image_bytes() if raw is None else raw
    catalog = builtin_catalog()
    return bind_slots(catalog, catalog.bindings()[0], inputs(raw, **changes), raw)


@pytest.mark.parametrize("index", range(6))
def test_builtin_roles_and_actual_asset(index):
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    raw = image_bytes()
    data = inputs(raw)
    result = bind_slots(catalog, pin, data, raw)
    assert result.template == catalog.resolve(pin)
    assert result.document_id == document_identity(pin, data)
    assert {slot.geometry.role: slot.value for slot in result.slots} == {
        "title": "新品",
        "product": "product",
        "price": "¥129.00",
        "cta": "立即选购",
    }
    assert result.asset.sha256 == data.product_digest
    assert result.asset.byte_size == len(raw)
    assert (result.asset.media_type, result.asset.width, result.asset.height) == (
        "image/png",
        12,
        10,
    )
    assert result.price == Decimal("129.00") and result.currency == "CNY"


@pytest.mark.parametrize("fmt, media", [("JPEG", "image/jpeg"), ("WEBP", "image/webp")])
def test_other_formats(fmt, media):
    assert bind(image_bytes(fmt)).asset.media_type == media


def test_deterministic_and_frozen():
    result = bind()
    assert result == bind()
    with pytest.raises(FrozenInstanceError):
        result.slots[0].value = "changed"
    with pytest.raises(FrozenInstanceError):
        result.asset.sha256 = "a" * 64


def test_optional_cta_and_exact_cents():
    result = bind(cta=None, price=Decimal("999999"))
    assert {s.geometry.role: s.value for s in result.slots} == {
        "title": "新品",
        "product": "product",
        "price": "¥999999.00",
    }


@pytest.mark.parametrize(
    "change", [{"version": 2}, {"digest": "a" * 64}, {"template_id": "unknown"}]
)
def test_no_template_fallback(change):
    catalog = builtin_catalog()
    raw = image_bytes()
    with pytest.raises(BindingError):
        bind_slots(catalog, replace(catalog.bindings()[0], **change), inputs(raw), raw)


def test_projection_not_accepted():
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw = image_bytes()
    with pytest.raises(BindingError):
        bind_slots(catalog.resolve(pin), pin, inputs(raw), raw)


def test_tamper_and_mutable_asset():
    catalog = builtin_catalog()
    pin = catalog.bindings()[0]
    raw = image_bytes()
    for altered in (image_bytes(size=(13, 10)), bytearray(raw)):
        with pytest.raises(BindingError):
            bind_slots(catalog, pin, inputs(raw), altered)


@pytest.mark.parametrize(
    "kind", ["empty", "text", "gif", "truncated", "wide", "pixels", "bytes", "animated"]
)
def test_invalid_asset(kind):
    if kind == "animated":
        buffer = BytesIO()
        Image.new("RGB", (5, 5), "red").save(
            buffer, format="PNG", save_all=True, append_images=[Image.new("RGB", (5, 5), "blue")]
        )
        raw = buffer.getvalue()
    else:
        factories = {
            "empty": lambda: b"",
            "text": lambda: b"not an image",
            "gif": lambda: image_bytes("GIF"),
            "truncated": lambda: image_bytes()[:24],
            "wide": lambda: image_bytes(size=(4097, 1)),
            "pixels": lambda: image_bytes(size=(3000, 3000)),
            "bytes": lambda: b"x" * (8 * 1024 * 1024 + 1),
        }
        raw = factories[kind]()
    with pytest.raises(BindingError):
        bind(raw)


@pytest.mark.parametrize("required", [True, None])
def test_cta_not_silently_dropped(required):
    catalog = builtin_catalog()
    base = catalog.resolve(catalog.bindings()[0])
    slots = []
    for s in base.slots:
        if s.role == "cta" and required is None:
            continue
        slots.append({**vars(s), "required": True})
    obj = dict(
        schema="poster-template-record/candidate-1",
        template_id="test-cta",
        version=1,
        width=base.width,
        height=base.height,
        slots=slots,
    )
    raw_record = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    pin = TemplateBinding("test-cta", 1, hashlib.sha256(raw_record).hexdigest())
    catalog = Catalog(((pin, raw_record),))
    raw = image_bytes()
    data = inputs(raw, cta=None) if required else inputs(raw)
    with pytest.raises(BindingError):
        bind_slots(catalog, pin, data, raw)
