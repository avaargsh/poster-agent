"""Candidate extraction must not bake foreground into a background layer."""

import pytest
from PIL import Image

from app.background_asset import derive_background_asset
from app.mask_composite import MaskError


def _fixture():
    background = Image.new("RGB", (4, 3), "red")
    approved = background.copy()
    approved.putpixel((1, 1), (0, 0, 0))  # Foreground pixel.
    approved.putpixel((1, 2), (127, 0, 0))  # Antialiased foreground edge.
    mask = Image.new("L", background.size, 255)
    mask.putpixel((1, 1), 0)
    mask.putpixel((1, 2), 0)
    candidate = approved.copy()
    candidate.putpixel((0, 0), (0, 0, 255))
    return background, approved, candidate, mask


def test_background_asset_keeps_original_background_beneath_foreground():
    background, approved, candidate, mask = _fixture()
    result = derive_background_asset(background, approved, candidate, mask)
    assert result.getpixel((0, 0)) == (0, 0, 255)
    assert result.getpixel((1, 1)) == (255, 0, 0)
    assert result.getpixel((1, 2)) == (255, 0, 0)
    assert background.getpixel((0, 0)) == (255, 0, 0)
    assert candidate.getpixel((1, 1)) == (0, 0, 0)


def test_changed_protected_pixel_is_rejected():
    background, approved, candidate, mask = _fixture()
    candidate.putpixel((1, 2), (0, 255, 0))
    with pytest.raises(MaskError):
        derive_background_asset(background, approved, candidate, mask)


def test_mismatched_original_background_in_editable_area_is_rejected():
    background, approved, candidate, mask = _fixture()
    background.putpixel((0, 0), (0, 255, 0))
    with pytest.raises(MaskError):
        derive_background_asset(background, approved, candidate, mask)


def test_unchanged_candidate_is_rejected():
    background, approved, _, mask = _fixture()
    with pytest.raises(MaskError):
        derive_background_asset(background, approved, approved.copy(), mask)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_incompatible_image_geometry_or_mode_is_rejected(index):
    images = list(_fixture())
    images[index] = Image.new("RGBA", (3, 4))
    with pytest.raises(MaskError):
        derive_background_asset(*images)


def test_nonbinary_mask_is_rejected():
    background, approved, candidate, mask = _fixture()
    mask.putpixel((0, 1), 128)
    with pytest.raises(MaskError):
        derive_background_asset(background, approved, candidate, mask)
