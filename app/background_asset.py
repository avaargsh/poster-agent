"""Extract editable background pixels without baking foreground into the asset."""

from PIL import Image, ImageChops

from app.mask_composite import MaskError, compose_masked_candidate


def derive_background_asset(
    original_background: Image.Image,
    approved: Image.Image,
    candidate: Image.Image,
    mask: Image.Image,
) -> Image.Image:
    """Derive a background-only image; callers must verify the full rerender.

    All inputs must have matching RGB geometry and a binary L mask. The
    original background must come from the same approved design, rendered
    without foreground layers. No authorization or persistence occurs here.
    """
    if ImageChops.difference(
        compose_masked_candidate(approved, original_background, mask), approved
    ).getbbox():
        raise MaskError("original background differs in editable pixels")
    if ImageChops.difference(
        compose_masked_candidate(approved, candidate, mask), candidate
    ).getbbox():
        raise MaskError("candidate changed protected pixels")
    if not ImageChops.difference(approved, candidate).getbbox():
        raise MaskError("candidate did not change pixels")
    return compose_masked_candidate(original_background, candidate, mask)
