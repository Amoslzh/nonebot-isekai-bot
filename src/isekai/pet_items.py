from __future__ import annotations

import random

from isekai import pet, season
from isekai import pet_progression as prog
from isekai.economy import INT64_MAX, ShopError, grant_item_tx
from isekai.item_effects import UseContext, register_item_effect

SUMMON_CIRCLE_GOODS_UUID = "isekai-summon-circle"
SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID = "isekai-shippuden-sasuke-summon-circle"
SHIPPUDEN_NARUTO_SUMMON_CIRCLE_GOODS_UUID = "isekai-shippuden-naruto-summon-circle"
SHIPPUDEN_OBITO_SUMMON_CIRCLE_GOODS_UUID = "isekai-shippuden-obito-summon-circle"
HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID = "isekai-hokage-random-summon-circle"
HOKAGE_RANDOM_SUMMON_CIRCLE_SOURCE = "ISEKAI_HOKAGE_RANDOM_SUMMON_CIRCLE"
SEAL_CAPSULE_GOODS_UUID = "isekai-seal-capsule"
REBIRTH_STONE_GOODS_UUID = "isekai-rebirth-stone"
AWAKENING_STONE_GOODS_UUID = "isekai-awakening-stone"
AWAKENING_POWER_GOODS_UUID = "isekai-awakening-power"
FORGETTING_POTION_GOODS_UUID = "isekai-forgetting-potion"
DOUBLE_XP_CARD_2_GOODS_UUID = "isekai-double-xp-card-2"
DOUBLE_XP_CARD_4_GOODS_UUID = "isekai-double-xp-card-4"
SEASON_XP_CARD_10_GOODS_UUID = "isekai-season-xp-card-10"
SHADOW_SHIFT_GOODS_UUID = "isekai-shadow-shift"
EXPERIENCE_EMPTY_CAPSULE_GOODS_UUID = "isekai-experience-empty-capsule"
EXPERIENCE_CAPSULE_GOODS_UUID = "isekai-experience-capsule"
TREE_EXPERIENCE_FRUIT_GOODS_UUID = "isekai-tree-experience-fruit"
EXPERIENCE_CAPSULE_XP = 20
SEASON_XP_CARD_XP = 10
EXPERIENCE_FRUIT_MAX_QUANTITY = 99

HOKAGE_RANDOM_SUMMON_CIRCLE_CHOICES: tuple[tuple[str, str], ...] = (
    (
        SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID,
        "疾风传佐助召唤阵",
    ),
    (
        SHIPPUDEN_NARUTO_SUMMON_CIRCLE_GOODS_UUID,
        "疾风传鸣人召唤阵",
    ),
    (
        SHIPPUDEN_OBITO_SUMMON_CIRCLE_GOODS_UUID,
        "疾风传带土召唤阵",
    ),
)


async def use_summon_circle(ctx: UseContext) -> str:
    if await pet.has_active_pet_tx(ctx.conn, ctx.group_id, ctx.qq_id):
        raise pet.ActivePetExistsError
    definition = pet.random_summon_definition()
    stage, _ = pet.stage_for_xp(definition, 0)
    await pet.add_active_pet_tx(
        ctx.conn,
        ctx.group_id,
        ctx.qq_id,
        definition.key,
        definition.rarity,
        stage.base_hp,
    )
    return f"召唤阵亮起，{definition.rarity}级宠物 {stage.name} 已出场！"


async def _use_specific_summon_circle(ctx: UseContext, pet_key: str) -> str:
    if await pet.has_active_pet_tx(ctx.conn, ctx.group_id, ctx.qq_id):
        raise pet.ActivePetExistsError
    definition = pet.definition_for_key(pet_key)
    if definition is None:
        raise pet.DefinitionNotFoundError
    stage, _ = pet.stage_for_xp(definition, 0)
    await pet.add_active_pet_tx(
        ctx.conn,
        ctx.group_id,
        ctx.qq_id,
        definition.key,
        definition.rarity,
        stage.base_hp,
    )
    return f"{ctx.goods.name}亮起，{definition.rarity}级宠物 {stage.name} 已出场！"


async def use_sasuke_summon_circle(ctx: UseContext) -> str:
    return await _use_specific_summon_circle(ctx, pet.SHIPPUDEN_SASUKE_PET_KEY)


async def use_naruto_summon_circle(ctx: UseContext) -> str:
    return await _use_specific_summon_circle(ctx, pet.SHIPPUDEN_NARUTO_PET_KEY)


async def use_obito_summon_circle(ctx: UseContext) -> str:
    return await _use_specific_summon_circle(ctx, pet.SHIPPUDEN_OBITO_PET_KEY)


def choose_hokage_random_circle() -> tuple[str, str]:
    if not HOKAGE_RANDOM_SUMMON_CIRCLE_CHOICES:
        raise pet.DefinitionNotFoundError
    return random.choice(HOKAGE_RANDOM_SUMMON_CIRCLE_CHOICES)


async def use_hokage_random_summon_circle(ctx: UseContext) -> str:
    target_uuid, fallback_name = choose_hokage_random_circle()
    goods = await grant_item_tx(
        conn=ctx.conn,
        group_id=ctx.group_id,
        qq_id=ctx.qq_id,
        target=target_uuid,
        quantity=1,
        kind=HOKAGE_RANDOM_SUMMON_CIRCLE_SOURCE,
    )
    name = goods.name.strip() or fallback_name
    return f"{ctx.goods.name}亮起，获得道具：{name} ×1。"


async def use_seal_capsule(ctx: UseContext) -> str:
    capacity = await pet.increase_seal_capacity_tx(ctx.conn, ctx.group_id, ctx.qq_id, 1)
    return f"封印胶囊生效，当前封印位上限：{capacity}。"


async def use_rebirth_stone(ctx: UseContext) -> str:
    result = await prog.rebirth_active_pet_tx(ctx.conn, ctx.group_id, ctx.qq_id)
    return (
        f"{result.pet_name}完成转生，获得{result.blessing_name}："
        f"{result.effect_name} +{prog.format_blessing_percent(result.added_bonus)}。\n"
        f"当前{result.blessing_name}："
        f"+{prog.format_blessing_percent(result.total_bonus)}。\n"
        "当前出场宠物已消失，可以使用召唤阵重新召唤。"
    )


async def use_awakening_stone(ctx: UseContext) -> str:
    result = await prog.awaken_active_pet_tx(ctx.conn, ctx.group_id, ctx.qq_id)
    count = result.awakening_count
    lines = [
        f"{result.pet_name}完成觉醒，获得觉醒技：{result.definition.command}。",
        f"今日可用次数：{count}/{count}。",
    ]
    description = result.definition.description.strip()
    if description:
        lines.append(description)
    if result.pet_consumed:
        blessing = result.blessing
        if blessing is not None:
            lines.append(
                f"额外获得{blessing.blessing_name}：{blessing.effect_name} "
                f"+{prog.format_blessing_percent(blessing.added_bonus)}。"
            )
            lines.append(
                f"当前{blessing.blessing_name}："
                f"+{prog.format_blessing_percent(blessing.total_bonus)}。"
            )
        lines.append(
            "本次觉醒后，当前出场宠物已消失。若想再次觉醒，需要重新获得并培养该宠物。"
        )
    else:
        lines.append(
            "首次觉醒不会消失。后续再次觉醒同种宠物会消失，并提升觉醒技每日使用次数。"
        )
    return "\n".join(lines)


async def use_awakening_power(ctx: UseContext) -> str:
    result = await prog.restore_active_pet_awakening_use_tx(
        ctx.conn, ctx.group_id, ctx.qq_id
    )
    remaining = result.count - result.used_after
    return (
        f"觉醒之力生效，{result.pet_name}的觉醒技使用次数恢复1次，"
        f"今日剩余 {remaining}/{result.count}。"
    )


async def use_forgetting_potion(ctx: UseContext) -> str:
    plan = await prog.reset_season_talents_tx(ctx.conn, ctx.group_id, ctx.qq_id)
    return f"赛季天赋点已重置。\n当前可分配：{plan.available_points} 点。"


async def _use_double_xp_card(ctx: UseContext, uses: int) -> str:
    change = await prog.add_item_effect_tx(
        ctx.conn,
        ctx.group_id,
        ctx.qq_id,
        prog.DOUBLE_MONSTER_PET_XP_EFFECT_KEY,
        uses,
    )
    return (
        f"已使用{ctx.goods.name}，深渊副本和异界裂痕战斗宠物经验双倍剩余 "
        f"{change.after} 次。"
    )


async def use_double_xp_card_2(ctx: UseContext) -> str:
    return await _use_double_xp_card(ctx, 2)


async def use_double_xp_card_4(ctx: UseContext) -> str:
    return await _use_double_xp_card(ctx, 4)


async def use_season_xp_card_10(ctx: UseContext) -> str:
    row = await ctx.conn.fetchrow(
        "SELECT id, name, starts_at, ends_at FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC, id DESC LIMIT 1"
    )
    if row is None:
        raise ShopError("赛季系统暂不可用")
    active = season.ActiveSeason(
        id=str(row["id"]),
        name=str(row["name"]),
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
    )
    try:
        result = await season.grant_season_xp_tx(
            ctx.conn,
            active,
            ctx.group_id,
            ctx.qq_id,
            SEASON_XP_CARD_XP,
            key="isekai.season_xp_card",
            source="ISEKAI_SEASON_XP_CARD_10",
        )
    except season.InvalidXPError as e:
        raise ShopError("赛季经验配置异常，请联系管理员。") from e
    if result.total_delta_xp <= 0:
        return "赛季经验卡已使用，当前赛季经验已达今日或等级上限。"
    if result.capped or result.base_xp_awarded < SEASON_XP_CARD_XP:
        message = (
            f"赛季经验卡生效，赛季经验 +{result.total_delta_xp}，已达今日或等级上限。"
        )
    else:
        message = f"赛季经验卡生效，赛季经验 +{result.total_delta_xp}。"
    if result.level_before < season.SEASON_ARTIFACT_UNLOCK_LEVEL <= result.level_after:
        message += "\n" + season.SEASON_ARTIFACT_UNLOCK_NOTICE
    return message


async def use_shadow_shift(ctx: UseContext) -> str:
    fields = ctx.text.strip().split()
    if not fields:
        raise pet.UseConditionNotMetError(prog.SHADOW_SHIFT_USE_HINT)
    if len(fields) > 2:  # noqa: PLR2004
        raise pet.InvalidPresetNameError
    if not pet._INT_RE.match(fields[0]):
        raise pet.InvalidSealIndexError
    index = int(fields[0], 10)
    if index <= 0 or index > INT64_MAX:
        raise pet.InvalidSealIndexError
    preset_index = 0
    if len(fields) == 2:  # noqa: PLR2004
        if not pet._INT_RE.match(fields[1]):
            raise pet.InvalidPresetNameError
        preset_index = int(fields[1], 10)
        if preset_index <= 0 or preset_index > INT64_MAX:
            raise pet.InvalidPresetNameError
    await prog.shift_active_pet_with_seal_index_tx(
        ctx.conn, ctx.group_id, ctx.qq_id, index
    )
    message = f"移形换影发动，已封印当前出场宠物，并召唤封印序号 {index} 的宠物出场。"
    if preset_index > 0:
        raise pet.EquipmentUnavailableError
    return message


async def use_experience_empty_capsule(ctx: UseContext) -> str:
    change = await prog.add_item_effect_tx(
        ctx.conn,
        ctx.group_id,
        ctx.qq_id,
        prog.EXPERIENCE_CAPSULE_ACTIVE_EFFECT_KEY,
        1,
    )
    return (
        f"经验空胶囊已启用，当前可填充胶囊：{change.after}。"
        f"经验胶囊：0/{EXPERIENCE_CAPSULE_XP}。"
    )


async def use_experience_capsule(ctx: UseContext) -> str:
    result = await prog.add_active_pet_xp_tx(
        ctx.conn, ctx.group_id, ctx.qq_id, EXPERIENCE_CAPSULE_XP
    )
    if result.added <= 0:
        return "经验胶囊已使用，当前出场宠物经验已达上限。"
    if result.added < EXPERIENCE_CAPSULE_XP:
        return f"经验胶囊生效，当前出场宠物经验 +{result.added}，经验已达上限。"
    return f"经验胶囊生效，当前出场宠物经验 +{result.added}。"


def choose_blessing_pet_type() -> str:
    types = prog.BLESSING_PET_TYPES
    return types[random.randrange(len(types))]


async def _use_blessing_item(ctx: UseContext, units: int) -> str:
    pet_type = choose_blessing_pet_type()
    result = await prog.grant_pet_blessing_tx(
        ctx.conn, ctx.group_id, ctx.qq_id, pet_type, units
    )
    return (
        f"{ctx.goods.name}生效，获得{result.blessing_name}："
        f"{result.effect_name} +{prog.format_blessing_percent(result.added_bonus)}。\n"
        f"当前{result.blessing_name}："
        f"+{prog.format_blessing_percent(result.total_bonus)}。"
    )


async def use_blessing_fire(ctx: UseContext) -> str:
    return await _use_blessing_item(ctx, prog.BLESSING_UNITS_PER_BLESSING_FIRE)


async def use_dust_blessing(ctx: UseContext) -> str:
    return await _use_blessing_item(ctx, prog.BLESSING_UNITS_PER_DUST_BLESSING)


async def use_experience_fruit(ctx: UseContext) -> str:
    result = await prog.add_active_pet_xp_tx(
        ctx.conn, ctx.group_id, ctx.qq_id, ctx.quantity
    )
    if ctx.quantity > 1:
        if result.capped:
            return (
                f"批量使用{ctx.goods.name} x{ctx.quantity}，当前出场宠物一共增加 "
                f"{result.added} 点经验，经验已达上限。"
            )
        return (
            f"批量使用{ctx.goods.name} x{ctx.quantity}，当前出场宠物一共增加 "
            f"{result.added} 点经验（{result.after}/{pet.MAX_XP}）。"
        )
    if result.capped:
        return (
            f"使用{ctx.goods.name} x{ctx.quantity}，当前出场宠物经验 +"
            f"{result.added}，经验已达上限。"
        )
    return (
        f"使用{ctx.goods.name} x{ctx.quantity}，当前出场宠物经验 +"
        f"{result.added}（{result.after}/{pet.MAX_XP}）。"
    )


def register_pet_item_effects() -> None:
    register_item_effect(SUMMON_CIRCLE_GOODS_UUID)(use_summon_circle)
    register_item_effect(SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID)(
        use_sasuke_summon_circle
    )
    register_item_effect(SHIPPUDEN_NARUTO_SUMMON_CIRCLE_GOODS_UUID)(
        use_naruto_summon_circle
    )
    register_item_effect(SHIPPUDEN_OBITO_SUMMON_CIRCLE_GOODS_UUID)(
        use_obito_summon_circle
    )
    register_item_effect(HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID)(
        use_hokage_random_summon_circle
    )
    register_item_effect(SEAL_CAPSULE_GOODS_UUID)(use_seal_capsule)
    register_item_effect(REBIRTH_STONE_GOODS_UUID)(use_rebirth_stone)
    register_item_effect(AWAKENING_STONE_GOODS_UUID)(use_awakening_stone)
    register_item_effect(AWAKENING_POWER_GOODS_UUID)(use_awakening_power)
    register_item_effect(FORGETTING_POTION_GOODS_UUID)(use_forgetting_potion)
    register_item_effect(DOUBLE_XP_CARD_2_GOODS_UUID)(use_double_xp_card_2)
    register_item_effect(DOUBLE_XP_CARD_4_GOODS_UUID)(use_double_xp_card_4)
    register_item_effect(SEASON_XP_CARD_10_GOODS_UUID)(use_season_xp_card_10)
    register_item_effect(SHADOW_SHIFT_GOODS_UUID, use_hint=prog.SHADOW_SHIFT_USE_HINT)(
        use_shadow_shift
    )
    register_item_effect(EXPERIENCE_EMPTY_CAPSULE_GOODS_UUID)(
        use_experience_empty_capsule
    )
    register_item_effect(EXPERIENCE_CAPSULE_GOODS_UUID)(use_experience_capsule)
    register_item_effect(season.BLESSING_FIRE_GOODS_UUID)(use_blessing_fire)
    register_item_effect(season.DUST_BLESSING_GOODS_UUID)(use_dust_blessing)
    register_item_effect(
        TREE_EXPERIENCE_FRUIT_GOODS_UUID,
        max_quantity=EXPERIENCE_FRUIT_MAX_QUANTITY,
        supports_batch=True,
    )(use_experience_fruit)
