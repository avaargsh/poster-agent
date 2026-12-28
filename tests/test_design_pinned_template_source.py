"""Exact template source metadata and initial candidate geometry admission."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from app.designs.models import BrandKit, BrandPolicy, DesignDocument, DocumentSource
from app.designs.pinned_template_source import PinnedTemplateSource, verify_initial_geometry
from app.designs.template_catalog import CatalogError, builtin_catalog

CATALOG = builtin_catalog()
PIN = CATALOG.bindings()[0]


def candidate(pin=PIN, *, cta=True):
    record = CATALOG.resolve(pin)
    nodes = []
    for slot in record.slots:
        if slot.role == "cta" and not cta:
            continue
        node = dict(
            node_id=slot.slot_id,
            role=slot.role,
            x=slot.x,
            y=slot.y,
            width=slot.width,
            height=slot.height,
        )
        if slot.role == "product":
            node.update(node_type="image", asset_id="product")
        else:
            text = "¥129.00" if slot.role == "price" else "新品"
            node.update(node_type="text", lines=[dict(text=text, x=slot.x, y=slot.y)])
        nodes.append(node)
    return DesignDocument(
        document_id="doc_example",
        page=dict(width=record.width, height=record.height, background="#ffffff"),
        nodes=nodes,
        asset_refs=[dict(asset_id="product")],
        font_refs=[dict(family="Noto Sans CJK SC", weight=700)],
        facts=dict(price=Decimal("129.00")),
        source=dict(template_id=pin.template_id),
    )


@pytest.mark.parametrize("pin", CATALOG.bindings())
@pytest.mark.parametrize("cta", [True, False])
def test_exact_pin_round_trip_and_geometry(pin, cta):
    source = PinnedTemplateSource.from_binding(pin)
    restored = PinnedTemplateSource.model_validate_json(source.model_dump_json())
    assert restored.binding == pin
    assert verify_initial_geometry(candidate(pin, cta=cta), restored, CATALOG) == CATALOG.resolve(
        pin
    )


@pytest.mark.parametrize(
    "change",
    [
        {"template_version": True},
        {"template_version": "1"},
        {"template_version": 0},
        {"template_version": 2**31},
        {"template_digest": "x"},
        {"template_digest": "A" * 64},
        {"template_id": "../bad"},
        {"extra": "bad"},
    ],
)
def test_malformed_source_rejected(change):
    data = PinnedTemplateSource.from_binding(PIN).model_dump()
    with pytest.raises(ValidationError):
        PinnedTemplateSource.model_validate(data | change)


def test_legacy_source_serialization_unchanged_and_not_a_pin():
    legacy = DocumentSource(template_id="square-promo-v1")
    assert legacy.model_dump() == {"kind": "template", "template_id": "square-promo-v1"}
    with pytest.raises(ValidationError):
        PinnedTemplateSource.model_validate(legacy.model_dump())
    with pytest.raises(ValidationError):
        DocumentSource.model_validate(PinnedTemplateSource.from_binding(PIN).model_dump())


@pytest.mark.parametrize("change", [{"template_version": 2}, {"template_digest": "a" * 64}])
def test_catalog_never_falls_back_to_latest_or_accepts_forged_pin(change):
    data = PinnedTemplateSource.from_binding(PIN).model_dump() | change
    with pytest.raises(CatalogError):
        verify_initial_geometry(candidate(), PinnedTemplateSource.model_validate(data), CATALOG)


@pytest.mark.parametrize(
    "change",
    [
        "legacy_source",
        "page",
        "slot",
        "missing_product",
        "hidden",
        "rotation",
        "opacity",
        "revision",
        "extra_decoration",
    ],
)
def test_invalid_candidate_geometry_rejected(change):
    doc = candidate()
    if change == "legacy_source":
        doc.source.template_id = "square-promo-v1"
    elif change == "page":
        doc.page.width += 1
    elif change == "slot":
        doc.nodes[0].x += 1
    elif change == "missing_product":
        doc.nodes = [node for node in doc.nodes if node.role != "product"]
    elif change == "hidden":
        doc.nodes[0].visible = False
    elif change == "rotation":
        doc.nodes[0].rotation = 1
    elif change == "opacity":
        doc.nodes[0].opacity = 0.5
    elif change == "revision":
        doc.revision = 2
    else:
        payload = doc.model_dump()
        payload["nodes"].append(
            dict(
                node_id="decoration",
                role="decoration",
                node_type="rect",
                x=1,
                y=1,
                width=2,
                height=2,
                fill="#ffffff",
            )
        )
        doc = DesignDocument.model_validate(payload)
    with pytest.raises(ValueError):
        verify_initial_geometry(doc, PinnedTemplateSource.from_binding(PIN), CATALOG)


@pytest.fixture(params=[1, 2])
def legacy_snapshot(request):
    doc = candidate()
    if request.param == 1:
        return doc
    kit = BrandKit(
        brand_id="synthetic",
        version=1,
        palette=dict(background="#ffffff", foreground="#111111", accent="#111111"),
        font_family="Noto Sans CJK SC",
        font_weights=(700,),
        logo=None,
    )
    payload = doc.model_dump(mode="python")
    payload["schema_version"] = 2
    payload["brand_policy"] = BrandPolicy(kit=kit, pin=kit.binding)
    return DesignDocument.model_validate(payload)


def test_legacy_snapshot_rejects_typed_pinned_source(legacy_snapshot):
    payload = legacy_snapshot.model_dump(mode="python")
    payload["source"] = PinnedTemplateSource.from_binding(PIN)
    with pytest.raises(ValidationError):
        DesignDocument.model_validate(payload)


def test_legacy_serialization_rejects_unvalidated_source_replacement(legacy_snapshot):
    changed = legacy_snapshot.model_copy(update={"source": PinnedTemplateSource.from_binding(PIN)})
    with pytest.raises(PydanticSerializationError):
        changed.model_dump_json()


def test_legacy_snapshot_serialization_preserves_existing_shape(legacy_snapshot):
    payload = legacy_snapshot.model_dump(mode="json")
    assert payload["source"] == {"kind": "template", "template_id": PIN.template_id}
    assert ("brand_policy" in payload) == (legacy_snapshot.schema_version == 2)
    assert DesignDocument.model_validate_json(legacy_snapshot.model_dump_json()) == legacy_snapshot
