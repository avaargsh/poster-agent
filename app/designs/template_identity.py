"""Canonical template-instance identity; not a storage or approval authority.

Legacy document IDs are unchanged. The candidate namespace is reserved for
future template integration; no current create or mutation path uses it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation, localcontext


def _match(value: object, pattern: str) -> None:
    if type(value) is not str or re.fullmatch(pattern, value) is None:
        raise ValueError("invalid identifier or digest")


def _plain(value: object, maximum: int) -> str:
    if type(value) is not str or not 1 <= len(value) <= maximum:
        raise ValueError("invalid text length or type")
    if any(
        ord(c) < 0x20
        or 0x7F <= ord(c) <= 0x9F
        or 0xD800 <= ord(c) <= 0xDFFF
        or ord(c) in (0xFFFE, 0xFFFF)
        for c in value
    ):
        raise ValueError("invalid text character")
    if not value.strip():
        raise ValueError("blank text")
    return value.strip()


@dataclass(frozen=True)
class TemplateBinding:
    template_id: str
    version: int
    digest: str

    def __post_init__(self) -> None:
        _match(self.template_id, r"[a-z0-9][a-z0-9-]{0,63}")
        if type(self.version) is not int or not 1 <= self.version <= 2**31 - 1:
            raise ValueError("invalid template version")
        _match(self.digest, r"[0-9a-f]{64}")


@dataclass(frozen=True)
class TemplateInputs:
    title: str
    price: Decimal
    product_asset_id: str
    product_digest: str
    cta: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", _plain(self.title, 35))
        if self.cta is not None:
            object.__setattr__(self, "cta", _plain(self.cta, 12))
        _match(self.product_asset_id, r"[a-z][a-z0-9_-]{0,63}")
        _match(self.product_digest, r"[0-9a-f]{64}")
        price = self.price
        if type(price) is not Decimal or not price.is_finite():
            raise ValueError("invalid price")
        if not 0 < price <= Decimal("999999"):
            raise ValueError("invalid price")
        try:
            with localcontext(Context(prec=32)):
                normalized = price.quantize(Decimal("0.01"))
        except InvalidOperation as exc:
            raise ValueError("invalid price precision") from exc
        if price != normalized:
            raise ValueError("invalid price precision")
        object.__setattr__(self, "price", normalized)


def document_identity(template: TemplateBinding, inputs: TemplateInputs) -> str:
    """Bind validated template and business inputs in a separate identity domain."""
    if type(template) is not TemplateBinding or type(inputs) is not TemplateInputs:
        raise ValueError("validated template binding and inputs required")
    payload = {
        "domain": "poster-agent/template-instance/v2",
        "template": {
            "id": template.template_id,
            "version": template.version,
            "sha256": template.digest,
        },
        "inputs": {
            "title": inputs.title,
            "price": format(inputs.price, ".2f"),
            "currency": "CNY",
            "product_asset_id": inputs.product_asset_id,
            "product_sha256": inputs.product_digest,
            "cta": inputs.cta,
        },
    }
    raw = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    return "doc_v2_" + hashlib.sha256(raw).hexdigest()[:56]
