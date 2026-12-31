from __future__ import annotations

import json
import random
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from isekai.character import (
    STAT_ATTACK_POWER,
    STAT_BASIC_ATTACK_DAMAGE_BONUS,
    STAT_BASIC_ATTACK_INTERVAL_REDUCTION,
    STAT_CRIT_DAMAGE,
    STAT_CRIT_RATE,
    STAT_DAMAGE_REDUCTION,
    STAT_MAX_HP,
    STAT_MAX_HP_BONUS,
    STAT_SKILL_ATTACK_POWER,
    STAT_SKILL_COOLDOWN_REDUCTION,
    STAT_SKILL_DAMAGE_BONUS,
    STAT_TOTAL_DAMAGE_BONUS,
    RoleStats,
    format_signed_raw_value,
    format_signed_stat_value,
    format_stats_delta,
    stat_definition,
)
from isekai.db import get_pool
from isekai.economy import (
    InsufficientGoldError,
    ItemNotFoundError,
    ensure_account_tx,
)
from isekai.season import (
    ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD,
    ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD,
    RIFT_DUST_GOODS_NAME,
    RIFT_DUST_GOODS_UUID,
    SEASON_ARTIFACT_BREAKTHROUGH_SOURCE,
    SEASON_ARTIFACT_ENHANCE_SOURCE,
    SEASON_ARTIFACT_REROLL_SOURCE,
    SEASON_ARTIFACT_SWITCH_SOURCE,
    SEASON_ARTIFACT_UNLOCK_LEVEL,
    ActiveSeason,
    ArtifactAlreadySelectedError,
    ArtifactBreakthroughOverflowError,
    ArtifactBreakthroughRequiresMaxLevelError,
    ArtifactInvalidAffixSlotError,
    ArtifactInvalidBreakthroughRollError,
    ArtifactInvalidTypeError,
    ArtifactLockedError,
    ArtifactMaxedError,
    ArtifactNotSelectedError,
    ArtifactStateChangedError,
    Progress,
    SeasonGoodsNotFoundError,
    get_progress,
    validate_identity,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import asyncpg

ARTIFACT_MAX_LEVEL = 30
ARTIFACT_ENHANCE_STAR_DUST_COST = 1000
ARTIFACT_REROLL_DUST_COST = 10
ARTIFACT_REROLL_STAR_DUST_COST = 1000
ARTIFACT_SWITCH_UNLOCK_DUST_COST = 200
ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST = 10000
ARTIFACT_BREAKTHROUGH_DUST_COST = 100
ARTIFACT_BREAKTHROUGH_STAR_DUST_COST = 5000
ARTIFACT_BREAKTHROUGH_DAMAGE_BONUS_PER_LEVEL = 500
ARTIFACT_BREAKTHROUGH_BASE_SUCCESS_PERCENT = 10
ARTIFACT_BREAKTHROUGH_FAIL_INCREASE_PERCENT = 1
ARTIFACT_BREAKTHROUGH_MAX_FAIL_BONUS_PERCENT = 90
ARTIFACT_MAX_LEVEL_CODE = ARTIFACT_MAX_LEVEL
_INT64_MAX = 2**63 - 1
_PERCENT_ROLL_RANGE = 100
_ARTIFACT_TYPES = ("裂刃", "咒纹", "磐守")
_THEME_ARTIFACT_IMAGE_BY_TYPE = {
    "裂刃": "sq_lieren.jpg",
    "咒纹": "sq_zhouwen.jpg",
    "磐守": "sq_panshou.jpg",
}


@dataclass(frozen=True, slots=True)
class ArtifactDefinition:
    artifact_type: str
    type_name: str
    name: str


@dataclass(frozen=True, slots=True)
class AffixInstance:
    key: str = ""
    quality: str = "C"
    value: int = 0


@dataclass(frozen=True, slots=True)
class AffixDefinition:
    key: str
    name: str
    stat_key: str
    values: dict[str, int]


@dataclass(frozen=True, slots=True)
class ArtifactEnhanceRequirementResult:
    target_level: int
    base_success_percent: int
    fail_bonus_percent: int
    dust_cost: int
    star_dust_cost: int


@dataclass(frozen=True, slots=True)
class UserArtifact:
    season_id: str = ""
    group_id: int = 0
    qq_id: int = 0
    artifact_type: str = ""
    level: int = 0
    fail_bonus_percent: int = 0
    breakthrough_level: int = 0
    breakthrough_fail_bonus_percent: int = 0
    affixes: tuple[AffixInstance, ...] = ()


@dataclass(frozen=True, slots=True)
class ArtifactSwitchInfo:
    newly_unlocked: bool
    dust_cost: int
    star_dust_cost: int


@dataclass(frozen=True, slots=True)
class ArtifactStatus:
    season_id: str = ""
    group_id: int = 0
    qq_id: int = 0
    season_level: int = 0
    unlocked: bool = False
    selected: bool = False
    artifact: UserArtifact | None = None
    definition: ArtifactDefinition = field(
        default_factory=lambda: ArtifactDefinition("", "", "")
    )
    fixed_stats: RoleStats = field(default_factory=RoleStats)
    total_damage_bonus: int = 0
    affix_stats: RoleStats = field(default_factory=RoleStats)
    next_requirement: ArtifactEnhanceRequirementResult | None = None
    effective_success_percent: int = 0
    breakthrough_success_percent: int = 0
    switch_info: ArtifactSwitchInfo | None = None
    unlocked_artifact_types: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EnhanceArtifactResult:
    artifact: ArtifactStatus
    requirement: ArtifactEnhanceRequirementResult
    chance_percent: int
    success: bool
    added_affix: AffixInstance | None = None


@dataclass(frozen=True, slots=True)
class BreakthroughArtifactResult:
    artifact: ArtifactStatus
    chance_percent: int
    success: bool


_ARTIFACT_DEFINITIONS = (
    ArtifactDefinition("裂刃", "裂刃", "幽焰断魂刃"),
    ArtifactDefinition("咒纹", "咒纹", "星翼双咒杖"),
    ArtifactDefinition("磐守", "磐守", "磐晶守誓斧"),
)

_ENHANCE_SEGMENTS = (
    (1, 70, 5, 10, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (4, 50, 5, 10, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (7, 40, 5, 10, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (10, 30, 3, 12, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (13, 25, 3, 12, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (16, 20, 3, 17, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (19, 15, 3, 23, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (22, 10, 3, 25, ARTIFACT_ENHANCE_STAR_DUST_COST),
    (25, 8, 3, 30, 3000),
    (28, 5, 3, 40, 4000),
)

_RIFTBLADE_ATTACK_GROWTH = (4, 6, 8, 11, 15, 21, 29, 39, 51, 66)
_HEXSPIRIT_SKILL_ATTACK_GROWTH = (8, 10, 13, 17, 22, 28, 36, 46, 58, 74)
_BULWARK_ATTACK_GROWTH = (4, 6, 9, 13, 19, 27, 38, 52, 67, 72)
_PERCENT_GROWTH = (100, 100, 100, 200, 200, 300, 400, 500, 600, 700)

_AFFIX_DEFINITIONS: tuple[AffixDefinition, ...] = (
    AffixDefinition(
        "max_hp",
        "生命值",
        STAT_MAX_HP,
        {"C": 10, "B": 20, "A": 40, "S": 100},
    ),
    AffixDefinition(
        "max_hp_bonus",
        "最大生命加成",
        STAT_MAX_HP_BONUS,
        {"C": 300, "B": 500, "A": 800, "S": 1200},
    ),
    AffixDefinition(
        "attack_power",
        "攻击力",
        STAT_ATTACK_POWER,
        {"C": 5, "B": 10, "A": 20, "S": 40},
    ),
    AffixDefinition(
        "skill_attack_power",
        "技能攻击力",
        STAT_SKILL_ATTACK_POWER,
        {"C": 8, "B": 15, "A": 40, "S": 80},
    ),
    AffixDefinition(
        "crit_rate",
        "暴击率",
        STAT_CRIT_RATE,
        {"C": 100, "B": 200, "A": 300, "S": 500},
    ),
    AffixDefinition(
        "crit_damage",
        "暴击伤害",
        STAT_CRIT_DAMAGE,
        {"C": 200, "B": 500, "A": 800, "S": 1500},
    ),
    AffixDefinition(
        "skill_cooldown_reduction",
        "技能冷却缩减",
        STAT_SKILL_COOLDOWN_REDUCTION,
        {"C": 200, "B": 300, "A": 400, "S": 600},
    ),
    AffixDefinition(
        "damage_reduction",
        "伤害减免",
        STAT_DAMAGE_REDUCTION,
        {"C": 100, "B": 200, "A": 300, "S": 500},
    ),
    AffixDefinition(
        "basic_attack_interval_reduction",
        "普攻间隔缩减",
        STAT_BASIC_ATTACK_INTERVAL_REDUCTION,
        {"C": 50, "B": 100, "A": 150, "S": 200},
    ),
    AffixDefinition(
        "basic_attack_damage_bonus",
        "普通攻击伤害加成",
        STAT_BASIC_ATTACK_DAMAGE_BONUS,
        {"C": 300, "B": 600, "A": 800, "S": 1000},
    ),
    AffixDefinition(
        "skill_damage_bonus",
        "技能伤害加成",
        STAT_SKILL_DAMAGE_BONUS,
        {"C": 500, "B": 700, "A": 900, "S": 1200},
    ),
)
_AFFIX_BY_KEY = {definition.key: definition for definition in _AFFIX_DEFINITIONS}
_QUALITY_WEIGHTS = (("C", 30), ("B", 30), ("A", 25), ("S", 15))


def normalize_artifact_type(artifact_type: str) -> str:
    cleaned = artifact_type.strip()
    return cleaned if cleaned in _ARTIFACT_TYPES else ""


def artifact_definitions() -> tuple[ArtifactDefinition, ...]:
    return _ARTIFACT_DEFINITIONS


def artifact_definition_by_type(artifact_type: str) -> ArtifactDefinition | None:
    normalized = normalize_artifact_type(artifact_type)
    for definition in _ARTIFACT_DEFINITIONS:
        if definition.artifact_type == normalized:
            return definition
    return None


def artifact_definition_by_text(text: str) -> ArtifactDefinition | None:
    normalized = text.strip().lower().removesuffix("神器")
    key = {
        "1": "裂刃",
        "裂刃": "裂刃",
        "riftblade": "裂刃",
        "2": "咒纹",
        "咒纹": "咒纹",
        "hexspirit": "咒纹",
        "3": "磐守",
        "磐守": "磐守",
        "bulwark": "磐守",
    }.get(normalized)
    if key is None:
        return None
    return artifact_definition_by_type(key)


def normalize_affix_quality(quality: str) -> str:
    cleaned = quality.strip().upper()
    return cleaned if cleaned in {"C", "B", "A", "S"} else "C"


def normalize_artifact_level(level: int) -> int:
    return max(0, min(level, ARTIFACT_MAX_LEVEL))


def normalize_user_artifact(artifact: UserArtifact) -> UserArtifact:
    return replace(
        artifact,
        artifact_type=normalize_artifact_type(artifact.artifact_type),
        level=normalize_artifact_level(artifact.level),
        fail_bonus_percent=max(0, artifact.fail_bonus_percent),
        breakthrough_level=max(0, artifact.breakthrough_level),
        breakthrough_fail_bonus_percent=max(
            0, artifact.breakthrough_fail_bonus_percent
        ),
        affixes=tuple(
            replace(affix, quality=normalize_affix_quality(affix.quality))
            for affix in artifact.affixes
        ),
    )


def _fixed_growth_for_level(artifact_type: str, level: int) -> RoleStats:
    index = max(0, (normalize_artifact_level(level) - 1) // 3)
    index = min(index, len(_PERCENT_GROWTH) - 1)
    normalized = normalize_artifact_type(artifact_type)
    if normalized == "咒纹":
        return RoleStats(
            skill_attack_power=_HEXSPIRIT_SKILL_ATTACK_GROWTH[index],
            skill_damage_bonus=_PERCENT_GROWTH[index],
        )
    if normalized == "磐守":
        return RoleStats(
            attack_power=_BULWARK_ATTACK_GROWTH[index],
            max_hp_bonus=_PERCENT_GROWTH[index],
        )
    return RoleStats(
        attack_power=_RIFTBLADE_ATTACK_GROWTH[index],
        crit_damage=_PERCENT_GROWTH[index],
    )


def raw_artifact_fixed_stats(artifact_type: str, level: int) -> RoleStats:
    normalized_level = normalize_artifact_level(level)
    normalized_type = normalize_artifact_type(artifact_type)
    if normalized_type == "咒纹":
        stats = RoleStats(skill_attack_power=80, skill_damage_bonus=1000)
    elif normalized_type == "磐守":
        stats = RoleStats(attack_power=80, max_hp_bonus=2000)
    else:
        stats = RoleStats(attack_power=50, crit_damage=2500)
    for current in range(1, normalized_level + 1):
        stats = stats.add(_fixed_growth_for_level(normalized_type, current))
    return stats


def artifact_fixed_stats(artifact_type: str, level: int) -> RoleStats:
    return raw_artifact_fixed_stats(artifact_type, level).normalize()


def artifact_total_damage_bonus_base(level: int) -> int:
    return 1000 + normalize_artifact_level(level) * 100


def artifact_total_damage_bonus_with_breakthrough(
    level: int, breakthrough_level: int
) -> int:
    bonus = artifact_total_damage_bonus_base(level)
    if breakthrough_level <= 0:
        return bonus
    if (
        breakthrough_level
        > (_INT64_MAX - bonus) // ARTIFACT_BREAKTHROUGH_DAMAGE_BONUS_PER_LEVEL
    ):
        return _INT64_MAX
    return bonus + breakthrough_level * ARTIFACT_BREAKTHROUGH_DAMAGE_BONUS_PER_LEVEL


def artifact_total_damage_bonus(level: int) -> int:
    return artifact_total_damage_bonus_with_breakthrough(level, 0)


def _clamp_percent(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))


def artifact_breakthrough_success_chance(fail_bonus_percent: int) -> int:
    cleaned = max(0, fail_bonus_percent)
    return _clamp_percent(ARTIFACT_BREAKTHROUGH_BASE_SUCCESS_PERCENT + cleaned, 0, 100)


def artifact_breakthrough_next_fail_bonus(fail_bonus_percent: int) -> int:
    cleaned = max(0, fail_bonus_percent)
    return _clamp_percent(
        cleaned + ARTIFACT_BREAKTHROUGH_FAIL_INCREASE_PERCENT,
        0,
        ARTIFACT_BREAKTHROUGH_MAX_FAIL_BONUS_PERCENT,
    )


def artifact_affix_count(level: int) -> int:
    return 1 + normalize_artifact_level(level) // 3


def artifact_enhance_requirement(
    target_level: int,
) -> ArtifactEnhanceRequirementResult | None:
    if target_level < 1 or target_level > ARTIFACT_MAX_LEVEL:
        return None
    index = (target_level - 1) // 3
    if index < 0 or index >= len(_ENHANCE_SEGMENTS):
        return None
    _, base, fail_add, dust, star = _ENHANCE_SEGMENTS[index]
    if star <= 0:
        star = ARTIFACT_ENHANCE_STAR_DUST_COST
    return ArtifactEnhanceRequirementResult(
        target_level=target_level,
        base_success_percent=base,
        fail_bonus_percent=fail_add,
        dust_cost=dust,
        star_dust_cost=star,
    )


def artifact_random_affix_pool() -> tuple[AffixDefinition, ...]:
    return tuple(
        definition
        for definition in _AFFIX_DEFINITIONS
        if definition.stat_key != STAT_TOTAL_DAMAGE_BONUS
    )


def _random_quality(rng: random.Random) -> str:
    total = sum(weight for _, weight in _QUALITY_WEIGHTS if weight > 0)
    if total <= 0:
        return "C"
    roll = rng.randrange(total)
    current = 0
    for quality, weight in _QUALITY_WEIGHTS:
        if weight <= 0:
            continue
        current += weight
        if roll < current:
            return normalize_affix_quality(quality)
    return "C"


def new_artifact_random_affix(rng: random.Random | None = None) -> AffixInstance:
    pool = artifact_random_affix_pool()
    if not pool:
        return AffixInstance()
    generator = rng or random.Random()
    definition = pool[generator.randrange(len(pool))]
    quality = _random_quality(generator)
    return AffixInstance(
        key=definition.key,
        quality=quality,
        value=definition.values[quality],
    )


def raw_artifact_affix_stats(affixes: tuple[AffixInstance, ...]) -> RoleStats:
    stats = RoleStats()
    for affix in affixes:
        if not affix.key:
            continue
        definition = _AFFIX_BY_KEY.get(affix.key)
        if definition is None or definition.stat_key == STAT_TOTAL_DAMAGE_BONUS:
            continue
        value = affix.value
        if value == 0:
            value = definition.values[normalize_affix_quality(affix.quality)]
        stats = stats.with_stat(definition.stat_key, value)
    return stats


def artifact_affix_stats(affixes: tuple[AffixInstance, ...]) -> RoleStats:
    return raw_artifact_affix_stats(affixes).normalize()


def artifact_success_chance(base_percent: int, fail_bonus_percent: int) -> int:
    return _clamp_percent(base_percent + fail_bonus_percent, 0, 100)


def artifact_next_fail_bonus(
    base_percent: int, current_fail_bonus: int, add_percent: int
) -> int:
    max_bonus = max(0, 100 - base_percent)
    return _clamp_percent(current_fail_bonus + add_percent, 0, max_bonus)


def raw_artifact_role_stats_for_pet_type(
    artifact: UserArtifact | None, pet_type: str
) -> RoleStats:
    if artifact is None:
        return RoleStats()
    normalized_type = normalize_artifact_type(artifact.artifact_type)
    if not normalized_type or normalized_type != normalize_artifact_type(pet_type):
        return RoleStats()
    normalized = normalize_user_artifact(artifact)
    stats = raw_artifact_fixed_stats(normalized.artifact_type, normalized.level)
    stats = stats.add(raw_artifact_affix_stats(normalized.affixes))
    return replace(
        stats,
        total_damage_bonus=stats.total_damage_bonus
        + artifact_total_damage_bonus_with_breakthrough(
            normalized.level, normalized.breakthrough_level
        ),
    )


def artifact_role_stats_for_pet_type(
    artifact: UserArtifact | None, pet_type: str
) -> RoleStats:
    return raw_artifact_role_stats_for_pet_type(artifact, pet_type).normalize()


def _decode_affixes(raw: Any) -> tuple[AffixInstance, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, list):
        return ()
    affixes: list[AffixInstance] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        affixes.append(
            AffixInstance(
                key=str(item.get("key", "")),
                quality=str(item.get("quality", "C")),
                value=_int_value(item.get("value", 0)),
            )
        )
    return tuple(affixes)


def _int_value(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _encode_affixes(affixes: tuple[AffixInstance, ...]) -> str:
    return json.dumps(
        [
            {"key": affix.key, "quality": affix.quality, "value": affix.value}
            for affix in affixes
        ],
        ensure_ascii=False,
    )


def _row_to_artifact(row: asyncpg.Record) -> UserArtifact:
    return normalize_user_artifact(
        UserArtifact(
            season_id=str(row["season_id"]),
            group_id=int(row["group_id"]),
            qq_id=int(row["qq_id"]),
            artifact_type=str(row["artifact_type"]),
            level=int(row["level"]),
            fail_bonus_percent=int(row["fail_bonus_percent"]),
            breakthrough_level=int(row["breakthrough_level"]),
            breakthrough_fail_bonus_percent=int(row["breakthrough_fail_bonus_percent"]),
            affixes=_decode_affixes(row["affixes"]),
        )
    )


_ARTIFACT_COLUMNS = (
    "season_id, group_id, qq_id, artifact_type, level, fail_bonus_percent, "
    "breakthrough_level, breakthrough_fail_bonus_percent, affixes"
)


def _build_status(  # noqa: PLR0913, PLR0917
    season_id: str,
    group_id: int,
    qq_id: int,
    season_level: int,
    artifact: UserArtifact | None,
    unlocked_types: tuple[str, ...],
) -> ArtifactStatus:
    unlocked = season_level >= SEASON_ARTIFACT_UNLOCK_LEVEL
    status = ArtifactStatus(
        season_id=season_id,
        group_id=group_id,
        qq_id=qq_id,
        season_level=season_level,
        unlocked=unlocked,
        unlocked_artifact_types=unlocked_types,
    )
    if artifact is None:
        return status
    normalized = normalize_user_artifact(artifact)
    if not normalized.artifact_type:
        return status
    definition = artifact_definition_by_type(normalized.artifact_type)
    if definition is None:
        return status
    next_requirement = artifact_enhance_requirement(normalized.level + 1)
    effective = 0
    if next_requirement is not None:
        effective = artifact_success_chance(
            next_requirement.base_success_percent,
            normalized.fail_bonus_percent,
        )
    return replace(
        status,
        selected=True,
        artifact=normalized,
        definition=definition,
        fixed_stats=artifact_fixed_stats(normalized.artifact_type, normalized.level),
        total_damage_bonus=artifact_total_damage_bonus_with_breakthrough(
            normalized.level, normalized.breakthrough_level
        ),
        affix_stats=artifact_affix_stats(normalized.affixes),
        next_requirement=next_requirement,
        effective_success_percent=effective,
        breakthrough_success_percent=artifact_breakthrough_success_chance(
            normalized.breakthrough_fail_bonus_percent
        ),
    )


def build_artifact_status_from_artifact(
    season_level: int, artifact: UserArtifact | None
) -> ArtifactStatus:
    if artifact is None:
        return _build_status("", 0, 0, season_level, None, ())
    normalized = normalize_user_artifact(artifact)
    return _build_status(
        normalized.season_id,
        normalized.group_id,
        normalized.qq_id,
        season_level,
        normalized,
        (normalized.artifact_type,) if normalized.artifact_type else (),
    )


async def _get_unlocked_types_tx(
    conn: asyncpg.Connection, season_id: str, group_id: int, qq_id: int
) -> tuple[str, ...]:
    rows = await conn.fetch(
        "SELECT artifact_type FROM season_user_artifacts "
        "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
        "ORDER BY artifact_type ASC",
        season_id,
        group_id,
        qq_id,
    )
    types: list[str] = []
    for row in rows:
        normalized = normalize_artifact_type(str(row["artifact_type"]))
        if normalized and normalized not in types:
            types.append(normalized)
    return tuple(types)


async def _get_artifact_tx(
    conn: asyncpg.Connection,
    season_id: str,
    group_id: int,
    qq_id: int,
    *,
    for_update: bool = False,
) -> UserArtifact | None:
    suffix = " FOR UPDATE" if for_update else ""
    row = await conn.fetchrow(
        f"SELECT {_ARTIFACT_COLUMNS} FROM season_user_artifacts "
        "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
        f"AND active = true{suffix}",
        season_id,
        group_id,
        qq_id,
    )
    return _row_to_artifact(row) if row is not None else None


async def get_artifact_status(
    season: ActiveSeason, group_id: int, qq_id: int
) -> ArtifactStatus:
    progress: Progress = await get_progress(season, group_id, qq_id)
    if progress.level < SEASON_ARTIFACT_UNLOCK_LEVEL:
        return _build_status(
            progress.season_id,
            group_id,
            qq_id,
            progress.level,
            None,
            (),
        )
    pool = await get_pool()
    async with pool.acquire() as conn:
        artifact = await _get_artifact_tx(conn, progress.season_id, group_id, qq_id)
        unlocked_types = await _get_unlocked_types_tx(
            conn, progress.season_id, group_id, qq_id
        )
    return _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        unlocked_types,
    )


async def _find_dust_goods_id_tx(conn: asyncpg.Connection) -> int:
    value = await conn.fetchval(
        "SELECT id FROM goods WHERE uuid = $1 OR name = $1 "
        "ORDER BY (uuid = $1) DESC, id LIMIT 1",
        RIFT_DUST_GOODS_UUID,
    )
    if value is None:
        raise SeasonGoodsNotFoundError
    return int(value)


async def _spend_artifact_cost_tx(  # noqa: PLR0913
    conn: asyncpg.Connection,
    group_id: int,
    qq_id: int,
    *,
    dust_cost: int,
    star_dust_cost: int,
    action_kind: str,
) -> int:
    if dust_cost > 0:
        goods_id = await _find_dust_goods_id_tx(conn)
        row = await conn.fetchrow(
            "UPDATE user_items SET quantity = quantity - $4, updated_at = now() "
            "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3 "
            "AND quantity >= $4 RETURNING quantity",
            group_id,
            qq_id,
            goods_id,
            dust_cost,
        )
        if row is None:
            raise ItemNotFoundError
        if int(row["quantity"]) == 0:
            await conn.execute(
                "DELETE FROM user_items "
                "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3",
                group_id,
                qq_id,
                goods_id,
            )
        await conn.execute(
            "INSERT INTO item_ledger "
            "(group_id, qq_id, goods_id, quantity, gold, kind) "
            "VALUES ($1, $2, $3, $4, 0, $5)",
            group_id,
            qq_id,
            goods_id,
            -dust_cost,
            action_kind,
        )
    if star_dust_cost > 0:
        row = await conn.fetchrow(
            "UPDATE user_accounts "
            "SET gold = gold - $1, spent_gold = spent_gold + $1, updated_at = now() "
            "WHERE group_id = $2 AND qq_id = $3 AND gold >= $1 RETURNING gold",
            star_dust_cost,
            group_id,
            qq_id,
        )
        if row is None:
            raise InsufficientGoldError
        await conn.execute(
            "INSERT INTO coin_ledger "
            "(group_id, qq_id, delta, balance_after, kind, source) "
            "VALUES ($1, $2, $3, $4, $5, $5)",
            group_id,
            qq_id,
            -star_dust_cost,
            int(row["gold"]),
            action_kind,
        )
    return 0


async def select_artifact(
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    text: str,
    *,
    rng: random.Random | None = None,
) -> ArtifactStatus:
    validate_identity(group_id, qq_id)
    progress = await get_progress(season, group_id, qq_id)
    status = _build_status(
        progress.season_id, group_id, qq_id, progress.level, None, ()
    )
    if not status.unlocked:
        raise ArtifactLockedError
    definition = artifact_definition_by_text(text)
    if definition is None:
        raise ArtifactInvalidTypeError
    affix = new_artifact_random_affix(rng)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        existing = await _get_artifact_tx(
            conn, progress.season_id, group_id, qq_id, for_update=True
        )
        if existing is not None:
            raise ArtifactAlreadySelectedError
        row = await conn.fetchrow(
            "INSERT INTO season_user_artifacts "
            "(season_id, group_id, qq_id, artifact_type, level, fail_bonus_percent, "
            "breakthrough_level, breakthrough_fail_bonus_percent, affixes, active) "
            "VALUES ($1, $2, $3, $4, 0, 0, 0, 0, $5::jsonb, true) "
            "ON CONFLICT (season_id, group_id, qq_id, artifact_type) "
            "DO UPDATE SET active = true, updated_at = now() "
            f"RETURNING {_ARTIFACT_COLUMNS}",
            progress.season_id,
            group_id,
            qq_id,
            definition.artifact_type,
            _encode_affixes((affix,)),
        )
        unlocked_types = await _get_unlocked_types_tx(
            conn, progress.season_id, group_id, qq_id
        )
    artifact = _row_to_artifact(row)
    if definition.artifact_type not in unlocked_types:
        unlocked_types = (*unlocked_types, definition.artifact_type)
    return _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        unlocked_types,
    )


async def enhance_artifact(
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    *,
    roll: Callable[[int], bool] | None = None,
    rng: random.Random | None = None,
) -> EnhanceArtifactResult:
    validate_identity(group_id, qq_id)
    progress = await get_progress(season, group_id, qq_id)
    if progress.level < SEASON_ARTIFACT_UNLOCK_LEVEL:
        raise ArtifactLockedError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        current = await _get_artifact_tx(
            conn, progress.season_id, group_id, qq_id, for_update=True
        )
        if current is None:
            raise ArtifactNotSelectedError
        if current.level >= ARTIFACT_MAX_LEVEL:
            raise ArtifactMaxedError
        target_level = current.level + 1
        requirement = artifact_enhance_requirement(target_level)
        if requirement is None:
            raise ArtifactMaxedError
        chance = artifact_success_chance(
            requirement.base_success_percent, current.fail_bonus_percent
        )
        generator = rng or random.Random()
        success = (
            roll(chance)
            if roll is not None
            else generator.randrange(_PERCENT_ROLL_RANGE) < chance
        )
        next_fail_bonus = 0
        added_affix: AffixInstance | None = None
        next_affixes = list(current.affixes)
        if success:
            if artifact_affix_count(target_level) > len(next_affixes):
                added_affix = new_artifact_random_affix(generator)
                next_affixes.append(added_affix)
        else:
            next_fail_bonus = artifact_next_fail_bonus(
                requirement.base_success_percent,
                current.fail_bonus_percent,
                requirement.fail_bonus_percent,
            )
        await _spend_artifact_cost_tx(
            conn,
            group_id,
            qq_id,
            dust_cost=requirement.dust_cost,
            star_dust_cost=requirement.star_dust_cost,
            action_kind=SEASON_ARTIFACT_ENHANCE_SOURCE,
        )
        next_level = target_level if success else current.level
        row = await conn.fetchrow(
            "UPDATE season_user_artifacts SET level = $5, "
            "fail_bonus_percent = $6, affixes = $7::jsonb, updated_at = now() "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
            "AND artifact_type = $4 AND active = true "
            f"RETURNING {_ARTIFACT_COLUMNS}",
            progress.season_id,
            group_id,
            qq_id,
            current.artifact_type,
            next_level,
            next_fail_bonus,
            _encode_affixes(tuple(next_affixes)),
        )
        if row is None:
            raise ArtifactStateChangedError
        artifact = _row_to_artifact(row)
    next_status = _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        (artifact.artifact_type,),
    )
    return EnhanceArtifactResult(
        artifact=next_status,
        requirement=requirement,
        chance_percent=chance,
        success=success,
        added_affix=added_affix,
    )


async def breakthrough_artifact(
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    *,
    roll: int | None = None,
    rng: random.Random | None = None,
) -> BreakthroughArtifactResult:
    validate_identity(group_id, qq_id)
    progress = await get_progress(season, group_id, qq_id)
    if progress.level < SEASON_ARTIFACT_UNLOCK_LEVEL:
        raise ArtifactLockedError
    roll_value = (
        roll
        if roll is not None
        else (rng or random.Random()).randrange(_PERCENT_ROLL_RANGE)
    )
    if roll_value < 0 or roll_value >= _PERCENT_ROLL_RANGE:
        raise ArtifactInvalidBreakthroughRollError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        current = await _get_artifact_tx(
            conn, progress.season_id, group_id, qq_id, for_update=True
        )
        if current is None:
            raise ArtifactNotSelectedError
        if current.level < ARTIFACT_MAX_LEVEL:
            raise ArtifactBreakthroughRequiresMaxLevelError
        chance = artifact_breakthrough_success_chance(
            current.breakthrough_fail_bonus_percent
        )
        success = roll_value < chance
        if success and current.breakthrough_level >= _INT64_MAX:
            raise ArtifactBreakthroughOverflowError
        await _spend_artifact_cost_tx(
            conn,
            group_id,
            qq_id,
            dust_cost=ARTIFACT_BREAKTHROUGH_DUST_COST,
            star_dust_cost=ARTIFACT_BREAKTHROUGH_STAR_DUST_COST,
            action_kind=SEASON_ARTIFACT_BREAKTHROUGH_SOURCE,
        )
        next_breakthrough = current.breakthrough_level + (1 if success else 0)
        next_fail = (
            0
            if success
            else artifact_breakthrough_next_fail_bonus(
                current.breakthrough_fail_bonus_percent
            )
        )
        row = await conn.fetchrow(
            "UPDATE season_user_artifacts "
            "SET breakthrough_level = $5, "
            "breakthrough_fail_bonus_percent = $6, updated_at = now() "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
            "AND artifact_type = $4 AND active = true "
            f"RETURNING {_ARTIFACT_COLUMNS}",
            progress.season_id,
            group_id,
            qq_id,
            current.artifact_type,
            next_breakthrough,
            next_fail,
        )
        if row is None:
            raise ArtifactStateChangedError
        artifact = _row_to_artifact(row)
    next_status = _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        (artifact.artifact_type,),
    )
    return BreakthroughArtifactResult(
        artifact=next_status,
        chance_percent=chance,
        success=success,
    )


async def reroll_artifact_affix(
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    slot: int,
    *,
    rng: random.Random | None = None,
) -> ArtifactStatus:
    validate_identity(group_id, qq_id)
    progress = await get_progress(season, group_id, qq_id)
    if progress.level < SEASON_ARTIFACT_UNLOCK_LEVEL:
        raise ArtifactLockedError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        current = await _get_artifact_tx(
            conn, progress.season_id, group_id, qq_id, for_update=True
        )
        if current is None:
            raise ArtifactNotSelectedError
        if slot < 1 or slot > len(current.affixes):
            raise ArtifactInvalidAffixSlotError
        await _spend_artifact_cost_tx(
            conn,
            group_id,
            qq_id,
            dust_cost=ARTIFACT_REROLL_DUST_COST,
            star_dust_cost=ARTIFACT_REROLL_STAR_DUST_COST,
            action_kind=SEASON_ARTIFACT_REROLL_SOURCE,
        )
        next_affixes = list(current.affixes)
        next_affixes[slot - 1] = new_artifact_random_affix(rng)
        row = await conn.fetchrow(
            "UPDATE season_user_artifacts SET affixes = $5::jsonb, "
            "updated_at = now() "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
            "AND artifact_type = $4 AND active = true "
            f"RETURNING {_ARTIFACT_COLUMNS}",
            progress.season_id,
            group_id,
            qq_id,
            current.artifact_type,
            _encode_affixes(tuple(next_affixes)),
        )
        if row is None:
            raise ArtifactStateChangedError
        artifact = _row_to_artifact(row)
    return _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        (artifact.artifact_type,),
    )


async def switch_artifact(
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    text: str,
    *,
    rng: random.Random | None = None,
) -> ArtifactStatus:
    validate_identity(group_id, qq_id)
    progress = await get_progress(season, group_id, qq_id)
    status = _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        None,
        (),
    )
    if not status.unlocked:
        raise ArtifactLockedError
    pool = await get_pool()
    async with pool.acquire() as conn:
        artifact = await _get_artifact_tx(conn, progress.season_id, group_id, qq_id)
    status = _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        (),
    )
    if not status.selected:
        raise ArtifactNotSelectedError
    definition = artifact_definition_by_text(text)
    if definition is None:
        raise ArtifactInvalidTypeError
    if (
        artifact is not None
        and normalize_artifact_type(artifact.artifact_type) == definition.artifact_type
    ):
        raise ArtifactAlreadySelectedError
    new_affix = new_artifact_random_affix(rng)
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        current = await _get_artifact_tx(
            conn, progress.season_id, group_id, qq_id, for_update=True
        )
        if current is None:
            raise ArtifactStateChangedError
        if current.artifact_type == definition.artifact_type:
            raise ArtifactAlreadySelectedError
        unlocked_types = await _get_unlocked_types_tx(
            conn, progress.season_id, group_id, qq_id
        )
        target_unlocked = definition.artifact_type in unlocked_types
        dust_cost = 0
        star_cost = 0
        if not target_unlocked:
            dust_cost = ARTIFACT_SWITCH_UNLOCK_DUST_COST
            star_cost = ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST
            await _spend_artifact_cost_tx(
                conn,
                group_id,
                qq_id,
                dust_cost=dust_cost,
                star_dust_cost=star_cost,
                action_kind=SEASON_ARTIFACT_SWITCH_SOURCE,
            )
        await conn.execute(
            "UPDATE season_user_artifacts SET active = false, updated_at = now() "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
            "AND active = true",
            progress.season_id,
            group_id,
            qq_id,
        )
        row = await conn.fetchrow(
            "INSERT INTO season_user_artifacts "
            "(season_id, group_id, qq_id, artifact_type, level, fail_bonus_percent, "
            "breakthrough_level, breakthrough_fail_bonus_percent, affixes, active) "
            "VALUES ($1, $2, $3, $4, 0, 0, 0, 0, $5::jsonb, true) "
            "ON CONFLICT (season_id, group_id, qq_id, artifact_type) "
            "DO UPDATE SET active = true, updated_at = now() "
            f"RETURNING {_ARTIFACT_COLUMNS}",
            progress.season_id,
            group_id,
            qq_id,
            definition.artifact_type,
            _encode_affixes((new_affix,)),
        )
        if row is None:
            raise ArtifactStateChangedError
        artifact = _row_to_artifact(row)
    next_types = list(unlocked_types)
    if definition.artifact_type not in next_types:
        next_types.append(definition.artifact_type)
    next_status = _build_status(
        progress.season_id,
        group_id,
        qq_id,
        progress.level,
        artifact,
        tuple(next_types),
    )
    return replace(
        next_status,
        switch_info=ArtifactSwitchInfo(
            newly_unlocked=not target_unlocked,
            dust_cost=dust_cost,
            star_dust_cost=star_cost,
        ),
    )


def _resolve_definition(status: ArtifactStatus) -> ArtifactDefinition:
    if status.definition.name:
        return status.definition
    if status.artifact is not None:
        resolved = artifact_definition_by_type(status.artifact.artifact_type)
        if resolved is not None:
            return resolved
    return ArtifactDefinition("", "", "")


def _artifact_type_unlocked(status: ArtifactStatus, artifact_type: str) -> bool:
    normalized = normalize_artifact_type(artifact_type)
    if (
        status.artifact is not None
        and normalize_artifact_type(status.artifact.artifact_type) == normalized
    ):
        return True
    return any(
        normalize_artifact_type(item) == normalized
        for item in status.unlocked_artifact_types
    )


def format_artifact_affix(affix: AffixInstance) -> str:
    definition = _AFFIX_BY_KEY.get(affix.key)
    quality = normalize_affix_quality(affix.quality)
    if definition is not None:
        value = affix.value
        if value == 0:
            value = definition.values[quality]
        stat_def = stat_definition(definition.stat_key)
        if stat_def is not None:
            formatted = format_signed_stat_value(value, stat_def)
            return f"{definition.name} {quality} {formatted}"
        return f"{definition.name} {quality} {format_signed_raw_value(value)}"
    return f"{affix.key.strip()} {quality} {format_signed_raw_value(affix.value)}"


def format_artifact_reset_reward_text(level: int) -> str:
    reward = 0
    if level >= ARTIFACT_MAX_LEVEL:
        reward = 3
    elif level >= ARTIFACT_MAX_LEVEL - 1:
        reward = 2
    elif level >= ARTIFACT_MAX_LEVEL - 2:
        reward = 1
    rule = (
        "Lv28 x1，Lv29 x2，Lv30 x3；按本赛季最高神器等级发放，不累计，"
        "赛季结束后发送到邮箱。"
    )
    if reward > 0:
        return f"赛季结束结算：按当前最高神器等级预计至少获得祝福火种 x{reward}。{rule}"
    return "赛季结束结算：Lv28 起可获得祝福火种奖励。" + rule


def format_artifact_selection_prompt() -> str:
    lines = ["赛季神器已开启，请选择神器类型："]
    for index, definition in enumerate(_ARTIFACT_DEFINITIONS, start=1):
        lines.append(
            f"{index}. {definition.type_name}：{definition.name}"
            f"（发送：赛季神器 {definition.type_name}）"
        )
    lines.append(
        "首次选择免费；之后可发送 切换神器 更换。首次切换到未解锁神器时，"
        f"需消耗{RIFT_DUST_GOODS_NAME} x{ARTIFACT_SWITCH_UNLOCK_DUST_COST}、"
        f"星尘 x{ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST}完成解锁；"
        "已解锁神器之间切换免费。"
    )
    lines.append("每种神器的等级、强化失败加成、突破进度和词条独立保留。")
    lines.append("Lv28 起的神器结算奖励会发送到邮箱。")
    return "\n".join(lines)


def format_artifact_conversation_prompt() -> str:
    lines = ["赛季神器已开启，请回复神器序号或类型。"]
    for index, definition in enumerate(_ARTIFACT_DEFINITIONS, start=1):
        lines.append(f"{index}. {definition.type_name}：{definition.name}")
    lines.append(
        "首次选择免费；首次切换到其他神器时需解锁，"
        f"消耗{RIFT_DUST_GOODS_NAME} x{ARTIFACT_SWITCH_UNLOCK_DUST_COST}、"
        f"星尘 x{ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST}；已解锁神器之间切换免费。"
    )
    lines.append("每种神器的进度独立保留。")
    lines.append("30秒内回复序号或类型，发送 取消 可退出选择。")
    return "\n".join(lines)


def _artifact_switch_option_suffix(
    status: ArtifactStatus | None, artifact_type: str
) -> str:
    if (
        status is not None
        and status.artifact is not None
        and normalize_artifact_type(status.artifact.artifact_type) == artifact_type
    ):
        return "（当前生效）"
    if status is not None and _artifact_type_unlocked(status, artifact_type):
        return "（已解锁，切换免费）"
    return (
        f"（未解锁，首次解锁需{RIFT_DUST_GOODS_NAME} x"
        f"{ARTIFACT_SWITCH_UNLOCK_DUST_COST}、星尘 x"
        f"{ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST}）"
    )


def format_artifact_switch_prompt(status: ArtifactStatus | None) -> str:
    lines = ["请选择要切换的赛季神器："]
    for index, definition in enumerate(_ARTIFACT_DEFINITIONS, start=1):
        lines.append(
            f"{index}. {definition.type_name}：{definition.name}"
            f"{_artifact_switch_option_suffix(status, definition.artifact_type)}"
        )
    if status is not None and status.selected:
        definition = _resolve_definition(status)
        if definition.name:
            lines.append(f"\n当前生效：{definition.name}（{definition.type_name}）")
    lines.append(
        "切换后目标神器立即生效；每种神器的等级、强化失败加成、突破次数、"
        "突破失败加成和词条独立保留。"
    )
    lines.append(
        "首次切换到未解锁神器："
        f"消耗{RIFT_DUST_GOODS_NAME} x{ARTIFACT_SWITCH_UNLOCK_DUST_COST}、"
        f"星尘 x{ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST}完成解锁；"
        "切换到已解锁神器：免费。"
    )
    lines.append("30秒内回复序号或类型，发送 取消 可退出选择。")
    return "\n".join(lines)


def format_artifact_next_requirement(status: ArtifactStatus) -> str:
    requirement = status.next_requirement
    if requirement is None:
        return "下次强化：已满级"
    chance = status.effective_success_percent
    if chance == 0:
        fail_bonus = status.artifact.fail_bonus_percent if status.artifact else 0
        chance = min(100, requirement.base_success_percent + fail_bonus)
    detail = f"基础 {requirement.base_success_percent}%"
    fail_bonus = status.artifact.fail_bonus_percent if status.artifact else 0
    if fail_bonus > 0:
        detail += f" + 失败加成 {fail_bonus}%"
    return (
        f"下次强化：Lv.{requirement.target_level}，成功率 {chance}%（{detail}），"
        f"消耗{RIFT_DUST_GOODS_NAME} x{requirement.dust_cost}，"
        f"星尘 x{requirement.star_dust_cost}"
    )


def format_artifact_breakthrough_status(status: ArtifactStatus | None) -> str:
    if status is None or not status.selected or status.artifact is None:
        return "突破：神器满级后开启。"
    breakthrough_level = max(0, status.artifact.breakthrough_level)
    chance = status.breakthrough_success_percent
    if chance <= 0:
        chance = artifact_breakthrough_success_chance(
            status.artifact.breakthrough_fail_bonus_percent
        )
    extra = artifact_total_damage_bonus_with_breakthrough(
        status.artifact.level, breakthrough_level
    ) - artifact_total_damage_bonus(status.artifact.level)
    dust_reward = (
        breakthrough_level * ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD
        if breakthrough_level <= _INT64_MAX // ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD
        else _INT64_MAX
    )
    capsule_reward = (
        breakthrough_level * ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD
        if breakthrough_level <= _INT64_MAX // ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD
        else _INT64_MAX
    )
    return (
        f"突破：+{breakthrough_level}（额外总伤害 "
        f"{format_signed_raw_value(extra, percent=True)}）\n"
        f"下次突破：成功率{chance}%，消耗{RIFT_DUST_GOODS_NAME} x"
        f"{ARTIFACT_BREAKTHROUGH_DUST_COST}、星尘 x"
        f"{ARTIFACT_BREAKTHROUGH_STAR_DUST_COST}\n"
        f"突破返还预计：{RIFT_DUST_GOODS_NAME} x{dust_reward}、"
        f"经验胶囊 x{capsule_reward}（赛季结束邮件）"
    )


def format_artifact_status(status: ArtifactStatus | None) -> str:
    if status is None:
        return "赛季系统暂不可用"
    if not status.unlocked:
        return "赛季神器将在赛季等级 Lv50 开放。"
    if not status.selected or status.artifact is None:
        return format_artifact_selection_prompt()
    definition = _resolve_definition(status)
    lines = [
        f"赛季神器：{definition.name}（{definition.type_name}）",
        f"等级：Lv.{status.artifact.level}/{ARTIFACT_MAX_LEVEL}",
        f"固定属性：{format_stats_delta(status.fixed_stats)}",
        "同类型宠物登场：总伤害 "
        f"{format_signed_raw_value(status.total_damage_bonus, percent=True)}",
    ]
    if status.next_requirement is not None:
        lines.append(format_artifact_next_requirement(status))
        lines.append(f"突破：Lv.{ARTIFACT_MAX_LEVEL} 后开启")
    else:
        lines.append("下次强化：已满级")
        lines.append(format_artifact_breakthrough_status(status))
    if status.artifact.affixes:
        affix_lines = [
            f"{index}. {format_artifact_affix(affix)}"
            for index, affix in enumerate(status.artifact.affixes, start=1)
        ]
        lines.append("附魔词条：\n" + "\n".join(affix_lines))
    else:
        lines.append("附魔词条：暂无")
    lines.append("")
    lines.append("发送：强化神器")
    if status.artifact.level >= ARTIFACT_MAX_LEVEL:
        lines.append("发送：突破神器")
    lines.extend(
        [
            "发送：洗练神器词条[序号]",
            "发送：切换神器",
            "切换规则：首次切换到未解锁神器需消耗"
            f"{RIFT_DUST_GOODS_NAME} x{ARTIFACT_SWITCH_UNLOCK_DUST_COST}、"
            f"星尘 x{ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST}完成解锁；"
            "已解锁神器之间切换免费。",
            format_artifact_reset_reward_text(status.artifact.level),
        ]
    )
    return "\n".join(lines)


def format_artifact_selected(status: ArtifactStatus | None) -> str:
    if status is None or not status.selected or status.artifact is None:
        return "赛季神器选择成功。"
    definition = _resolve_definition(status)
    return (
        f"已选择赛季神器：{definition.name}（{definition.type_name}）\n"
        "首次选择免费。之后可发送 切换神器 更换：首次切换到其他神器时需先解锁并"
        "消耗材料，已解锁神器之间切换免费；每种神器的进度都会保留。\n\n"
        f"{format_artifact_status(status)}"
    )


def format_artifact_switched(status: ArtifactStatus | None) -> str:
    if status is None or not status.selected or status.artifact is None:
        return "神器切换完成。"
    definition = _resolve_definition(status)
    if status.switch_info is not None and not status.switch_info.newly_unlocked:
        return (
            f"神器切换完成：{definition.name}（{definition.type_name}）已生效。\n"
            "本次切换免费：目标神器已解锁。\n"
            "原神器进度已保留，之后可随时免费切换回来。\n\n"
            f"{format_artifact_status(status)}"
        )
    dust_cost = ARTIFACT_SWITCH_UNLOCK_DUST_COST
    star_cost = ARTIFACT_SWITCH_UNLOCK_STAR_DUST_COST
    if status.switch_info is not None:
        if status.switch_info.dust_cost > 0:
            dust_cost = status.switch_info.dust_cost
        if status.switch_info.star_dust_cost > 0:
            star_cost = status.switch_info.star_dust_cost
    return (
        f"神器切换完成：{definition.name}（{definition.type_name}）已生效。\n"
        f"首次解锁消耗：{RIFT_DUST_GOODS_NAME} x{dust_cost}，星尘 x{star_cost}。\n"
        "该神器已解锁，之后切换回来无需再次消耗。\n"
        "原神器进度已保留。\n\n"
        f"{format_artifact_status(status)}"
    )


def format_enhance_artifact_result(result: EnhanceArtifactResult | None) -> str:
    if result is None:
        return "赛季神器暂时无法回应，请稍后再试。"
    status = result.artifact
    definition = _resolve_definition(status)
    name = definition.name
    verb = "强化成功" if result.success else "强化失败"
    lines = [
        f"{verb}：{name} Lv.{status.artifact.level if status.artifact else 0}",
        f"本次成功率：{result.chance_percent}%",
        f"消耗：{RIFT_DUST_GOODS_NAME} x{result.requirement.dust_cost}，"
        f"星尘 x{result.requirement.star_dust_cost}",
    ]
    if result.success:
        fixed_text = format_stats_delta(status.fixed_stats)
        if fixed_text == "暂无" and status.artifact is not None:
            fixed_text = format_stats_delta(
                artifact_fixed_stats(
                    status.artifact.artifact_type, status.artifact.level
                )
            )
        total_damage = status.total_damage_bonus
        if total_damage == 0 and status.artifact is not None:
            total_damage = artifact_total_damage_bonus(status.artifact.level)
        lines.append(f"强化后固定属性：{fixed_text}")
        lines.append(
            "强化后同类型宠物登场：总伤害 "
            f"{format_signed_raw_value(total_damage, percent=True)}"
        )
        if result.added_affix is not None:
            lines.append(f"新增附魔词条：{format_artifact_affix(result.added_affix)}")
        return "\n".join(lines)
    fail_bonus = status.artifact.fail_bonus_percent if status.artifact else 0
    lines.append(f"失败加成：{fail_bonus}%")
    return "\n".join(lines)


def format_breakthrough_artifact_result(
    result: BreakthroughArtifactResult | None,
) -> str:
    if result is None:
        return "赛季神器暂时无法回应，请稍后再试。"
    status = result.artifact
    name = _resolve_definition(status).name or "赛季神器"
    breakthrough_level = status.artifact.breakthrough_level if status.artifact else 0
    if result.success:
        lines = [f"突破成功：{name}，突破第{breakthrough_level}次"]
    else:
        lines = [f"突破失败：{name}"]
    lines.append(f"本次成功率：{result.chance_percent}%")
    lines.append(
        f"消耗：{RIFT_DUST_GOODS_NAME} x{ARTIFACT_BREAKTHROUGH_DUST_COST}，"
        f"星尘 x{ARTIFACT_BREAKTHROUGH_STAR_DUST_COST}"
    )
    if result.success:
        lines.append(
            "突破后同类型宠物登场：总伤害 "
            f"{format_signed_raw_value(status.total_damage_bonus, percent=True)}"
        )
        lines.append(
            f"赛季结束时邮箱奖励：{RIFT_DUST_GOODS_NAME} x"
            f"{ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD}、经验胶囊 x"
            f"{ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD}"
        )
    else:
        lines.append(f"下次成功率：{status.breakthrough_success_percent}%")
    return "\n".join(lines)


def format_reroll_artifact_affix_result(
    status: ArtifactStatus | None, slot: int
) -> str:
    lines = [
        f"洗练完成：第{slot}个词条",
        f"消耗：{RIFT_DUST_GOODS_NAME} x{ARTIFACT_REROLL_DUST_COST}，"
        f"星尘 x{ARTIFACT_REROLL_STAR_DUST_COST}",
    ]
    if (
        status is not None
        and status.artifact is not None
        and 1 <= slot <= len(status.artifact.affixes)
    ):
        lines.append(
            f"{slot}. {format_artifact_affix(status.artifact.affixes[slot - 1])}"
        )
    return "\n".join(lines)


def artifact_image_filename(artifact_type: str) -> str | None:
    return _THEME_ARTIFACT_IMAGE_BY_TYPE.get(normalize_artifact_type(artifact_type))
