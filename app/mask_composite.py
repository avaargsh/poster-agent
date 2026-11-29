"""Deterministic post-composition, not a model inpainting guarantee."""

from io import BytesIO

from PIL import Image, UnidentifiedImageError

MAX_MASK_BYTES = 4 * 1024 * 1024


class MaskError(ValueError):
    """The local mask or candidate cannot be safely composed."""


def read_binary_mask(blob: bytes, size: tuple[int, int]) -> Image.Image:
    """Read a single-channel PNG: white editable, black protected."""
    if not 0 < len(blob) <= MAX_MASK_BYTES or not all(1 <= n <= 2048 for n in size):
        raise MaskError("mask exceeds bounds")
    try:
        with Image.open(BytesIO(blob)) as image:
            if (
                image.format != "PNG"
                or image.mode not in ("1", "L")
                or image.size != size
                or getattr(image, "n_frames", 1) != 1
            ):
                raise MaskError("mask must be a matching single-channel PNG")
            mask = image.convert("L")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise MaskError("invalid mask image") from exc
    _validate_mask(mask)
    return mask


def _validate_mask(mask: Image.Image) -> None:
    if mask.mode != "L":
        raise MaskError("mask must use L mode")
    counts = mask.histogram()
    if not counts[0] or not counts[255] or any(counts[1:255]):
        raise MaskError("mask must contain both black and white only")


def compose_masked_candidate(
    source: Image.Image, candidate: Image.Image, mask: Image.Image
) -> Image.Image:
    """Copy candidate pixels only inside the mask; never rescale or blend."""
    if (
        source.mode != "RGB"
        or candidate.mode != "RGB"
        or source.size != candidate.size
        or source.size != mask.size
    ):
        raise MaskError("source, candidate and mask geometry must match")
    _validate_mask(mask)
    return Image.composite(candidate, source, mask)
