"""Resolve a trusted local font face for candidate text measurement only.

Callers must supply an operator-pinned digest and face, not arbitrary uploaded
fonts. This profile does not prove the SVG renderer uses the same font.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO

import fontTools
import PIL
from fontTools.ttLib import TTFont, TTLibError
from PIL import ImageFont, features

MAX_FONT_BYTES = 64 * 1024 * 1024


class FontProfileError(ValueError):
    pass


@dataclass(frozen=True)
class FontProfile:
    data: bytes = field(repr=False)
    sha256: str
    index: int
    family: str
    weight: int
    coverage: frozenset[int] = field(init=False, repr=False)
    fingerprint: str = field(init=False)

    def __post_init__(self) -> None:
        if (
            type(self.data) is not bytes
            or not 1 <= len(self.data) <= MAX_FONT_BYTES
            or type(self.sha256) is not str
            or re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None
            or not hmac.compare_digest(hashlib.sha256(self.data).hexdigest(), self.sha256)
        ):
            raise FontProfileError("invalid font bytes or digest")
        if (
            type(self.index) is not int
            or not 0 <= self.index <= 63
            or type(self.family) is not str
            or not 1 <= len(self.family) <= 128
            or any(unicodedata.category(ch)[0] == "C" for ch in self.family)
            or type(self.weight) is not int
            or self.weight not in (400, 700)
        ):
            raise FontProfileError("invalid pinned face")
        header = self.data[:4]
        if header not in (b"ttcf", b"\x00\x01\x00\x00", b"OTTO") or (
            header != b"ttcf" and self.index != 0
        ):
            raise FontProfileError("unsupported font container or face index")
        try:
            with TTFont(BytesIO(self.data), fontNumber=self.index, lazy=True) as font:
                if (
                    font["name"].getBestFamilyName() != self.family
                    or font["OS/2"].usWeightClass != self.weight
                    or "fvar" in font
                ):
                    raise FontProfileError("font face mismatch or variable font")
                glyphs = set(font.getGlyphOrder()[1:]) - {".notdef"}
                coverage = frozenset(
                    codepoint
                    for codepoint, glyph in (font.getBestCmap() or {}).items()
                    if glyph in glyphs
                    and 0 <= codepoint <= 0x10FFFF
                    and not 0xD800 <= codepoint <= 0xDFFF
                )
            face = self.font(32)
            if not coverage or face.getname()[0] != self.family:
                raise FontProfileError("missing cmap or measurement face mismatch")
        except FontProfileError:
            raise
        except (
            OSError,
            TTLibError,
            KeyError,
            IndexError,
            ValueError,
            TypeError,
            AssertionError,
        ) as exc:
            raise FontProfileError("unreadable font face") from exc
        object.__setattr__(self, "coverage", coverage)
        raw = json.dumps(
            self.provenance(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        object.__setattr__(self, "fingerprint", hashlib.sha256(raw).hexdigest())

    def provenance(self) -> dict:
        """Exact physical-face and runtime fingerprint payload; never font bytes."""
        return {
            "domain": "poster-agent/font-profile/candidate-1",
            "sha256": self.sha256,
            "index": self.index,
            "family": self.family,
            "weight": self.weight,
            "engine": "Pillow/BASIC",
            "pillow": PIL.__version__,
            "freetype": features.version("freetype2"),
            "fonttools": fontTools.__version__,
            "unicode": unicodedata.unidata_version,
        }

    def font(self, size: int) -> ImageFont.FreeTypeFont:
        if type(size) is not int or not 1 <= size <= 512:
            raise FontProfileError("invalid font size")
        try:
            return ImageFont.truetype(
                BytesIO(self.data), size, index=self.index, layout_engine=ImageFont.Layout.BASIC
            )
        except (OSError, ValueError) as exc:
            raise FontProfileError("font measurement unavailable") from exc

    def require_text(self, text: str) -> None:
        """Require bounded simple text, not general shaping or grapheme support."""
        if type(text) is not str or not 1 <= len(text) <= 256 or not text.strip():
            raise FontProfileError("invalid text")
        for ch in text:
            if (
                ord(ch) not in self.coverage
                or unicodedata.category(ch)[0] in "CM"
                or unicodedata.bidirectional(ch) in ("R", "AL", "AN")
                or (ch.isspace() and ch != " ")
            ):
                raise FontProfileError("unsupported text or missing glyph")
