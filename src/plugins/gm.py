from __future__ import annotations

import re
from collections.abc import Mapping

from nonebot import on_command
from nonebot.adapters.onebot.v11 import (
    Bot,
    Event,
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)
from nonebot.log import logger
from nonebot.params import CommandArg

from isekai import pet
from isekai.economy import (
    INT64_MAX,
    GoodsNotFoundError,
    InvalidQuantityError,
    ItemNotFoundError,
    QuantityTooLargeError,
)
from isekai.gm import (
    GM_SOURCE,
    GMUnavailableError,
    InvalidCoinAmountError,
    add_item_allow_unregistered,
    adjust_gold,
    consume_item,
)
from isekai.season import (
    InvalidSeasonError,
    ResetSeasonRequest,
    SeasonAlreadyActiveError,
    SeasonAlreadyExistsError,
    SeasonUnavailableError,
    format_reset_season_result,
)
from isekai.season_reset import reset_season, reset_to_next_season
from isekai.settings import admin_user_ids

_INT64_MIN = -(2**63)
_INT_RE = re.compile(r"^[+-]?[0-9]+$")

_GOLD_USAGE = "请发送：GM赠送星尘 @成员 [星尘变动数量，可为负数]"
_GOLD_UNAVAILABLE = "GM星尘系统暂不可用。"
_GOLD_ZERO = "星尘变动数量不能为 0。"
_GOLD_FAILED = "GM调整星尘失败，请稍后再试。"
_GRANT_ITEM_USAGE = "请发送：GM赠送道具 @成员 [道具名] [数量]"
_RECYCLE_ITEM_USAGE = "请发送：GM回收道具 @成员 [道具名] [数量]"
_ITEM_UNAVAILABLE = "GM道具系统暂不可用。"
_ITEM_QUANTITY_INVALID = "道具数量必须是 1-999。"
_GRANT_ITEM_GOODS_NOT_FOUND = "没有找到这个道具。"
_RECYCLE_ITEM_NOT_FOUND = "没有找到这个道具或数量不足。"
_GRANT_ITEM_FAILED = "GM赠送道具失败，请稍后再试。"
_RECYCLE_ITEM_FAILED = "GM回收道具失败，请稍后再试。"
_RESET_SEASON_USAGE = "请发送：GM重置赛季 或 GM重置赛季 [赛季ID] [赛季名称]"
_RESET_SEASON_UNAVAILABLE = "赛季系统暂不可用。"
_RESET_SEASON_INVALID = "赛季参数不正确，请发送：GM重置赛季 [赛季ID] [赛季名称]"
_RESET_SEASON_ACTIVE = "目标赛季已经是当前赛季。"
_RESET_SEASON_EXISTS = "目标赛季ID已存在，请换一个新的赛季ID，避免继承旧进度。"
_RESET_SEASON_FAILED = "GM重置赛季失败，请稍后再试。"
_TEST_PET_GROUP_ONLY = "请在群内使用GM获取测试宠物。"
_TEST_PET_ACTIVE = "当前有出场宠物，请先封印后再获取测试宠物。"
_TEST_PET_UNAVAILABLE = "GM测试宠物系统暂不可用。"
_TEST_PET_FAILED = "GM获取测试宠物失败，请稍后再试。"

grant_gold_matcher = on_command("GM赠送星尘", aliases={"GM赠送金币"})
grant_item_matcher = on_command("GM赠送道具")
recycle_item_matcher = on_command("GM回收道具")
test_pet_matcher = on_command("GM获取测试宠物")
reset_season_matcher = on_command("GM重置赛季")


def is_admin(event: Event) -> bool:
    user_id = getattr(event, "user_id", 0)
    return isinstance(user_id, int) and user_id in admin_user_ids()


def first_at_target(message: Message) -> int | None:
    for segment in message:
        if segment.type != "at":
            continue
        qq = str(segment.data.get("qq", "")).strip()
        if qq.isdigit() and int(qq) > 0:
            return int(qq)
    return None


async def fetch_member_display_name(bot: Bot, group_id: int, qq_id: int) -> str:
    if group_id <= 0:
        return str(qq_id)
    try:
        info = await bot.get_group_member_info(group_id=group_id, user_id=qq_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"获取群 {group_id} 成员 {qq_id} 昵称失败：{e}")
        return str(qq_id)
    if isinstance(info, Mapping):
        card = str(info.get("card") or "").strip()
        nickname = str(info.get("nickname") or "").strip()
        return card or nickname or str(qq_id)
    return str(qq_id)


def _parse_int64(text: str) -> int | None:
    if not _INT_RE.match(text):
        return None
    value = int(text, 10)
    if value < _INT64_MIN or value > INT64_MAX:
        return None
    return value


def parse_nonzero_int64(text: str) -> int | None:
    fields = text.strip().split()
    if len(fields) != 1:
        return None
    value = _parse_int64(fields[0])
    if value is None or value == 0:
        return None
    return value


def parse_grant_item_args(text: str) -> tuple[str, int, bool]:
    fields = text.strip().split()
    if len(fields) < 2:  # noqa: PLR2004
        return "", 0, False
    quantity = _parse_int64(fields[-1])
    if quantity is None or quantity <= 0:
        return "", 0, False
    item_name = " ".join(fields[:-1]).strip()
    if not item_name:
        return "", 0, False
    return item_name, quantity, True


def parse_reset_season_args(
    text: str,
) -> tuple[ResetSeasonRequest | None, bool, bool]:
    fields = text.strip().split()
    if not fields:
        return None, False, True
    season_id = fields[0].strip()
    if not season_id:
        return None, False, False
    request = ResetSeasonRequest(
        new_season_id=season_id,
        new_season_name=" ".join(fields[1:]).strip(),
    )
    return request, True, True


def _event_group_id(event: Event) -> int:
    if isinstance(event, GroupMessageEvent):
        return event.group_id
    return 0


def _event_target(message: Message, event: Event) -> int | None:
    if not isinstance(event, GroupMessageEvent):
        return None
    return first_at_target(message)


@grant_gold_matcher.handle()
async def handle_grant_gold(
    bot: Bot, event: Event, arg: Message = CommandArg()
) -> None:
    if not is_admin(event):
        return
    target_qq_id = _event_target(arg, event)
    amount = parse_nonzero_int64(arg.extract_plain_text())
    if target_qq_id is None or amount is None:
        await grant_gold_matcher.finish(_GOLD_USAGE)
    group_id = _event_group_id(event)
    try:
        result = await adjust_gold(target_qq_id, group_id, amount, source=GM_SOURCE)
    except GMUnavailableError:
        await grant_gold_matcher.finish(_GOLD_UNAVAILABLE)
    except InvalidCoinAmountError:
        await grant_gold_matcher.finish(_GOLD_ZERO)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"GM调整星尘失败：{e}")
        await grant_gold_matcher.finish(_GOLD_FAILED)
    target_name = await fetch_member_display_name(bot, group_id, target_qq_id)
    if amount > 0:
        await grant_gold_matcher.finish(
            f"GM调整星尘成功：已给 {target_name} 增加{amount}星尘，"
            f"当前星尘：{result.balance_after}。"
        )
    await grant_gold_matcher.finish(
        f"GM调整星尘成功：已给 {target_name} 扣除{-amount}星尘，"
        f"当前星尘：{result.balance_after}。"
    )


@grant_item_matcher.handle()
async def handle_grant_item(
    bot: Bot, event: Event, arg: Message = CommandArg()
) -> None:
    if not is_admin(event):
        return
    target_qq_id = _event_target(arg, event)
    item_name, quantity, ok = parse_grant_item_args(arg.extract_plain_text())
    if target_qq_id is None or not ok:
        await grant_item_matcher.finish(_GRANT_ITEM_USAGE)
    group_id = _event_group_id(event)
    try:
        result = await add_item_allow_unregistered(
            target_qq_id,
            group_id,
            item_name,
            quantity,
            source=GM_SOURCE,
        )
    except GMUnavailableError:
        await grant_item_matcher.finish(_ITEM_UNAVAILABLE)
    except GoodsNotFoundError:
        await grant_item_matcher.finish(_GRANT_ITEM_GOODS_NOT_FOUND)
    except (InvalidQuantityError, QuantityTooLargeError):
        await grant_item_matcher.finish(_ITEM_QUANTITY_INVALID)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"GM赠送道具失败：{e}")
        await grant_item_matcher.finish(_GRANT_ITEM_FAILED)
    target_name = await fetch_member_display_name(bot, group_id, target_qq_id)
    await grant_item_matcher.finish(
        f"GM赠送道具成功：已给 {target_name} 赠送{result.goods_name} "
        f"×{quantity}，当前数量：{result.quantity_after}。"
    )


@recycle_item_matcher.handle()
async def handle_recycle_item(
    bot: Bot, event: Event, arg: Message = CommandArg()
) -> None:
    if not is_admin(event):
        return
    target_qq_id = _event_target(arg, event)
    item_name, quantity, ok = parse_grant_item_args(arg.extract_plain_text())
    if target_qq_id is None or not ok:
        await recycle_item_matcher.finish(_RECYCLE_ITEM_USAGE)
    group_id = _event_group_id(event)
    try:
        result = await consume_item(
            target_qq_id,
            group_id,
            item_name,
            quantity,
            source=GM_SOURCE,
        )
    except GMUnavailableError:
        await recycle_item_matcher.finish(_ITEM_UNAVAILABLE)
    except (GoodsNotFoundError, ItemNotFoundError):
        await recycle_item_matcher.finish(_RECYCLE_ITEM_NOT_FOUND)
    except (InvalidQuantityError, QuantityTooLargeError):
        await recycle_item_matcher.finish(_ITEM_QUANTITY_INVALID)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"GM回收道具失败：{e}")
        await recycle_item_matcher.finish(_RECYCLE_ITEM_FAILED)
    target_name = await fetch_member_display_name(bot, group_id, target_qq_id)
    await recycle_item_matcher.finish(
        f"GM回收道具成功：已从 {target_name} 回收{result.goods_name} "
        f"×{quantity}，当前数量：{result.quantity_after}。"
    )


@test_pet_matcher.handle()
async def handle_get_test_pet(event: Event) -> None:
    if not is_admin(event):
        return
    if not isinstance(event, GroupMessageEvent):
        await test_pet_matcher.finish(_TEST_PET_GROUP_ONLY)
    try:
        view = await pet.add_test_pet(event.group_id, event.user_id)
    except pet.ActivePetExistsError:
        await test_pet_matcher.finish(_TEST_PET_ACTIVE)
    except pet.PetUnavailableError:
        await test_pet_matcher.finish(_TEST_PET_UNAVAILABLE)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"GM获取测试宠物失败：{e}")
        await test_pet_matcher.finish(_TEST_PET_FAILED)
    await test_pet_matcher.finish(
        f"GM获取测试宠物成功：{view.stage.name}，"
        f"生命{view.pet.current_hp}/{view.stage.base_hp}，"
        f"普通攻击{view.stage.base_attack}。"
    )


@reset_season_matcher.handle()
async def handle_reset_season(event: Event, arg: Message = CommandArg()) -> None:
    if not isinstance(event, PrivateMessageEvent) or not is_admin(event):
        return
    request, explicit, ok = parse_reset_season_args(arg.extract_plain_text())
    if not ok or (explicit and request is None):
        await reset_season_matcher.finish(_RESET_SEASON_USAGE)
    try:
        if explicit and request is not None:
            result = await reset_season(request)
        else:
            result = await reset_to_next_season()
    except SeasonUnavailableError:
        await reset_season_matcher.finish(_RESET_SEASON_UNAVAILABLE)
    except InvalidSeasonError:
        await reset_season_matcher.finish(_RESET_SEASON_INVALID)
    except SeasonAlreadyActiveError:
        await reset_season_matcher.finish(_RESET_SEASON_ACTIVE)
    except SeasonAlreadyExistsError:
        await reset_season_matcher.finish(_RESET_SEASON_EXISTS)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"GM重置赛季失败：{e}")
        await reset_season_matcher.finish(_RESET_SEASON_FAILED)
    await reset_season_matcher.finish(format_reset_season_result(result))
