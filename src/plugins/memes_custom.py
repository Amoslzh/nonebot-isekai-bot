import time
from dataclasses import dataclass
from io import BytesIO

import httpx
from nonebot import on_command
from nonebot.adapters.onebot.v11 import Message, MessageEvent, MessageSegment
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule
from PIL import Image, ImageOps

from isekai.render import ASSETS_DIR

__plugin_meta__ = PluginMetadata(
    name="自研表情",
    description="项目自研表情「操」",
    usage=("操 自己\n操 @某人\n操 @某人 @另一人\n也可以直接发送图片作为头像素材"),
)


def _is_cao_command_message(message: Message) -> bool:
    if not message or message[0].type != "text":
        return False
    text = str(message[0]).lstrip()
    if not text.startswith("操"):
        return False
    rest = text[1:]
    return not rest or rest[0].isspace()


async def _cao_command_rule(event: MessageEvent) -> bool:
    return _is_cao_command_message(event.get_message())


cao_meme_matcher = on_command("操", rule=Rule(_cao_command_rule))

_IMAGE_DIR = ASSETS_DIR / "modules" / "memes" / "images"
_AVATAR_CACHE_TTL = 600.0
_AVATAR_CACHE_MAX = 256
_AVATAR_TIMEOUT = 5.0
_IMAGE_TIMEOUT = 15.0
_MIN_IMAGES = 2
_MAX_IMAGES = 3
_MAX_TEXTS = 0
_avatar_cache: dict[int, tuple[float, bytes]] = {}


@dataclass(frozen=True, slots=True)
class _AvatarSlot:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class _CaoVariant:
    background: str
    slots: tuple[_AvatarSlot, ...]


@dataclass(frozen=True, slots=True)
class _AvatarTarget:
    qq_id: int


@dataclass(frozen=True, slots=True)
class _ImageSource:
    url: str


@dataclass(slots=True)
class _ParsedInput:
    items: list[_AvatarTarget | _ImageSource]
    text_count: int = 0
    error: str = ""


_CAO_VARIANTS: dict[int, _CaoVariant] = {
    2: _CaoVariant(
        "cao.png",
        (
            _AvatarSlot(103, 93, 162, 136),
            _AvatarSlot(601, 277, 213, 179),
        ),
    ),
    3: _CaoVariant(
        "cao_2targets.png",
        (
            _AvatarSlot(103, 93, 162, 136),
            _AvatarSlot(601, 277, 213, 179),
            _AvatarSlot(807, 137, 157, 132),
        ),
    ),
}


def _parse_text_tokens(
    text: str, sender_id: int, items: list[_AvatarTarget | _ImageSource]
) -> int:
    text_count = 0
    for token in text.split():
        if token == "自己":
            items.append(_AvatarTarget(sender_id))
        elif token.startswith("@") and token[1:].isdigit() and int(token[1:]) > 0:
            items.append(_AvatarTarget(int(token[1:])))
        elif token.startswith("#"):
            continue
        else:
            text_count += 1
    return text_count


def parse_cao_input(arg: Message, sender_id: int) -> _ParsedInput:
    parsed = _ParsedInput(items=[])
    for segment in arg:
        if segment.type == "text":
            text = str(segment.data.get("text", ""))
            parsed.text_count += _parse_text_tokens(text, sender_id, parsed.items)
        elif segment.type == "at":
            qq = str(segment.data.get("qq", ""))
            if qq.isdigit() and int(qq) > 0:
                parsed.items.append(_AvatarTarget(int(qq)))
        elif segment.type == "image":
            source = str(
                segment.data.get("url") or segment.data.get("file") or ""
            ).strip()
            if not source.startswith(("http://", "https://")):
                parsed.error = "暂不支持该图片来源"
                return parsed
            parsed.items.append(_ImageSource(url=source))
    return parsed


def _with_sender_avatar(
    items: list[_AvatarTarget | _ImageSource], sender_id: int
) -> list[_AvatarTarget | _ImageSource]:
    if items and (len(items) + 1) in _CAO_VARIANTS and sender_id > 0:
        return [_AvatarTarget(sender_id), *items]
    return items


def validate_cao_input(items: list[object], text_count: int) -> str | None:
    image_count = len(items)
    if not _MIN_IMAGES <= image_count <= _MAX_IMAGES:
        return (
            f"图片数量不符合，应为 {_MIN_IMAGES} ~ {_MAX_IMAGES}，"
            f"实际传入 {image_count}"
        )
    if text_count > _MAX_TEXTS:
        return f"文字数量不符合，应为 0，实际传入 {text_count}"
    return None


def _cover_fit(image: Image.Image, width: int, height: int) -> Image.Image:
    return ImageOps.fit(
        image.convert("RGBA"),
        (width, height),
        method=Image.Resampling.LANCZOS,
    )


def render_cao_meme(images: list[bytes]) -> bytes:
    variant = _CAO_VARIANTS.get(len(images))
    if variant is None:
        raise ValueError
    with Image.open(_IMAGE_DIR / variant.background) as background_raw:
        background = background_raw.convert("RGBA")
    canvas = Image.new("RGBA", background.size, (0, 0, 0, 0))
    for data, slot in zip(images, variant.slots, strict=True):
        with Image.open(BytesIO(data)) as raw:
            tile = _cover_fit(raw, slot.width, slot.height)
        canvas.alpha_composite(tile, (slot.x, slot.y))
    canvas.alpha_composite(background)
    buffer = BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


async def _fetch_url_bytes(url: str, request_timeout: float) -> bytes | None:
    try:
        async with httpx.AsyncClient(timeout=request_timeout) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.content
    except httpx.HTTPError as e:
        logger.warning(f"下载表情素材失败（{url}）：{e}")
        return None


async def _fetch_qq_avatar(qq_id: int) -> bytes | None:
    cached = _avatar_cache.get(qq_id)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _AVATAR_CACHE_TTL:
        return cached[1]
    data = await _fetch_url_bytes(
        f"https://q1.qlogo.cn/g?b=qq&nk={qq_id}&s=640",
        _AVATAR_TIMEOUT,
    )
    if data is None:
        return None
    if len(_avatar_cache) >= _AVATAR_CACHE_MAX:
        oldest = min(_avatar_cache, key=lambda key: _avatar_cache[key][0])
        _avatar_cache.pop(oldest, None)
    _avatar_cache[qq_id] = (now, data)
    return data


async def _resolve_item(item: _AvatarTarget | _ImageSource) -> bytes | None:
    if isinstance(item, _AvatarTarget):
        return await _fetch_qq_avatar(item.qq_id)
    return await _fetch_url_bytes(item.url, _IMAGE_TIMEOUT)


@cao_meme_matcher.handle()
async def handle_cao_meme(
    event: MessageEvent, matcher: Matcher, arg: Message = CommandArg()
) -> None:
    parsed = parse_cao_input(arg, event.user_id)
    if parsed.error:
        await matcher.finish(parsed.error)

    items = _with_sender_avatar(parsed.items, event.user_id)
    error = validate_cao_input(items, parsed.text_count)
    if error is not None:
        await matcher.finish(error)

    images: list[bytes] = []
    for item in items:
        data = await _resolve_item(item)
        if data is None:
            message = (
                "获取 QQ 头像失败，请稍后重试"
                if isinstance(item, _AvatarTarget)
                else "图片下载失败，请稍后重试"
            )
            await matcher.finish(message)
        images.append(data)

    try:
        output = render_cao_meme(images)
    except (OSError, ValueError) as e:
        logger.warning(f"自研表情「操」生成失败：{e}")
        await matcher.finish("表情生成失败，请稍后重试")
    await matcher.finish(Message(MessageSegment.image(output)))
