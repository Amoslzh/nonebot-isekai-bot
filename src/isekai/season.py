from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from isekai.character import (
    PERCENT_SCALE,
    STAT_CRIT_RATE,
    STAT_MAX_HP_BONUS,
    STAT_SKILL_DAMAGE_BONUS,
    RoleStats,
    format_schedule_stats_delta,
    format_stats_delta,
    stat_definition,
)
from isekai.db import get_pool
from isekai.economy import TZ_SHANGHAI, ShopError, ensure_account_tx
from isekai.item_effects import register_item_effect

if TYPE_CHECKING:
    import asyncpg

    from isekai.item_effects import UseContext

SEASON_MAX_LEVEL = 100
SEASON_DAILY_BASE_XP_LIMIT = 90
SEASON_ARTIFACT_UNLOCK_LEVEL = 50
SEASON_ARTIFACT_UNLOCK_NOTICE = (
    "赛季等级已到达50级，赛季神器已开启，可发送“赛季神器”查看。"
)
SEASON_SIGNIN_BASE_XP = 10
SEASON_SIGNIN_TASK_KEY = "signin.daily"
DEFAULT_DAILY_TASK_COUNT = 3
DAILY_TASK_BONUS_XP = 30
DAILY_TASK_RIFT_DUST_REWARD = 2
DAILY_TASK_ACTION_POWER_REWARD = 2
MAX_LEVEL_DAILY_TASK_REWARD_QUANTITY = 1
MAX_INT64 = 2**63 - 1
ARTIFACT_RESET_REWARD_MIN_LEVEL = 28
DEFAULT_SEASON_ID = "season_0"
DEFAULT_SEASON_NAME = "异界远征 S1"
ACTIVE_SEASON_STATUS = "active"
ENDED_SEASON_STATUS = "ended"

EXPEDITION_MARK_GOODS_UUID = "season-expedition-mark"
EXPEDITION_MARK_GOODS_NAME = "远征印记"
EXPEDITION_MARK_USE_HINT = (
    "远征印记用于赛季商店。\n"
    "发送 赛季商店 查看兑换；发送 赛季兑换 [序号/道具名] ?[数量] 兑换，"
    "也可用 远征兑换 或 遗产兑换。"
)
SEASON_RESET_REWARD_SOURCE = "SEASON_RESET_EXPEDITION_MARK"
RIFT_DUST_GOODS_UUID = "season-rift-dust"
RIFT_DUST_GOODS_NAME = "断界辉尘"
RIFT_DUST_USE_HINT = (
    "断界辉尘用于赛季神器。\n"
    "发送 赛季神器 查看；发送 强化神器 升级；"
    "发送 洗练神器词条[序号] 洗练指定词条。"
)
SEASON_ARTIFACT_ENHANCE_SOURCE = "SEASON_ARTIFACT_ENHANCE"
SEASON_ARTIFACT_REROLL_SOURCE = "SEASON_ARTIFACT_REROLL"
SEASON_ARTIFACT_SWITCH_SOURCE = "SEASON_ARTIFACT_SWITCH"
SEASON_ARTIFACT_SELECT_SOURCE = "SEASON_ARTIFACT_SELECT"
SEASON_ARTIFACT_DUST_DROP_SOURCE = "SEASON_ARTIFACT_DUST_DROP"
SEASON_DAILY_TASK_RIFT_DUST_SOURCE = "SEASON_DAILY_TASK_RIFT_DUST"
SEASON_ARTIFACT_BREAKTHROUGH_SOURCE = "SEASON_ARTIFACT_BREAKTHROUGH"
ARTIFACT_BREAKTHROUGH_CAPSULE_GOODS_UUID = "isekai-experience-capsule"
ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD = 100
ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD = 1
BLESSING_FIRE_GOODS_UUID = "season-blessing-fire"
BLESSING_FIRE_GOODS_NAME = "祝福火种"
DUST_BLESSING_GOODS_UUID = "season-dust-blessing"
DUST_BLESSING_GOODS_NAME = "辉尘祝福"
EXPERIENCE_FRUIT_GOODS_UUID = "isekai-tree-experience-fruit"
EXPERIENCE_FRUIT_GOODS_NAME = "经验果实"
SEASON_DAILY_TASK_MAX_LEVEL_REWARD_SOURCE = "SEASON_DAILY_TASK_MAX_LEVEL_REWARD"

_MID_LEVEL_START = 10
_HIGH_LEVEL_START = 90
_XP_REQUIRED_LOW = 10
_XP_REQUIRED_MID = 30
_XP_REQUIRED_HIGH = 120
_SEASON_ID_PATTERN = re.compile(r"^season_(\d+)$")
_SEASON_NAME_PATTERN = re.compile(r"S(\d+)")
_WEEKLY_THEME_ANCHOR = date(2026, 8, 3)
_SEASON_RESET_WARNING_LEAD = timedelta(minutes=10)
_SHANGHAI = ZoneInfo("Asia/Shanghai")


class SeasonError(Exception):
    pass


class InvalidXPError(ValueError):
    pass


class SeasonUnavailableError(SeasonError):
    pass


class InvalidIdentityError(SeasonError):
    pass


class NoTaskDefinitionsError(SeasonError):
    pass


class InvalidSeasonError(SeasonError):
    pass


class SeasonAlreadyActiveError(SeasonError):
    pass


class SeasonAlreadyExistsError(SeasonError):
    pass


class ArtifactLockedError(SeasonError):
    pass


class ArtifactInvalidTypeError(SeasonError):
    pass


class ArtifactAlreadySelectedError(SeasonError):
    pass


class ArtifactNotSelectedError(SeasonError):
    pass


class ArtifactMaxedError(SeasonError):
    pass


class ArtifactBreakthroughRequiresMaxLevelError(SeasonError):
    pass


class ArtifactStateChangedError(SeasonError):
    pass


class ArtifactInvalidBreakthroughRollError(SeasonError):
    pass


class ArtifactBreakthroughOverflowError(SeasonError):
    pass


class ArtifactInvalidAffixSlotError(SeasonError):
    pass


class SeasonGoodsNotFoundError(SeasonError):
    pass


@dataclass(frozen=True, slots=True)
class ActiveSeason:
    id: str
    name: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SeasonProgress:
    level: int
    current_xp: int
    required_xp: int


@dataclass(frozen=True, slots=True)
class Progress:
    season_id: str
    group_id: int
    qq_id: int
    total_xp: int
    level: int
    current_xp: int
    required_xp: int
    max_level: int = SEASON_MAX_LEVEL
    daily_base_xp: int = 0


@dataclass(frozen=True, slots=True)
class SeasonXPGrantResult:
    season_id: str
    season_name: str
    base_xp_awarded: int
    base_xp_capped: bool
    daily_base_xp_after: int
    level_before: int
    level_after: int
    total_xp_after: int
    capped: bool
    bonus_xp: int = 0
    bonus_xp_awarded: int = 0
    special_xp: int = 0
    special_xp_awarded: int = 0
    rift_dust_awarded: int = 0
    task_item_name: str = ""
    task_item_quantity: int = 0
    total_delta_xp: int = 0
    task_matched: bool = False
    task_key: str = ""
    task_title: str = ""
    task_claimed: bool = False
    task_already_claimed: bool = False


@dataclass(frozen=True, slots=True)
class BenefitTier:
    key: str
    name: str
    description: str
    min_level: int
    value: int


@dataclass(frozen=True, slots=True)
class Benefit:
    key: str
    name: str
    description: str
    min_level: int
    value: int


@dataclass(frozen=True, slots=True)
class BenefitsResult:
    season_id: str
    group_id: int
    qq_id: int
    level: int
    benefits: tuple[Benefit, ...]


@dataclass(frozen=True, slots=True)
class RegisteredBenefitsResult:
    season: ActiveSeason
    benefits: tuple[BenefitTier, ...]


@dataclass(frozen=True, slots=True)
class TaskDefinition:
    key: str
    title: str
    description: str
    base_xp: int = 0
    bonus_xp: int = DAILY_TASK_BONUS_XP


@dataclass(frozen=True, slots=True)
class DailyTask:
    season_id: str
    task_date: str
    group_id: int
    qq_id: int
    slot: int
    key: str
    title: str
    description: str
    base_xp: int
    bonus_xp: int
    claimed: bool


@dataclass(frozen=True, slots=True)
class DailyTasksResult:
    season_id: str
    date: str
    created: bool
    level: int
    rift_dust_reward: int
    tasks: tuple[DailyTask, ...]
    season_name: str = ""


@dataclass(frozen=True, slots=True)
class ResetSeasonRequest:
    new_season_id: str
    new_season_name: str = ""
    starts_at: datetime | None = None
    ends_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ResetSeasonResult:
    previous_season: ActiveSeason
    current_season: ActiveSeason
    reset_equipment_count: int
    rewarded_player_count: int
    season_reward_mail_count: int
    expedition_mark_count: int
    blessing_fire_count: int
    breakthrough_rift_dust_count: int
    breakthrough_experience_capsule_count: int
    notification_group_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ThemeBonusStatus:
    theme_name: str
    pet_type_name: str
    stats: RoleStats
    active: bool
    doubled: bool


@dataclass(frozen=True, slots=True)
class ThemeStatus:
    season: ThemeBonusStatus
    week: ThemeBonusStatus


BENEFIT_FARM_PLOT_EXTRA = "farm.plot.extra"
BENEFIT_MAX_STAMINA = "stamina.max"
BENEFIT_MAX_PARKING = "parking.max"
BENEFIT_PET_SEAL_CAPACITY = "pet.seal.capacity"
BENEFIT_STAMINA_RECOVERY = "stamina.recovery"
BENEFIT_ISEKAI_TREE_SLOT_EXTRA = "isekai_tree.slot.extra"
BENEFIT_ISEKAI_TREE_HARVEST_EXTRA = "isekai_tree.harvest.extra"
BENEFIT_DAILY_TASK_COUNT = "daily_task.count"
BENEFIT_DAILY_TASK_RIFT_DUST = "daily_task.rift_dust"
BENEFIT_CRIT_RATE = STAT_CRIT_RATE
BENEFIT_SKILL_DAMAGE_BONUS = STAT_SKILL_DAMAGE_BONUS
BENEFIT_MAX_HP_BONUS = STAT_MAX_HP_BONUS
BENEFIT_TREASURE_ACTION_POWER = "treasure.action_power"
BENEFIT_TREASURE_ACTION_POWER_RECOVERY = "treasure.action_power_recovery"
BENEFIT_SEASON_ARTIFACT = "season.artifact"
BENEFIT_SEASON_RESET_BLESSING = "season.reset.blessing_fire"

_CUMULATIVE_BENEFITS = frozenset(
    {
        BENEFIT_FARM_PLOT_EXTRA,
        BENEFIT_MAX_STAMINA,
        BENEFIT_MAX_PARKING,
        BENEFIT_PET_SEAL_CAPACITY,
        BENEFIT_STAMINA_RECOVERY,
        BENEFIT_ISEKAI_TREE_SLOT_EXTRA,
        BENEFIT_ISEKAI_TREE_HARVEST_EXTRA,
        BENEFIT_DAILY_TASK_COUNT,
        BENEFIT_DAILY_TASK_RIFT_DUST,
        BENEFIT_TREASURE_ACTION_POWER,
        BENEFIT_TREASURE_ACTION_POWER_RECOVERY,
        BENEFIT_CRIT_RATE,
        BENEFIT_SKILL_DAMAGE_BONUS,
        BENEFIT_MAX_HP_BONUS,
        BENEFIT_SEASON_RESET_BLESSING,
    }
)


def _tier(
    key: str, name: str, description: str, min_level: int, value: int = 0
) -> BenefitTier:
    return BenefitTier(key, name, description, min_level, value)


_BENEFIT_CATALOG: tuple[BenefitTier, ...] = (
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +1", 5, 1),
    _tier(BENEFIT_FARM_PLOT_EXTRA, "农场田地", "农场田地 +1", 10, 1),
    _tier(BENEFIT_ISEKAI_TREE_SLOT_EXTRA, "异界之树结果位", "异界之树结果位 +1", 11, 1),
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +1", 12, 1),
    _tier(
        BENEFIT_TREASURE_ACTION_POWER_RECOVERY,
        "秘境行动力恢复间隔",
        "秘境行动力恢复间隔 -5分钟",
        13,
        5,
    ),
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +2", 15, 2),
    _tier(BENEFIT_MAX_PARKING, "最大停车数", "最大停车数 +1", 16, 1),
    _tier(BENEFIT_PET_SEAL_CAPACITY, "封印位", "封印位 +1", 18, 1),
    _tier(BENEFIT_ISEKAI_TREE_SLOT_EXTRA, "异界之树结果位", "异界之树结果位 +1", 20, 1),
    _tier(
        BENEFIT_TREASURE_ACTION_POWER_RECOVERY,
        "秘境行动力恢复间隔",
        "秘境行动力恢复间隔 -5分钟",
        21,
        5,
    ),
    _tier(BENEFIT_TREASURE_ACTION_POWER, "秘境行动力", "秘境行动力 +1", 22, 1),
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +2", 24, 2),
    _tier(BENEFIT_FARM_PLOT_EXTRA, "农场田地", "农场田地 +1", 25, 1),
    _tier(
        BENEFIT_ISEKAI_TREE_HARVEST_EXTRA,
        "异界之树每日总收获次数",
        "异界之树每日收获总次数 +1",
        26,
        1,
    ),
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +2", 28, 2),
    _tier(BENEFIT_ISEKAI_TREE_SLOT_EXTRA, "异界之树结果位", "异界之树结果位 +1", 30, 1),
    _tier(
        BENEFIT_CRIT_RATE,
        "暴击率",
        "暴击率 +5%",
        35,
        PERCENT_SCALE * 5 // 100,
    ),
    _tier(BENEFIT_STAMINA_RECOVERY, "体力恢复间隔", "体力恢复间隔 -10分钟", 38, 10),
    _tier(
        BENEFIT_SKILL_DAMAGE_BONUS,
        "技能伤害",
        "技能伤害 +15%",
        40,
        PERCENT_SCALE * 15 // 100,
    ),
    _tier(
        BENEFIT_MAX_HP_BONUS,
        "生命值",
        "生命值 +20%",
        45,
        PERCENT_SCALE * 20 // 100,
    ),
    _tier(BENEFIT_STAMINA_RECOVERY, "体力恢复间隔", "体力恢复间隔 -10分钟", 48, 10),
    _tier(BENEFIT_DAILY_TASK_COUNT, "每日任务个数", "每日任务个数 +1", 49, 1),
    _tier(BENEFIT_SEASON_ARTIFACT, "赛季神器", "开放赛季神器", 50, 0),
    _tier(BENEFIT_TREASURE_ACTION_POWER, "秘境行动力", "秘境行动力 +2", 51, 2),
    _tier(
        BENEFIT_DAILY_TASK_RIFT_DUST,
        "每日任务奖励断界辉尘",
        "每日任务奖励断界辉尘 +2",
        52,
        2,
    ),
    _tier(
        BENEFIT_DAILY_TASK_RIFT_DUST,
        "每日任务奖励断界辉尘",
        "每日任务奖励断界辉尘 +2",
        54,
        2,
    ),
    _tier(
        BENEFIT_DAILY_TASK_RIFT_DUST,
        "每日任务奖励断界辉尘",
        "每日任务奖励断界辉尘 +2",
        56,
        2,
    ),
    _tier(
        BENEFIT_ISEKAI_TREE_HARVEST_EXTRA,
        "异界之树每日总收获次数",
        "异界之树每日收获总次数 +1",
        57,
        1,
    ),
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +2", 60, 2),
    _tier(
        BENEFIT_TREASURE_ACTION_POWER_RECOVERY,
        "秘境行动力恢复间隔",
        "秘境行动力恢复间隔 -5分钟",
        62,
        5,
    ),
    _tier(BENEFIT_DAILY_TASK_COUNT, "每日任务个数", "每日任务个数 +1", 65, 1),
    _tier(BENEFIT_MAX_STAMINA, "最大体力", "最大体力 +4", 70, 4),
    _tier(BENEFIT_STAMINA_RECOVERY, "体力恢复间隔", "体力恢复间隔 -10分钟", 80, 10),
    _tier(BENEFIT_TREASURE_ACTION_POWER, "秘境行动力", "秘境行动力 +2", 82, 2),
    _tier(
        BENEFIT_SEASON_RESET_BLESSING,
        "赛季重置祝福火种",
        "赛季重置时祝福火种 +1",
        95,
        1,
    ),
    _tier(
        BENEFIT_SEASON_RESET_BLESSING,
        "赛季重置祝福火种",
        "赛季重置时祝福火种 +1",
        100,
        1,
    ),
)

_TASK_CATALOG: tuple[TaskDefinition, ...] = (
    TaskDefinition("signin.daily", "完成签到", "发送 签到 完成一次每日签到", 1),
    TaskDefinition("farm.harvest", "收获成熟作物", "发送 收菜 收获一次成熟作物", 1),
    TaskDefinition("farm.plant", "播种一次", "发送 播种 种下一颗异界种子"),
    TaskDefinition("farm.water", "浇水一次", "发送 浇水 给作物减少成熟时间"),
    TaskDefinition("farm.steal", "偷菜成功", "发送 偷菜 @成员 成功偷取一次作物"),
    TaskDefinition("farm.order.submit", "提交农场订单", "提交一次农场订单换取星尘"),
    TaskDefinition("parking.park", "完成停车", "发送 停车 完成一次停车"),
    TaskDefinition("parking.collect", "完成收车", "发送 收车 或 一键收车 完成一次收车"),
    TaskDefinition(
        "starwish.mark", "刻印一次星符", "发送 刻印星符4236 完成一次星符刻印"
    ),
    TaskDefinition(
        "starwish.claim", "收取一次星尘回响", "发送 收取星尘回响 收取一次已揭晓回响"
    ),
    TaskDefinition(
        "lottery.rift_echo.listen",
        "聆听一次裂痕回响",
        "发送 聆听回响 或 十连回响 完成一次裂痕回响",
    ),
    TaskDefinition(
        "isekai.rift.defeat.green_water_spirit",
        "击败绿水灵",
        "参与异界裂痕并击败一次绿水灵",
        1,
    ),
    TaskDefinition(
        "isekai.rift.defeat.zombie_mushrooms",
        "击败僵尸蘑菇",
        "参与异界裂痕并击败一次僵尸蘑菇",
        1,
    ),
    TaskDefinition(
        "isekai.rift.defeat.forest_lord",
        "击败森林之主",
        "参与异界裂痕并击败一次森林之主",
        1,
    ),
)


def xp_required_for_next_level(level: int) -> int:
    if level >= SEASON_MAX_LEVEL:
        return 0
    if level >= _HIGH_LEVEL_START:
        return _XP_REQUIRED_HIGH
    if level < _MID_LEVEL_START:
        return _XP_REQUIRED_LOW
    return _XP_REQUIRED_MID


MAX_TOTAL_XP = sum(
    xp_required_for_next_level(level) for level in range(1, SEASON_MAX_LEVEL)
)


def progress_from_total_xp(total_xp: int) -> SeasonProgress:
    remaining = max(0, min(total_xp, MAX_TOTAL_XP))
    level = 1
    while level < SEASON_MAX_LEVEL:
        required = xp_required_for_next_level(level)
        if remaining < required:
            return SeasonProgress(
                level=level, current_xp=remaining, required_xp=required
            )
        remaining -= required
        level += 1
    return SeasonProgress(level=SEASON_MAX_LEVEL, current_xp=0, required_xp=0)


def season_display_name(display_name: str) -> str:
    return display_name.strip() or "旅人"


def format_season_xp_text(display_name: str, result: SeasonXPGrantResult | None) -> str:
    if result is None:
        return ""
    lines: list[str] = []
    if result.base_xp_awarded > 0:
        lines.append(
            f"{season_display_name(display_name)}赛季经验 + {result.base_xp_awarded}"
        )
    notice = daily_task_reward_notice(result)
    if notice:
        lines.append(notice)
    if (
        result.level_before < SEASON_ARTIFACT_UNLOCK_LEVEL
        and result.level_after >= SEASON_ARTIFACT_UNLOCK_LEVEL
    ):
        lines.append(SEASON_ARTIFACT_UNLOCK_NOTICE)
    return "\n".join(lines)


def daily_task_reward_notice(result: SeasonXPGrantResult | None) -> str:
    if result is None or not result.task_claimed:
        return ""
    summary = daily_task_reward_summary(
        result.task_title,
        result.task_key,
        result.bonus_xp_awarded,
        result.rift_dust_awarded,
        result.task_item_name,
        result.task_item_quantity,
    )
    return f"你已完成{summary}" if summary else ""


def daily_task_reward_summary(  # noqa: PLR0913, PLR0917
    title: str,
    key: str,
    bonus_xp: int,
    rift_dust: int,
    item_name: str,
    item_quantity: int,
) -> str:
    label = title.strip() or key.strip() or "今日赛季任务"
    parts: list[str] = []
    if bonus_xp > 0:
        parts.append(f"赛季经验 + {bonus_xp}")
    if item_quantity > 0 and item_name.strip():
        parts.append(f"{item_name.strip()} ×{item_quantity}")
    if DAILY_TASK_ACTION_POWER_REWARD > 0:
        parts.append(f"秘境行动力 + {DAILY_TASK_ACTION_POWER_REWARD}")
    if not parts:
        return ""
    text = f"「{label}」" + "，".join(parts)
    if rift_dust > 0:
        text += f"，{RIFT_DUST_GOODS_NAME} + {rift_dust}"
    return text


def registered_benefit_tiers() -> tuple[BenefitTier, ...]:
    return tuple(sorted(_BENEFIT_CATALOG, key=lambda tier: (tier.min_level, tier.key)))


def benefit_description(key: str, name: str, value: int) -> str:
    if value == 0:
        return name
    sign = "+" if value >= 0 else ""
    definition = stat_definition(key)
    if definition is not None and definition.is_percent:
        return f"{name} {sign}{value * 100 / PERCENT_SCALE:.2f}%"
    if key in {BENEFIT_STAMINA_RECOVERY, BENEFIT_TREASURE_ACTION_POWER_RECOVERY}:
        if value > 0:
            return f"{name} -{value}分钟"
        return f"{name} +{-value}分钟"
    if value > 0:
        return f"{name} +{value}"
    return f"{name} {value}"


def benefits_for_level(level: int) -> tuple[Benefit, ...]:
    selected: dict[str, Benefit] = {}
    for tier in _BENEFIT_CATALOG:
        if level < tier.min_level:
            continue
        benefit = Benefit(
            key=tier.key,
            name=tier.name,
            description=tier.description,
            min_level=tier.min_level,
            value=tier.value,
        )
        current = selected.get(tier.key)
        if tier.key in _CUMULATIVE_BENEFITS:
            if current is not None:
                total = current.value + tier.value
                selected[tier.key] = replace(
                    current,
                    value=total,
                    description=benefit_description(current.key, current.name, total),
                )
            else:
                selected[tier.key] = benefit
            continue
        if current is None or tier.min_level >= current.min_level:
            selected[tier.key] = benefit
    return tuple(sorted(selected.values(), key=lambda item: (item.min_level, item.key)))


def raw_role_stats_for_level_benefits(level: int) -> RoleStats:
    stats = RoleStats()
    for benefit in benefits_for_level(level):
        stats = stats.with_stat(benefit.key, benefit.value)
    return stats


def role_stats_for_level_benefits(level: int) -> RoleStats:
    return raw_role_stats_for_level_benefits(level).normalize()


def daily_task_count_for_level(level: int) -> int:
    count = DEFAULT_DAILY_TASK_COUNT
    for benefit in benefits_for_level(level):
        if benefit.key == BENEFIT_DAILY_TASK_COUNT and benefit.value > 0:
            count += benefit.value
    return max(count, DEFAULT_DAILY_TASK_COUNT)


def daily_task_rift_dust_reward_for_level(level: int) -> int:
    if level < SEASON_ARTIFACT_UNLOCK_LEVEL:
        return 0
    reward = DAILY_TASK_RIFT_DUST_REWARD
    for benefit in benefits_for_level(level):
        if benefit.key == BENEFIT_DAILY_TASK_RIFT_DUST and benefit.value > 0:
            reward += benefit.value
    return reward


def isekai_tree_harvest_total_bonus_for_level(level: int) -> int:
    return sum(
        benefit.value
        for benefit in benefits_for_level(level)
        if benefit.key == BENEFIT_ISEKAI_TREE_HARVEST_EXTRA and benefit.value > 0
    )


def season_reset_blessing_fire_reward_for_level(level: int) -> int:
    return sum(
        benefit.value
        for benefit in benefits_for_level(level)
        if benefit.key == BENEFIT_SEASON_RESET_BLESSING and benefit.value > 0
    )


def expedition_marks_for_level(level: int) -> int:
    return max(0, level) * 2


def artifact_reset_blessing_fire_reward(level: int) -> int:
    if level >= ARTIFACT_RESET_REWARD_MIN_LEVEL + 2:
        return 3
    if level >= ARTIFACT_RESET_REWARD_MIN_LEVEL + 1:
        return 2
    if level >= ARTIFACT_RESET_REWARD_MIN_LEVEL:
        return 1
    return 0


def reset_blessing_fire_reward(season_level: int, artifact_level: int) -> int:
    return season_reset_blessing_fire_reward_for_level(
        season_level
    ) + artifact_reset_blessing_fire_reward(artifact_level)


def artifact_breakthrough_reward_quantity_checked(
    breakthrough_level: int, reward_per_level: int
) -> tuple[int, bool]:
    if breakthrough_level <= 0 or reward_per_level <= 0:
        return 0, True
    if breakthrough_level > MAX_INT64 // reward_per_level:
        return 0, False
    return breakthrough_level * reward_per_level, True


def artifact_breakthrough_reward_quantity(
    breakthrough_level: int, reward_per_level: int
) -> int:
    quantity, ok = artifact_breakthrough_reward_quantity_checked(
        breakthrough_level, reward_per_level
    )
    return quantity if ok else MAX_INT64


def artifact_breakthrough_rift_dust_reward_quantity(breakthrough_level: int) -> int:
    return artifact_breakthrough_reward_quantity(
        breakthrough_level, ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD
    )


def artifact_breakthrough_capsule_reward_quantity(breakthrough_level: int) -> int:
    return artifact_breakthrough_reward_quantity(
        breakthrough_level, ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD
    )


def add_artifact_breakthrough_levels(current: int, additional: int) -> tuple[int, bool]:
    if current < 0 or additional < 0:
        return 0, False
    total = current + additional
    if total > MAX_INT64:
        return 0, False
    return total, True


async def _reject_passive_item_use(_ctx: UseContext) -> str:
    raise ShopError("该道具是被动道具，无法主动使用")


def register_season_item_effects() -> None:
    register_item_effect(EXPEDITION_MARK_GOODS_UUID, use_hint=EXPEDITION_MARK_USE_HINT)(
        _reject_passive_item_use
    )
    register_item_effect(RIFT_DUST_GOODS_UUID, use_hint=RIFT_DUST_USE_HINT)(
        _reject_passive_item_use
    )


def task_catalog() -> tuple[TaskDefinition, ...]:
    return _TASK_CATALOG


def find_task_definition(key: str) -> TaskDefinition | None:
    cleaned = key.strip()
    for task in _TASK_CATALOG:
        if task.key == cleaned:
            return task
    return None


def _daily_task_weight(
    season_id: str, group_id: int, qq_id: int, task_date: str, key: str
) -> int:
    digest = hashlib.sha256(
        f"{season_id}:{group_id}:{qq_id}:{task_date}:{key}:season-daily-task-v1".encode()
    ).digest()
    return int.from_bytes(digest[:8], "big")


def pick_daily_tasks(
    season_id: str, group_id: int, qq_id: int, task_date: str, count: int
) -> tuple[TaskDefinition, ...]:
    catalog = list(_TASK_CATALOG)
    if count <= 0 or count > len(catalog):
        count = len(catalog)
    catalog.sort(
        key=lambda task: (
            _daily_task_weight(season_id, group_id, qq_id, task_date, task.key),
            task.key,
        )
    )
    return tuple(catalog[:count])


def validate_identity(group_id: int, qq_id: int) -> None:
    if group_id <= 0 or qq_id <= 0:
        raise InvalidIdentityError


async def get_active_season() -> ActiveSeason | None:
    pool = await get_pool()
    row = await pool.fetchrow(
        "SELECT id, name, starts_at, ends_at FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC, id DESC LIMIT 1"
    )
    if row is None:
        return None
    return ActiveSeason(
        id=str(row["id"]),
        name=str(row["name"]),
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
    )


def _normalize_source(source: str, key: str, *, special: bool = False) -> str:
    cleaned = source.strip()
    if cleaned:
        return cleaned
    if key.strip():
        return key.strip()
    return "season.special" if special else "season"


def _clamp_base_xp(base_xp: int, today_base_xp: int) -> int:
    if base_xp <= 0:
        return 0
    left = SEASON_DAILY_BASE_XP_LIMIT - today_base_xp
    if left <= 0:
        return 0
    return min(base_xp, left)


def _apply_max_level_cap(
    total_xp: int, base_candidate: int, bonus_candidate: int
) -> tuple[int, int, bool]:
    left = MAX_TOTAL_XP - total_xp
    if left <= 0:
        return 0, 0, base_candidate > 0 or bonus_candidate > 0
    base_awarded = min(base_candidate, left)
    left -= base_awarded
    bonus_awarded = min(bonus_candidate, left)
    capped = base_awarded < base_candidate or bonus_awarded < bonus_candidate
    return base_awarded, bonus_awarded, capped


def _apply_special_max_level_cap(total_xp: int, special: int) -> tuple[int, bool]:
    if special <= 0:
        return 0, False
    left = MAX_TOTAL_XP - total_xp
    if left <= 0:
        return 0, True
    if special > left:
        return left, True
    return special, False


async def _ensure_progress_tx(
    conn: asyncpg.Connection, season_id: str, group_id: int, qq_id: int
) -> int:
    await conn.execute(
        "INSERT INTO season_user_progress (season_id, group_id, qq_id) "
        "VALUES ($1, $2, $3) ON CONFLICT (season_id, group_id, qq_id) DO NOTHING",
        season_id,
        group_id,
        qq_id,
    )
    return int(
        await conn.fetchval(
            "SELECT total_xp FROM season_user_progress "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 FOR UPDATE",
            season_id,
            group_id,
            qq_id,
        )
    )


async def _ensure_daily_base_xp_tx(
    conn: asyncpg.Connection, season_id: str, group_id: int, qq_id: int, day: date
) -> int:
    await conn.execute(
        "INSERT INTO season_user_daily_xp "
        "(season_id, xp_date, group_id, qq_id) VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (season_id, xp_date, group_id, qq_id) DO NOTHING",
        season_id,
        day,
        group_id,
        qq_id,
    )
    return int(
        await conn.fetchval(
            "SELECT base_xp FROM season_user_daily_xp "
            "WHERE season_id = $1 AND xp_date = $2 AND group_id = $3 AND qq_id = $4 "
            "FOR UPDATE",
            season_id,
            day,
            group_id,
            qq_id,
        )
    )


async def _current_daily_base_xp_tx(
    conn: asyncpg.Connection, season_id: str, group_id: int, qq_id: int, day: date
) -> int:
    value = await conn.fetchval(
        "SELECT base_xp FROM season_user_daily_xp "
        "WHERE season_id = $1 AND xp_date = $2 AND group_id = $3 AND qq_id = $4",
        season_id,
        day,
        group_id,
        qq_id,
    )
    return int(value or 0)


async def _claim_matched_task_tx(  # noqa: PLR0913, PLR0917
    conn: asyncpg.Connection,
    season_id: str,
    task_date: date,
    group_id: int,
    qq_id: int,
    key: str,
) -> tuple[bool, bool, bool, int, str]:
    task_key = key.strip()
    if not task_key:
        return False, False, False, 0, ""
    row = await conn.fetchrow(
        "SELECT bonus_xp, title, claimed_at FROM season_user_daily_tasks "
        "WHERE season_id = $1 AND task_date = $2 AND group_id = $3 "
        "AND qq_id = $4 AND task_key = $5",
        season_id,
        task_date,
        group_id,
        qq_id,
        task_key,
    )
    if row is None:
        return False, False, False, 0, ""
    bonus_xp = int(row["bonus_xp"])
    title = str(row["title"])
    if row["claimed_at"] is not None:
        return True, False, True, bonus_xp, title
    updated = await conn.fetchrow(
        "UPDATE season_user_daily_tasks SET claimed_at = now() "
        "WHERE season_id = $1 AND task_date = $2 AND group_id = $3 "
        "AND qq_id = $4 AND task_key = $5 AND claimed_at IS NULL "
        "RETURNING bonus_xp, title",
        season_id,
        task_date,
        group_id,
        qq_id,
        task_key,
    )
    if updated is None:
        return True, False, True, bonus_xp, title
    return True, True, False, int(updated["bonus_xp"]), str(updated["title"])


async def _find_season_goods_tx(
    conn: asyncpg.Connection, uuid: str
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT id, uuid, name FROM goods WHERE uuid = $1 OR name = $1 "
        "ORDER BY (uuid = $1) DESC, id LIMIT 1",
        uuid,
    )


async def _increment_item_no_ledger_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int, goods_id: int, quantity: int
) -> int:
    value = await conn.fetchval(
        "INSERT INTO user_items (group_id, qq_id, goods_id, quantity) "
        "VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (group_id, qq_id, goods_id) "
        "DO UPDATE SET quantity = user_items.quantity + EXCLUDED.quantity, "
        "updated_at = now() RETURNING quantity",
        group_id,
        qq_id,
        goods_id,
        quantity,
    )
    return int(value)


async def _decrement_item_no_ledger_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int, goods_id: int, quantity: int
) -> int | None:
    row = await conn.fetchrow(
        "UPDATE user_items SET quantity = quantity - $4, updated_at = now() "
        "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3 AND quantity >= $4 "
        "RETURNING quantity",
        group_id,
        qq_id,
        goods_id,
        quantity,
    )
    if row is None:
        return None
    remaining = int(row["quantity"])
    if remaining <= 0:
        await conn.execute(
            "DELETE FROM user_items "
            "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3",
            group_id,
            qq_id,
            goods_id,
        )
    return remaining


async def _grant_daily_rift_dust_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int, quantity: int
) -> int:
    if quantity <= 0:
        return 0
    goods = await _find_season_goods_tx(conn, RIFT_DUST_GOODS_UUID)
    if goods is None:
        raise SeasonGoodsNotFoundError
    await _increment_item_no_ledger_tx(
        conn, group_id, qq_id, int(goods["id"]), quantity
    )
    await conn.execute(
        "INSERT INTO item_ledger (group_id, qq_id, goods_id, quantity, gold, kind) "
        "VALUES ($1, $2, $3, $4, 0, $5)",
        group_id,
        qq_id,
        int(goods["id"]),
        quantity,
        SEASON_DAILY_TASK_RIFT_DUST_SOURCE,
    )
    return quantity


async def _grant_max_level_task_reward_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int
) -> str:
    goods = await _find_season_goods_tx(conn, EXPERIENCE_FRUIT_GOODS_UUID)
    if goods is None:
        raise SeasonGoodsNotFoundError
    quantity = MAX_LEVEL_DAILY_TASK_REWARD_QUANTITY
    await _increment_item_no_ledger_tx(
        conn, group_id, qq_id, int(goods["id"]), quantity
    )
    await conn.execute(
        "INSERT INTO item_ledger (group_id, qq_id, goods_id, quantity, gold, kind) "
        "VALUES ($1, $2, $3, $4, 0, $5)",
        group_id,
        qq_id,
        int(goods["id"]),
        quantity,
        SEASON_DAILY_TASK_MAX_LEVEL_REWARD_SOURCE,
    )
    return str(goods["name"])


async def grant_season_xp_tx(  # noqa: PLR0913
    conn: asyncpg.Connection,
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    base_xp: int,
    *,
    key: str = "",
    source: str = "",
    task_date: date | None = None,
    special_xp: int = 0,
    idempotency_key: str = "",
) -> SeasonXPGrantResult:
    if base_xp < 0 or special_xp < 0:
        raise InvalidXPError
    validate_identity(group_id, qq_id)
    task_day = task_date or datetime.now(TZ_SHANGHAI).date()
    task_key = key.strip()
    clean_source = _normalize_source(source, key, special=special_xp > 0)
    await ensure_account_tx(conn, qq_id, group_id)
    total_xp = await _ensure_progress_tx(conn, season.id, group_id, qq_id)
    today_base_xp = await _ensure_daily_base_xp_tx(
        conn, season.id, group_id, qq_id, task_day
    )
    (
        task_matched,
        task_claimed,
        task_already_claimed,
        bonus_xp,
        task_title,
    ) = await _claim_matched_task_tx(
        conn, season.id, task_day, group_id, qq_id, task_key
    )
    level_before = progress_from_total_xp(total_xp).level
    max_level_reached = total_xp >= MAX_TOTAL_XP
    base_candidate = _clamp_base_xp(base_xp, today_base_xp)
    bonus_candidate = bonus_xp if task_claimed and not max_level_reached else 0
    base_awarded, bonus_awarded, capped = _apply_max_level_cap(
        total_xp, base_candidate, bonus_candidate
    )
    special_awarded, special_capped = _apply_special_max_level_cap(
        total_xp + base_awarded + bonus_awarded, special_xp
    )
    capped = capped or special_capped
    total_delta = base_awarded + bonus_awarded + special_awarded
    total_xp_after = total_xp + total_delta
    daily_base_xp_after = today_base_xp + base_awarded
    level_after = progress_from_total_xp(total_xp_after).level
    rift_dust_awarded = (
        daily_task_rift_dust_reward_for_level(level_after) if task_claimed else 0
    )
    if base_awarded > 0:
        await conn.execute(
            "UPDATE season_user_daily_xp "
            "SET base_xp = base_xp + $1, updated_at = now() "
            "WHERE season_id = $2 AND xp_date = $3 "
            "AND group_id = $4 AND qq_id = $5",
            base_awarded,
            season.id,
            task_day,
            group_id,
            qq_id,
        )
    if total_delta > 0:
        await conn.execute(
            "UPDATE season_user_progress "
            "SET total_xp = total_xp + $1, updated_at = now() "
            "WHERE season_id = $2 AND group_id = $3 AND qq_id = $4",
            total_delta,
            season.id,
            group_id,
            qq_id,
        )
    if base_xp > 0 or special_xp > 0 or task_matched or total_delta > 0:
        await conn.execute(
            "INSERT INTO season_xp_ledger "
            "(season_id, qq_id, group_id, delta_xp, base_xp, bonus_xp, "
            "special_xp, level_before, level_after, total_xp_after, "
            "source, task_key, idempotency_key) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)",
            season.id,
            qq_id,
            group_id,
            total_delta,
            base_awarded,
            bonus_awarded,
            special_awarded,
            level_before,
            level_after,
            total_xp_after,
            clean_source,
            task_key,
            idempotency_key.strip(),
        )
    if rift_dust_awarded > 0:
        rift_dust_awarded = await _grant_daily_rift_dust_tx(
            conn, group_id, qq_id, rift_dust_awarded
        )
    task_item_name = ""
    task_item_quantity = 0
    if task_claimed and max_level_reached:
        task_item_name = await _grant_max_level_task_reward_tx(conn, group_id, qq_id)
        task_item_quantity = MAX_LEVEL_DAILY_TASK_REWARD_QUANTITY

    return SeasonXPGrantResult(
        season_id=season.id,
        season_name=season.name,
        base_xp_awarded=base_awarded,
        base_xp_capped=base_xp > base_awarded,
        daily_base_xp_after=daily_base_xp_after,
        level_before=level_before,
        level_after=level_after,
        total_xp_after=total_xp_after,
        capped=capped,
        bonus_xp=bonus_xp,
        bonus_xp_awarded=bonus_awarded,
        special_xp=special_xp,
        special_xp_awarded=special_awarded,
        rift_dust_awarded=rift_dust_awarded,
        task_item_name=task_item_name,
        task_item_quantity=task_item_quantity,
        total_delta_xp=total_delta,
        task_matched=task_matched,
        task_key=task_key,
        task_title=task_title,
        task_claimed=task_claimed,
        task_already_claimed=task_already_claimed,
    )


async def grant_season_xp(  # noqa: PLR0913
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    base_xp: int,
    *,
    key: str = "",
    source: str = "",
    task_date: date | None = None,
    special_xp: int = 0,
    idempotency_key: str = "",
) -> SeasonXPGrantResult:
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        return await grant_season_xp_tx(
            conn,
            season,
            group_id,
            qq_id,
            base_xp,
            key=key,
            source=source,
            task_date=task_date,
            special_xp=special_xp,
            idempotency_key=idempotency_key,
        )


async def grant_special_season_xp(  # noqa: PLR0913
    season: ActiveSeason,
    group_id: int,
    qq_id: int,
    special_xp: int,
    *,
    key: str = "",
    source: str = "",
    task_date: date | None = None,
) -> SeasonXPGrantResult:
    return await grant_season_xp(
        season,
        group_id,
        qq_id,
        0,
        key=key,
        source=source,
        task_date=task_date,
        special_xp=special_xp,
    )


async def get_progress(
    season: ActiveSeason, group_id: int, qq_id: int, day: date | None = None
) -> Progress:
    validate_identity(group_id, qq_id)
    task_day = day or datetime.now(TZ_SHANGHAI).date()
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        total_xp = await _ensure_progress_tx(conn, season.id, group_id, qq_id)
        daily = await _current_daily_base_xp_tx(
            conn, season.id, group_id, qq_id, task_day
        )
    state = progress_from_total_xp(total_xp)
    return Progress(
        season_id=season.id,
        group_id=group_id,
        qq_id=qq_id,
        total_xp=total_xp,
        level=state.level,
        current_xp=state.current_xp,
        required_xp=state.required_xp,
        daily_base_xp=daily,
    )


async def get_benefits(
    season: ActiveSeason, group_id: int, qq_id: int, day: date | None = None
) -> BenefitsResult:
    progress = await get_progress(season, group_id, qq_id, day)
    return BenefitsResult(
        season_id=progress.season_id,
        group_id=group_id,
        qq_id=qq_id,
        level=progress.level,
        benefits=benefits_for_level(progress.level),
    )


async def claim_today_tasks(
    season: ActiveSeason, group_id: int, qq_id: int, task_day: date | None = None
) -> DailyTasksResult:
    validate_identity(group_id, qq_id)
    day = task_day or datetime.now(TZ_SHANGHAI).date()
    day_text = day.isoformat()
    progress = await get_progress(season, group_id, qq_id, day)
    tasks = pick_daily_tasks(
        season.id,
        group_id,
        qq_id,
        day_text,
        daily_task_count_for_level(progress.level),
    )
    if not tasks:
        raise NoTaskDefinitionsError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        existing = int(
            await conn.fetchval(
                "SELECT COUNT(*) FROM season_user_daily_tasks "
                "WHERE season_id = $1 AND task_date = $2 "
                "AND group_id = $3 AND qq_id = $4",
                season.id,
                day,
                group_id,
                qq_id,
            )
        )
        if existing < len(tasks):
            for index, task in enumerate(tasks):
                if index < existing:
                    continue
                await conn.execute(
                    "INSERT INTO season_user_daily_tasks "
                    "(season_id, task_date, group_id, qq_id, slot, task_key, "
                    "title, description, base_xp, bonus_xp) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) "
                    "ON CONFLICT DO NOTHING",
                    season.id,
                    day,
                    group_id,
                    qq_id,
                    index + 1,
                    task.key,
                    task.title,
                    task.description,
                    task.base_xp,
                    task.bonus_xp,
                )
        rows = await conn.fetch(
            "SELECT season_id, task_date::TEXT AS task_date, group_id, qq_id, slot, "
            "task_key, title, description, base_xp, bonus_xp, claimed_at "
            "FROM season_user_daily_tasks "
            "WHERE season_id = $1 AND task_date = $2 AND group_id = $3 AND qq_id = $4 "
            "ORDER BY slot ASC",
            season.id,
            day,
            group_id,
            qq_id,
        )
    daily_tasks = tuple(
        DailyTask(
            season_id=str(row["season_id"]),
            task_date=str(row["task_date"]),
            group_id=int(row["group_id"]),
            qq_id=int(row["qq_id"]),
            slot=int(row["slot"]),
            key=str(row["task_key"]),
            title=str(row["title"]),
            description=str(row["description"]),
            base_xp=int(row["base_xp"]),
            bonus_xp=int(row["bonus_xp"]),
            claimed=row["claimed_at"] is not None,
        )
        for row in rows
    )
    return DailyTasksResult(
        season_id=season.id,
        season_name=season.name,
        date=day_text,
        created=existing == 0,
        level=progress.level,
        rift_dust_reward=daily_task_rift_dust_reward_for_level(progress.level),
        tasks=daily_tasks,
    )


def theme_for_season_id(season_id: str) -> int:
    index = 0
    cleaned = season_id.strip()
    if "_" in cleaned:
        suffix = cleaned.rsplit("_", 1)[1]
        if suffix.isdigit() and int(suffix) >= 0:
            index = int(suffix)
    return index % 3


def theme_for_week(now: datetime) -> int:
    local = now.astimezone(_SHANGHAI) if now.tzinfo else now.replace(tzinfo=_SHANGHAI)
    local_date = local.date()
    days = (local_date - _WEEKLY_THEME_ANCHOR).days
    weeks = days // 7
    return weeks % 3


_THEME_NAMES = ("裂刃", "咒纹", "磐守")
_THEME_TYPES = ("riftblade", "hexspirit", "bulwark")
_THEME_SEASON_STATS = (
    RoleStats(crit_rate=1000),
    RoleStats(skill_damage_bonus=1500),
    RoleStats(max_hp_bonus=1500),
)
_THEME_WEEK_STATS = (
    RoleStats(crit_rate=500),
    RoleStats(skill_damage_bonus=1000),
    RoleStats(max_hp_bonus=2000, attack_power=20),
)


def _normalize_pet_type(pet_type: str) -> str:
    cleaned = pet_type.strip()
    return cleaned if cleaned in _THEME_TYPES else ""


def theme_status_at(season_id: str, now: datetime, pet_type: str = "") -> ThemeStatus:
    pet = _normalize_pet_type(pet_type)
    season_index = theme_for_season_id(season_id)
    week_index = theme_for_week(now)
    season_stats = _THEME_SEASON_STATS[season_index]
    season_active = True
    season_doubled = bool(pet and pet == _THEME_TYPES[season_index])
    if season_doubled:
        season_stats = season_stats.add(season_stats).normalize()
    season_status = ThemeBonusStatus(
        theme_name=f"{_THEME_NAMES[season_index]}赛季",
        pet_type_name=_THEME_NAMES[season_index],
        stats=season_stats,
        active=season_active,
        doubled=season_doubled,
    )
    week_status = ThemeBonusStatus(
        theme_name=f"{_THEME_NAMES[week_index]}周",
        pet_type_name=_THEME_NAMES[week_index],
        stats=_THEME_WEEK_STATS[week_index],
        active=bool(pet and pet == _THEME_TYPES[week_index]),
        doubled=False,
    )
    return ThemeStatus(season=season_status, week=week_status)


def theme_role_stats_at(season_id: str, now: datetime, pet_type: str) -> RoleStats:
    status = theme_status_at(season_id, now, pet_type)
    stats = status.season.stats
    if status.week.active:
        stats = stats.add(status.week.stats)
    return stats.normalize()


def format_theme_overview(status: ThemeStatus | None) -> str:
    if status is None:
        return ""
    lines: list[str] = []
    if status.season.theme_name.strip():
        lines.append(f"\n当前主题：{status.season.theme_name}")
        lines.append(f"\n赛季增益：{format_stats_delta(status.season.stats)}")
        lines.append(
            f"\n同类型加成：{status.season.pet_type_name}宠物出场时，赛季增益翻倍"
        )
    if status.week.theme_name.strip():
        lines.append(f"\n本周主题：{status.week.theme_name}")
        lines.append(
            f"\n周增益：{status.week.pet_type_name}宠物出场时，"
            f"{format_stats_delta(status.week.stats)}"
        )
    return "".join(lines)


def format_season_theme_bonus(theme: ThemeBonusStatus | None) -> str:
    if theme is None:
        return format_season_theme_bonus(
            ThemeBonusStatus("", "", RoleStats(), active=False, doubled=False)
        )
    theme_name = theme.pet_type_name.strip() or "同主题"
    compact = format_schedule_stats_delta(theme.stats, compact=True)
    return f"全体宠物{compact}，{theme_name}宠物出场时翻倍。"


def format_weekly_theme_rotation_notice(
    now: datetime, season_id: str = DEFAULT_SEASON_ID
) -> str:
    status = theme_status_at(season_id, now, "")
    if not status.week.theme_name.strip():
        return ""
    week = status.week
    return (
        "本周主题已轮换："
        f"\n本周轮到：{week.theme_name}"
        f"\n增益：{week.pet_type_name}宠物出场时，"
        f"{format_schedule_stats_delta(week.stats)}"
        "\n发送 赛季 或 我的属性 可查看当前主题生效状态。"
    )


def _two_digit_month_end(start: datetime, months: int) -> datetime:
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    base = datetime(year, month, 1, tzinfo=start.tzinfo)
    return base + timedelta(days=start.day - 1)


def default_season_end_at(starts_at: datetime | None) -> datetime | None:
    if starts_at is None:
        return None
    base = _two_digit_month_end(starts_at, 2)
    return base.replace(
        hour=starts_at.hour,
        minute=starts_at.minute,
        second=starts_at.second,
        microsecond=starts_at.microsecond,
    )


def next_season_reset_at(now: datetime) -> datetime:
    local = (
        now.astimezone(TZ_SHANGHAI) if now.tzinfo else now.replace(tzinfo=TZ_SHANGHAI)
    )
    for year in range(local.year, local.year + 2):
        for month in (1, 3, 5, 7, 9, 11):
            candidate = datetime(year, month, 1, tzinfo=TZ_SHANGHAI)
            if candidate > local:
                return candidate
    return datetime(local.year + 1, 1, 1, tzinfo=TZ_SHANGHAI)


def season_end_at(season: ActiveSeason, now: datetime) -> datetime:
    if season.ends_at is not None:
        return season.ends_at
    if season.starts_at is not None:
        result = default_season_end_at(season.starts_at)
        if result is not None:
            return result
    return next_season_reset_at(now)


def season_reset_warning_window_for_end(now: datetime, ends_at: datetime) -> bool:
    remaining = ends_at - now
    return timedelta(0) < remaining <= _SEASON_RESET_WARNING_LEAD


def season_reset_warning_window(now: datetime) -> bool:
    return season_reset_warning_window_for_end(now, next_season_reset_at(now))


def season_reset_due_at(now: datetime, ends_at: datetime) -> bool:
    return now >= ends_at


def next_season_id(current_id: str) -> str:
    match = _SEASON_ID_PATTERN.fullmatch(current_id.strip())
    if not match:
        return "season_1"
    return f"season_{int(match.group(1)) + 1}"


def next_season_name(current_name: str, current_id: str) -> str:
    name = current_name.strip()
    matches = list(_SEASON_NAME_PATTERN.finditer(name))
    if matches:
        last = matches[-1]
        number = int(last.group(1))
        if number > 0:
            return name[: last.start(1)] + str(number + 1) + name[last.end(1) :]
    return default_season_name_for_id(next_season_id(current_id))


def default_season_name_for_id(season_id: str) -> str:
    cleaned = season_id.strip()
    match = _SEASON_ID_PATTERN.fullmatch(cleaned)
    if not match:
        return cleaned
    return f"异界远征 S{int(match.group(1)) + 1}"


def season_reset_warning_key(season: ActiveSeason, ends_at: datetime) -> str:
    utc = ends_at.astimezone(ZoneInfo("UTC"))
    fractional = f".{utc.microsecond:06d}".rstrip("0") if utc.microsecond else ""
    return f"{season.id.strip()}|{utc.strftime('%Y-%m-%dT%H:%M:%S')}{fractional}Z"


def format_season_reset_warning_notice(season: ActiveSeason, now: datetime) -> str:
    theme = theme_status_at(next_season_id(season.id), now, "").season
    return (
        "赛季将在 10 分钟后重置。"
        "\n裂痕和深渊入口已暂时关闭；如有进行中的副本队伍或战斗，已中止。"
        "\n重置内容：赛季等级、天赋、神器进入新赛季；属性装备卸下并封印 30 天；"
        "旧破封石、断界辉尘、深渊碎片，以及 C/B/A/S 级装备宝箱将全部回收；"
        "新赛季可重新获取破封石提前解封装备；结算奖励会发送到邮箱。"
        f"\n下赛季主题：{theme.theme_name}"
        f"\n赛季增益：{format_season_theme_bonus(theme)}"
    )


def format_season_reset_complete_notice(
    result: ResetSeasonResult | None, now: datetime
) -> str:
    if result is None:
        return "赛季重置完成。"
    theme = theme_status_at(result.current_season.id, now, "").season
    return (
        "赛季重置完成，结算奖励已发送到邮箱。"
        "\n本次已回收旧赛季道具：破封石、断界辉尘、深渊碎片，以及 C/B/A/S 级装备宝箱。"
        f"\n本赛季轮换到：{theme.theme_name}"
        f"\n赛季增益：{format_season_theme_bonus(theme)}"
        "\n发送 我的邮箱 领取奖励，发送 赛季 查看详情。"
    )


def format_reset_season_result(result: ResetSeasonResult | None) -> str:
    if result is None:
        return "赛季重置完成。"
    previous = result.previous_season.id
    if result.previous_season.name:
        previous += " / " + result.previous_season.name
    current = result.current_season.id
    if result.current_season.name:
        current += " / " + result.current_season.name
    return (
        f"赛季重置完成：{previous} -> {current}。\n"
        "赛季等级和天赋点已切换到新赛季重新开始。\n"
        f"已重置属性装备附魔：{result.reset_equipment_count} 件。\n"
        f"结算奖励已发送到玩家邮箱：{result.season_reward_mail_count} 封"
        f"（{result.rewarded_player_count} 名玩家）。\n"
        f"邮箱附件统计：远征印记 {result.expedition_mark_count} 枚，"
        f"祝福火种 {result.blessing_fire_count} 个。\n"
        f"神器突破返还：断界辉尘 {result.breakthrough_rift_dust_count} 个，"
        f"经验胶囊 {result.breakthrough_experience_capsule_count} 个。\n"
        "已回收旧赛季道具：破封石、断界辉尘、深渊碎片，以及 C/B/A/S 级装备宝箱。"
    )


def format_progress(progress: Progress | None) -> str:
    if progress is None:
        return "赛季系统暂不可用"
    required = progress.required_xp if progress.required_xp > 0 else 30
    return (
        f"当前赛季：{progress.season_id}\n"
        f"赛季等级：Lv.{progress.level} / {progress.max_level}\n"
        f"当前赛季经验：{progress.current_xp}/{required}\n"
        f"今日普通经验：{progress.daily_base_xp}/{SEASON_DAILY_BASE_XP_LIMIT}"
    )


def format_benefit_value(name: str, description: str, value: int) -> str:
    cleaned = description.strip()
    if cleaned:
        return cleaned
    if value > 0:
        return f"{name} +{value}"
    if value < 0:
        return f"{name} {value}"
    return name


def format_my_progress(
    progress: Progress | None, benefits: BenefitsResult | None
) -> str:
    text = format_progress(progress)
    if benefits is None or not benefits.benefits:
        return text + "\n\n当前赛季增益：暂无"
    lines = [text, "", "当前赛季增益："]
    for index, benefit in enumerate(benefits.benefits, start=1):
        value = format_benefit_value(benefit.name, benefit.description, benefit.value)
        lines.append(f"{index}. {value}")
    return "\n".join(lines)


def season_remaining_days(now: datetime, ends_at: datetime) -> int:
    if ends_at <= now:
        return 0
    seconds = (ends_at - now).total_seconds()
    return math.ceil(seconds / 86400)


def format_registered_benefits_at(
    result: RegisteredBenefitsResult | None, now: datetime, settlement_marks: int
) -> str:
    if result is None:
        return "赛季系统暂不可用"
    lines = [f"当前赛季：{result.season.id}"]
    lines.append(format_theme_overview(theme_status_at(result.season.id, now, "")))
    remaining = season_remaining_days(now, season_end_at(result.season, now))
    lines.append(
        f"\n距离赛季结束还剩{remaining}天。当前结算奖励：{settlement_marks}个远征印记，"
        "赛季结束后发送到邮箱；可发送 我的邮箱 查收，发送 赛季商店 兑换。"
    )
    if not result.benefits:
        lines.append("\n已注册赛季增益：暂无")
        return "".join(lines)
    lines.append("\n已注册赛季增益：")
    lines.extend(
        f"\nLv.{benefit.min_level} "
        f"{format_benefit_value(benefit.name, benefit.description, benefit.value)}"
        for benefit in result.benefits
    )
    return "".join(lines)


def format_daily_tasks(result: DailyTasksResult | None) -> str:
    if result is None or not result.tasks:
        return "今日赛季任务为空"
    max_level = result.level >= SEASON_MAX_LEVEL
    lines: list[str] = []
    if result.created:
        lines.append("你领取了今日任务")
    if max_level:
        lines.append(
            f"赛季已满级，每日任务的赛季经验奖励已替换为{EXPERIENCE_FRUIT_GOODS_NAME} "
            f"×{MAX_LEVEL_DAILY_TASK_REWARD_QUANTITY}。"
        )
    lines.append("今日赛季任务：")
    for task in result.tasks:
        status = "已完成" if task.claimed else "未完成"
        if max_level:
            reward = (
                f"{EXPERIENCE_FRUIT_GOODS_NAME} ×{MAX_LEVEL_DAILY_TASK_REWARD_QUANTITY}"
            )
        else:
            reward = f"+{task.bonus_xp} 赛季经验"
        reward += f" +{DAILY_TASK_ACTION_POWER_REWARD} 秘境行动力"
        if result.rift_dust_reward > 0:
            reward += f" +{result.rift_dust_reward} {RIFT_DUST_GOODS_NAME}"
        lines.append(f"{task.slot}. {task.title} {reward} [{status}]")
    return "\n".join(lines)


def format_season_shop_text(mark_balance: int, catalog: tuple[Any, ...]) -> str:
    lines = [
        "赛季商店",
        f"持有{EXPEDITION_MARK_GOODS_NAME}：{mark_balance}",
        "赛季重置时按旧赛季等级 x2 结算远征印记，并发送到邮箱。",
        "",
        "可兑换：",
    ]
    for index, entry in enumerate(catalog, start=1):
        lines.append(
            f"{index}. {entry.name} - {EXPEDITION_MARK_GOODS_NAME} x{entry.cost_marks}"
            f"（赛季限购 {entry.limit}）"
        )
    lines.extend(
        [
            "",
            "发送：赛季兑换 [序号/道具名] ?[数量]",
            "例如：赛季兑换 1 / 远征兑换 祝福火种",
            "祝福火种使用：使用道具 祝福火种（随机获得一层祝福）",
        ]
    )
    return "\n".join(lines)
