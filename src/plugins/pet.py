from __future__ import annotations

from typing import TYPE_CHECKING

import asyncpg
from nonebot import on_command
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.log import logger
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata

from isekai import pet, pet_codex, pet_items, pet_progression
from isekai.economy import ItemNotFoundError, ShopError
from isekai.item_effects import use_item
from isekai.pet import PetError

if TYPE_CHECKING:
    from nonebot.matcher import Matcher

__plugin_meta__ = PluginMetadata(
    name="宠物",
    description="宠物召唤、封印、放逐、收养、展示、进阶与图鉴",
    usage=(
        "我的宠物\n"
        "宠物图鉴 ?[页码]\n"
        "技能图鉴\n"
        "觉醒图鉴\n"
        "我的觉醒\n"
        "我的祝福\n"
        "我的封印\n"
        "召唤宠物 [封印序号]\n"
        "封印宠物\n"
        "放逐宠物\n"
        "放逐之地\n"
        "收养宠物 [放逐之地序号]\n"
        "移形换影[封印序号] ?[装备方案序号]\n"
        "宠物技能：断魂击、低语诅咒、投石、千鸟、多重影分身、螺旋丸、豪火球之术\n"
        "觉醒技能：幽冥爆斩、灾厄降临、钢岩束缚、麒麟、螺旋丸手里剑、神威"
    ),
)

pet_items.register_pet_item_effects()

my_pet_matcher = on_command("我的宠物")
pet_codex_matcher = on_command("宠物图鉴")
skill_codex_matcher = on_command("技能图鉴")
awakening_codex_matcher = on_command("觉醒图鉴")
my_awakening_matcher = on_command("我的觉醒")
my_blessing_matcher = on_command("我的祝福")
my_seals_matcher = on_command("我的封印")
summon_pet_matcher = on_command("召唤宠物")
seal_pet_matcher = on_command("封印宠物")
exile_pet_matcher = on_command("放逐宠物")
exile_land_matcher = on_command("放逐之地")
adopt_pet_matcher = on_command("收养宠物")
shadow_shift_matcher = on_command("移形换影")

_PET_DB_ERROR = "宠物系统出错了，请稍后再试。"


@my_pet_matcher.handle()
async def handle_my_pet(event: GroupMessageEvent) -> None:
    try:
        view = await pet.active_pet(event.group_id, event.user_id)
    except PetError as e:
        await my_pet_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询出场宠物失败：{e}")
        await my_pet_matcher.finish(_PET_DB_ERROR)
    if view is None:
        await my_pet_matcher.finish(pet.MY_PET_EMPTY_TEXT)
    text = pet.format_active_pet(view)
    image = pet.active_pet_image_bytes(view)
    if image is None:
        await my_pet_matcher.finish(text)
    await my_pet_matcher.finish(
        Message(
            [
                MessageSegment.image(image),
                MessageSegment.text("\n" + text),
            ]
        )
    )


@pet_codex_matcher.handle()
async def handle_pet_codex(arg: Message = CommandArg()) -> None:
    page = pet.parse_seal_index(arg.extract_plain_text()) or 1
    try:
        image = pet_codex.render_pet_codex_page(page)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"宠物图鉴生成失败：{e}")
        await pet_codex_matcher.finish("宠物图鉴生成失败，请稍后再试。")
    await pet_codex_matcher.finish(Message(MessageSegment.image(image)))


@skill_codex_matcher.handle()
async def handle_skill_codex() -> None:
    try:
        image = pet_codex.render_skill_codex()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"技能图鉴生成失败：{e}")
        await skill_codex_matcher.finish("技能图鉴生成失败，请稍后再试。")
    await skill_codex_matcher.finish(Message(MessageSegment.image(image)))


@awakening_codex_matcher.handle()
async def handle_awakening_codex() -> None:
    try:
        image = pet_codex.render_awakening_codex()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"觉醒图鉴生成失败：{e}")
        await awakening_codex_matcher.finish("觉醒图鉴生成失败，请稍后再试。")
    await awakening_codex_matcher.finish(Message(MessageSegment.image(image)))


@my_awakening_matcher.handle()
async def handle_my_awakenings(event: GroupMessageEvent) -> None:
    try:
        views = await pet_progression.get_awakenings(event.group_id, event.user_id)
    except PetError as e:
        await my_awakening_matcher.finish(pet.pet_command_error_text(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询我的觉醒失败：{e}")
        await my_awakening_matcher.finish(_PET_DB_ERROR)
    await my_awakening_matcher.finish(pet_progression.format_my_awakenings(views))


@my_blessing_matcher.handle()
async def handle_my_blessings(event: GroupMessageEvent) -> None:
    try:
        counts = await pet_progression.get_blessing_counts(
            event.group_id, event.user_id
        )
    except PetError as e:
        await my_blessing_matcher.finish(pet.pet_command_error_text(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询我的祝福失败：{e}")
        await my_blessing_matcher.finish(_PET_DB_ERROR)
    await my_blessing_matcher.finish(pet_progression.format_my_blessings(counts))


@my_seals_matcher.handle()
async def handle_my_seals(event: GroupMessageEvent) -> None:
    try:
        sealed = await pet.sealed_pets(event.group_id, event.user_id)
        capacity = await pet.seal_capacity(event.group_id, event.user_id)
    except PetError as e:
        await my_seals_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询封印宠物失败：{e}")
        await my_seals_matcher.finish(_PET_DB_ERROR)
    await my_seals_matcher.finish(pet.format_my_seals(sealed, capacity))


@summon_pet_matcher.handle()
async def handle_summon_pet(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    index = pet.parse_seal_index(arg.extract_plain_text())
    if index <= 0:
        await summon_pet_matcher.finish("请发送：召唤宠物 [封印序号]")
    try:
        view = await pet.activate_sealed_pet(event.group_id, event.user_id, index)
    except PetError as e:
        await summon_pet_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"召唤宠物失败：{e}")
        await summon_pet_matcher.finish(_PET_DB_ERROR)
    await summon_pet_matcher.finish(f"{view.stage.name} 已出场。")


@seal_pet_matcher.handle()
async def handle_seal_pet(event: GroupMessageEvent) -> None:
    try:
        view = await pet.seal_active_pet(event.group_id, event.user_id)
    except PetError as e:
        await seal_pet_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"封印宠物失败：{e}")
        await seal_pet_matcher.finish(_PET_DB_ERROR)
    await seal_pet_matcher.finish(f"已封印 {view.stage.name}。")


@exile_pet_matcher.handle()
async def handle_exile_pet(event: GroupMessageEvent) -> None:
    try:
        view = await pet.exile_active_pet(event.group_id, event.user_id)
    except PetError as e:
        await exile_pet_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"放逐宠物失败：{e}")
        await exile_pet_matcher.finish(_PET_DB_ERROR)
    await exile_pet_matcher.finish(f"已将 {view.stage.name} 放逐到放逐之地。")


@exile_land_matcher.handle()
async def handle_exile_land(event: GroupMessageEvent) -> None:
    try:
        exiled = await pet.exiled_pets(event.group_id)
    except PetError as e:
        await exile_land_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询放逐之地失败：{e}")
        await exile_land_matcher.finish(_PET_DB_ERROR)
    await exile_land_matcher.finish(pet.format_exile_land(exiled))


@adopt_pet_matcher.handle()
async def handle_adopt_pet(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    index = pet.parse_seal_index(arg.extract_plain_text())
    if index <= 0:
        await adopt_pet_matcher.finish("请发送：收养宠物 [放逐之地序号]")
    try:
        view = await pet.adopt_exiled_pet(event.group_id, event.user_id, index)
    except pet.PetNotFoundError:
        await adopt_pet_matcher.finish("没有这个放逐之地序号。")
    except PetError as e:
        await adopt_pet_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"收养宠物失败：{e}")
        await adopt_pet_matcher.finish(_PET_DB_ERROR)
    await adopt_pet_matcher.finish(
        f"已收养 {view.stage.name}，经验损失40%，当前经验{pet.clamp_xp(view.pet.xp)}。"
    )


def _build_skill_matcher(command: str) -> type[Matcher]:
    matcher = on_command(command)

    @matcher.handle()
    async def _handle_skill(event: GroupMessageEvent) -> None:
        try:
            await pet.use_skill(event.group_id, event.user_id, command)
        except PetError as e:
            await matcher.finish(str(e))
        except (asyncpg.PostgresError, OSError) as e:
            logger.warning(f"使用宠物技能 {command} 失败：{e}")
            await matcher.finish(_PET_DB_ERROR)
        await matcher.finish(pet.NO_ACTIVE_BATTLE_TEXT)

    return matcher


skill_matchers = {
    command: _build_skill_matcher(command) for command in pet.skill_commands()
}


def _build_awakening_skill_matcher(command: str) -> type[Matcher]:
    matcher = on_command(command)

    @matcher.handle()
    async def _handle_awakening_skill() -> None:
        await matcher.finish(pet.NO_ACTIVE_BATTLE_TEXT)

    return matcher


awakening_skill_matchers = {
    command: _build_awakening_skill_matcher(command)
    for command in pet_progression.awakening_skill_commands()
}


@shadow_shift_matcher.handle()
async def handle_shadow_shift(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    raw = arg.extract_plain_text()
    parsed = pet_progression.parse_shadow_shift_text(raw)
    if parsed is None:
        await shadow_shift_matcher.finish(pet_progression.SHADOW_SHIFT_USAGE_PROMPT)
    try:
        result = await use_item(
            event.user_id,
            event.group_id,
            pet_items.SHADOW_SHIFT_GOODS_UUID,
            1,
            parsed.canonical,
        )
    except ItemNotFoundError:
        await shadow_shift_matcher.finish("移形换影不足。")
    except pet.UseConditionNotMetError:
        await shadow_shift_matcher.finish(pet_progression.SHADOW_SHIFT_USAGE_PROMPT)
    except (
        pet.InvalidPresetNameError,
        pet.PresetNotFoundError,
        pet.PresetUnavailableError,
    ) as e:
        await shadow_shift_matcher.finish(str(e))
    except PetError as e:
        await shadow_shift_matcher.finish(pet.pet_command_error_text(e))
    except ShopError as e:
        await shadow_shift_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"使用移形换影失败：{e}")
        await shadow_shift_matcher.finish(_PET_DB_ERROR)
    await shadow_shift_matcher.finish(result.message)
