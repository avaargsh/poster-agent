"""Offline candidate recheck; no model execution."""

import hashlib
from io import BytesIO

import pytest
from PIL import Image

from app.candidate_recheck import recheck_candidate


def png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def inputs():
    source = Image.new("RGB", (8, 8), "red")
    mask = Image.new("L", source.size, 0)
    mask.paste(255, (0, 0, 4, 8))
    return source, mask


def test_changes_only_inside_mask():
    source, mask = inputs()
    candidate = source.copy()
    candidate.paste("blue", (0, 0, 4, 8))
    blob = png(candidate)
    result = recheck_candidate(png(source), blob, png(mask))
    assert result["status"] == "MASK_PRESERVED"
    assert result["changed_editable_pixels"] == 32
    assert result["changed_protected_pixels"] == 0
    assert result["candidate_sha256"] == hashlib.sha256(blob).hexdigest()
    assert result["quality_verified"] is False


def test_single_channel_protected_change_is_detected():
    source, mask = inputs()
    candidate = source.copy()
    candidate.putpixel((7, 7), (255, 1, 0))
    result = recheck_candidate(png(source), png(candidate), png(mask))
    assert result["status"] == "PROTECTED_PIXELS_CHANGED"
    assert result["changed_protected_pixels"] == 1


def test_no_change_does_not_pass_as_repair():
    source, mask = inputs()
    result = recheck_candidate(png(source), png(source), png(mask))
    assert result["status"] == "NO_PIXEL_CHANGE"


def test_geometry_mismatch_rejected():
    source, mask = inputs()
    with pytest.raises(ValueError):
        recheck_candidate(png(source), png(Image.new("RGB", (4, 4))), png(mask))
