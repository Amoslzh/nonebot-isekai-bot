from collections.abc import Callable

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebug import App

EventFactory = Callable[[str], GroupMessageEvent]


async def test_help_render_card_png() -> None:
    from src.plugins import help as help_plugin

    data = await help_plugin.render_image(
        "帮助", [("ping", "检查机器人是否在线")], "发送「帮助」返回模块列表"
    )
    assert data.startswith(b"\x89PNG\r\n\x1a\n")


async def test_help_menu_image(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import help as help_plugin

    async def fake_render(*_args: object, **_kwargs: object) -> bytes:
        return b"fake-image"

    monkeypatch.setattr(help_plugin, "render_image", fake_render)

    async with app.test_matcher(help_plugin.help_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("帮助")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(b"fake-image")), result=True
        )


async def test_help_detail_text_fallback(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import help as help_plugin

    async def failing_render(*_args: object, **_kwargs: object) -> bytes:
        raise RuntimeError

    monkeypatch.setattr(help_plugin, "render_image", failing_render)

    async with app.test_matcher(help_plugin.help_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("帮助 ping")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "ping\n检查机器人是否在线\n用法：ping", result=True)


async def test_help_unknown_module(app: App, group_event: EventFactory) -> None:
    from src.plugins import help as help_plugin

    async with app.test_matcher(help_plugin.help_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("帮助 不存在的模块")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "没有找到模块「不存在的模块」", result=True)


def test_help_plugins_include_memes_and_exclude_other_third_party(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from src.plugins import help as help_plugin

    memes = SimpleNamespace(
        name="memes",
        module_name="nonebot_plugin_memes",
        metadata=SimpleNamespace(name="表情包制作", description="制作各种沙雕表情包"),
    )
    other = SimpleNamespace(
        name="other",
        module_name="nonebot_plugin_other",
        metadata=SimpleNamespace(name="其他", description="不应出现在帮助"),
    )
    own = SimpleNamespace(
        name="ping",
        module_name="src.plugins.ping",
        metadata=SimpleNamespace(name="ping", description="连通性测试"),
    )
    monkeypatch.setattr(help_plugin, "get_loaded_plugins", lambda: [memes, other, own])

    names = [meta.name for _, meta in help_plugin._own_plugins()]

    assert "表情包制作" in names
    assert "ping" in names
    assert "其他" not in names
