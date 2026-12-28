"""A render target binds a persisted snapshot, not an input-derived preview ID."""

from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from app.designs.revision_render_target import RevisionRenderTarget
from app.designs.template_identity import TemplateBinding, TemplateInputs, document_identity

A = "a" * 64
B = "b" * 64
C = "c" * 64
PIN = TemplateBinding("hero-square", 1, A)
TARGET = RevisionRenderTarget("doc_persisted_01", 1, PIN, B, C)


def test_canonical_digest():
    assert TARGET.digest == "8d8145be390fef54b0e71b710fb0f019c86a8bccb8b7f22bb11fef50376ea3e6"


def test_title_edit_changes_candidate_but_not_persistent_identity():
    inputs = TemplateInputs("新品", Decimal("129.00"), "product", C)
    edited = replace(inputs, title="限时新品")
    assert document_identity(PIN, inputs) != document_identity(PIN, edited)
    next_target = replace(TARGET, revision=2, spec_digest=A)
    assert next_target.document_id == TARGET.document_id
    assert next_target.digest != TARGET.digest


@pytest.mark.parametrize(
    "change",
    [
        {"document_id": "doc_persisted_02"},
        {"revision": 2},
        {"template": replace(PIN, template_id="split-square")},
        {"template": replace(PIN, version=2)},
        {"template": replace(PIN, digest=B)},
        {"spec_digest": A},
        {"asset_manifest_digest": A},
    ],
)
def test_each_snapshot_component_changes_digest(change):
    assert replace(TARGET, **change).digest != TARGET.digest


@pytest.mark.parametrize(
    "change",
    [
        {"document_id": "doc_v2_" + "a" * 56},
        {"document_id": "bad/id"},
        {"document_id": ""},
        {"revision": True},
        {"revision": 0},
        {"revision": 2**63},
        {"template": {"template_id": "hero-square", "version": 1, "digest": A}},
        {"spec_digest": "bad"},
        {"asset_manifest_digest": A.upper()},
    ],
)
def test_invalid_or_transient_target_rejected(change):
    with pytest.raises(ValueError):
        replace(TARGET, **change)


def test_target_is_frozen():
    with pytest.raises(FrozenInstanceError):
        TARGET.revision = 2
