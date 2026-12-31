from nonebot import on_command
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.plugin import Plugin, PluginMetadata, get_loaded_plugins
from PIL import Image, ImageDraw, ImageFont

from isekai.render import load_font, png_bytes, wrap_text

__plugin_meta__ = PluginMetadata(
    name="帮助",
    description="查看可用模块与用法",
    usage="帮助 [模块名]",
)

help_matcher = on_command("帮助", aliases={"help", "菜单"})

_WIDTH = 640
_PADDING = 24
_CARD_PAD_X = 16
_CARD_PAD_Y = 12
_CARD_GAP = 10
_BG = (16, 20, 24)
_CARD = (27, 34, 43)
_FG = (245, 245, 245)
_MUTED = (185, 196, 207)
_TIP = (138, 151, 165)
_EXTERNAL_PLUGINS = frozenset({"nonebot_plugin_memes"})


def _own_plugins() -> list[tuple[Plugin, PluginMetadata]]:
    prefix = f"{__package__}."
    pairs = [
        (plugin, plugin.metadata)
        for plugin in get_loaded_plugins()
        if plugin.metadata
        and (
            plugin.module_name.startswith(prefix)
            or plugin.module_name in _EXTERNAL_PLUGINS
        )
    ]
    return sorted(pairs, key=lambda pair: pair[0].name)


def _line_height(font: ImageFont.FreeTypeFont) -> int:
    ascent, descent = font.getmetrics()
    return ascent + descent


def _render_card(title: str, items: list[tuple[str, str]], tip: str) -> bytes:
    title_font = load_font(26, bold=True)
    name_font = load_font(18, bold=True)
    desc_font = load_font(15)
    tip_font = load_font(13)
    content_width = _WIDTH - _PADDING * 2 - _CARD_PAD_X * 2

    title_height = _line_height(title_font)
    name_height = _line_height(name_font)
    desc_height = _line_height(desc_font)
    tip_height = _line_height(tip_font)
    desc_gap = 6

    cards: list[tuple[str, list[str], int]] = []
    height = _PADDING + title_height + 14
    for name, desc in items:
        lines = wrap_text(desc, desc_font, content_width) if desc else []
        card_height = _CARD_PAD_Y * 2 + name_height
        if lines:
            card_height += desc_gap + len(lines) * desc_height
        cards.append((name, lines, card_height))
        height += card_height + _CARD_GAP

    tip_lines = wrap_text(tip, tip_font, _WIDTH - _PADDING * 2) if tip else []
    if tip_lines:
        height += 4 + len(tip_lines) * tip_height
    height = max(height + _PADDING, 120)

    image = Image.new("RGB", (_WIDTH, height), _BG)
    draw = ImageDraw.Draw(image)
    y = _PADDING
    draw.text((_PADDING, y), title, font=title_font, fill=_FG)
    y += title_height + 14

    for name, lines, card_height in cards:
        draw.rounded_rectangle(
            (_PADDING, y, _WIDTH - _PADDING, y + card_height),
            radius=10,
            fill=_CARD,
        )
        x = _PADDING + _CARD_PAD_X
        draw.text((x, y + _CARD_PAD_Y), name, font=name_font, fill=_FG)
        line_y = y + _CARD_PAD_Y + name_height + desc_gap
        for line in lines:
            draw.text((x, line_y), line, font=desc_font, fill=_MUTED)
            line_y += desc_height
        y += card_height + _CARD_GAP

    if tip_lines:
        y += 4
        for line in tip_lines:
            draw.text((_PADDING, y), line, font=tip_font, fill=_TIP)
            y += tip_height

    return png_bytes(image)


async def render_image(title: str, items: list[tuple[str, str]], tip: str) -> bytes:
    return _render_card(title, items, tip)


@help_matcher.handle()
async def handle_help(matcher: Matcher, arg: Message = CommandArg()) -> None:
    name = arg.extract_plain_text().strip()
    plugins = _own_plugins()

    if name:
        found = next(
            (pair for pair in plugins if name in {pair[0].name, pair[1].name}), None
        )
        if found is None:
            await matcher.finish(f"没有找到模块「{name}」")
        meta = found[1]
        title = meta.name
        items = [("用法", meta.usage)]
        tip = "发送「帮助」返回模块列表"
        text = f"{meta.name}\n{meta.description}\n用法：{meta.usage}"
    else:
        title = "异界机器人 · 模块列表"
        items = [(meta.name, meta.description) for _, meta in plugins]
        tip = "发送「帮助 模块名」查看具体用法"
        text = "\n".join(
            ["可用模块：", *(f"- {name_}：{desc}" for name_, desc in items), tip]
        )

    try:
        image = await render_image(title, items, tip)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"帮助图片渲染失败，改为发送文本：{e}")
        await matcher.finish(text)

    await matcher.finish(Message(MessageSegment.image(image)))
