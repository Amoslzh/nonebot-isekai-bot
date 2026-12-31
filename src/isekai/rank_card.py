from __future__ import annotations

import asyncio
import time
from io import BytesIO
from typing import TYPE_CHECKING

import httpx
from nonebot.log import logger
from PIL import Image, ImageDraw, ImageFont, ImageOps

from isekai.render import load_font, png_bytes

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from nonebot.adapters.onebot.v11 import Bot

    from isekai.economy import RankResult

_WIDTH = 900
_PADDING = 26
_ROW_HEIGHT = 64
_ROW_GAP = 8
_ROW_RADIUS = 14
_AVATAR_SIZE = 44
_AVATAR_FETCH_SIZE = 96
_BADGE_RADIUS = 18
_TITLE_FONT_SIZE = 30
_TIP_FONT_SIZE = 16
_NAME_FONT_SIZE = 18
_GOLD_FONT_SIZE = 19
_SUFFIX_FONT_SIZE = 13
_RANK_FONT_SIZE = 16
_HIGHLIGHT_OUTLINE_WIDTH = 2

_AVATAR_CACHE_TTL = 600.0
_AVATAR_CACHE_MAX = 512
_avatar_cache: dict[int, tuple[float, bytes]] = {}

_NAME_CACHE_TTL = 600.0
_NAME_CACHE_MAX = 512
_name_cache: dict[tuple[int, int], tuple[float, str]] = {}

_BG_TOP = (15, 20, 32)
_BG_BOTTOM = (28, 35, 54)
_CARD_FILL = (31, 39, 56)
_CARD_OUTLINE = (48, 60, 82)
_CARD_HIGHLIGHT_OUTLINE = (255, 212, 132)
_TEXT = (245, 248, 255)
_MUTED = (168, 182, 204)
_GOLD = (255, 212, 132)
_AVATAR_BG = (66, 80, 104)
_AVATAR_FG = (190, 204, 224)
_AVATAR_RING = (92, 110, 140)
_BADGE_DARK = (20, 24, 36)
_BADGE_DEFAULT_BG = (52, 62, 82)
_BADGE_DEFAULT_FG = (220, 228, 240)
_BADGE_COLORS = {
    1: ((255, 212, 132), _BADGE_DARK),
    2: ((200, 210, 224), _BADGE_DARK),
    3: ((224, 164, 112), _BADGE_DARK),
}


async def fetch_avatar_bytes(qq_id: int) -> bytes | None:
    cached = _avatar_cache.get(qq_id)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _AVATAR_CACHE_TTL:
        return cached[1]
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(
                "https://q1.qlogo.cn/g",
                params={"b": "qq", "nk": str(qq_id), "s": "640"},
            )
            response.raise_for_status()
            with Image.open(BytesIO(response.content)) as img:
                avatar = ImageOps.fit(
                    img.convert("RGB"),
                    (_AVATAR_FETCH_SIZE, _AVATAR_FETCH_SIZE),
                    method=Image.Resampling.LANCZOS,
                )
                buffer = BytesIO()
                avatar.save(buffer, format="JPEG", quality=88)
                data = buffer.getvalue()
    except (httpx.HTTPError, OSError, ValueError) as e:
        logger.warning(f"获取 QQ {qq_id} 头像失败，使用默认头像：{e}")
        return None
    if len(_avatar_cache) >= _AVATAR_CACHE_MAX:
        oldest = min(_avatar_cache, key=lambda key: _avatar_cache[key][0])
        _avatar_cache.pop(oldest, None)
    _avatar_cache[qq_id] = (now, data)
    return data


async def fetch_rank_avatars(qq_ids: Iterable[int]) -> dict[int, bytes]:
    unique_ids = list(dict.fromkeys(qq_ids))
    fetched = await asyncio.gather(*(fetch_avatar_bytes(qq_id) for qq_id in unique_ids))
    return {
        qq_id: data
        for qq_id, data in zip(unique_ids, fetched, strict=True)
        if data is not None
    }


async def fetch_member_name(bot: Bot, group_id: int, qq_id: int) -> str | None:
    cache_key = (group_id, qq_id)
    cached = _name_cache.get(cache_key)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _NAME_CACHE_TTL:
        return cached[1]
    try:
        info = await bot.get_group_member_info(group_id=group_id, user_id=qq_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"获取群 {group_id} 成员 {qq_id} 昵称失败：{e}")
        return None
    name = (
        str(info.get("card") or "").strip() or str(info.get("nickname") or "").strip()
    )
    if not name:
        return None
    if len(_name_cache) >= _NAME_CACHE_MAX:
        oldest = min(_name_cache, key=lambda key: _name_cache[key][0])
        _name_cache.pop(oldest, None)
    _name_cache[cache_key] = (now, name)
    return name


async def fetch_rank_names(
    bot: Bot, group_id: int, qq_ids: Iterable[int]
) -> dict[int, str]:
    unique_ids = list(dict.fromkeys(qq_ids))
    fetched = await asyncio.gather(
        *(fetch_member_name(bot, group_id, qq_id) for qq_id in unique_ids)
    )
    return {
        qq_id: name
        for qq_id, name in zip(unique_ids, fetched, strict=True)
        if name is not None
    }


def _background(width: int, height: int) -> Image.Image:
    strip = Image.new("RGB", (1, height))
    strip_draw = ImageDraw.Draw(strip)
    span = max(1, height - 1)
    for y in range(height):
        ratio = y / span
        color = (
            round(_BG_TOP[0] + (_BG_BOTTOM[0] - _BG_TOP[0]) * ratio),
            round(_BG_TOP[1] + (_BG_BOTTOM[1] - _BG_TOP[1]) * ratio),
            round(_BG_TOP[2] + (_BG_BOTTOM[2] - _BG_TOP[2]) * ratio),
        )
        strip_draw.point((0, y), fill=color)
    return strip.resize((width, height))


def _placeholder_avatar(size: int) -> Image.Image:
    placeholder = Image.new("RGB", (size, size), _AVATAR_BG)
    pdraw = ImageDraw.Draw(placeholder)
    cx = size // 2
    head_r = max(2, size // 6)
    head_cy = int(size * 0.38)
    pdraw.ellipse(
        (cx - head_r, head_cy - head_r, cx + head_r, head_cy + head_r),
        fill=_AVATAR_FG,
    )
    body_w = int(size * 0.72)
    body_top = head_cy + head_r + max(1, size // 12)
    pdraw.ellipse(
        (cx - body_w // 2, body_top, cx + body_w // 2, body_top + size),
        fill=_AVATAR_FG,
    )
    return placeholder


def _avatar_tile(data: bytes | None, size: int) -> Image.Image:
    if not data:
        return _placeholder_avatar(size)
    try:
        with Image.open(BytesIO(data)) as img:
            return ImageOps.fit(
                img.convert("RGB"),
                (size, size),
                method=Image.Resampling.LANCZOS,
            )
    except (OSError, ValueError):
        return _placeholder_avatar(size)


def _paste_avatar(
    image: Image.Image, tile: Image.Image, x: int, y: int, size: int
) -> None:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    image.paste(tile, (x, y), mask)


def _ellipsize(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: float,
) -> str:
    if max_width <= 0:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while trimmed and draw.textlength(trimmed + ellipsis, font=font) > max_width:
        trimmed = trimmed[:-1]
    return f"{trimmed}{ellipsis}"


def render_gold_rank_png(
    result: RankResult,
    avatars: Mapping[int, bytes],
    *,
    names: Mapping[int, str] | None = None,
    title: str,
    tip: str,
) -> bytes:
    title_font = load_font(_TITLE_FONT_SIZE, bold=True)
    tip_font = load_font(_TIP_FONT_SIZE)
    name_font = load_font(_NAME_FONT_SIZE, bold=True)
    gold_font = load_font(_GOLD_FONT_SIZE, bold=True)
    suffix_font = load_font(_SUFFIX_FONT_SIZE)
    rank_font = load_font(_RANK_FONT_SIZE, bold=True)

    title_ascent, title_descent = title_font.getmetrics()
    tip_ascent, tip_descent = tip_font.getmetrics()
    header_top = _PADDING
    title_height = title_ascent + title_descent
    tip_height = tip_ascent + tip_descent
    content_top = header_top + title_height + 10 + tip_height + 16
    row_count = len(result.entries)
    body_height = (
        row_count * _ROW_HEIGHT + (row_count - 1) * _ROW_GAP if row_count else 0
    )
    width = _WIDTH
    height = content_top + body_height + _PADDING

    image = _background(width, height)
    draw = ImageDraw.Draw(image)
    y = header_top
    draw.text((width // 2, y), title, font=title_font, fill=_TEXT, anchor="mt")
    y += title_height + 10
    draw.text((width // 2, y), tip, font=tip_font, fill=_MUTED, anchor="mt")

    pad = _PADDING
    right_edge = width - pad
    suffix = "星尘"
    suffix_w = draw.textlength(suffix, font=suffix_font)
    y = content_top
    for index, entry in enumerate(result.entries, 1):
        highlight = result.my_rank > 0 and index == result.my_rank
        draw.rounded_rectangle(
            (pad, y, right_edge, y + _ROW_HEIGHT),
            radius=_ROW_RADIUS,
            fill=_CARD_FILL,
            outline=_CARD_HIGHLIGHT_OUTLINE if highlight else _CARD_OUTLINE,
            width=_HIGHLIGHT_OUTLINE_WIDTH if highlight else 1,
        )
        cy = y + _ROW_HEIGHT // 2

        badge_bg, badge_fg = _BADGE_COLORS.get(
            index, (_BADGE_DEFAULT_BG, _BADGE_DEFAULT_FG)
        )
        rank_cx = pad + 34
        draw.ellipse(
            (
                rank_cx - _BADGE_RADIUS,
                cy - _BADGE_RADIUS,
                rank_cx + _BADGE_RADIUS,
                cy + _BADGE_RADIUS,
            ),
            fill=badge_bg,
        )
        draw.text((rank_cx, cy), str(index), font=rank_font, fill=badge_fg, anchor="mm")

        avatar_x = pad + 64
        avatar_y = cy - _AVATAR_SIZE // 2
        tile = _avatar_tile(avatars.get(entry.qq_id), _AVATAR_SIZE)
        _paste_avatar(image, tile, avatar_x, avatar_y, _AVATAR_SIZE)
        draw.ellipse(
            (
                avatar_x,
                avatar_y,
                avatar_x + _AVATAR_SIZE - 1,
                avatar_y + _AVATAR_SIZE - 1,
            ),
            outline=_AVATAR_RING,
            width=1,
        )

        suffix_x = right_edge - 18
        draw.text((suffix_x, cy), suffix, font=suffix_font, fill=_MUTED, anchor="rm")
        gold_text = f"★ {entry.gold:,}"
        gold_right = suffix_x - suffix_w - 8
        gold_width = draw.textlength(gold_text, font=gold_font)
        name_x = pad + 122
        display_name = (names or {}).get(entry.qq_id) or f"QQ {entry.qq_id}"
        name_max_width = gold_right - gold_width - name_x - 16
        draw.text(
            (name_x, cy),
            _ellipsize(draw, display_name, name_font, name_max_width),
            font=name_font,
            fill=_TEXT,
            anchor="lm",
        )
        draw.text(
            (gold_right, cy),
            gold_text,
            font=gold_font,
            fill=_GOLD,
            anchor="rm",
        )
        y += _ROW_HEIGHT + _ROW_GAP

    return png_bytes(image)
