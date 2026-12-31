from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import asyncpg

from isekai import pet, season
from isekai.db import get_pool
from isekai.economy import (
    INT64_MAX,
    ShopError,
    ensure_account_tx,
    today_start_shanghai,
)

if TYPE_CHECKING:
    from asyncpg import Connection, Record

DEFAULT_SEASON_ID = "season_0"

BLESSING_RIFTBLLADE = "裂刃"
BLESSING_HEXSPIRIT = "咒纹"
BLESSING_BULWARK = "磐守"
BLESSING_PET_TYPES = (
    BLESSING_RIFTBLLADE,
    BLESSING_HEXSPIRIT,
    BLESSING_BULWARK,
)
_BLESSING_UNIT = 10
_BLESSING_PER_REBIRTH = {
    BLESSING_RIFTBLLADE: 500,
    BLESSING_HEXSPIRIT: 500,
    BLESSING_BULWARK: 700,
}
_BLESSING_DISPLAY_NAME = {
    BLESSING_RIFTBLLADE: "裂刃祝福",
    BLESSING_HEXSPIRIT: "咒纹祝福",
    BLESSING_BULWARK: "磐守祝福",
}
_BLESSING_EFFECT_NAME = {
    BLESSING_RIFTBLLADE: "普通攻击基础伤害",
    BLESSING_HEXSPIRIT: "技能基础伤害",
    BLESSING_BULWARK: "宠物基础生命",
}
BLESSING_UNITS_PER_LAYER = 10
BLESSING_UNITS_PER_REBIRTH = 10
BLESSING_UNITS_PER_THIRD_STAGE_REBIRTH = 5
BLESSING_UNITS_PER_BLESSING_FIRE = 10
BLESSING_UNITS_PER_REPEATED_AWAKENING = 5
BLESSING_UNITS_PER_DUST_BLESSING = 1

AWAKENING_MAX_COUNT = 5

DOUBLE_MONSTER_PET_XP_EFFECT_KEY = "isekai.double_monster_pet_xp"
EXPERIENCE_CAPSULE_ACTIVE_EFFECT_KEY = "isekai.experience_capsule_active"

SHADOW_SHIFT_USAGE_PROMPT = (
    "请发送：移形换影[封印序号] ?[装备方案序号]，例如：移形换影4 或 移形换影3 2"
)
SHADOW_SHIFT_USE_HINT = (
    "移形换影无法直接使用。\n"
    "发送 移形换影[封印序号] 使用，例如：移形换影4。\n"
    "也可附带装备方案序号，例如：移形换影3 2。\n"
    "效果：消耗1个移形换影，封印当前出场宠物，并召唤封印序号对应的宠物出场；"
    "附带装备方案序号时，会同时切换到该装备方案。"
)
SHADOW_SHIFT_EQUIPMENT_UNAVAILABLE = "装备方案暂时无法切换，移形换影未消耗。"


@dataclass(frozen=True, slots=True)
class AwakeningDefinition:
    pet_key: str
    command: str
    description: str
    image: str
    effect_key: str
    fixed_damage: int = 0
    max_hp_damage_percent: int = 0


_AWAKENING_DEFINITIONS: tuple[AwakeningDefinition, ...] = (
    AwakeningDefinition(
        pet_key="hexspirit_sheep",
        command="灾厄降临",
        description=(
            "灾厄觉醒技。对怪物造成（技能伤害×250%），并使怪物接下来的2次攻击"
            "伤害降低（30%+（赛季等级×0.4）%），并清空怪物身上的护盾。"
        ),
        image="awakening_calamity_fall.gif",
        effect_key="BattleEffectAwakeningCalamityFall",
    ),
    AwakeningDefinition(
        pet_key="riftblade_ghost",
        command="幽冥爆斩",
        description=(
            "幽冥觉醒技。对怪物造成（最终普通攻击伤害×180%）伤害，并重置普通攻击"
            "和断魂击的冷却时间；下次普通攻击暴击伤害+（50%+（赛季等级×1）%）。"
        ),
        image="awakening_underworld_slash.gif",
        effect_key="BattleEffectAwakeningUnderworldSlash",
    ),
    AwakeningDefinition(
        pet_key="bulwark_rockgolem",
        command="钢岩束缚",
        description=(
            "峦岳觉醒技。对怪物造成（1000+有效最大生命值×（450%+赛季等级%））"
            "伤害，并使怪物眩晕（3秒+赛季等级×0.05秒）；若目标已处于眩晕状态，"
            "则将眩晕延长至10秒，重置投石冷却，并使怪物接下来10秒内受到的后续"
            "伤害提高（10%+赛季等级×0.3%），本次伤害不受该加成影响。"
        ),
        image="awakening_steel_rock_bind.gif",
        effect_key="BattleEffectAwakeningSteelRockBind",
        fixed_damage=1000,
        max_hp_damage_percent=45000,
    ),
    AwakeningDefinition(
        pet_key=pet.SHIPPUDEN_SASUKE_PET_KEY,
        command="麒麟",
        description=(
            "造成（技能伤害×220%），并使怪物感电30秒；感电期间，千鸟伤害提高"
            "（30%+赛季等级×0.35%）。"
        ),
        image="shippuden_sasuke_kirin.jpg",
        effect_key="BattleEffectAwakeningSasukeKirin",
    ),
    AwakeningDefinition(
        pet_key=pet.SHIPPUDEN_NARUTO_PET_KEY,
        command="螺旋丸手里剑",
        description=(
            "造成（固定1000+有效最大生命值×（300%+赛季等级%））的伤害，结算总"
            "伤害加成；不受技能攻击力和技能伤害加成影响，使怪物眩晕5秒；影分身"
            "存在时最终伤害翻倍，眩晕延长至7.5秒。"
        ),
        image="shippuden_naruto_rasenshuriken.png",
        effect_key="BattleEffectAwakeningNarutoShuriken",
        fixed_damage=1000,
        max_hp_damage_percent=30000,
    ),
    AwakeningDefinition(
        pet_key=pet.SHIPPUDEN_OBITO_PET_KEY,
        command="神威",
        description=(
            "神威本身不造成伤害。遁入神威空间，免疫怪物接下来的3次普通攻击和技能"
            "攻击，但不免疫机制伤害；接下来的3次普通攻击暴击率提高（20%+赛季等级"
            "×0.4%），暴击伤害提高（100%+赛季等级×1%）；强化普通攻击命中灼烧状态"
            "的怪物时，暴击伤害额外提高50%，技能攻击不消耗强化次数且不能暴击。"
        ),
        image="shippuden_obito_kamui.webp",
        effect_key="BattleEffectAwakeningObitoKamui",
    ),
)
_AWAKENING_BY_COMMAND = {d.command: d for d in _AWAKENING_DEFINITIONS}
_AWAKENING_BY_PET_KEY = {d.pet_key: d for d in _AWAKENING_DEFINITIONS}


@dataclass(frozen=True, slots=True)
class AwakeningView:
    definition: AwakeningDefinition
    count: int
    used: int

    @property
    def total_uses(self) -> int:
        return max(self.count, 0)

    @property
    def remaining_uses(self) -> int:
        return max(self.total_uses - self.used, 0)


@dataclass(frozen=True, slots=True)
class AwakeningUseResult:
    count: int
    used: int
    definition: AwakeningDefinition


@dataclass(frozen=True, slots=True)
class BlessingGrant:
    pet_type: str
    count: int
    added_units: int

    @property
    def blessing_name(self) -> str:
        return blessing_display_name(self.pet_type)

    @property
    def effect_name(self) -> str:
        return blessing_effect_name(self.pet_type)

    @property
    def added_bonus(self) -> int:
        return blessing_total_percent(self.pet_type, self.added_units)

    @property
    def total_bonus(self) -> int:
        return blessing_total_percent(self.pet_type, self.count)


@dataclass(frozen=True, slots=True)
class RebirthResult:
    pet_key: str
    pet_name: str
    pet_type: str
    blessing_name: str
    effect_name: str
    count: int
    added_bonus: int
    total_bonus: int


@dataclass(frozen=True, slots=True)
class AwakenResult:
    pet_key: str
    pet_name: str
    pet_type: str
    definition: AwakeningDefinition
    awakening_count: int
    pet_consumed: bool
    blessing: BlessingGrant | None = None


@dataclass(frozen=True, slots=True)
class RestoreAwakeningResult:
    pet_key: str
    pet_name: str
    definition: AwakeningDefinition
    count: int
    used_before: int
    used_after: int


@dataclass(frozen=True, slots=True)
class ActivePetXPResult:
    before: int
    after: int
    added: int
    requested: int
    capped: bool


@dataclass(frozen=True, slots=True)
class ActivePetHPDamage:
    before: int
    after: int
    requested: int
    damaged: int


@dataclass(frozen=True, slots=True)
class ItemEffectChange:
    before: int
    after: int
    delta: int


@dataclass(frozen=True, slots=True)
class ItemEffectConsume:
    before: int
    after: int
    consumed: bool


@dataclass(frozen=True, slots=True)
class SeasonTalentReset:
    level: int
    total_points: int
    used_points: int
    available_points: int


@dataclass(frozen=True, slots=True)
class ShadowShiftCommand:
    seal_index: int
    preset_index: int
    canonical: str


def awakening_skill_commands() -> list[str]:
    return sorted(_AWAKENING_BY_COMMAND)


def awakening_definitions() -> list[AwakeningDefinition]:
    return list(_AWAKENING_DEFINITIONS)


def awakening_definition_for_command(
    command: str,
) -> AwakeningDefinition | None:
    return _AWAKENING_BY_COMMAND.get(command.strip())


def awakening_definition_for_pet(pet_key: str) -> AwakeningDefinition | None:
    return _AWAKENING_BY_PET_KEY.get(pet_key.strip())


def blessing_display_name(pet_type: str) -> str:
    return _BLESSING_DISPLAY_NAME.get(pet_type.strip(), "未知祝福")


def blessing_effect_name(pet_type: str) -> str:
    return _BLESSING_EFFECT_NAME.get(pet_type.strip(), "未知加成")


def normalize_blessing_units(units: int) -> int:
    return max(units, 0)


def blessing_total_percent(pet_type: str, units: int) -> int:
    normalized = normalize_blessing_units(units)
    if normalized <= 0:
        return 0
    per_rebirth = _BLESSING_PER_REBIRTH.get(pet_type.strip(), 0)
    if per_rebirth <= 0:
        return 0
    return per_rebirth * normalized // _BLESSING_UNIT


def blessing_layer_text(units: int) -> str:
    normalized = normalize_blessing_units(units)
    if normalized <= 0:
        return "0层"
    whole, tenth = divmod(normalized, _BLESSING_UNIT)
    return f"{whole}.{tenth}层"


def format_blessing_percent(value: int) -> str:
    if value <= 0:
        return "0%"
    whole, remainder = divmod(value, 100)
    if remainder == 0:
        return f"{whole}%"
    fraction = f"{remainder:02d}".rstrip("0")
    return f"{whole}.{fraction}%"


def apply_blessing_percent(value: int, bonus: int) -> int:
    if value <= 0:
        return 0
    if bonus == 0:
        return value
    return value * (10000 + bonus) // 10000


def rebirth_blessing_units_for_xp(xp: int) -> tuple[int, bool]:
    clamped = pet.clamp_xp(xp)
    if clamped >= pet.STAGE4_XP:
        return BLESSING_UNITS_PER_REBIRTH, True
    if clamped >= pet.STAGE3_XP:
        return BLESSING_UNITS_PER_THIRD_STAGE_REBIRTH, True
    return 0, False


def blessing_counts_from_values(values: dict[str, int]) -> dict[str, int]:
    return {
        pet_type: normalize_blessing_units(int(values.get(pet_type, 0)))
        for pet_type in BLESSING_PET_TYPES
    }


def format_my_blessings(counts: dict[str, int]) -> str:
    normalized = blessing_counts_from_values(counts)
    lines = ["我的祝福：", "仅在异界裂痕中生效"]
    for pet_type in BLESSING_PET_TYPES:
        units = normalized[pet_type]
        lines.append(
            f"{blessing_display_name(pet_type)}：{blessing_layer_text(units)}，"
            f"{blessing_effect_name(pet_type)} +"
            f"{format_blessing_percent(blessing_total_percent(pet_type, units))}"
        )
    return "\n".join(lines)


def format_my_awakenings(views: list[AwakeningView]) -> str:
    if not views:
        return (
            "当前没有已觉醒宠物技能。\n"
            "满级宠物使用觉醒之石后，可以获得觉醒技每日使用次数。"
        )
    lines = ["我的觉醒："]
    lines.extend(
        f"{view.definition.command}: {view.remaining_uses}/{view.total_uses}"
        for view in views
    )
    return "\n".join(lines)


def parse_shadow_shift_text(text: str) -> ShadowShiftCommand | None:
    fields = text.strip().split()
    if not fields or len(fields) > 2:  # noqa: PLR2004
        return None
    if not pet._INT_RE.match(fields[0]):
        return None
    seal_index = int(fields[0], 10)
    if seal_index <= 0 or seal_index > INT64_MAX:
        return None
    preset_index = 0
    if len(fields) == 2:  # noqa: PLR2004
        if not pet._INT_RE.match(fields[1]):
            return None
        preset_index = int(fields[1], 10)
        if preset_index <= 0 or preset_index > INT64_MAX:
            return None
        canonical = f"{seal_index} {preset_index}"
    else:
        canonical = str(seal_index)
    return ShadowShiftCommand(
        seal_index=seal_index,
        preset_index=preset_index,
        canonical=canonical,
    )


async def _lock_active_pet_row_tx(
    conn: Connection, group_id: int, qq_id: int
) -> Record | None:
    return await conn.fetchrow(
        f"SELECT {pet.USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = true "
        "AND caretaking = false AND exiled = false ORDER BY id LIMIT 1 FOR UPDATE",
        group_id,
        qq_id,
    )


async def get_awakenings(group_id: int, qq_id: int) -> list[AwakeningView]:
    today = today_start_shanghai().date()
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT a.pet_key, a.awakening_count, "
            "COALESCE(d.used_count, 0) AS used_count "
            "FROM user_pet_awakenings a "
            "LEFT JOIN user_pet_awakening_daily_uses d "
            "ON d.group_id = a.group_id AND d.qq_id = a.qq_id "
            "AND d.pet_key = a.pet_key AND d.use_date = $3 "
            "WHERE a.group_id = $1 AND a.qq_id = $2 "
            "AND a.awakening_count > 0 "
            "ORDER BY a.created_at ASC, a.pet_key ASC",
            group_id,
            qq_id,
            today,
        )
    views: list[AwakeningView] = []
    for row in rows:
        definition = awakening_definition_for_pet(str(row["pet_key"]))
        count = int(row["awakening_count"] or 0)
        if definition is None or count <= 0:
            continue
        views.append(
            AwakeningView(
                definition=definition,
                count=count,
                used=int(row["used_count"] or 0),
            )
        )
    return views


async def consume_awakening_use(
    group_id: int, qq_id: int, command: str
) -> AwakeningUseResult:
    cleaned = command.strip()
    definition = awakening_definition_for_command(cleaned)
    if definition is None:
        raise pet.AwakeningSkillNotFoundError
    today = today_start_shanghai().date()
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        count = await conn.fetchval(
            "SELECT awakening_count FROM user_pet_awakenings "
            "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 FOR UPDATE",
            group_id,
            qq_id,
            definition.pet_key,
        )
        if count is None or int(count) <= 0:
            raise pet.AwakeningNotFoundError
        count_int = int(count)
        await conn.execute(
            "INSERT INTO user_pet_awakening_daily_uses "
            "(group_id, qq_id, pet_key, use_date) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (group_id, qq_id, pet_key, use_date) DO NOTHING",
            group_id,
            qq_id,
            definition.pet_key,
            today,
        )
        used_before = int(
            await conn.fetchval(
                "SELECT used_count FROM user_pet_awakening_daily_uses "
                "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 "
                "AND use_date = $4 FOR UPDATE",
                group_id,
                qq_id,
                definition.pet_key,
                today,
            )
        )
        if used_before >= count_int:
            raise pet.AwakeningUseExhaustedError
        used_after = int(
            await conn.fetchval(
                "UPDATE user_pet_awakening_daily_uses "
                "SET used_count = used_count + 1, updated_at = now() "
                "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 "
                "AND use_date = $4 RETURNING used_count",
                group_id,
                qq_id,
                definition.pet_key,
                today,
            )
        )
    return AwakeningUseResult(count=count_int, used=used_after, definition=definition)


async def grant_pet_blessing_tx(
    conn: Connection, group_id: int, qq_id: int, pet_type: str, units: int
) -> BlessingGrant:
    cleaned_type = pet_type.strip()
    if cleaned_type not in BLESSING_PET_TYPES:
        raise pet.InvalidDefinitionError
    if units <= 0:
        raise pet.UseConditionNotMetError
    total = await conn.fetchval(
        "INSERT INTO user_pet_blessings "
        "(group_id, qq_id, pet_type, rebirth_count) VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (group_id, qq_id, pet_type) DO UPDATE SET "
        "rebirth_count = user_pet_blessings.rebirth_count + EXCLUDED.rebirth_count, "
        "updated_at = now() RETURNING rebirth_count",
        group_id,
        qq_id,
        cleaned_type,
        units,
    )
    return BlessingGrant(
        pet_type=cleaned_type,
        count=int(total or 0),
        added_units=units,
    )


async def get_blessing_counts(group_id: int, qq_id: int) -> dict[str, int]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT pet_type, rebirth_count FROM user_pet_blessings "
            "WHERE group_id = $1 AND qq_id = $2",
            group_id,
            qq_id,
        )
    values = {str(row["pet_type"]): int(row["rebirth_count"] or 0) for row in rows}
    return blessing_counts_from_values(values)


async def rebirth_active_pet_tx(
    conn: Connection, group_id: int, qq_id: int
) -> RebirthResult:
    row = await _lock_active_pet_row_tx(conn, group_id, qq_id)
    if row is None:
        raise pet.NoActivePetError
    view = pet.view_from_pet(pet._user_pet_from_row(row))
    units, allowed = rebirth_blessing_units_for_xp(view.pet.xp)
    if not allowed or units <= 0:
        raise pet.RebirthStageLockedError
    pet_type = view.definition.pet_type.strip()
    blessing = await grant_pet_blessing_tx(conn, group_id, qq_id, pet_type, units)
    await conn.execute(
        "DELETE FROM user_pets WHERE id = $1 AND group_id = $2 AND qq_id = $3",
        view.pet.id,
        group_id,
        qq_id,
    )
    return RebirthResult(
        pet_key=view.definition.key,
        pet_name=view.stage.name,
        pet_type=pet_type,
        blessing_name=blessing.blessing_name,
        effect_name=blessing.effect_name,
        count=blessing.count,
        added_bonus=blessing.added_bonus,
        total_bonus=blessing.total_bonus,
    )


async def awaken_active_pet_tx(
    conn: Connection, group_id: int, qq_id: int
) -> AwakenResult:
    row = await _lock_active_pet_row_tx(conn, group_id, qq_id)
    if row is None:
        raise pet.NoActivePetError
    view = pet.view_from_pet(pet._user_pet_from_row(row))
    if pet.clamp_xp(view.pet.xp) < pet.MAX_XP:
        raise pet.PetXPNotFullError
    definition = awakening_definition_for_pet(view.definition.key)
    if definition is None:
        raise pet.AwakeningSkillNotFoundError
    await conn.execute(
        "INSERT INTO user_pet_awakenings "
        "(group_id, qq_id, pet_key, awakening_count) VALUES ($1, $2, $3, 0) "
        "ON CONFLICT (group_id, qq_id, pet_key) DO NOTHING",
        group_id,
        qq_id,
        definition.pet_key,
    )
    count_before = int(
        await conn.fetchval(
            "SELECT awakening_count FROM user_pet_awakenings "
            "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 FOR UPDATE",
            group_id,
            qq_id,
            definition.pet_key,
        )
    )
    if count_before >= AWAKENING_MAX_COUNT:
        raise pet.AwakeningLimitReachedError
    count_after = int(
        await conn.fetchval(
            "UPDATE user_pet_awakenings "
            "SET awakening_count = awakening_count + 1, updated_at = now() "
            "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 "
            "RETURNING awakening_count",
            group_id,
            qq_id,
            definition.pet_key,
        )
    )
    consumed = count_after > 1
    blessing: BlessingGrant | None = None
    if consumed:
        blessing = await grant_pet_blessing_tx(
            conn,
            group_id,
            qq_id,
            view.definition.pet_type,
            BLESSING_UNITS_PER_REPEATED_AWAKENING,
        )
        await conn.execute(
            "DELETE FROM user_pets WHERE id = $1 AND group_id = $2 AND qq_id = $3",
            view.pet.id,
            group_id,
            qq_id,
        )
    return AwakenResult(
        pet_key=view.definition.key,
        pet_name=view.stage.name,
        pet_type=view.definition.pet_type,
        definition=definition,
        awakening_count=count_after,
        pet_consumed=consumed,
        blessing=blessing,
    )


async def restore_active_pet_awakening_use_tx(
    conn: Connection, group_id: int, qq_id: int
) -> RestoreAwakeningResult:
    row = await _lock_active_pet_row_tx(conn, group_id, qq_id)
    if row is None:
        raise pet.NoActivePetError
    view = pet.view_from_pet(pet._user_pet_from_row(row))
    definition = awakening_definition_for_pet(view.definition.key)
    if definition is None:
        raise pet.AwakeningSkillNotFoundError
    count = await conn.fetchval(
        "SELECT awakening_count FROM user_pet_awakenings "
        "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 FOR UPDATE",
        group_id,
        qq_id,
        definition.pet_key,
    )
    if count is None or int(count) <= 0:
        raise pet.AwakeningNotFoundError
    today = today_start_shanghai().date()
    used_before = await conn.fetchval(
        "SELECT used_count FROM user_pet_awakening_daily_uses "
        "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 "
        "AND use_date = $4 FOR UPDATE",
        group_id,
        qq_id,
        definition.pet_key,
        today,
    )
    if used_before is None or int(used_before) <= 0:
        raise pet.AwakeningUseNotConsumedError
    used_before_int = int(used_before)
    used_after = int(
        await conn.fetchval(
            "UPDATE user_pet_awakening_daily_uses "
            "SET used_count = used_count - 1, updated_at = now() "
            "WHERE group_id = $1 AND qq_id = $2 AND pet_key = $3 "
            "AND use_date = $4 RETURNING used_count",
            group_id,
            qq_id,
            definition.pet_key,
            today,
        )
    )
    return RestoreAwakeningResult(
        pet_key=view.definition.key,
        pet_name=view.stage.name,
        definition=definition,
        count=int(count),
        used_before=used_before_int,
        used_after=used_after,
    )


async def add_active_pet_xp_tx(
    conn: Connection, group_id: int, qq_id: int, delta: int
) -> ActivePetXPResult:
    if delta <= 0:
        raise pet.InvalidXPDeltaError
    row = await _lock_active_pet_row_tx(conn, group_id, qq_id)
    if row is None:
        raise pet.NoActivePetError
    view = pet.view_from_pet(pet._user_pet_from_row(row))
    before = pet.clamp_xp(view.pet.xp)
    after = pet.clamp_xp(before + delta)
    added = after - before
    if after != view.pet.xp:
        await conn.execute(
            "UPDATE user_pets SET xp = $1, updated_at = now() "
            "WHERE id = $2 AND group_id = $3 AND qq_id = $4",
            after,
            view.pet.id,
            group_id,
            qq_id,
        )
    return ActivePetXPResult(
        before=before,
        after=after,
        added=added,
        requested=delta,
        capped=after >= pet.MAX_XP and added < delta,
    )


async def damage_active_pet_hp_tx(
    conn: Connection, group_id: int, qq_id: int, amount: int
) -> ActivePetHPDamage:
    if amount <= 0:
        raise pet.InvalidHPDamageError
    row = await _lock_active_pet_row_tx(conn, group_id, qq_id)
    if row is None:
        raise pet.NoActivePetError
    view = pet.view_from_pet(pet._user_pet_from_row(row))
    before = max(0, view.pet.current_hp)
    after = max(0, before - amount)
    damaged = before - after
    if after != view.pet.current_hp:
        await conn.execute(
            "UPDATE user_pets SET current_hp = $1, updated_at = now() "
            "WHERE id = $2 AND group_id = $3 AND qq_id = $4",
            after,
            view.pet.id,
            group_id,
            qq_id,
        )
    return ActivePetHPDamage(
        before=before,
        after=after,
        requested=amount,
        damaged=damaged,
    )


async def item_effect_remaining_tx(
    conn: Connection, group_id: int, qq_id: int, effect_key: str
) -> int:
    key = effect_key.strip()
    if not key:
        raise ShopError("道具效果配置异常，请联系管理员。")
    value = await conn.fetchval(
        "SELECT CASE WHEN expires_at IS NULL OR expires_at > clock_timestamp() "
        "THEN remaining ELSE 0 END FROM user_item_effects "
        "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3",
        group_id,
        qq_id,
        key,
    )
    return max(0, int(value or 0))


async def add_item_effect_tx(
    conn: Connection, group_id: int, qq_id: int, effect_key: str, delta: int
) -> ItemEffectChange:
    key = effect_key.strip()
    if not key:
        raise ShopError("道具效果配置异常，请联系管理员。")
    if delta <= 0:
        raise pet.InvalidEffectDeltaError
    await conn.execute(
        "INSERT INTO user_item_effects (group_id, qq_id, effect_key, remaining) "
        "VALUES ($1, $2, $3, 0) ON CONFLICT DO NOTHING",
        group_id,
        qq_id,
        key,
    )
    before = int(
        await conn.fetchval(
            "SELECT CASE WHEN expires_at IS NULL OR expires_at > clock_timestamp() "
            "THEN remaining ELSE 0 END FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3 FOR UPDATE",
            group_id,
            qq_id,
            key,
        )
    )
    after = int(
        await conn.fetchval(
            "UPDATE user_item_effects SET remaining = $4, expires_at = NULL, "
            "updated_at = now() WHERE group_id = $1 AND qq_id = $2 "
            "AND effect_key = $3 RETURNING remaining",
            group_id,
            qq_id,
            key,
            before + delta,
        )
    )
    return ItemEffectChange(before=before, after=after, delta=delta)


async def set_item_effect_tx(
    conn: Connection, group_id: int, qq_id: int, effect_key: str, remaining: int
) -> ItemEffectChange:
    key = effect_key.strip()
    if not key:
        raise ShopError("道具效果配置异常，请联系管理员。")
    if remaining < 0:
        raise pet.UseConditionNotMetError
    await conn.execute(
        "INSERT INTO user_item_effects (group_id, qq_id, effect_key, remaining) "
        "VALUES ($1, $2, $3, 0) ON CONFLICT DO NOTHING",
        group_id,
        qq_id,
        key,
    )
    before = int(
        await conn.fetchval(
            "SELECT CASE WHEN expires_at IS NULL OR expires_at > clock_timestamp() "
            "THEN remaining ELSE 0 END FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3 FOR UPDATE",
            group_id,
            qq_id,
            key,
        )
    )
    after = int(
        await conn.fetchval(
            "UPDATE user_item_effects SET remaining = $4, expires_at = NULL, "
            "updated_at = now() WHERE group_id = $1 AND qq_id = $2 "
            "AND effect_key = $3 RETURNING remaining",
            group_id,
            qq_id,
            key,
            remaining,
        )
    )
    return ItemEffectChange(before=before, after=after, delta=after - before)


async def consume_item_effect_tx(
    conn: Connection, group_id: int, qq_id: int, effect_key: str, amount: int
) -> ItemEffectConsume:
    key = effect_key.strip()
    if not key:
        raise ShopError("道具效果配置异常，请联系管理员。")
    if amount <= 0:
        raise pet.InvalidEffectDeltaError
    before = await conn.fetchval(
        "SELECT CASE WHEN expires_at IS NULL OR expires_at > clock_timestamp() "
        "THEN remaining ELSE 0 END FROM user_item_effects "
        "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3 FOR UPDATE",
        group_id,
        qq_id,
        key,
    )
    before_int = max(0, int(before or 0))
    if before_int < amount:
        return ItemEffectConsume(before=before_int, after=before_int, consumed=False)
    after_int = int(
        await conn.fetchval(
            "UPDATE user_item_effects SET remaining = remaining - $4, "
            "updated_at = now() WHERE group_id = $1 AND qq_id = $2 "
            "AND effect_key = $3 RETURNING remaining",
            group_id,
            qq_id,
            key,
            amount,
        )
    )
    return ItemEffectConsume(before=before_int, after=after_int, consumed=True)


async def reset_season_talents_tx(
    conn: Connection, group_id: int, qq_id: int
) -> SeasonTalentReset:
    season_id = await conn.fetchval(
        "SELECT id FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC, id DESC LIMIT 1"
    )
    if season_id is None:
        raise ShopError("赛季系统暂不可用")
    season_id_text = str(season_id)
    await ensure_account_tx(conn, qq_id, group_id)
    await conn.execute(
        "INSERT INTO season_user_progress (season_id, group_id, qq_id) "
        "VALUES ($1, $2, $3) "
        "ON CONFLICT (season_id, group_id, qq_id) DO NOTHING",
        season_id_text,
        group_id,
        qq_id,
    )
    total_xp = int(
        await conn.fetchval(
            "SELECT total_xp FROM season_user_progress "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 FOR UPDATE",
            season_id_text,
            group_id,
            qq_id,
        )
    )
    await conn.execute(
        "DELETE FROM season_user_talents "
        "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
        season_id_text,
        group_id,
        qq_id,
    )
    level = season.progress_from_total_xp(total_xp).level
    return SeasonTalentReset(
        level=level,
        total_points=level,
        used_points=0,
        available_points=level,
    )


async def shift_active_pet_with_seal_index_tx(
    conn: Connection, group_id: int, qq_id: int, index: int
) -> pet.PetView:
    if index <= 0:
        raise pet.InvalidSealIndexError
    active_row = await conn.fetchrow(
        f"SELECT {pet.USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = true "
        "AND caretaking = false AND exiled = false "
        "ORDER BY id LIMIT 1 FOR UPDATE",
        group_id,
        qq_id,
    )
    if active_row is None:
        raise pet.NoActivePetError
    sealed_row = await conn.fetchrow(
        f"SELECT {pet.USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = false "
        "AND caretaking = false AND exiled = false "
        "ORDER BY updated_at ASC, id ASC OFFSET $3 LIMIT 1 FOR UPDATE",
        group_id,
        qq_id,
        index - 1,
    )
    if sealed_row is None:
        raise pet.InvalidSealIndexError
    await conn.execute(
        "UPDATE user_pets SET active = false, caretaking = false, exiled = false, "
        "exiled_at = NULL, updated_at = now() "
        "WHERE id = $1 AND group_id = $2 AND qq_id = $3",
        int(active_row["id"]),
        group_id,
        qq_id,
    )
    try:
        row = await conn.fetchrow(
            f"UPDATE user_pets SET active = true, caretaking = false, "
            f"exiled = false, exiled_at = NULL, updated_at = now() "
            f"WHERE id = $1 AND group_id = $2 AND qq_id = $3 "
            f"RETURNING {pet.USER_PET_COLUMNS}",
            int(sealed_row["id"]),
            group_id,
            qq_id,
        )
    except asyncpg.UniqueViolationError as e:
        raise pet.ActivePetExistsError from e
    if row is None:
        raise pet.PetNotFoundError
    return pet.view_from_pet(pet._user_pet_from_row(row))
