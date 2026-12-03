"""Explicit V3 snapshot contract; not yet admitted by the legacy repository."""

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from test_design_pinned_template_source import CATALOG, PIN, candidate

from app.designs.models import (
    BrandKit,
    BrandPalette,
    BrandPolicy,
    DesignDocument,
    VersionedDesignDocument,
)
from app.designs.pinned_template_source import PinnedTemplateSource, verify_initial_geometry
from app.designs.template_catalog import CatalogError


def make_brand_policy():
    kit = BrandKit(
        brand_id="synthetic",
        version=1,
        palette=BrandPalette(
            background="#ffffff",
            foreground="#111111",
            accent="#111111",
        ),
        font_family="Noto Sans CJK SC",
        font_weights=(700,),
        logo=None,
    )
    return BrandPolicy(kit=kit, pin=kit.binding)


def versioned_payload(pin=PIN, *, branded=None):
    data = candidate(pin).model_dump(mode="python")
    data["schema_version"] = 3
    data["source"] = PinnedTemplateSource.from_binding(pin).model_dump()
    data["asset_refs"][0].update(sha256="a" * 64, media_type="image/png", byte_size=10)
    if branded is not None:
        data["brand_policy"] = branded
    return data


@pytest.mark.parametrize("pin", CATALOG.bindings())
def test_versioned_round_trip_keeps_exact_template_binding(pin):
    doc = VersionedDesignDocument.model_validate(versioned_payload(pin))
    restored = VersionedDesignDocument.model_validate_json(doc.model_dump_json())
    assert restored == doc
    assert restored.source.binding == pin
    assert verify_initial_geometry(restored, restored.source, CATALOG) == CATALOG.resolve(pin)
    with pytest.raises(ValidationError):
        DesignDocument.model_validate_json(doc.model_dump_json())


def test_explicit_version_and_source_required():
    for key in ("schema_version", "source"):
        payload = versioned_payload()
        del payload[key]
        with pytest.raises(ValidationError):
            VersionedDesignDocument.model_validate(payload)
    for version in (1, 2, "3", True):
        with pytest.raises(ValidationError):
            VersionedDesignDocument.model_validate(
                versioned_payload() | {"schema_version": version}
            )


@pytest.mark.parametrize(
    "change",
    [
        {"template_version": True},
        {"template_version": 0},
        {"template_digest": "bad"},
        {"template_digest": "A" * 64},
    ],
)
def test_invalid_source_rejected(change):
    payload = versioned_payload()
    payload["source"].update(change)
    with pytest.raises(ValidationError):
        VersionedDesignDocument.model_validate(payload)


def test_unbound_product_and_transient_document_rejected():
    payload = versioned_payload()
    payload["asset_refs"] = [{"asset_id": "product"}]
    with pytest.raises(ValidationError):
        VersionedDesignDocument.model_validate(payload)
    with pytest.raises(ValidationError):
        VersionedDesignDocument.model_validate(
            versioned_payload() | {"document_id": "doc_v2_" + "a" * 56}
        )


def test_versioned_geometry_refuses_mismatched_explicit_pin():
    doc = VersionedDesignDocument.model_validate(versioned_payload())
    other = PinnedTemplateSource.from_binding(CATALOG.bindings()[1])
    with pytest.raises(CatalogError):
        verify_initial_geometry(doc, other, CATALOG)


def test_versioned_copy_cannot_serialize_unpinned_source():
    doc = VersionedDesignDocument.model_validate(versioned_payload())
    changed = doc.model_copy(update={"source": candidate().source})
    with pytest.raises(PydanticSerializationError):
        changed.model_dump_json()


def test_brand_policy_roundtrip_without_legacy_conversion():
    policy = make_brand_policy()
    doc = VersionedDesignDocument.model_validate(versioned_payload(branded=policy))
    assert doc.brand_policy == policy
    assert VersionedDesignDocument.model_validate_json(doc.model_dump_json()) == doc
    with pytest.raises(ValidationError):
        DesignDocument.model_validate_json(doc.model_dump_json())


def test_shared_business_price_invariant():
    payload = versioned_payload()
    next(node for node in payload["nodes"] if node["role"] == "price")["lines"][0]["text"] = "¥1.00"
    with pytest.raises(ValidationError):
        VersionedDesignDocument.model_validate(payload)


def test_versioned_copy_cannot_serialize_downgraded_schema():
    doc = VersionedDesignDocument.model_validate(versioned_payload())
    changed = doc.model_copy(update={"schema_version": 2})
    with pytest.raises(PydanticSerializationError):
        changed.model_dump_json()


def test_model_copy_cannot_serialize_invalid_template_pin():
    doc = VersionedDesignDocument.model_validate(versioned_payload())
    changed = doc.model_copy(
        update={"source": doc.source.model_copy(update={"template_version": 0})}
    )
    with pytest.raises(PydanticSerializationError):
        changed.model_dump_json()
