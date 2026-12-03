"""Pinned template geometry contract and built-in catalog regression."""

import hashlib
import json
from dataclasses import replace

import pytest

from app.designs.template_catalog import Catalog, CatalogError, builtin_catalog
from app.designs.template_identity import TemplateBinding


def record():
    return {
        "schema": "poster-template-record/candidate-1",
        "template_id": "test-square",
        "version": 1,
        "width": 1024,
        "height": 1024,
        "slots": [
            dict(
                slot_id=role,
                role=role,
                kind=kind,
                required=True,
                x=20,
                y=y,
                width=width,
                height=height,
            )
            for role, kind, y, width, height in (
                ("title", "text", 20, 980, 140),
                ("product", "image", 180, 980, 620),
                ("price", "price", 830, 600, 120),
            )
        ],
    }


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def entry(obj):
    raw = encode(obj)
    return TemplateBinding(obj["template_id"], obj["version"], hashlib.sha256(raw).hexdigest()), raw


def test_builtin_six_native_layouts():
    catalog = builtin_catalog()
    bindings = catalog.bindings()
    assert len(bindings) == 6
    assert {p.template_id for p in bindings} == {
        f"{family}-{size}-layout2"
        for family in ("hero", "split", "offer")
        for size in ("square", "portrait")
    }
    assert bindings == builtin_catalog().bindings()
    for pin in bindings:
        resolved = catalog.resolve(pin)
        assert (resolved.width, resolved.height) == (
            (1024, 1024) if "square" in pin.template_id else (1080, 1350)
        )
        assert {s.role for s in resolved.slots} == {"title", "product", "price", "cta"}
        assert resolved.binding == pin


def test_exact_resolution_and_immutable_record():
    pin, raw = entry(record())
    catalog = Catalog(((pin, raw),))
    resolved = catalog.resolve(pin)
    assert resolved.slots[0].width == 980
    with pytest.raises(AttributeError):
        resolved.slots[0].width = 900
    with pytest.raises(TypeError):
        catalog.records[(pin.template_id, pin.version)] = resolved


@pytest.mark.parametrize("change", [{"version": 2}, {"digest": "a" * 64}, {"template_id": "other"}])
def test_no_fallback(change):
    pin, raw = entry(record())
    with pytest.raises(CatalogError):
        Catalog(((pin, raw),)).resolve(replace(pin, **change))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(width=True),
        lambda r: r.update(height=4097),
        lambda r: r.update(extra=True),
        lambda r: r.update(schema="unknown"),
        lambda r: r["slots"][0].update(x=-1),
        lambda r: r["slots"][0].update(width=0),
        lambda r: r["slots"][0].update(width=1024),
        lambda r: r["slots"][0].update(y=200),
        lambda r: r["slots"][0].update(kind="image"),
        lambda r: r["slots"][0].update(required=False),
        lambda r: r["slots"][0].update(required=1),
        lambda r: r["slots"][0].update(slot_id="product"),
        lambda r: r["slots"][0].update(role="price", kind="price"),
        lambda r: r["slots"][0].update(role=[]),
        lambda r: r["slots"][0].update(extra=True),
        lambda r: r["slots"][0].update(x=20.0),
        lambda r: r["slots"].pop(),
    ],
)
def test_invalid_geometry_even_when_pinned(mutate):
    obj = record()
    mutate(obj)
    with pytest.raises(CatalogError):
        Catalog((entry(obj),))


def test_record_tamper_and_conflicting_pin():
    obj = record()
    pin, raw = entry(obj)
    obj["slots"][0]["width"] = 900
    other_pin, other_raw = entry(obj)
    with pytest.raises(CatalogError):
        Catalog(((pin, other_raw),))
    with pytest.raises(CatalogError):
        Catalog(((pin, raw), (other_pin, other_raw)))


@pytest.mark.parametrize(
    "transform",
    [lambda b: b" " + b, lambda b: b.replace(b'"version":1', b'"version":1,"version":1')],
)
def test_noncanonical_or_duplicate_keys(transform):
    pin, raw = entry(record())
    raw = transform(raw)
    with pytest.raises(CatalogError):
        Catalog(((replace(pin, digest=hashlib.sha256(raw).hexdigest()), raw),))


def test_mismatched_record_id():
    pin, raw = entry(record())
    with pytest.raises(CatalogError):
        Catalog(((replace(pin, template_id="another"), raw),))


def test_builtin_version_one_digest_vectors():
    pins = builtin_catalog().bindings()
    assert {p.version for p in pins} == {1}
    assert {p.template_id: p.digest for p in pins} == {
        "hero-portrait-layout2": "ac5f014f1aa40f5c91b680904b2c7bcc908effad9c446df1433ea28fff6533ae",
        "hero-square-layout2": "8ec3aee5296b6931ee45c09ebcee4adb69d5ccf3925c2d816ea66340d72c96e6",
        "offer-portrait-layout2": "c6ca9523803b3a27e2584f4d099da5ec79f2aeeffcc489c649887cc59adb2adf",
        "offer-square-layout2": "1c51791fcc2f097007dd627882de2c9043dc747f9c2a524b58b077e12798122d",
        "split-portrait-layout2": "b1043a035dfae24ee568575a66640283d7952cd64fcfce92285badc63303cd83",
        "split-square-layout2": "a77fb405e4e8087064e949cc08957ff488e9422cb66ca71c426b6df12b41a771",
    }
