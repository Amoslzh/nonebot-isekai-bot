from __future__ import annotations

from dataclasses import dataclass, replace

PERCENT_SCALE = 10000
MAX_SKILL_COOLDOWN_REDUCTION = PERCENT_SCALE * 40 // 100
MAX_DAMAGE_REDUCTION = PERCENT_SCALE * 50 // 100
MAX_BASIC_ATTACK_INTERVAL_REDUCTION = 2000

STAT_MAX_HP = "max_hp"
STAT_MAX_HP_BONUS = "max_hp_bonus"
STAT_ATTACK_POWER = "attack_power"
STAT_SKILL_ATTACK_POWER = "skill_attack_power"
STAT_CRIT_RATE = "crit_rate"
STAT_CRIT_DAMAGE = "crit_damage"
STAT_SKILL_COOLDOWN_REDUCTION = "skill_cooldown_reduction"
STAT_DAMAGE_REDUCTION = "damage_reduction"
STAT_BASIC_ATTACK_INTERVAL_REDUCTION = "basic_attack_interval_reduction"
STAT_BASIC_ATTACK_DAMAGE_BONUS = "basic_attack_damage_bonus"
STAT_SKILL_DAMAGE_BONUS = "skill_damage_bonus"
STAT_TOTAL_DAMAGE_BONUS = "total_damage_bonus"

UNIT_INTEGER = "integer"
UNIT_PERCENT = "percent"
UNIT_MILLISECONDS = "milliseconds"

_LABELS = {
    STAT_MAX_HP_BONUS: "最大生命",
    STAT_BASIC_ATTACK_DAMAGE_BONUS: "普通攻击伤害",
    STAT_SKILL_DAMAGE_BONUS: "技能伤害",
}


@dataclass(frozen=True, slots=True)
class StatDefinition:
    key: str
    label: str
    is_percent: bool = False
    unit: str = UNIT_INTEGER


STAT_DEFINITIONS: tuple[StatDefinition, ...] = (
    StatDefinition(STAT_MAX_HP, "生命值"),
    StatDefinition(
        STAT_MAX_HP_BONUS, "最大生命加成", is_percent=True, unit=UNIT_PERCENT
    ),
    StatDefinition(STAT_ATTACK_POWER, "攻击力"),
    StatDefinition(STAT_SKILL_ATTACK_POWER, "技能攻击力"),
    StatDefinition(STAT_CRIT_RATE, "暴击率", is_percent=True, unit=UNIT_PERCENT),
    StatDefinition(STAT_CRIT_DAMAGE, "暴击伤害", is_percent=True, unit=UNIT_PERCENT),
    StatDefinition(
        STAT_SKILL_COOLDOWN_REDUCTION,
        "技能冷却缩减",
        is_percent=True,
        unit=UNIT_PERCENT,
    ),
    StatDefinition(
        STAT_DAMAGE_REDUCTION, "伤害减免", is_percent=True, unit=UNIT_PERCENT
    ),
    StatDefinition(
        STAT_BASIC_ATTACK_INTERVAL_REDUCTION,
        "普攻间隔缩减",
        is_percent=False,
        unit=UNIT_MILLISECONDS,
    ),
    StatDefinition(
        STAT_BASIC_ATTACK_DAMAGE_BONUS,
        "普通攻击伤害加成",
        is_percent=True,
        unit=UNIT_PERCENT,
    ),
    StatDefinition(
        STAT_SKILL_DAMAGE_BONUS, "技能伤害加成", is_percent=True, unit=UNIT_PERCENT
    ),
    StatDefinition(
        STAT_TOTAL_DAMAGE_BONUS, "总伤害", is_percent=True, unit=UNIT_PERCENT
    ),
)
_STAT_BY_KEY = {definition.key: definition for definition in STAT_DEFINITIONS}


@dataclass(frozen=True, slots=True)
class RoleStats:
    max_hp: int = 0
    max_hp_bonus: int = 0
    attack_power: int = 0
    skill_attack_power: int = 0
    crit_rate: int = 0
    crit_damage: int = 0
    skill_cooldown_reduction: int = 0
    damage_reduction: int = 0
    basic_attack_interval_reduction: int = 0
    basic_attack_damage_bonus: int = 0
    skill_damage_bonus: int = 0
    total_damage_bonus: int = 0

    def add(self, other: RoleStats) -> RoleStats:
        return RoleStats(
            *(getattr(self, field) + getattr(other, field) for field in _FIELDS)
        )

    def subtract(self, other: RoleStats) -> RoleStats:
        return RoleStats(
            *(getattr(self, field) - getattr(other, field) for field in _FIELDS)
        )

    def scale_percent(self, percent: int) -> RoleStats:
        return RoleStats(*(getattr(self, field) * percent // 100 for field in _FIELDS))

    def normalize(self) -> RoleStats:
        values = {field: getattr(self, field) for field in _FIELDS}
        values["max_hp"] = max(0, values["max_hp"])
        values["max_hp_bonus"] = max(-PERCENT_SCALE, values["max_hp_bonus"])
        values["attack_power"] = max(0, values["attack_power"])
        values["skill_attack_power"] = max(0, values["skill_attack_power"])
        values["crit_rate"] = _clamp(values["crit_rate"], 0, PERCENT_SCALE)
        values["crit_damage"] = max(0, values["crit_damage"])
        values["skill_cooldown_reduction"] = _clamp(
            values["skill_cooldown_reduction"], 0, MAX_SKILL_COOLDOWN_REDUCTION
        )
        values["damage_reduction"] = _clamp(
            values["damage_reduction"], 0, MAX_DAMAGE_REDUCTION
        )
        values["basic_attack_interval_reduction"] = _clamp(
            values["basic_attack_interval_reduction"],
            0,
            MAX_BASIC_ATTACK_INTERVAL_REDUCTION,
        )
        values["basic_attack_damage_bonus"] = max(
            -PERCENT_SCALE, values["basic_attack_damage_bonus"]
        )
        values["skill_damage_bonus"] = max(-PERCENT_SCALE, values["skill_damage_bonus"])
        values["total_damage_bonus"] = max(-PERCENT_SCALE, values["total_damage_bonus"])
        return RoleStats(**values)

    def stat_value(self, key: str) -> int:
        return int(getattr(self, key))

    def with_stat(self, key: str, value: int) -> RoleStats:
        if key not in _FIELDS:
            return self
        return replace(self, **{key: getattr(self, key) + value})


_FIELDS = tuple(RoleStats.__dataclass_fields__)


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))


def default_role_stats() -> RoleStats:
    return RoleStats(crit_rate=PERCENT_SCALE // 10, crit_damage=PERCENT_SCALE * 3 // 2)


def apply_stat(stats: RoleStats, key: str, value: int) -> RoleStats:
    return stats.with_stat(key, value)


def stat_definition(key: str) -> StatDefinition | None:
    return _STAT_BY_KEY.get(key)


def format_milliseconds(value: int) -> str:
    text = f"{value / 1000:.2f}"
    return _trim_decimal(text) + "s"


def _trim_decimal(text: str) -> str:
    return text.rstrip("0").rstrip(".")


def format_signed_stat_value(value: int, definition: StatDefinition) -> str:
    sign = "+" if value >= 0 else ""
    if definition.unit == UNIT_MILLISECONDS:
        return sign + format_milliseconds(value)
    if definition.is_percent:
        return f"{sign}{value * 100 / PERCENT_SCALE:.2f}%"
    return f"{sign}{value}"


def format_signed_raw_value(value: int, *, percent: bool = False) -> str:
    sign = "+" if value >= 0 else ""
    if percent:
        return f"{sign}{value * 100 / PERCENT_SCALE:.2f}%"
    return f"{sign}{value}"


def format_stats_delta(stats: RoleStats) -> str:
    normalized = stats.normalize()
    parts: list[str] = []
    for definition in STAT_DEFINITIONS:
        value = normalized.stat_value(definition.key)
        if value == 0:
            continue
        label = _LABELS.get(definition.key, definition.label)
        parts.append(f"{label} {format_signed_stat_value(value, definition)}")
    return "、".join(parts) if parts else "暂无"


def _compact_percent(value: int) -> str:
    return _trim_decimal(f"{value * 100 / PERCENT_SCALE:.2f}") + "%"


def format_schedule_stat_value(
    value: int, definition: StatDefinition, *, compact: bool
) -> str:
    if definition.unit == UNIT_MILLISECONDS:
        return format_milliseconds(value)
    if definition.is_percent:
        if compact:
            return _compact_percent(value)
        return f"{value * 100 / PERCENT_SCALE:.2f}%"
    return str(value)


def format_schedule_stats_delta(stats: RoleStats, *, compact: bool = False) -> str:
    normalized = stats.normalize()
    parts: list[str] = []
    for definition in STAT_DEFINITIONS:
        value = normalized.stat_value(definition.key)
        if value == 0:
            continue
        label = _LABELS.get(definition.key, definition.label)
        sign = "+" if value >= 0 else ""
        raw = format_schedule_stat_value(value, definition, compact=compact)
        parts.append(f"{label} {sign}{raw}")
    return "、".join(parts) if parts else "暂无"
