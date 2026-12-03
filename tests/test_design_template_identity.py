"""Canonical identity for candidate template inputs, not legacy document IDs."""

from dataclasses import replace
from decimal import Decimal, localcontext

import pytest

from app.designs.template_identity import TemplateBinding, TemplateInputs, document_identity

A = "a" * 64
B = "b" * 64
T = TemplateBinding("hero-square", 1, A)
I = TemplateInputs("新品", Decimal("129.00"), "product", B, "立即选购")


def test_delimiter_ambiguity_removed():
    first = TemplateInputs("A", Decimal("1.00"), "x", B, "2.00|y")
    second = TemplateInputs("A|1.00|x", Decimal("2.00"), "y", B)
    assert document_identity(T, first) != document_identity(T, second)


def test_known_identity_vector():
    expected = "doc_v2_5ae5a4be5c4e81a1b1b47300c908988e91d98b7be72cf88e674a92da"
    assert document_identity(T, I) == expected


@pytest.mark.parametrize("change", [{"template_id": "split-square"}, {"version": 2}, {"digest": B}])
def test_template_binding_changes_identity(change):
    assert document_identity(replace(T, **change), I) != document_identity(T, I)


@pytest.mark.parametrize(
    "change",
    [
        {"title": "其他商品"},
        {"price": Decimal("129.01")},
        {"product_asset_id": "different"},
        {"product_digest": A},
        {"cta": None},
    ],
)
def test_input_changes_identity(change):
    assert document_identity(T, replace(I, **change)) != document_identity(T, I)


def test_decimal_scale_and_whitespace_normalize():
    changed = replace(I, price=Decimal("129"), title=" 新品 ", cta=" 立即选购 ")
    assert document_identity(T, changed) == document_identity(T, I)


@pytest.mark.parametrize(
    "change", [{"version": True}, {"version": 0}, {"digest": "xyz"}, {"template_id": "bad|id"}]
)
def test_invalid_template_rejected(change):
    with pytest.raises(ValueError):
        replace(T, **change)


@pytest.mark.parametrize(
    "change",
    [
        {"price": Decimal("NaN")},
        {"price": Decimal("0")},
        {"price": Decimal("1.001")},
        {"price": 129},
        {"title": "\n新品"},
        {"title": " "},
        {"cta": "\x00"},
        {"product_digest": "bad"},
        {"product_asset_id": "bad|id"},
    ],
)
def test_invalid_input_rejected(change):
    with pytest.raises(ValueError):
        replace(I, **change)


def test_ambient_decimal_context_independent():
    with localcontext() as context:
        context.prec = 2
        assert document_identity(T, replace(I, price=Decimal("129.00"))) == document_identity(T, I)


def test_unvalidated_inputs_rejected():
    with pytest.raises(ValueError):
        document_identity({"id": "hero-square"}, I)
    with pytest.raises(ValueError):
        document_identity(T, {"title": "新品"})
