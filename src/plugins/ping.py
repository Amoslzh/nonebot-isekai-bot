from nonebot import on_command
from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="ping",
    description="检查机器人是否在线",
    usage="ping",
)

ping = on_command("ping")


@ping.handle()
async def handle_ping() -> None:
    await ping.finish("pong")
