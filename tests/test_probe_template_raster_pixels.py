import io

import pytest
from PIL import Image

from scripts.probe_template_raster_pixels import REFERENCE, SCOPE, classify, compare, fingerprints


def render(color, compress_level=6):
    stream = io.BytesIO()
    Image.new("RGBA", (20, 20), color).save(stream, format="PNG", compress_level=compress_level)
    return stream.getvalue()


def test_byte_only_and_pixel_differences_are_separate():
    left = fingerprints("<svg/>", render("red", 0))
    same_pixels = fingerprints("<svg/>", render("red", 9))
    assert left["png_sha256"] != same_pixels["png_sha256"]
    assert classify(left, same_pixels) == "png_bytes_only"
    assert classify(left, fingerprints("<svg/>", render("blue", 0))) == "decoded_pixels_differ"
    assert classify(left, left) == "identical"
    assert classify(left, fingerprints("<svg> </svg>", render("red", 0))) == "svg_input_changed"


def test_inconsistent_identical_png_evidence_is_rejected():
    left = fingerprints("<svg/>", render("red"))
    with pytest.raises(ValueError, match="inconsistent"):
        classify(left, {**left, "rgba_sha256": "0" * 64})


def test_comparison_binds_revision_and_cases():
    row = fingerprints("<svg/>", render("red"))
    cases = {f"case-{i}": {**row, "layout": str(i)} for i in range(6)}
    evidence = {"scope": SCOPE, "schema": 1, "source": REFERENCE, "cases": cases}
    assert set(compare(evidence, evidence)["classification"].values()) == {"identical"}
    with pytest.raises(ValueError, match="incompatible"):
        compare(evidence, {**evidence, "source": "f" * 40})
    changed = dict(cases)
    changed["another-case"] = changed.pop("case-0")
    with pytest.raises(ValueError, match="case sets"):
        compare(evidence, {**evidence, "cases": changed})
