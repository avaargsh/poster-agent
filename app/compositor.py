"""确定性海报渲染：背景 + 原始 SKU + Logo + 可编辑文字。"""

from __future__ import annotations

import io
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .schemas import PosterSpec, price_text

SIZE = 1024
_CLASSIC_PRICE_LABEL = "限时到手价"
FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]


def get_font(size: int) -> ImageFont.FreeTypeFont:
    choices = [os.getenv("POSTER_FONT_PATH", ""), *FONT_CANDIDATES]
    for file in choices:
        if file and Path(file).is_file():
            try:
                return ImageFont.truetype(file, size)
            except OSError:
                pass
    raise RuntimeError("找不到中文字体，请设置 POSTER_FONT_PATH 指向支持中文的 .ttf/.ttc 字体")


def _cover(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return ImageOps.fit(image.convert("RGB"), size, method=Image.Resampling.LANCZOS)


def _contain(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return ImageOps.contain(image.convert("RGBA"), size, method=Image.Resampling.LANCZOS)


def local_background(style: str) -> Image.Image:
    """本地确定性渐变背景（不是 AI 生图）。"""
    palette = ((30, 55, 111), (8, 22, 55))
    if "粉" in style or "浪漫" in style:
        palette = ((151, 65, 120), (38, 27, 71))
    if "绿" in style or "自然" in style:
        palette = ((36, 112, 94), (11, 47, 68))
    if "橙" in style or "暖阳" in style:
        palette = ((194, 92, 34), (89, 39, 29))
    if "紫" in style or "梦幻" in style:
        palette = ((110, 65, 157), (39, 28, 82))
    img = Image.new("RGB", (SIZE, SIZE))
    draw = ImageDraw.Draw(img)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        color = tuple(int(a * (1 - t) + b * t) for a, b in zip(*palette))
        draw.line((0, y, SIZE, y), fill=color)
    for i in range(6):
        r = 120 + i * 82
        draw.arc((655 - r, 510 - r, 655 + r, 510 + r), 0, 360, fill=(60, 130, 173), width=2)
    return img


def _fit_text(
    draw: ImageDraw.ImageDraw, text: str, max_width: int, max_size: int = 64, min_size: int = 23
) -> ImageFont.FreeTypeFont:
    for size in range(max_size, min_size - 1, -2):
        font = get_font(size)
        if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
            return font
    return get_font(min_size)


def _break_lines(
    draw: ImageDraw.ImageDraw,
    value: str,
    font: ImageFont.FreeTypeFont,
    width: int,
    max_lines: int = 2,
) -> list[str]:
    lines: list[str] = []
    line = ""
    for ch in value:
        candidate = line + ch
        if line and draw.textbbox((0, 0), candidate, font=font)[2] > width:
            lines.append(line)
            line = ch
        else:
            line = candidate
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        raise ValueError("标题太长，超出两行海报布局，请缩短标题")
    return lines


def _price_strings(spec: PosterSpec) -> tuple[str, str | None]:
    sale = "¥" + price_text(spec.price)
    original = (
        "原价 ¥" + price_text(spec.original_price) if spec.original_price is not None else None
    )
    return sale, original


def classic_visible_text(spec: PosterSpec) -> tuple[str, ...]:
    """Return the visible strings in the classic square poster."""
    sale, original = _price_strings(spec)
    return (spec.title, spec.subtitle, _CLASSIC_PRICE_LABEL, sale, original or "", spec.cta)


def _measure_text_layout(draw: ImageDraw.ImageDraw, spec: PosterSpec) -> dict:
    """Validate and measure every fixed square-layout text region without rendering."""
    title_font = _fit_text(draw, spec.title, 405, max_size=61, min_size=35)
    title_lines = _break_lines(draw, spec.title, title_font, 410)
    title_top = 274
    subtitle_top = title_top + 86 * len(title_lines) + 10

    subtitle_font = _fit_text(draw, spec.subtitle, 400, max_size=29, min_size=20)
    if spec.subtitle:
        subtitle_box = draw.textbbox((0, 0), spec.subtitle, font=subtitle_font)
        subtitle_width = subtitle_box[2] - subtitle_box[0]
        subtitle_height = subtitle_box[3] - subtitle_box[1]
        if subtitle_width > 400 or subtitle_top + subtitle_height > 600:
            raise ValueError("副标题超出方形海报安全排版区域，请缩短副标题")

    price_value, original_value = _price_strings(spec)
    price_font = _fit_text(draw, price_value, 418, max_size=105, min_size=45)
    price_box = draw.textbbox((0, 0), price_value, font=price_font)
    if price_box[2] - price_box[0] > 418:
        raise ValueError("价格过长，无法安全排版")

    original_font = None
    if original_value is not None:
        original_font = _fit_text(draw, original_value, 405, max_size=28, min_size=20)
        original_box = draw.textbbox((0, 0), original_value, font=original_font)
        if original_box[2] - original_box[0] > 405:
            raise ValueError("原价过长，无法安全排版")

    cta_font = _fit_text(draw, spec.cta, 300, max_size=36, min_size=21)
    cta_box = draw.textbbox((0, 0), spec.cta, font=cta_font)
    if cta_box[2] - cta_box[0] > 300:
        raise ValueError("CTA 文案过长，无法放入按钮")

    return {
        "title_font": title_font,
        "title_lines": title_lines,
        "title_top": title_top,
        "subtitle_font": subtitle_font,
        "subtitle_top": subtitle_top,
        "price_value": price_value,
        "price_font": price_font,
        "original_value": original_value,
        "original_font": original_font,
        "cta_font": cta_font,
        "cta_box": cta_box,
    }


def _product_in_frame(
    product: Image.Image, frame: tuple[int, int, int, int], spec: PosterSpec
) -> tuple[Image.Image, tuple[int, int]]:
    """Contain original pixels inside an explicit safe frame; never crop the SKU."""
    x, y, width, height = frame
    factor = 0.78 if spec.product_scale == "compact" else 1.0
    # An image exactly as tall as its frame cannot move vertically: all three
    # position controls would produce the same pixels. Reserve travel space
    # for the hero template and explicit top/bottom placement.
    # The historical classic + center + full path deliberately stays identical.
    travel = 80 if spec.layout_id == "hero" or spec.product_align != "center" else 0
    image = _contain(product, (int(width * factor), int((height - travel) * factor)))
    room = height - image.height
    align_y = {"top": 0, "center": room // 2, "bottom": room}[spec.product_align]
    return image, (x + (width - image.width) // 2, y + align_y)


def _measure_hero_layout(draw: ImageDraw.ImageDraw, spec: PosterSpec) -> dict:
    title_font = _fit_text(draw, spec.title, 580, max_size=54, min_size=31)
    lines = _break_lines(draw, spec.title, title_font, 580)
    subtitle_y = 692 + 64 * (len(lines) - 1)
    subtitle_font = _fit_text(draw, spec.subtitle, 585, max_size=27, min_size=19)
    if spec.subtitle:
        box = draw.textbbox((0, 0), spec.subtitle, font=subtitle_font)
        title_bottom = max(
            draw.textbbox((75, 637 + index * 64), line, font=title_font)[3]
            for index, line in enumerate(lines)
        )
        # Font anchors are not ink edges. The shared layout inspector and
        # compositor both consume this adjusted subtitle origin.
        subtitle_y = max(subtitle_y, title_bottom + 8 - box[1])
        if box[2] - box[0] > 585 or subtitle_y + box[3] > 801:
            raise ValueError("副标题超出商品主体优先版式安全区域，请缩短文案")
    price_value, original_value = _price_strings(spec)
    price_font = _fit_text(draw, price_value, 545, max_size=79, min_size=43)
    price_box = draw.textbbox((0, 0), price_value, font=price_font)
    if price_box[2] - price_box[0] > 545:
        raise ValueError("价格过长，无法安全排版")
    original_font = None
    if original_value is not None:
        original_font = _fit_text(draw, original_value, 530, max_size=25, min_size=19)
        old_box = draw.textbbox((0, 0), original_value, font=original_font)
        if old_box[2] - old_box[0] > 530:
            raise ValueError("原价过长，无法安全排版")
    cta_font = _fit_text(draw, spec.cta, 260, max_size=32, min_size=20)
    cta_box = draw.textbbox((0, 0), spec.cta, font=cta_font)
    if cta_box[2] - cta_box[0] > 260:
        raise ValueError("CTA 文案过长，无法放入按钮")
    return {
        "title_font": title_font,
        "title_lines": lines,
        "subtitle_y": subtitle_y,
        "subtitle_font": subtitle_font,
        "price_value": price_value,
        "price_font": price_font,
        "original_value": original_value,
        "original_font": original_font,
        "cta_font": cta_font,
        "cta_box": cta_box,
    }


def _compose_hero(
    spec: PosterSpec,
    product: Image.Image,
    logo: Image.Image | None,
    background: Image.Image,
) -> bytes:
    """Square hero template: product above and price/copy in protected footer."""
    offset = spec.layer_layout
    canvas = _cover(background, (SIZE, SIZE)).convert("RGBA")
    overlay = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle((32, 615, 992, 985), radius=30, fill=(2, 18, 42, 219))
    canvas = Image.alpha_composite(canvas, overlay)
    product_img, (x, y) = _product_in_frame(product, (257, 112, 510, 480), spec)
    if product_img.getextrema()[3][0] == 255:
        card = Image.new("RGBA", (554, 514), (255, 255, 255, 241))
        mask = Image.new("L", card.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 553, 513), radius=30, fill=255)
        card.putalpha(mask)
        canvas.alpha_composite(card, (235, 92))
    canvas.alpha_composite(product_img, (x, y))
    if logo is not None:
        logo_img = _contain(logo, (200, 68))
        canvas.alpha_composite(logo_img, (755 + offset.logo_dx, 641 + offset.logo_dy))

    draw = ImageDraw.Draw(canvas)
    layout = _measure_hero_layout(draw, spec)
    for index, line in enumerate(layout["title_lines"]):
        draw.text(
            (75 + offset.title_dx, 637 + index * 64 + offset.title_dy),
            line,
            font=layout["title_font"],
            fill="#FFFFFF",
        )
    if spec.subtitle:
        draw.text(
            (76 + offset.title_dx, layout["subtitle_y"] + offset.title_dy),
            spec.subtitle,
            font=layout["subtitle_font"],
            fill="#CAE4FF",
        )
    draw.text(
        (76 + offset.price_dx, 801 + offset.price_dy), "活动价", font=get_font(27), fill="#CDE6FF"
    )
    draw.text(
        (66 + offset.price_dx, 830 + offset.price_dy),
        layout["price_value"],
        font=layout["price_font"],
        fill="#FFE596",
        stroke_width=1,
        stroke_fill="#D59F52",
    )
    if layout["original_value"] is not None:
        draw.text(
            (80 + offset.price_dx, 944 + offset.price_dy),
            layout["original_value"],
            font=layout["original_font"],
            fill="#BBD2ED",
        )
    draw.rounded_rectangle(
        (660 + offset.cta_dx, 877 + offset.cta_dy, 959 + offset.cta_dx, 951 + offset.cta_dy),
        radius=26,
        fill="#F8CA5A",
    )
    cta_box = layout["cta_box"]
    draw.text(
        (809 + offset.cta_dx - (cta_box[2] - cta_box[0]) / 2, 894 + offset.cta_dy),
        spec.cta,
        font=layout["cta_font"],
        fill="#203653",
    )
    output = io.BytesIO()
    canvas.convert("RGB").save(output, "PNG", optimize=True)
    return output.getvalue()


def validate_square_layout(
    spec: PosterSpec,
    logo: Image.Image | None = None,
) -> None:
    """Reject pixel-accurate cross-layer collisions before an AI claim.

    Existing text-overflow safeguards are also run by the shared detector.
    Import inside the function to keep geometry inspection reusable.
    """
    from .layout_collision import inspect_square_layout

    report = inspect_square_layout(spec, logo)
    if report["status"] != "PASS":
        issues = report["issues"]
        raise ValueError(
            "方形海报图层碰撞或越界："
            + "；".join(item["message"] for item in issues[:3])
            + "。可用图层检测与一键修正工具调整。"
        )


def compose(
    spec: PosterSpec, product: Image.Image, logo: Image.Image | None, background: Image.Image
) -> bytes:
    # The create and edit APIs share this final guard. A failed edit does not
    # mutate the published PNG/version, and the original source stays intact.
    validate_square_layout(spec, logo)
    if spec.layout_id == "hero":
        return _compose_hero(spec, product, logo, background)
    offset = spec.layer_layout
    canvas = _cover(background, (SIZE, SIZE)).convert("RGBA")
    overlay = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    overlay_draw.rounded_rectangle((32, 44, 510, 980), radius=30, fill=(2, 18, 42, 207))
    canvas = Image.alpha_composite(canvas, overlay)

    # 商品主体使用原图，透明 PNG 能获得最佳合成效果。
    product_rgba, (product_x, product_y) = _product_in_frame(product, (542, 205, 460, 680), spec)
    if product_rgba.getextrema()[3][0] == 255:  # 白底或不透明图，保留完整素材而非虚假抠图
        card = Image.new("RGBA", (474, 700), (255, 255, 255, 241))
        mask = Image.new("L", card.size, 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle((0, 0, 473, 699), radius=30, fill=255)
        card.putalpha(mask)
        canvas.alpha_composite(card, (535, 190))
    canvas.alpha_composite(product_rgba, (product_x, product_y))

    if logo is not None:
        logo_image = _contain(logo, (260, 105))
        canvas.alpha_composite(logo_image, (75 + offset.logo_dx, 82 + offset.logo_dy))

    draw = ImageDraw.Draw(canvas)
    layout = _measure_text_layout(draw, spec)
    for index, line in enumerate(layout["title_lines"]):
        draw.text(
            (75 + offset.title_dx, layout["title_top"] + index * 86 + offset.title_dy),
            line,
            font=layout["title_font"],
            fill="#FFFFFF",
            stroke_width=0,
        )
    if spec.subtitle:
        draw.text(
            (75 + offset.title_dx, layout["subtitle_top"] + offset.title_dy),
            spec.subtitle,
            font=layout["subtitle_font"],
            fill="#CAE4FF",
        )

    draw.text(
        (75 + offset.price_dx, 610 + offset.price_dy),
        _CLASSIC_PRICE_LABEL,
        font=get_font(31),
        fill="#CDE6FF",
    )
    draw.text(
        (65 + offset.price_dx, 668 + offset.price_dy),
        layout["price_value"],
        font=layout["price_font"],
        fill="#FFE596",
        stroke_width=1,
        stroke_fill="#D59F52",
    )
    if layout["original_value"] is not None:
        draw.text(
            (78 + offset.price_dx, 800 + offset.price_dy),
            layout["original_value"],
            font=layout["original_font"],
            fill="#BBD2ED",
        )
    draw.rounded_rectangle(
        (76 + offset.cta_dx, 867 + offset.cta_dy, 410 + offset.cta_dx, 934 + offset.cta_dy),
        radius=28,
        fill="#F8CA5A",
    )
    cta_box = layout["cta_box"]
    draw.text(
        (243 + offset.cta_dx - (cta_box[2] - cta_box[0]) / 2, 877 + offset.cta_dy),
        spec.cta,
        font=layout["cta_font"],
        fill="#203653",
    )
    output = io.BytesIO()
    canvas.convert("RGB").save(output, "PNG", optimize=True)
    return output.getvalue()
