"""Candidate text fitting using actual Pillow BASIC font measurements."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import FrozenInstanceError, replace
from io import BytesIO

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from app.designs import measured_layout
from app.designs.font_profile import FontProfile
from app.designs.measured_layout import LayoutError, LayoutPolicy, TextBox, fit_text


@pytest.fixture
def face():
    builder = FontBuilder(1000, isTTF=True)
    order = [".notdef", "space", "A", "uni65B0"]
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({32: "space", 65: "A", 0x65B0: "uni65B0"})
    glyphs = {name: TTGlyphPen(None).glyph() for name in order}
    for name, left, bottom, right, top in (
        ("A", -100, -100, 450, 700),
        ("uni65B0", 0, -200, 500, 780),
    ):
        pen = TTGlyphPen(None)
        pen.moveTo((left, bottom))
        pen.lineTo((right, bottom))
        pen.lineTo((right, top))
        pen.lineTo((left, top))
        pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (500, -100 if name == "A" else 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Synthetic", "styleName": "Bold"})
    builder.setupOS2(usWeightClass=700)
    builder.setupPost()
    buffer = BytesIO()
    builder.save(buffer)
    raw = buffer.getvalue()
    return FontProfile(raw, hashlib.sha256(raw).hexdigest(), 0, "Synthetic", 700)


def test_fit_uses_real_font_metrics_and_preserves_input(face):
    box = TextBox(7, 11, 68, 120)
    policy = LayoutPolicy(min_size=16, max_size=32, max_lines=4, padding=4, line_gap=3)
    value = "A新A 新AA新"
    result = fit_text(face, value, box, policy)
    assert result == fit_text(face, value, box, policy)
    assert result.font_fingerprint == face.fingerprint
    assert "".join(line.text for line in result.lines) == value
    assert len(result.lines) > 1
    assert 16 <= result.font_size <= 32
    font = face.font(result.font_size)
    for line in result.lines:
        left, top, right, bottom = font.getbbox(line.text, anchor="ls")
        assert bottom > top
        assert line.x + left >= box.x + policy.padding
        assert line.x + max(right, font.getlength(line.text)) <= box.x + box.width - policy.padding
        assert line.baseline + top >= box.y + policy.padding
        assert line.baseline + bottom <= box.y + box.height - policy.padding
    with pytest.raises(FrozenInstanceError):
        result.font_size = 20


def test_shrink_to_fit_without_truncating(face):
    result = fit_text(face, "AAAA", TextBox(0, 0, 48, 80), LayoutPolicy(12, 32, 1, 2, 0))
    assert 12 <= result.font_size < 32
    assert len(result.lines) == 1 and result.lines[0].text == "AAAA"


@pytest.mark.parametrize("value", ["一", "", "A\nA", " A", "A ", "A\u0301"])
def test_invalid_text_rejected(face, value):
    with pytest.raises(LayoutError):
        fit_text(face, value, TextBox(0, 0, 100, 100), LayoutPolicy())


@pytest.mark.parametrize(
    "box, policy",
    [
        (TextBox(0, 0, 1, 100), LayoutPolicy()),
        (TextBox(0, 0, 100, 1), LayoutPolicy()),
        (TextBox(0, 0, 12, 60), LayoutPolicy(24, 24, 1, 0, 0)),
        (TextBox(0, 0, 30, 80), LayoutPolicy(32, 32, 1, 0, 0)),
    ],
)
def test_unfit_rejected(face, box, policy):
    with pytest.raises(LayoutError):
        fit_text(face, "AAAA", box, policy)


@pytest.mark.parametrize("changes", [{"x": -1}, {"height": 0}, {"width": True}, {"x": 4096}])
def test_invalid_box(changes):
    with pytest.raises(LayoutError):
        replace(TextBox(0, 0, 100, 100), **changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"max_size": 513},
        {"min_size": 0},
        {"min_size": 65},
        {"max_lines": 0},
        {"padding": -1},
        {"line_gap": True},
    ],
)
def test_invalid_policy(changes):
    with pytest.raises(LayoutError):
        replace(LayoutPolicy(), **changes)


def test_fingerprint_binds_policy_box_and_exact_text(face):
    box = TextBox(0, 0, 160, 100)
    policy = LayoutPolicy()
    a = fit_text(face, "A新", box, policy)
    assert len(a.layout_sha256) == 64
    for value, b, p in (
        ("AA", box, policy),
        ("A新", replace(box, x=1), policy),
        ("A新", box, replace(policy, line_gap=7)),
    ):
        assert fit_text(face, value, b, p).layout_sha256 != a.layout_sha256


def test_gap_and_bounds_for_wrapped_lines(face):
    policy = LayoutPolicy(24, 24, 5, 2, 5)
    result = fit_text(face, "A新A新A新", TextBox(0, 0, 30, 150), policy)
    assert len(result.lines) >= 3
    font = face.font(24)
    for a, b in zip(result.lines, result.lines[1:]):
        assert b.baseline + font.getbbox(b.text, anchor="ls")[1] >= (
            a.baseline + font.getbbox(a.text, anchor="ls")[3] + 5
        )


def test_repeated_prefix_metrics_are_reused_within_one_font_size(face, monkeypatch):
    box = TextBox(0, 0, 52, 180)
    policy = LayoutPolicy(24, 24, 6, 2, 3)
    value = "A新A新A新A新"
    expected = fit_text(face, value, box, policy)
    original = measured_layout._bounds
    calls = Counter()

    def counted(font, text):
        calls[(font.size, text)] += 1
        return original(font, text)

    monkeypatch.setattr(measured_layout, "_bounds", counted)
    assert fit_text(face, value, box, policy) == expected
    assert len(expected.lines) > 1
    assert calls and max(calls.values()) == 1

    # The next independent call must remeasure rather than sharing mutable state.
    before = calls.copy()
    assert fit_text(face, value, box, policy) == expected
    assert calls == before + before
