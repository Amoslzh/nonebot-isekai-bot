from __future__ import annotations

import asyncpg
from nonebot import get_bot, on_command
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.log import logger
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata

from isekai import isekai_tree as tree
from isekai.economy import ShopError
from isekai.pet import PetError

__plugin_meta__ = PluginMetadata(
    name="异界之树",
    description="宠物照看、经验果实成长、收获和偷果玩法",
    usage=(
        "异界之树指令：\n"
        "    异界之树\n"
        "    异界之树 @成员\n"
        "    照看异界之树\n"
        "    召回照看宠物\n"
        "    撒下精华 [结果位序号]\n"
        "    一键撒下精华\n"
        "    收获果实 [结果位序号]\n"
        "    偷果 @成员 [结果位序号]"
    ),
)

_TREE_DB_ERROR = "异界之树操作失败，请稍后再试。"

tree_matcher = on_command("异界之树")
start_caretaking_matcher = on_command("照看异界之树")
recall_caretaking_matcher = on_command("召回照看宠物")
plant_matcher = on_command("撒下精华")
plant_all_matcher = on_command("一键撒下精华")
harvest_matcher = on_command("收获果实")
steal_matcher = on_command("偷果")


def parse_optional_index(text: str) -> int:
    for field in text.strip().split():
        cleaned = field.strip("()（）#号位")
        try:
            value = int(cleaned, 10)
        except ValueError:
            continue
        if value > 0:
            return value
    return 0


def first_at_target(event: GroupMessageEvent) -> int:
    for segment in event.get_message():
        if segment.type != "at":
            continue
        qq = str(segment.data.get("qq", "")).strip()
        if not qq or qq == "all":
            continue
        try:
            value = int(qq, 10)
        except ValueError:
            continue
        if value > 0:
            return value
    return 0


def sender_display_name(event: GroupMessageEvent) -> str:
    card = (event.sender.card or "").strip()
    if card:
        return card
    nickname = (event.sender.nickname or "").strip()
    if nickname:
        return nickname
    return str(event.user_id)


async def resolve_member_display_name(
    event: GroupMessageEvent, group_id: int, qq_id: int
) -> str:
    try:
        bot = get_bot(event.self_id)
        info = await bot.get_group_member_info(group_id=group_id, user_id=qq_id)
        card = str(info.get("card") or "").strip()
        if card:
            return card
        nickname = str(info.get("nickname") or "").strip()
        if nickname:
            return nickname
    except Exception:  # noqa: BLE001
        logger.debug(f"读取群成员昵称失败：{qq_id}")
    return str(qq_id)


@tree_matcher.handle()
async def handle_tree(event: GroupMessageEvent) -> None:
    target_qq_id = first_at_target(event)
    if target_qq_id <= 0:
        target_qq_id = event.user_id
        title = sender_display_name(event) + " 的异界之树"
    else:
        title = (
            await resolve_member_display_name(event, event.group_id, target_qq_id)
            + " 的异界之树"
        )
    try:
        view = await tree.view_tree(event.group_id, target_qq_id)
    except (tree.IsekaiTreeError, PetError) as e:
        await tree_matcher.finish(tree.reply_tree_error(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询异界之树失败：{e}")
        await tree_matcher.finish(_TREE_DB_ERROR)
    text = tree.format_tree_text(title, view)
    try:
        image = tree.render_tree_image(view, title)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"异界之树图片生成失败：{e}")
        await tree_matcher.finish(text)
    await tree_matcher.finish(
        Message(
            [
                MessageSegment.image(image),
                MessageSegment.text("\n" + text),
            ]
        )
    )


@start_caretaking_matcher.handle()
async def handle_start_caretaking(event: GroupMessageEvent) -> None:
    try:
        view = await tree.start_caretaking(event.group_id, event.user_id)
    except (tree.IsekaiTreeError, PetError) as e:
        await start_caretaking_matcher.finish(tree.reply_tree_error(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"照看异界之树失败：{e}")
        await start_caretaking_matcher.finish(_TREE_DB_ERROR)
    await start_caretaking_matcher.finish(
        f"{view.stage.name} 开始照看异界之树。照看期间不会作为出场宠物参与战斗。"
    )


@recall_caretaking_matcher.handle()
async def handle_recall_caretaking(event: GroupMessageEvent) -> None:
    try:
        view = await tree.recall_caretaking(event.group_id, event.user_id)
    except (tree.IsekaiTreeError, PetError) as e:
        await recall_caretaking_matcher.finish(tree.reply_tree_error(e, recall=True))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"召回照看宠物失败：{e}")
        await recall_caretaking_matcher.finish(_TREE_DB_ERROR)
    if view is not None and not view.pet.active and not view.pet.caretaking:
        await recall_caretaking_matcher.finish(
            f"已召回照看宠物：{view.stage.name}，已放入封印。"
        )
    await recall_caretaking_matcher.finish(f"已召回照看宠物：{view.stage.name}。")


@plant_matcher.handle()
async def handle_plant(event: GroupMessageEvent, arg: Message = CommandArg()) -> None:
    index = parse_optional_index(arg.extract_plain_text())
    try:
        result = await tree.plant(event.group_id, event.user_id, index)
    except ShopError as e:
        await plant_matcher.finish(tree.reply_tree_error(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"撒下精华失败：{e}")
        await plant_matcher.finish(_TREE_DB_ERROR)
    await plant_matcher.finish(
        f"已在 {result.slot_index} 号结果位撒下异界精华，果实将在照看下成长。"
    )


@plant_all_matcher.handle()
async def handle_plant_all(event: GroupMessageEvent) -> None:
    try:
        result = await tree.plant_all(event.group_id, event.user_id)
    except ShopError as e:
        await plant_all_matcher.finish(tree.reply_tree_error(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"一键撒下精华失败：{e}")
        await plant_all_matcher.finish(_TREE_DB_ERROR)
    if result is None or not result.slots:
        await plant_all_matcher.finish("当前没有空结果位可以撒下精华。")
    slots_text = "、".join(str(index) for index in result.slots)
    await plant_all_matcher.finish(
        f"已向 {result.amount} 个空结果位撒下异界精华：{slots_text} 号结果位，"
        "果实将在照看下成长。"
    )


@harvest_matcher.handle()
async def handle_harvest(event: GroupMessageEvent, arg: Message = CommandArg()) -> None:
    index = parse_optional_index(arg.extract_plain_text())
    try:
        result = await tree.harvest(event.group_id, event.user_id, index)
    except ShopError as e:
        await harvest_matcher.finish(tree.reply_tree_error(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"收获果实失败：{e}")
        await harvest_matcher.finish(_TREE_DB_ERROR)
    if index > 0:
        await harvest_matcher.finish(
            f"收获成功：{index} 号结果位获得经验果实 x{result.amount}，"
            "已放入道具。"
            f"该宠物今日还可收获 {result.pet_harvests_remaining} 次，"
            f"今日总收获果实次数还剩 {result.total_harvests_remaining} 次。"
        )
    await harvest_matcher.finish(
        f"收获成功：共获得经验果实 x{result.amount}，已放入道具。"
        f"该宠物今日还可收获 {result.pet_harvests_remaining} 次，"
        f"今日总收获果实次数还剩 {result.total_harvests_remaining} 次。"
    )


@steal_matcher.handle()
async def handle_steal(event: GroupMessageEvent, arg: Message = CommandArg()) -> None:
    target_qq_id = first_at_target(event)
    if target_qq_id <= 0:
        await steal_matcher.finish("请发送：偷果 @成员 [结果位序号]")
    index = parse_optional_index(arg.extract_plain_text())
    if index <= 0:
        index = 1
    try:
        result = await tree.steal(event.group_id, event.user_id, target_qq_id, index)
    except tree.TreeNoCaretakerError:
        await steal_matcher.finish("对方异界之树当前没有照看宠物，不能偷果。")
    except ShopError as e:
        await steal_matcher.finish(tree.reply_tree_error(e, steal=True))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"偷果失败：{e}")
        await steal_matcher.finish(_TREE_DB_ERROR)
    actor = await resolve_member_display_name(event, event.group_id, event.user_id)
    target = await resolve_member_display_name(event, event.group_id, target_qq_id)
    if result.attack_triggered and not result.stolen:
        await steal_matcher.finish(
            f"{actor} 偷果时被 {target} 的{result.caretaker_pet_name}发现，"
            f"受到 {result.attack_damage} 点伤害，偷果失败。"
        )
    if result.attack_triggered:
        await steal_matcher.finish(
            f"{actor} 偷走了 {target} 的经验果实 x1，"
            f"但被{result.caretaker_pet_name}发现，"
            f"受到 {result.attack_damage} 点伤害。"
            f"该结果位剩余 {result.remaining} 个。"
        )
    await steal_matcher.finish(
        f"{actor} 偷走了 {target} 的经验果实 x1。该结果位剩余 {result.remaining} 个。"
    )
