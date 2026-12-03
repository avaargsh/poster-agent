"""Exercise actual SFNT faces and cmap coverage using original synthetic fonts."""

from __future__ import annotations

import hashlib
from io import BytesIO

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont

from app.designs.font_profile import FontProfile, FontProfileError


def font_bytes(family="Synthetic", weight=700, cmap=None):
    mapping = {65: "A", 0x65B0: "uni65B0"} if cmap is None else cmap
    order = [".notdef", "A", "uni65B0"]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(mapping)
    builder.setupGlyf({name: TTGlyphPen(None).glyph() for name in order})
    builder.setupHorizontalMetrics({name: (500, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": family, "styleName": "Bold"})
    builder.setupOS2(usWeightClass=weight)
    builder.setupPost()
    buf = BytesIO()
    builder.save(buf)
    return buf.getvalue()


def profile(raw, **changes):
    args = dict(
        data=raw, sha256=hashlib.sha256(raw).hexdigest(), index=0, family="Synthetic", weight=700
    )
    return FontProfile(**(args | changes))


def test_real_font_coverage_and_measurement():
    p = profile(font_bytes())
    assert p.coverage == frozenset({65, 0x65B0})
    p.require_text("A新")
    assert p.font(32).getlength("A新") > 0
    assert p.fingerprint == profile(p.data).fingerprint
    with pytest.raises(FontProfileError):
        p.require_text("一")


@pytest.mark.parametrize(
    "changes",
    [
        {"sha256": "a" * 64},
        {"index": True},
        {"index": -1},
        {"index": 1},
        {"weight": 400},
        {"family": "Other"},
    ],
)
def test_pinned_face_and_digest_reject(changes):
    with pytest.raises(FontProfileError):
        profile(font_bytes(), **changes)


@pytest.mark.parametrize("raw", [b"", b"not a font", b"wOFF" + b"x" * 100, b"\x00\x01\x00\x00"])
def test_malformed_font_rejected(raw):
    with pytest.raises(FontProfileError):
        profile(raw)


def test_ttc_face_index_is_bound():
    collection = TTCollection()
    collection.fonts = [TTFont(BytesIO(font_bytes())), TTFont(BytesIO(font_bytes("Second")))]
    buf = BytesIO()
    try:
        collection.save(buf)
    finally:
        collection.close()
    raw = buf.getvalue()
    first = profile(raw)
    second = profile(raw, index=1, family="Second")
    assert first.sha256 == second.sha256
    assert first.fingerprint != second.fingerprint
    with pytest.raises(FontProfileError):
        profile(raw, index=1)
    with pytest.raises(FontProfileError):
        profile(raw, index=2)


@pytest.mark.parametrize("text", ["", "\n", "A\x00", "A\u0301", "A\ud800", "A\u200d", "一"])
def test_unsupported_text(text):
    with pytest.raises(FontProfileError):
        profile(font_bytes()).require_text(text)


@pytest.mark.parametrize("size", [True, 0, 513, 32.0])
def test_font_size_bound(size):
    with pytest.raises(FontProfileError):
        profile(font_bytes()).font(size)
