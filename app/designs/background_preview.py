"""Prepare a candidate-bound, foreground-preserving design preview in memory."""

import hashlib
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageChops, UnidentifiedImageError

from app.background_asset import derive_background_asset
from app.mask_composite import MaskError, read_binary_mask

from .background_mask import plan_background_mask, render_original_background
from .models import MAX_ASSET_BYTES, AssetRef, DesignDocument, ImageNode
from .rasterization import RasterArtifact, rasterize_svg
from .rendering import render_svg


@dataclass(frozen=True)
class BackgroundPreview:
    document: DesignDocument
    asset_ref: AssetRef
    asset_png: bytes
    raster: RasterArtifact


def _sha(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _rgb(blob: bytes, size: tuple[int, int]) -> Image.Image:
    try:
        with Image.open(BytesIO(blob)) as image:
            if (
                image.format != "PNG"
                or image.size != size
                or image.mode not in ("RGB", "RGBA")
                or getattr(image, "n_frames", 1) != 1
            ):
                raise MaskError("unexpected preview raster")
            if image.mode == "RGBA" and image.getchannel("A").getextrema() != (255, 255):
                raise MaskError("preview raster must be opaque")
            return image.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise MaskError("invalid preview raster") from exc


def prepare_background_preview(
    document: DesignDocument,
    assets: dict[str, bytes],
    receipt: dict,
    candidate_png: bytes,
) -> BackgroundPreview:
    """Use a trusted journal receipt and approved snapshot; never commit a revision.

    The caller must authorize and read the current approved snapshot and receipt
    from storage. This function validates their content, not authorization.
    """
    if (
        receipt.get("document_id") != document.document_id
        or type(receipt.get("revision")) is not int
        or receipt["revision"] != document.revision
        or receipt.get("status") != "EXECUTED"
        or not isinstance(candidate_png, bytes)
        or not 0 < len(candidate_png) <= 4 * 1024 * 1024
        or receipt.get("candidate_sha256") != _sha(candidate_png)
    ):
        raise MaskError("candidate receipt mismatch")
    size = (document.page.width, document.page.height)
    svg = render_svg(document, assets=assets)
    source = rasterize_svg(svg)
    if (
        receipt.get("svg_sha256") != source.svg_sha256
        or receipt.get("png_sha256") != source.png_sha256
        or receipt.get("rasterizer") != source.rasterizer
        or (source.width, source.height) != size
    ):
        raise MaskError("candidate source mismatch")
    original = render_original_background(document, svg, source)
    mask = plan_background_mask(document, svg, source)
    if receipt.get("mask_sha256") != _sha(mask.png):
        raise MaskError("candidate mask mismatch")
    candidate = _rgb(candidate_png, size)
    background = derive_background_asset(
        _rgb(original.png, size),
        _rgb(source.png, size),
        candidate,
        read_binary_mask(mask.png, size),
    )
    buffer = BytesIO()
    background.save(buffer, format="PNG", optimize=False)
    blob = buffer.getvalue()
    if not 0 < len(blob) <= MAX_ASSET_BYTES:
        raise MaskError("background exceeds asset size limit")
    digest = _sha(blob)
    asset_id = "bg_" + digest[:60]
    ref = AssetRef(asset_id=asset_id, sha256=digest, media_type="image/png", byte_size=len(blob))
    old = next((node for node in document.nodes if node.role == "background"), None)
    if old is not None and (old.locked or not old.visible):
        raise MaskError("background layer is not editable")
    node_id = old.node_id if old is not None else "background_asset"
    if old is None and any(node.node_id == node_id for node in document.nodes):
        raise MaskError("background node identity collision")
    refs = {item.asset_id: item for item in document.asset_refs}
    if asset_id in refs and (refs[asset_id] != ref or assets.get(asset_id) != blob):
        raise MaskError("background asset identity collision")
    if asset_id in assets and assets[asset_id] != blob:
        raise MaskError("background asset bytes collision")
    # Historical revisions retain their own references. Do not accumulate
    # replaced background-only assets in the new snapshot, or remove a
    # shared product/logo reference (including hidden foreground nodes).
    if (
        isinstance(old, ImageNode)
        and old.asset_id != asset_id
        and not any(
            isinstance(item, ImageNode)
            and item.role != "background"
            and item.asset_id == old.asset_id
            for item in document.nodes
        )
    ):
        refs.pop(old.asset_id, None)
    refs[asset_id] = ref
    node = ImageNode(
        node_id=node_id,
        role="background",
        x=0,
        y=0,
        width=size[0],
        height=size[1],
        asset_id=asset_id,
        fit="contain",
    )
    payload = document.model_dump()
    payload["nodes"] = [node.model_dump()] + [
        item.model_dump() for item in document.nodes if item.role != "background"
    ]
    payload["asset_refs"] = [item.model_dump() for item in refs.values()]
    preview = DesignDocument.model_validate(payload)
    raster = rasterize_svg(render_svg(preview, assets={**assets, asset_id: blob}))
    if (
        raster.rasterizer != source.rasterizer
        or (raster.width, raster.height) != size
        or ImageChops.difference(_rgb(raster.png, size), candidate).getbbox()
    ):
        raise MaskError("complete preview rerender differs from candidate")
    return BackgroundPreview(preview, ref, blob, raster)


def verify_committed_background_preview(
    source: DesignDocument,
    source_assets: dict[str, bytes],
    committed: DesignDocument,
    committed_assets: dict[str, bytes],
    receipt: dict,
    candidate_png: bytes,
) -> BackgroundPreview:
    """Reproduce a historical background transition from trusted snapshots.

    The caller must separately verify journal ownership, policy, approval and
    committed command identity. This function only proves exact content; it
    cannot authorize mutation or classify an observation as quality verified.
    """
    if (
        committed.document_id != source.document_id
        or committed.revision != source.revision + 1
    ):
        raise MaskError("background transition revision mismatch")

    preview = prepare_background_preview(source, source_assets, receipt, candidate_png)
    expected = preview.document.model_copy(update={"revision": source.revision + 1})
    if committed != expected:
        raise MaskError("committed background snapshot differs from verified preview")

    available = {**source_assets, preview.asset_ref.asset_id: preview.asset_png}
    expected_ids = {ref.asset_id for ref in expected.asset_refs}
    if (
        not expected_ids <= available.keys()
        or committed_assets != {asset_id: available[asset_id] for asset_id in expected_ids}
    ):
        raise MaskError("committed background asset bytes differ from verified preview")

    return preview
