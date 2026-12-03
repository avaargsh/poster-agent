"""Read-only template geometry from trusted server records, not client projections.

This catalog does not authorize rendering, writes or publication. Built-in
records are original synthetic layouts, not external assets or fonts.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from itertools import combinations
from types import MappingProxyType
from typing import Mapping

from .template_identity import TemplateBinding

SCHEMA = "poster-template-record/candidate-1"
MAX_RECORD = 65536
_KINDS = MappingProxyType({"title": "text", "product": "image", "price": "price", "cta": "text"})
_BUILTIN_DIGESTS = MappingProxyType(
    {
        "hero-portrait-layout2": "ac5f014f1aa40f5c91b680904b2c7bcc908effad9c446df1433ea28fff6533ae",
        "hero-square-layout2": "8ec3aee5296b6931ee45c09ebcee4adb69d5ccf3925c2d816ea66340d72c96e6",
        "offer-portrait-layout2": "c6ca9523803b3a27e2584f4d099da5ec79f2aeeffcc489c649887cc59adb2adf",
        "offer-square-layout2": "1c51791fcc2f097007dd627882de2c9043dc747f9c2a524b58b077e12798122d",
        "split-portrait-layout2": "b1043a035dfae24ee568575a66640283d7952cd64fcfce92285badc63303cd83",
        "split-square-layout2": "a77fb405e4e8087064e949cc08957ff488e9422cb66ca71c426b6df12b41a771",
    }
)


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class GeometrySlot:
    slot_id: str
    role: str
    kind: str
    required: bool
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class TemplateRecord:
    binding: TemplateBinding
    width: int
    height: int
    slots: tuple[GeometrySlot, ...]


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CatalogError("duplicate JSON key")
        result[key] = value
    return result


def _fields(value, keys):
    if type(value) is not dict or value.keys() != set(keys):
        raise CatalogError("invalid record fields")


def _overlap(a: GeometrySlot, b: GeometrySlot) -> bool:
    return (
        a.x < b.x + b.width
        and b.x < a.x + a.width
        and a.y < b.y + b.height
        and b.y < a.y + a.height
    )


def _decode(pin: TemplateBinding, raw: bytes) -> TemplateRecord:
    if (
        type(pin) is not TemplateBinding
        or type(raw) is not bytes
        or not 1 <= len(raw) <= MAX_RECORD
    ):
        raise CatalogError("invalid pin or record")
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), pin.digest):
        raise CatalogError("record digest mismatch")
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        if _canonical(obj) != raw:
            raise CatalogError("noncanonical record")
        _fields(obj, ("schema", "template_id", "version", "width", "height", "slots"))
        if (
            obj["schema"] != SCHEMA
            or obj["template_id"] != pin.template_id
            or type(obj["version"]) is not int
            or obj["version"] != pin.version
        ):
            raise CatalogError("record identity mismatch")
        width, height = obj["width"], obj["height"]
        if any(type(n) is not int or not 64 <= n <= 4096 for n in (width, height)):
            raise CatalogError("invalid canvas")
        if type(obj["slots"]) is not list or not 3 <= len(obj["slots"]) <= 4:
            raise CatalogError("invalid slot collection")
        ids, roles, slots = set(), set(), []
        for value in obj["slots"]:
            _fields(value, ("slot_id", "role", "kind", "required", "x", "y", "width", "height"))
            slot = GeometrySlot(**value)
            if (
                type(slot.slot_id) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", slot.slot_id)
                or type(slot.role) is not str
                or slot.role not in _KINDS
                or slot.kind != _KINDS[slot.role]
                or type(slot.required) is not bool
                or (slot.role != "cta" and not slot.required)
                or slot.slot_id in ids
                or slot.role in roles
            ):
                raise CatalogError("invalid or duplicate slot")
            if (
                any(type(n) is not int for n in (slot.x, slot.y, slot.width, slot.height))
                or min(slot.x, slot.y) < 0
                or min(slot.width, slot.height) <= 0
                or slot.x + slot.width > width
                or slot.y + slot.height > height
            ):
                raise CatalogError("slot outside canvas")
            ids.add(slot.slot_id)
            roles.add(slot.role)
            slots.append(slot)
        if not {"title", "product", "price"} <= roles:
            raise CatalogError("essential slot missing")
        if any(_overlap(a, b) for a, b in combinations(slots, 2)):
            raise CatalogError("overlapping slots")
        return TemplateRecord(pin, width, height, tuple(slots))
    except CatalogError:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise CatalogError("invalid canonical record") from exc


@dataclass(frozen=True, init=False)
class Catalog:
    records: Mapping[tuple[str, int], TemplateRecord]

    def __init__(self, entries: tuple[tuple[TemplateBinding, bytes], ...]):
        if type(entries) is not tuple or not 1 <= len(entries) <= 256:
            raise CatalogError("invalid trusted catalog entries")
        records = {}
        for entry in entries:
            if type(entry) is not tuple or len(entry) != 2:
                raise CatalogError("invalid catalog entry")
            record = _decode(*entry)
            key = (record.binding.template_id, record.binding.version)
            if key in records:
                raise CatalogError("duplicate template version")
            records[key] = record
        object.__setattr__(self, "records", MappingProxyType(records))

    def bindings(self) -> tuple[TemplateBinding, ...]:
        return tuple(self.records[key].binding for key in sorted(self.records))

    def resolve(self, pin: TemplateBinding) -> TemplateRecord:
        if type(pin) is not TemplateBinding:
            raise CatalogError("exact template binding required")
        record = self.records.get((pin.template_id, pin.version))
        if record is None or record.binding != pin:
            raise CatalogError("unknown template binding")
        return record

    def export_record(self, pin: TemplateBinding) -> bytes:
        """Return canonical trusted bytes so persisted documents survive catalog rotation."""
        record = self.resolve(pin)
        return _canonical(
            {
                "schema": SCHEMA,
                "template_id": record.binding.template_id,
                "version": record.binding.version,
                "width": record.width,
                "height": record.height,
                "slots": [
                    {
                        "slot_id": slot.slot_id,
                        "role": slot.role,
                        "kind": slot.kind,
                        "required": slot.required,
                        "x": slot.x,
                        "y": slot.y,
                        "width": slot.width,
                        "height": slot.height,
                    }
                    for slot in record.slots
                ],
            }
        )

    def export_record(self, pin: TemplateBinding) -> bytes:
        """Return canonical trusted bytes so persisted documents survive catalog rotation."""
        record = self.resolve(pin)
        return _canonical(
            {
                "schema": SCHEMA,
                "template_id": record.binding.template_id,
                "version": record.binding.version,
                "width": record.width,
                "height": record.height,
                "slots": [
                    {
                        "slot_id": slot.slot_id,
                        "role": slot.role,
                        "kind": slot.kind,
                        "required": slot.required,
                        "x": slot.x,
                        "y": slot.y,
                        "width": slot.width,
                        "height": slot.height,
                    }
                    for slot in record.slots
                ],
            }
        )


def builtin_catalog() -> Catalog:
    """Six first-party layout records; no user-supplied geometry or model calls."""
    entries = []
    for w, h, size in ((1024, 1024, "square"), (1080, 1350, "portrait")):
        m, inner = 40, w - 80
        left = inner * 44 // 100
        layouts = {
            "hero": (
                (m, m, inner, 180),
                (m, 240, inner, h - 480),
                (m, h - 210, inner * 3 // 5, 150),
                (m + inner * 3 // 5 + 20, h - 210, inner - inner * 3 // 5 - 20, 150),
            ),
            "split": (
                (m, m, left, h * 35 // 100),
                (m + left + 20, m, inner - left - 20, h - 2 * m),
                (m, h * 40 // 100, left, 150),
                (m, h * 65 // 100, left, 130),
            ),
            "offer": (
                (m, m, inner, 145),
                (m, 400, inner, h - 590),
                (m, 200, inner, 170),
                (m, h - 160, inner, 100),
            ),
        }
        for family, rectangles in layouts.items():
            template_id = f"{family}-{size}-layout2"
            slots = [
                dict(
                    slot_id=slot_id,
                    role=role,
                    kind=_KINDS[role],
                    required=role != "cta",
                    x=x,
                    y=y,
                    width=width,
                    height=height,
                )
                for (slot_id, role), (x, y, width, height) in zip(
                    (
                        ("headline", "title"),
                        ("sku", "product"),
                        ("cost", "price"),
                        ("action", "cta"),
                    ),
                    rectangles,
                    strict=True,
                )
            ]
            raw = _canonical(
                dict(
                    schema=SCHEMA,
                    template_id=template_id,
                    version=1,
                    width=w,
                    height=h,
                    slots=slots,
                )
            )
            entries.append((TemplateBinding(template_id, 1, _BUILTIN_DIGESTS[template_id]), raw))
    return Catalog(tuple(entries))
