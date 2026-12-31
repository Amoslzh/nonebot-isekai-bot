from collections.abc import Callable

from nonebot.adapters.onebot.v11 import Adapter, Bot, GroupMessageEvent
from nonebug import App


async def test_ping(app: App, group_event: Callable[[str], GroupMessageEvent]) -> None:
    from src.plugins.ping import ping

    async with app.test_matcher(ping) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("ping")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "pong", result=True)
