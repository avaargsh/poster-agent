"""Local candidate composition must not modify protected pixels."""

from io import BytesIO

import pytest
from PIL import Image

from app.mask_composite import MaskError, compose_masked_candidate, read_binary_mask


def _png(mask):
    buffer = BytesIO()
    mask.save(buffer, format="PNG")
    return buffer.getvalue()


def test_only_white_mask_pixels_are_replaced():
    source = Image.new("RGB", (4, 3), "red")
    candidate = Image.new("RGB", (4, 3), "blue")
    mask = Image.new("L", source.size, 0)
    mask.putpixel((1, 1), 255)
    result = compose_masked_candidate(source, candidate, read_binary_mask(_png(mask), source.size))
    for y in range(source.height):
        for x in range(source.width):
            expected = candidate if (x, y) == (1, 1) else source
            assert result.getpixel((x, y)) == expected.getpixel((x, y))
    assert source.getpixel((1, 1)) == (255, 0, 0)


@pytest.mark.parametrize("fill", [0, 128, 255])
def test_empty_full_or_nonbinary_mask_is_rejected(fill):
    mask = Image.new("L", (4, 3), fill)
    if fill == 128:
        mask.putpixel((1, 1), 255)
    with pytest.raises(MaskError):
        read_binary_mask(_png(mask), (4, 3))


def test_mask_and_candidate_dimensions_must_match_without_resizing():
    mask = Image.new("L", (4, 3), 0)
    mask.putpixel((1, 1), 255)
    with pytest.raises(MaskError):
        read_binary_mask(_png(mask), (3, 4))
    with pytest.raises(MaskError):
        compose_masked_candidate(
            Image.new("RGB", (4, 3)), Image.new("RGB", (3, 4)), mask
        )


def test_non_mask_modes_and_invalid_files_are_rejected():
    with pytest.raises(MaskError):
        read_binary_mask(_png(Image.new("RGB", (4, 3))), (4, 3))
    with pytest.raises(MaskError):
        read_binary_mask(b"not a png", (4, 3))
