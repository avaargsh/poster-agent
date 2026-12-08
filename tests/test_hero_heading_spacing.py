"""Check the rendered title and subtitle geometry, not just their baseline spacing."""

import pytest
from PIL import Image, ImageChops, ImageDraw

from app.compositor import _measure_hero_layout
from app.schemas import PosterSpec


@pytest.mark.parametrize(
    ("title", "lines"),
    [("声波电动牙刷（演示）", 1), ("声波电动牙刷家庭便携旅行护理套装限量新品推荐", 2)],
)
def test_hero_subtitle_keeps_eight_pixels_below_title_ink(title, lines):
    spec = PosterSpec(title=title, subtitle="新品登场", price="199.90", layout_id="hero")
    title_mask = Image.new("L", (1024, 1024))
    subtitle_mask = title_mask.copy()
    title_draw = ImageDraw.Draw(title_mask)
    layout = _measure_hero_layout(title_draw, spec)
    assert len(layout["title_lines"]) == lines
    for index, line in enumerate(layout["title_lines"]):
        title_draw.text((75, 637 + 64 * index), line, 255, font=layout["title_font"])
    ImageDraw.Draw(subtitle_mask).text(
        (76, layout["subtitle_y"]), spec.subtitle, 255, font=layout["subtitle_font"]
    )
    assert ImageChops.darker(title_mask, subtitle_mask).getbbox() is None
    assert subtitle_mask.getbbox()[1] - title_mask.getbbox()[3] >= 8
    assert subtitle_mask.getbbox()[3] <= 801
