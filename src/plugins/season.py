from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import asyncpg
from nonebot import on_command, on_message
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.log import logger
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from nonebot.rule import TrieRule

from isekai.artifact import (
    ArtifactStatus,
    artifact_definition_by_text,
    artifact_image_filename,
    breakthrough_artifact,
    enhance_artifact,
    format_artifact_conversation_prompt,
    format_artifact_selected,
    format_artifact_status,
    format_artifact_switch_prompt,
    format_artifact_switched,
    format_breakthrough_artifact_result,
    format_enhance_artifact_result,
    format_reroll_artifact_affix_result,
    get_artifact_status,
    reroll_artifact_affix,
    select_artifact,
    switch_artifact,
)
from isekai.economy import (
    TZ_SHANGHAI,
    ShopError,
    list_inventory,
)
from isekai.render import ASSETS_DIR
from isekai.season import (
    ActiveSeason,
    ArtifactInvalidTypeError,
    ArtifactLockedError,
    ArtifactNotSelectedError,
    InvalidIdentityError,
    RegisteredBenefitsResult,
    SeasonError,
    SeasonUnavailableError,
    claim_today_tasks,
    expedition_marks_for_level,
    format_daily_tasks,
    format_my_progress,
    format_registered_benefits_at,
    format_season_shop_text,
    get_active_season,
    get_benefits,
    get_progress,
    register_season_item_effects,
    registered_benefit_tiers,
)
from isekai.season_shop import (
    SEASON_EXCHANGE_MAX_QUANTITY,
    exchange_season_item,
    expedition_mark_balance,
    format_season_artifact_error,
    format_season_exchange_success,
    format_season_shop_error,
    parse_artifact_affix_slot,
    parse_season_exchange_args,
    season_exchange_catalog,
    season_exchange_entry_by_target,
)

__plugin_meta__ = PluginMetadata(
    name="赛季",
    description="查看赛季等级、经验和每日赛季任务",
    usage=(
        "赛季系统\n"
        "指令：\n"
        "    赛季\n"
        "    我的赛季\n"
        "    今日任务\n"
        "    赛季神器\n"
        "    赛季神器 [裂刃/咒纹/磐守]\n"
        "    切换神器\n"
        "    强化神器\n"
        "    洗练神器词条[序号]\n"
        "    突破神器\n"
        "    赛季商店\n"
        "    赛季兑换 [序号/道具名] ?[数量]"
    ),
)

register_season_item_effects()

season_matcher = on_command("赛季")
my_season_matcher = on_command("我的赛季")
daily_tasks_matcher = on_command("今日任务")
artifact_matcher = on_command("赛季神器")
switch_artifact_matcher = on_command("切换神器", aliases={"切换赛季神器"})
enhance_artifact_matcher = on_command("强化神器")
breakthrough_artifact_matcher = on_command("突破神器")
reroll_artifact_matcher = on_command("洗练神器词条")
season_shop_matcher = on_command("赛季商店", aliases={"遗产商店", "远征商店"})
season_exchange_matcher = on_command("赛季兑换", aliases={"远征兑换", "遗产兑换"})

_ARTIFACT_IMAGE_DIR = ASSETS_DIR / "modules" / "season" / "images"
_CONVERSATION_TTL_SECONDS = 30.0
_CANCEL_WORDS = {"取消", "算了", "不选"}
_SELECT_CANCEL_MESSAGE = "已取消当前操作。"
_SWITCH_CANCEL_MESSAGE = "已取消切换神器。"
_TIMEOUT_MESSAGE = "当前操作已超时，请重新发送指令。"
_SELECT_REJECT_MESSAGE = "请选择：裂刃 / 咒纹 / 磐守，或发送 取消。"
_SWITCH_REJECT_MESSAGE = "请选择神器序号或类型：1 裂刃 / 2 咒纹 / 3 磐守，或发送 取消。"
_SEASON_UNAVAILABLE_TEXT = "赛季系统暂不可用"
_SEASON_ERROR_TEXT = "赛季系统出错了，请稍后再试"
_ARTIFACT_ERROR_TEXT = "赛季神器暂时无法回应，请稍后再试。"
_SHOP_ERROR_TEXT = "赛季商店暂时无法回应，请稍后再试。"
_SHOP_USAGE_TEXT = (
    "赛季商店用于查看兑换列表。\n兑换请发送：赛季兑换 [序号/道具名] ?[数量]"
)
_EXCHANGE_USAGE_TEXT = "请发送：赛季兑换 [序号/道具名] ?[数量]"
_EXCHANGE_UNKNOWN_TEXT = "赛季兑换没有这个兑换项。\n发送 赛季商店 查看可兑换道具。"
_REROLL_USAGE_TEXT = "请发送：洗练神器词条[序号]\n例如：洗练神器词条3"


@dataclass(slots=True)
class _PendingConversation:
    action: Literal["select", "switch"]
    expires_at: float


_conversations: dict[tuple[int, int], _PendingConversation] = {}


def _conversation_key(event: GroupMessageEvent) -> tuple[int, int]:
    return event.group_id, event.user_id


def _set_conversation(
    event: GroupMessageEvent, action: Literal["select", "switch"]
) -> None:
    _conversations[_conversation_key(event)] = _PendingConversation(
        action=action, expires_at=time.monotonic() + _CONVERSATION_TTL_SECONDS
    )


def _clear_conversation(event: GroupMessageEvent) -> None:
    _conversations.pop(_conversation_key(event), None)


def _pending_conversation(
    event: GroupMessageEvent,
) -> _PendingConversation | None:
    return _conversations.get(_conversation_key(event))


def _is_command_text(text: str) -> bool:
    stripped = text.lstrip()
    if not stripped:
        return False
    try:
        return bool(TrieRule.prefix.longest_prefix(stripped))
    except (AttributeError, KeyError, ValueError):
        return False


def _conversation_rule(event: GroupMessageEvent) -> bool:
    text = event.get_plaintext().strip()
    if not text:
        return False
    if _is_command_text(text):
        return False
    return _pending_conversation(event) is not None


conversation_matcher = on_message(priority=2, block=True, rule=_conversation_rule)


def _season_error_text(error: Exception) -> str:
    if isinstance(error, SeasonUnavailableError):
        return _SEASON_UNAVAILABLE_TEXT
    if isinstance(error, InvalidIdentityError):
        return "只能在群内查看赛季信息"
    return _SEASON_ERROR_TEXT


def _artifact_message(status: ArtifactStatus | None, text: str) -> str | Message:
    if status is None or not status.selected or status.artifact is None:
        return text
    filename = artifact_image_filename(status.artifact.artifact_type)
    if not filename:
        return text
    path = _ARTIFACT_IMAGE_DIR / filename
    try:
        image = path.read_bytes()
    except OSError:
        return text
    return Message(
        [
            MessageSegment.image(image),
            MessageSegment.text("\n" + text),
        ]
    )


async def _active_season_or_raise() -> ActiveSeason:
    season = await get_active_season()
    if season is None:
        raise SeasonUnavailableError
    return season


@season_matcher.handle()
async def handle_season(event: GroupMessageEvent) -> None:
    now = datetime.now(TZ_SHANGHAI)
    try:
        season = await _active_season_or_raise()
        progress = await get_progress(season, event.group_id, event.user_id)
    except SeasonError as e:
        await season_matcher.finish(_season_error_text(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询赛季信息失败：{e}")
        await season_matcher.finish(_SEASON_ERROR_TEXT)
    result = RegisteredBenefitsResult(
        season=season, benefits=registered_benefit_tiers()
    )
    marks = expedition_marks_for_level(progress.level)
    await season_matcher.finish(format_registered_benefits_at(result, now, marks))


@my_season_matcher.handle()
async def handle_my_season(event: GroupMessageEvent) -> None:
    try:
        season = await _active_season_or_raise()
        progress = await get_progress(season, event.group_id, event.user_id)
        benefits = await get_benefits(season, event.group_id, event.user_id)
    except SeasonError as e:
        await my_season_matcher.finish(_season_error_text(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询我的赛季失败：{e}")
        await my_season_matcher.finish(_SEASON_ERROR_TEXT)
    await my_season_matcher.finish(format_my_progress(progress, benefits))


@daily_tasks_matcher.handle()
async def handle_daily_tasks(event: GroupMessageEvent) -> None:
    try:
        season = await _active_season_or_raise()
        result = await claim_today_tasks(season, event.group_id, event.user_id)
    except SeasonError as e:
        await daily_tasks_matcher.finish(_season_error_text(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询每日赛季任务失败：{e}")
        await daily_tasks_matcher.finish(_SEASON_ERROR_TEXT)
    await daily_tasks_matcher.finish(format_daily_tasks(result))


async def _handle_artifact_select(event: GroupMessageEvent, arg_text: str) -> None:
    try:
        season = await _active_season_or_raise()
        status = await select_artifact(season, event.group_id, event.user_id, arg_text)
    except SeasonError as e:
        await artifact_matcher.finish(format_season_artifact_error(e, "select"))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"选择赛季神器失败：{e}")
        await artifact_matcher.finish(_ARTIFACT_ERROR_TEXT)
    _clear_conversation(event)
    await artifact_matcher.finish(
        _artifact_message(status, format_artifact_selected(status))
    )


@artifact_matcher.handle()
async def handle_artifact(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    arg_text = arg.extract_plain_text().strip()
    if arg_text:
        await _handle_artifact_select(event, arg_text)
        return
    try:
        season = await _active_season_or_raise()
        status = await get_artifact_status(season, event.group_id, event.user_id)
    except SeasonError as e:
        await artifact_matcher.finish(format_season_artifact_error(e, "status"))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询赛季神器失败：{e}")
        await artifact_matcher.finish(_ARTIFACT_ERROR_TEXT)
    if status.unlocked and not status.selected:
        _set_conversation(event, "select")
        await artifact_matcher.finish(format_artifact_conversation_prompt())
    await artifact_matcher.finish(
        _artifact_message(status, format_artifact_status(status))
    )


@switch_artifact_matcher.handle()
async def handle_switch_artifact(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    if arg.extract_plain_text().strip():
        await switch_artifact_matcher.finish(
            "请直接发送：切换神器，根据提示选择目标神器。"
        )
    try:
        season = await _active_season_or_raise()
        status = await get_artifact_status(season, event.group_id, event.user_id)
    except SeasonError as e:
        await switch_artifact_matcher.finish(format_season_artifact_error(e, "switch"))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"切换神器查询失败：{e}")
        await switch_artifact_matcher.finish(_ARTIFACT_ERROR_TEXT)
    if not status.unlocked:
        await switch_artifact_matcher.finish(
            format_season_artifact_error(ArtifactLockedError(), "switch")
        )
    if not status.selected:
        await switch_artifact_matcher.finish(
            format_season_artifact_error(ArtifactNotSelectedError(), "switch")
        )
    _set_conversation(event, "switch")
    await switch_artifact_matcher.finish(format_artifact_switch_prompt(status))


@enhance_artifact_matcher.handle()
async def handle_enhance_artifact(event: GroupMessageEvent) -> None:
    try:
        season = await _active_season_or_raise()
        result = await enhance_artifact(season, event.group_id, event.user_id)
    except SeasonError as e:
        await enhance_artifact_matcher.finish(
            format_season_artifact_error(e, "enhance")
        )
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"强化神器失败：{e}")
        await enhance_artifact_matcher.finish(_ARTIFACT_ERROR_TEXT)
    text = format_enhance_artifact_result(result)
    await enhance_artifact_matcher.finish(_artifact_message(result.artifact, text))


@breakthrough_artifact_matcher.handle()
async def handle_breakthrough_artifact(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    if arg.extract_plain_text().strip():
        await breakthrough_artifact_matcher.finish("请直接发送：突破神器")
    try:
        season = await _active_season_or_raise()
        result = await breakthrough_artifact(season, event.group_id, event.user_id)
    except SeasonError as e:
        await breakthrough_artifact_matcher.finish(
            format_season_artifact_error(e, "breakthrough")
        )
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"突破神器失败：{e}")
        await breakthrough_artifact_matcher.finish(_ARTIFACT_ERROR_TEXT)
    text = format_breakthrough_artifact_result(result)
    await breakthrough_artifact_matcher.finish(_artifact_message(result.artifact, text))


@reroll_artifact_matcher.handle()
async def handle_reroll_artifact_affix(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    slot = parse_artifact_affix_slot(arg.extract_plain_text())
    if slot is None:
        await reroll_artifact_matcher.finish(_REROLL_USAGE_TEXT)
    try:
        season = await _active_season_or_raise()
        status = await reroll_artifact_affix(
            season, event.group_id, event.user_id, slot
        )
    except SeasonError as e:
        await reroll_artifact_matcher.finish(format_season_artifact_error(e, "reroll"))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"洗练神器词条失败：{e}")
        await reroll_artifact_matcher.finish(_ARTIFACT_ERROR_TEXT)
    await reroll_artifact_matcher.finish(
        _artifact_message(status, format_reroll_artifact_affix_result(status, slot))
    )


@season_shop_matcher.handle()
async def handle_season_shop(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    if arg.extract_plain_text().strip():
        await season_shop_matcher.finish(_SHOP_USAGE_TEXT)
    try:
        items = await list_inventory(event.user_id, event.group_id)
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询赛季商店失败：{e}")
        await season_shop_matcher.finish(_SHOP_ERROR_TEXT)
    mark_balance = expedition_mark_balance(items)
    await season_shop_matcher.finish(
        format_season_shop_text(mark_balance, season_exchange_catalog())
    )


@season_exchange_matcher.handle()
async def handle_season_exchange(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    target, quantity = parse_season_exchange_args(arg.extract_plain_text())
    if not target or quantity <= 0:
        await season_exchange_matcher.finish(_EXCHANGE_USAGE_TEXT)
    if quantity > SEASON_EXCHANGE_MAX_QUANTITY:
        await season_exchange_matcher.finish("兑换数量需要在 1-999 之间。")
    entry = season_exchange_entry_by_target(target)
    if entry is None:
        await season_exchange_matcher.finish(_EXCHANGE_UNKNOWN_TEXT)
    try:
        result = await exchange_season_item(
            event.group_id, event.user_id, entry, quantity
        )
    except (SeasonError, ShopError) as e:
        await season_exchange_matcher.finish(
            format_season_shop_error(e, entry, quantity, entry.cost_marks * quantity)
        )
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"赛季兑换失败：{e}")
        await season_exchange_matcher.finish(_SHOP_ERROR_TEXT)
    await season_exchange_matcher.finish(
        format_season_exchange_success(entry, quantity, result)
    )


async def _reject_conversation(
    event: GroupMessageEvent, pending: _PendingConversation, message: str
) -> None:
    _conversations[_conversation_key(event)] = _PendingConversation(
        action=pending.action,
        expires_at=time.monotonic() + _CONVERSATION_TTL_SECONDS,
    )
    await conversation_matcher.finish(message)


async def _handle_select_answer(
    event: GroupMessageEvent, pending: _PendingConversation, text: str
) -> None:
    try:
        season = await _active_season_or_raise()
        status = await select_artifact(season, event.group_id, event.user_id, text)
    except SeasonError as e:
        if isinstance(e, ArtifactInvalidTypeError):
            await _reject_conversation(event, pending, _SELECT_REJECT_MESSAGE)
            return
        _clear_conversation(event)
        await conversation_matcher.finish(format_season_artifact_error(e, "select"))
        return
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"选择赛季神器失败：{e}")
        _clear_conversation(event)
        await conversation_matcher.finish(_ARTIFACT_ERROR_TEXT)
        return
    _clear_conversation(event)
    await conversation_matcher.finish(
        _artifact_message(status, format_artifact_selected(status))
    )


async def _handle_switch_answer(
    event: GroupMessageEvent, pending: _PendingConversation, text: str
) -> None:
    if artifact_definition_by_text(text) is None:
        await _reject_conversation(event, pending, _SWITCH_REJECT_MESSAGE)
        return
    try:
        season = await _active_season_or_raise()
        status = await switch_artifact(season, event.group_id, event.user_id, text)
    except SeasonError as e:
        if isinstance(e, ArtifactInvalidTypeError):
            await _reject_conversation(event, pending, _SWITCH_REJECT_MESSAGE)
            return
        _clear_conversation(event)
        await conversation_matcher.finish(format_season_artifact_error(e, "switch"))
        return
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"切换神器失败：{e}")
        _clear_conversation(event)
        await conversation_matcher.finish(_ARTIFACT_ERROR_TEXT)
        return
    _clear_conversation(event)
    await conversation_matcher.finish(
        _artifact_message(status, format_artifact_switched(status))
    )


@conversation_matcher.handle()
async def handle_artifact_conversation(event: GroupMessageEvent) -> None:
    key = _conversation_key(event)
    pending = _conversations.get(key)
    if pending is None:
        return
    if time.monotonic() > pending.expires_at:
        _conversations.pop(key, None)
        await conversation_matcher.finish(_TIMEOUT_MESSAGE)
    text = event.get_plaintext().strip()
    if text in _CANCEL_WORDS:
        _conversations.pop(key, None)
        cancel_message = (
            _SWITCH_CANCEL_MESSAGE
            if pending.action == "switch"
            else _SELECT_CANCEL_MESSAGE
        )
        await conversation_matcher.finish(cancel_message)
    if pending.action == "select":
        await _handle_select_answer(event, pending, text)
    else:
        await _handle_switch_answer(event, pending, text)
