"""Durable provenance for a trusted, measured V3 candidate, not export approval."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from io import BytesIO
from typing import Annotated, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .approvals import Digest, snapshot_digests
from .font_profile import FontProfile
from .models import ImageNode, VersionedDesignDocument
from .native_template_candidate import NativeTemplateCandidate
from .poster_composite import branded_candidate_digest

_MAX_PNG_BYTES = 24 * 1024 * 1024
_MAX_PAGE_PIXELS = 8_000_000
RuntimeVersion = Annotated[str, StringConstraints(min_length=1, max_length=128)]
TransientId = Annotated[str, StringConstraints(pattern=r"^doc_v2_[0-9a-f]{56}$")]


def _digest(payload: object) -> str:
    raw = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(raw.encode()).hexdigest()


class FontProvenance(BaseModel):
    """Original runtime descriptor; validation does not depend on today's font/runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    domain: Literal["poster-agent/font-profile/candidate-1"]
    sha256: Digest
    index: Annotated[int, Field(ge=0, le=63)]
    family: Literal["Noto Sans CJK SC"]
    weight: Literal[400, 700]
    engine: Literal["Pillow/BASIC"]
    pillow: RuntimeVersion
    freetype: RuntimeVersion
    fonttools: RuntimeVersion
    unicode: RuntimeVersion

    @property
    def fingerprint(self) -> str:
        return _digest(self.model_dump(mode="json"))


class NativePreviewReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: Literal[1] = 1
    preview_sha256: Digest
    font: FontProvenance
    layout_plan_sha256: Digest
    draft_spec_sha256: Digest
    draft_assets_sha256: Digest
    transient_document_id: TransientId
    asset_sha256: Digest
    text_raster_sha256: Digest
    canvas: tuple[int, int]
    product_box: tuple[int, int, int, int]
    png_sha256: Digest
    pixel_sha256: Digest


@dataclass(frozen=True)
class NativePreviewArtifact:
    receipt: NativePreviewReceipt
    png: bytes

    @classmethod
    def from_candidate(
        cls, candidate: NativeTemplateCandidate, profile: FontProfile
    ) -> NativePreviewArtifact:
        """Capture only the exact output of the trusted preview reconstruction."""
        preview = candidate.preview
        poster = preview.poster
        plan = poster.layout_plan
        font = FontProvenance.model_validate(profile.provenance())
        if (
            font.fingerprint != preview.font_fingerprint
            or plan.font_fingerprint != font.fingerprint
            or plan.binding != candidate.document.source.binding
            or plan.document_id != poster.document_id
            or plan.asset.sha256 != poster.asset_sha256
        ):
            raise ValueError("native preview provenance mismatch")
        draft_spec, draft_assets = snapshot_digests(candidate.document)
        return cls(
            NativePreviewReceipt(
                preview_sha256=preview.receipt_sha256,
                font=font,
                layout_plan_sha256=plan.plan_sha256,
                draft_spec_sha256=draft_spec,
                draft_assets_sha256=draft_assets,
                transient_document_id=poster.document_id,
                asset_sha256=poster.asset_sha256,
                text_raster_sha256=poster.text_raster_sha256,
                canvas=(poster.width, poster.height),
                product_box=poster.product_box,
                png_sha256=poster.png_sha256,
                pixel_sha256=preview.pixel_sha256,
            ),
            poster.png,
        )

    def validate(self, document: VersionedDesignDocument) -> None:
        """Recheck original receipt, document anchors, and actual persisted PNG bytes."""
        receipt = self.receipt
        # Every measured projection originates at draft revision 1. The
        # persistence binding separately covers its assigned ID and revision.
        draft = document.model_copy(
            update={"document_id": "draft_" + receipt.preview_sha256[:56], "revision": 1}
        )
        if snapshot_digests(draft) != (receipt.draft_spec_sha256, receipt.draft_assets_sha256):
            raise ValueError("native preview draft snapshot mismatch")
        policy = document.brand_policy
        width, height = receipt.canvas
        x, y, w, h = receipt.product_box
        product = next(
            (
                node
                for node in document.nodes
                if isinstance(node, ImageNode) and node.role == "product"
            ),
            None,
        )
        if (
            policy is None
            or len(document.asset_refs) != 1
            or document.asset_refs[0].sha256 != receipt.asset_sha256
            or len(document.font_refs) != 1
            or document.font_refs[0].family != receipt.font.family
            or document.font_refs[0].weight != receipt.font.weight
            or (width, height) != (document.page.width, document.page.height)
            or not (0 < width * height <= _MAX_PAGE_PIXELS)
            or product is None
            or not (
                w > 0
                and h > 0
                and product.x <= x < x + w <= product.x + product.width
                and product.y <= y < y + h <= product.y + product.height
            )
        ):
            raise ValueError("native preview document mismatch")
        if (
            type(self.png) is not bytes
            or not 0 < len(self.png) <= _MAX_PNG_BYTES
            or hashlib.sha256(self.png).hexdigest() != receipt.png_sha256
        ):
            raise ValueError("native preview PNG digest mismatch")
        with Image.open(BytesIO(self.png), formats=["PNG"]) as bitmap:
            if (
                bitmap.size != receipt.canvas
                or bitmap.mode != "RGBA"
                or getattr(bitmap, "n_frames", 1) != 1
                or hashlib.sha256(bitmap.tobytes()).hexdigest() != receipt.pixel_sha256
            ):
                raise ValueError("native preview pixel mismatch")
        if (
            branded_candidate_digest(
                brand=policy.pin,
                font_fingerprint=receipt.font.fingerprint,
                document_id=receipt.transient_document_id,
                asset_sha256=receipt.asset_sha256,
                text_raster_sha256=receipt.text_raster_sha256,
                canvas=receipt.canvas,
                product_box=receipt.product_box,
                png_sha256=receipt.png_sha256,
                pixel_sha256=receipt.pixel_sha256,
            )
            != receipt.preview_sha256
        ):
            raise ValueError("native preview receipt digest mismatch")

    def binding_digest(self, document: VersionedDesignDocument) -> str:
        spec, assets = snapshot_digests(document)
        return _digest(
            {
                "domain": "poster-agent/native-preview-persistence/v1",
                "document_id": document.document_id,
                "revision": document.revision,
                "spec_digest": spec,
                "asset_manifest_digest": assets,
                "receipt": self.receipt.model_dump(mode="json"),
            }
        )
