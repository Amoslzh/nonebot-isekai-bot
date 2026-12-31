from collections.abc import Callable
from io import BytesIO

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebug import App
from PIL import Image

EventFactory = Callable[[str | Message], GroupMessageEvent]


def _solid_png(color: tuple[int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    buffer = BytesIO()
    Image.new("RGBA", size, (*color, 255)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_render_cao_meme_two_and_three_avatars() -> None:
    from src.plugins import memes_custom as plugin

    red = _solid_png((255, 0, 0))
    blue = _solid_png((0, 0, 255))
    green = _solid_png((0, 255, 0))

    two = Image.open(BytesIO(plugin.render_cao_meme([red, blue])))
    assert two.size == (976, 852)
    assert two.getpixel((103 + 162 // 2, 93 + 136 // 2))[:3] == (255, 0, 0)
    assert two.getpixel((601 + 213 // 2, 277 + 179 // 2))[:3] == (0, 0, 255)

    three = Image.open(BytesIO(plugin.render_cao_meme([red, blue, green])))
    assert three.size == (976, 852)
    assert three.getpixel((807 + 157 // 2, 137 + 132 // 2))[:3] == (0, 255, 0)


def test_parse_cao_input_segments_and_auto_sender() -> None:
    from src.plugins import memes_custom as plugin

    parsed = plugin.parse_cao_input(Message("自己 @123"), sender_id=10)
    assert parsed.items == [plugin._AvatarTarget(10), plugin._AvatarTarget(123)]
    assert parsed.text_count == 0

    message = Message(
        [
            MessageSegment.text("你好 "),
            MessageSegment.at(200),
            MessageSegment.image("https://example.com/a.png"),
        ]
    )
    parsed = plugin.parse_cao_input(message, sender_id=10)
    assert parsed.items == [
        plugin._AvatarTarget(200),
        plugin._ImageSource("https://example.com/a.png"),
    ]
    assert parsed.text_count == 1

    assert plugin._with_sender_avatar([plugin._AvatarTarget(200)], sender_id=10) == [
        plugin._AvatarTarget(10),
        plugin._AvatarTarget(200),
    ]
    assert plugin._with_sender_avatar(
        [plugin._AvatarTarget(200), plugin._AvatarTarget(201)], sender_id=10
    ) == [
        plugin._AvatarTarget(10),
        plugin._AvatarTarget(200),
        plugin._AvatarTarget(201),
    ]
    assert plugin._with_sender_avatar([], sender_id=10) == []


def test_validate_cao_input() -> None:
    from src.plugins import memes_custom as plugin

    assert plugin.validate_cao_input([object(), object()], 0) is None
    assert plugin.validate_cao_input([object(), object(), object()], 0) is None
    assert (
        plugin.validate_cao_input([object()], 0)
        == "图片数量不符合，应为 2 ~ 3，实际传入 1"
    )
    assert (
        plugin.validate_cao_input([object(), object()], 1)
        == "文字数量不符合，应为 0，实际传入 1"
    )


async def test_cao_meme_command_self(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import memes_custom as plugin

    avatar = _solid_png((255, 0, 0))
    seen: list[object] = []

    async def fake_resolve(item: object) -> bytes:
        seen.append(item)
        return avatar

    monkeypatch.setattr(plugin, "_resolve_item", fake_resolve)
    expected = plugin.render_cao_meme([avatar, avatar])

    async with app.test_matcher(plugin.cao_meme_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("操 自己")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(expected)), result=True
        )

    assert seen == [plugin._AvatarTarget(10), plugin._AvatarTarget(10)]


async def test_cao_meme_command_at_targets(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import memes_custom as plugin

    avatar = _solid_png((0, 0, 255))
    seen: list[object] = []

    async def fake_resolve(item: object) -> bytes:
        seen.append(item)
        return avatar

    monkeypatch.setattr(plugin, "_resolve_item", fake_resolve)
    expected = plugin.render_cao_meme([avatar, avatar, avatar])

    async with app.test_matcher(plugin.cao_meme_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event(
            Message(
                [
                    MessageSegment.text("操 "),
                    MessageSegment.at(200),
                    MessageSegment.text(" "),
                    MessageSegment.at(201),
                ]
            )
        )
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(expected)), result=True
        )

    assert seen == [
        plugin._AvatarTarget(10),
        plugin._AvatarTarget(200),
        plugin._AvatarTarget(201),
    ]


async def test_cao_meme_command_text_only_rejected(
    app: App, group_event: EventFactory
) -> None:
    from src.plugins import memes_custom as plugin

    async with app.test_matcher(plugin.cao_meme_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("操 你好")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, "图片数量不符合，应为 2 ~ 3，实际传入 0", result=True
        )


def test_cao_command_message_rule() -> None:
    from src.plugins import memes_custom as plugin

    assert plugin._is_cao_command_message(
        Message([MessageSegment.text("操"), MessageSegment.at(200)])
    )
    assert plugin._is_cao_command_message(Message("操 自己"))
    assert plugin._is_cao_command_message(Message("操"))
    assert not plugin._is_cao_command_message(Message("操你"))
    assert not plugin._is_cao_command_message(Message("操，"))


async def test_cao_meme_command_without_space_before_at(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import memes_custom as plugin

    avatar = _solid_png((255, 0, 0))
    seen: list[object] = []

    async def fake_resolve(item: object) -> bytes:
        seen.append(item)
        return avatar

    monkeypatch.setattr(plugin, "_resolve_item", fake_resolve)
    expected = plugin.render_cao_meme([avatar, avatar])

    async with app.test_matcher(plugin.cao_meme_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event(
            Message([MessageSegment.text("操"), MessageSegment.at(200)])
        )
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(expected)), result=True
        )

    assert seen == [plugin._AvatarTarget(10), plugin._AvatarTarget(200)]
