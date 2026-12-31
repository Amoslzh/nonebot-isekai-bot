from __future__ import annotations

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from PIL import ImageFont

if TYPE_CHECKING:
    from PIL import Image

ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets"
FONT_DIR = ASSETS_DIR / "fonts"
SANS_FONT_PATH = FONT_DIR / "NotoSansSC-VF.ttf"
TITLE_FONT_PATH = FONT_DIR / "MaShanZheng-Regular.ttf"


@lru_cache(maxsize=64)
def load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(SANS_FONT_PATH), size)
    font.set_variation_by_name("Bold" if bold else "Regular")
    return font


@lru_cache(maxsize=32)
def load_title_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(TITLE_FONT_PATH), size)


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for raw_line in text.splitlines() or [""]:
        if not raw_line:
            lines.append("")
            continue
        current = ""
        for char in raw_line:
            if font.getlength(current + char) <= max_width or not current:
                current += char
            else:
                lines.append(current)
                current = char
        lines.append(current)
    return lines


def png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def render_html_image(  # noqa: PLR0913
    html: str,
    *,
    width: int = 640,
    height: int | None = None,
    device_pixel_ratio: float = 2.0,
    image_format: Literal["png", "jpeg"] = "png",
    quality: int | None = None,
) -> bytes:
    from nonebot import require

    require("nonebot_plugin_htmlrender")
    from nonebot_plugin_htmlrender import render_html

    image = await render_html(
        html,
        width=width,
        height=height,
        device_pixel_ratio=device_pixel_ratio,
        image_format=image_format,
        quality=quality,
    )
    return image.data
