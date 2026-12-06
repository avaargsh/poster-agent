"""Bounded candidate text fitting, not a renderer or a persisted document.

Use only a trusted FontProfile. Preserve every character and reject overflow;
Pillow BASIC metrics do not establish SVG font or shaping equivalence.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import cache, partial

from PIL import ImageFont

from .font_profile import FontProfile, FontProfileError


class LayoutError(ValueError):
    pass


@dataclass(frozen=True)
class TextBox:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if (
            any(type(n) is not int for n in (self.x, self.y, self.width, self.height))
            or min(self.x, self.y) < 0
            or min(self.width, self.height) <= 0
            or self.x + self.width > 4096
            or self.y + self.height > 4096
        ):
            raise LayoutError("invalid text box")


@dataclass(frozen=True)
class LayoutPolicy:
    min_size: int = 18
    max_size: int = 64
    max_lines: int = 3
    padding: int = 4
    line_gap: int = 6

    def __post_init__(self) -> None:
        if any(type(n) is not int for n in asdict(self).values()) or not (
            8 <= self.min_size <= self.max_size <= 128
            and 1 <= self.max_lines <= 12
            and 0 <= self.padding <= 64
            and 0 <= self.line_gap <= 64
        ):
            raise LayoutError("invalid layout policy")


@dataclass(frozen=True)
class MeasuredLine:
    text: str
    x: int
    baseline: int


@dataclass(frozen=True)
class MeasuredLayout:
    font_fingerprint: str
    font_size: int
    lines: tuple[MeasuredLine, ...]
    layout_sha256: str


def _bounds(font: ImageFont.FreeTypeFont, value: str) -> tuple[int, int, int, int]:
    left, top, right, bottom = font.getbbox(value, anchor="ls")
    return min(0, left), top, max(right, math.ceil(font.getlength(value))), bottom


def _wrap(
    bounds_for: Callable[[str], tuple[int, int, int, int]], text: str, width: int, limit: int
) -> list[str] | None:
    lines = []
    while text:
        if len(lines) >= limit:
            return None
        best = boundary = 0
        for end in range(1, len(text) + 1):
            prefix = text[:end]
            left, _, right, _ = bounds_for(prefix)
            if right - left > width:
                break
            if prefix.strip() and (end == len(text) or text[end:].strip()):
                best = end
                if prefix.endswith(" "):
                    boundary = end
        if not best:
            return None
        cut = boundary if best < len(text) and boundary else best
        lines.append(text[:cut])
        text = text[cut:]
    return lines


def fit_text(profile: FontProfile, text: str, box: TextBox, policy: LayoutPolicy) -> MeasuredLayout:
    """Return measured baseline placement or reject; never clip or drop text."""
    layout, _ = _fit_text_with_font(profile, text, box, policy)
    return layout


def _fit_text_with_font(
    profile: FontProfile, text: str, box: TextBox, policy: LayoutPolicy
) -> tuple[MeasuredLayout, ImageFont.FreeTypeFont]:
    """Retain only the selected face for immediate internal rasterization."""
    if (
        type(profile) is not FontProfile
        or type(box) is not TextBox
        or type(policy) is not LayoutPolicy
        or type(text) is not str
        or text != text.strip()
    ):
        raise LayoutError("validated profile, text box and policy required")
    try:
        profile.require_text(text)
        width = box.width - 2 * policy.padding
        height = box.height - 2 * policy.padding
        if min(width, height) <= 0:
            raise LayoutError("no usable text area")
        for size in range(policy.max_size, policy.min_size - 1, -1):
            font = profile.font(size)
            # Cache only within this font size and layout attempt; no shared font state.
            bounds_for = cache(partial(_bounds, font))
            lines = _wrap(bounds_for, text, width, policy.max_lines)
            if not lines:
                continue
            bounds = [bounds_for(line) for line in lines]
            total = sum(b - t for _, t, _, b in bounds) + policy.line_gap * (len(lines) - 1)
            if total > height:
                continue
            top = box.y + policy.padding + (height - total) // 2
            placed = []
            for line, (left, t, _, b) in zip(lines, bounds, strict=True):
                placed.append(MeasuredLine(line, box.x + policy.padding - left, top - t))
                top += b - t + policy.line_gap
            payload = {
                "domain": "poster-agent/measured-layout/candidate-1",
                "profile": profile.fingerprint,
                "text": text,
                "box": asdict(box),
                "policy": asdict(policy),
                "size": size,
                "lines": [asdict(line) for line in placed],
            }
            raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            layout = MeasuredLayout(
                profile.fingerprint, size, tuple(placed), hashlib.sha256(raw.encode()).hexdigest()
            )
            return layout, font
    except FontProfileError as exc:
        raise LayoutError("unsupported measurement profile or text") from exc
    raise LayoutError("text cannot fit within policy")
