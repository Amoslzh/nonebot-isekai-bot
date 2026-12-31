from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from nonebot import get_loaded_plugins, on_command
from nonebot.adapters.onebot.v11 import (
    Event,
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)
from nonebot.log import logger
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule

from isekai.settings import admin_user_ids, allowed_group_ids

if TYPE_CHECKING:
    from typing import Any

__plugin_meta__ = PluginMetadata(
    name="管理员",
    description="管理当前群的机器人模块开关",
    usage=(
        "管理员指令：\n"
        "    关闭全部模块\n"
        "    开启全部模块\n"
        "    关闭模块 [模块名]\n"
        "    开启模块 [模块名]\n"
        "    重置怪物\n"
        "    重置行动力（仅限管理员私聊）\n"
        "说明：模块开关只影响当前群，管理员模块无法关闭。"
    ),
)

ADMIN_MODULE_ID = "admin"
ADMIN_MODULE_NAME = "管理员"
_IGNORED_PLUGIN_IDS = frozenset(
    {
        "nonebot_plugin_access_control",
        "nonebot_plugin_apscheduler",
        "nonebot_plugin_htmlrender",
        "nonebot_plugin_localstore",
        "nonebot_plugin_orm",
        "nonebot_plugin_session",
        "nonebot_plugin_uninfo",
        "nonebot_plugin_waiter",
        "nonebot_plugin_alconna",
        "nonebot_plugin_alconna:uniseg",
    }
)
_GROUP_CONTEXT_MESSAGE = "模块开关是按群独立生效的，请在目标群内使用这个指令。"
_SWITCH_USAGE_MESSAGE = "请发送：开启模块 [模块名] 或 关闭模块 [模块名]"
_SWITCH_FAILED_MESSAGE = "模块开关操作失败，请稍后再试。"


class ModuleSwitchError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class ModuleInfo:
    plugin_id: str
    name: str


def normalize_module_name(name: str) -> str:
    return name.strip().casefold()


def parse_module_name(text: str) -> str:
    cleaned = text.strip()
    cleaned = cleaned.removeprefix("(").removesuffix(")")
    cleaned = cleaned.removeprefix("（").removesuffix("）")
    return cleaned.strip()


def format_module_status(module: ModuleInfo) -> str:
    name = module.name.strip()
    if not name or name == module.plugin_id:
        return module.plugin_id
    return f"{name}({module.plugin_id})"


def list_modules() -> list[ModuleInfo]:
    modules: list[ModuleInfo] = []
    for plugin in get_loaded_plugins():
        plugin_id = str(plugin.id_)
        if plugin_id == ADMIN_MODULE_ID or plugin_id in _IGNORED_PLUGIN_IDS:
            continue
        metadata = plugin.metadata
        if metadata is None:
            continue
        if getattr(metadata, "type", None) == "library":
            continue
        if not plugin.matcher:
            continue
        name = str(getattr(metadata, "name", "") or "").strip() or plugin_id
        modules.append(ModuleInfo(plugin_id=plugin_id, name=name))
    modules.sort(key=lambda module: (module.name, module.plugin_id))
    return modules


def resolve_module(text: str) -> ModuleInfo | None:
    key = normalize_module_name(text)
    if not key:
        return None
    if key in {
        normalize_module_name(ADMIN_MODULE_ID),
        normalize_module_name(ADMIN_MODULE_NAME),
    }:
        return ModuleInfo(plugin_id=ADMIN_MODULE_ID, name=ADMIN_MODULE_NAME)
    for module in list_modules():
        if key in {
            normalize_module_name(module.plugin_id),
            normalize_module_name(module.name),
        }:
            return module
    return None


def _plugin_service(plugin_id: str):
    from nonebot_plugin_access_control_api.service import (
        create_plugin_service,
        get_plugin_service,
    )

    service = get_plugin_service(plugin_id)
    if service is not None:
        return service
    return create_plugin_service(plugin_id)


async def set_module_enabled(plugin_id: str, group_id: int, *, enabled: bool) -> None:
    service = _plugin_service(plugin_id)
    if service is None:
        raise ModuleSwitchError(plugin_id)
    ok = await service.set_permission(f"qq:g{group_id}", enabled)
    if not ok:
        raise ModuleSwitchError(plugin_id)


def _admin_switch_rule(event: Event) -> bool:
    if not isinstance(event, (GroupMessageEvent, PrivateMessageEvent)):
        return False
    user_id = getattr(event, "user_id", 0)
    if not isinstance(user_id, int) or user_id not in admin_user_ids():
        return False
    if isinstance(event, PrivateMessageEvent):
        return True
    allowed = allowed_group_ids()
    return not allowed or event.group_id in allowed


def _admin_private_rule(event: Event) -> bool:
    if not isinstance(event, PrivateMessageEvent):
        return False
    user_id = getattr(event, "user_id", 0)
    return isinstance(user_id, int) and user_id in admin_user_ids()


disable_all_matcher = on_command(
    "关闭全部模块", rule=Rule(_admin_switch_rule), priority=1, block=True
)
enable_all_matcher = on_command(
    "开启全部模块", rule=Rule(_admin_switch_rule), priority=1, block=True
)
disable_module_matcher = on_command(
    "关闭模块", rule=Rule(_admin_switch_rule), priority=1, block=True
)
enable_module_matcher = on_command(
    "开启模块", rule=Rule(_admin_switch_rule), priority=1, block=True
)
reset_monsters_matcher = on_command(
    "重置怪物", rule=Rule(_admin_switch_rule), priority=1, block=True
)
reset_action_power_matcher = on_command(
    "重置行动力", rule=Rule(_admin_private_rule), priority=1, block=True
)


async def _apply_all_modules(
    group_id: int, *, enabled: bool
) -> list[ModuleInfo] | None:
    modules = list_modules()
    for module in modules:
        try:
            await set_module_enabled(module.plugin_id, group_id, enabled=enabled)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"切换群 {group_id} 模块 {module.plugin_id} 失败：{e}")
            return None
    return modules


@disable_all_matcher.handle()
async def handle_disable_all(event: Event) -> None:
    if not isinstance(event, GroupMessageEvent):
        await disable_all_matcher.finish(_GROUP_CONTEXT_MESSAGE)
    modules = await _apply_all_modules(event.group_id, enabled=False)
    if modules is None:
        await disable_all_matcher.finish(_SWITCH_FAILED_MESSAGE)
    await disable_all_matcher.finish(
        f"已关闭本群全部可关闭模块，共 {len(modules)} 个。管理员模块保持开启。"
    )


@enable_all_matcher.handle()
async def handle_enable_all(event: Event) -> None:
    if not isinstance(event, GroupMessageEvent):
        await enable_all_matcher.finish(_GROUP_CONTEXT_MESSAGE)
    modules = await _apply_all_modules(event.group_id, enabled=True)
    if modules is None:
        await enable_all_matcher.finish(_SWITCH_FAILED_MESSAGE)
    await enable_all_matcher.finish(f"已开启本群全部模块，共 {len(modules)} 个。")


async def _set_module(
    event: Event, matcher: Any, raw_text: str, *, enabled: bool
) -> None:
    name = parse_module_name(raw_text)
    if not name:
        await matcher.finish(_SWITCH_USAGE_MESSAGE)
    if not isinstance(event, GroupMessageEvent):
        await matcher.finish(_GROUP_CONTEXT_MESSAGE)
    module = resolve_module(name)
    if module is None:
        await matcher.finish(f"没有找到模块：{name}。")
    if module.plugin_id == ADMIN_MODULE_ID and not enabled:
        await matcher.finish("管理员模块不能关闭。")
    try:
        if module.plugin_id != ADMIN_MODULE_ID:
            await set_module_enabled(module.plugin_id, event.group_id, enabled=enabled)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"切换群 {event.group_id} 模块 {module.plugin_id} 失败：{e}")
        await matcher.finish(_SWITCH_FAILED_MESSAGE)
    action = "开启" if enabled else "关闭"
    await matcher.finish(f"已{action}本群模块：{format_module_status(module)}。")


@disable_module_matcher.handle()
async def handle_disable_module(event: Event, arg: Message = CommandArg()) -> None:
    await _set_module(
        event, disable_module_matcher, arg.extract_plain_text(), enabled=False
    )


@enable_module_matcher.handle()
async def handle_enable_module(event: Event, arg: Message = CommandArg()) -> None:
    await _set_module(
        event, enable_module_matcher, arg.extract_plain_text(), enabled=True
    )


@reset_monsters_matcher.handle()
async def handle_reset_monsters() -> None:
    await reset_monsters_matcher.finish("怪物数量重置暂不可用。")


@reset_action_power_matcher.handle()
async def handle_reset_action_power() -> None:
    await reset_action_power_matcher.finish("秘境行动力重置暂不可用。")
