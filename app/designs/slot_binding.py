"""Resolve template slots and inspect actual product bytes without writing state."""

from __future__ import annotations

import hashlib
import hmac
import warnings
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO

from PIL import Image

from .template_catalog import Catalog, CatalogError, GeometrySlot, TemplateRecord
from .template_identity import TemplateBinding, TemplateInputs, document_identity

MAX_BYTES = 8 * 1024 * 1024
MAX_DIMENSION = 4096
MAX_PIXELS = 8_000_000
_MEDIA = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


class BindingError(ValueError):
    pass


@dataclass(frozen=True)
class AssetReceipt:
    asset_id: str
    sha256: str
    byte_size: int
    media_type: str
    width: int
    height: int


@dataclass(frozen=True)
class BoundSlot:
    geometry: GeometrySlot
    value: str


@dataclass(frozen=True)
class BoundInstance:
    template: TemplateRecord
    document_id: str
    price: Decimal
    currency: str
    asset: AssetReceipt
    slots: tuple[BoundSlot, ...]


def inputs_for_product(
    title: str, price: Decimal, raw: bytes, cta: str | None = None
) -> TemplateInputs:
    """Construct the same content-addressed input identity for preview and confirmation."""

    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_BYTES:
        raise BindingError("invalid asset size or type")
    digest = hashlib.sha256(raw).hexdigest()
    return TemplateInputs(title, price, "asset_" + digest[:48], digest, cta)


def _inspect_image(inputs: TemplateInputs, raw: bytes) -> AssetReceipt:
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_BYTES:
        raise BindingError("invalid asset size or type")
    digest = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(digest, inputs.product_digest):
        raise BindingError("asset digest mismatch")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw), formats=list(_MEDIA)) as image:
                width, height = image.size
                fmt = image.format
                if fmt not in _MEDIA or not (
                    1 <= width <= MAX_DIMENSION
                    and 1 <= height <= MAX_DIMENSION
                    and width * height <= MAX_PIXELS
                ):
                    raise BindingError("unsupported image format or dimensions")
                if getattr(image, "n_frames", 1) != 1:
                    raise BindingError("animated image not supported")
                image.verify()
            with Image.open(BytesIO(raw), formats=[fmt]) as image:
                image.load()
    except BindingError:
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise BindingError("image verification failed") from exc
    return AssetReceipt(inputs.product_asset_id, digest, len(raw), _MEDIA[fmt], width, height)


def bind_slots(
    catalog: Catalog, pin: TemplateBinding, inputs: TemplateInputs, raw: bytes
) -> BoundInstance:
    """Use a trusted server catalog, never a caller-supplied geometry projection.

    The result is candidate evidence only, not authorization or persisted state.
    """
    if type(catalog) is not Catalog or type(inputs) is not TemplateInputs:
        raise BindingError("trusted catalog and validated inputs required")
    try:
        template = catalog.resolve(pin)
    except CatalogError as exc:
        raise BindingError("unknown template binding") from exc
    if inputs.cta is not None and not any(slot.role == "cta" for slot in template.slots):
        raise BindingError("CTA not supported by template")
    values = {
        "title": inputs.title,
        "product": inputs.product_asset_id,
        "price": f"¥{inputs.price:.2f}",
        "cta": inputs.cta,
    }
    slots = []
    for slot in template.slots:
        value = values[slot.role]
        if value is None:
            if slot.required:
                raise BindingError("required value missing")
            continue
        slots.append(BoundSlot(slot, value))
    asset = _inspect_image(inputs, raw)
    return BoundInstance(
        template, document_identity(pin, inputs), inputs.price, "CNY", asset, tuple(slots)
    )
