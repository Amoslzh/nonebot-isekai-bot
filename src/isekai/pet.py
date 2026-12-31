from __future__ import annotations

import random
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import asyncpg
from nonebot.log import logger

from isekai.db import get_pool
from isekai.economy import INT64_MAX, ShopError, ensure_account_tx
from isekai.render import ASSETS_DIR
from isekai.season import (
    BENEFIT_PET_SEAL_CAPACITY,
    benefits_for_level,
    progress_from_total_xp,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from pathlib import Path

    from asyncpg import Connection, Record

STAGE_COUNT = 4
STAGE2_XP = 50
STAGE3_XP = 200
STAGE4_XP = 400
MAX_XP = STAGE4_XP
DEFAULT_SEAL_CAPACITY = 3
EXILE_ADOPTION_XP_RETAIN_PERCENT = 60

RARITY_C = "C"
RARITY_B = "B"
RARITY_A = "A"
RARITY_S = "S"

PET_IMAGE_DIR = ASSETS_DIR / "modules" / "isekai" / "images" / "pets"
DEFEATED_IMAGE_NAME = "cwsw.gif"

GM_TEST_PET_KEY = "gm-test-pet"
GM_TEST_PET_NAME = "GM测试宠物"
GM_TEST_PET_MAX_HP = 10000
GM_TEST_PET_ATTACK = 50000

SHIPPUDEN_SASUKE_PET_KEY = "cursemark_shippuden_sasuke"
SHIPPUDEN_NARUTO_PET_KEY = "bulwark_shippuden_naruto"
SHIPPUDEN_OBITO_PET_KEY = "riftblade_shippuden_obito"

DEFAULT_ERROR_TEXT = "宠物系统出错了，请稍后再试。"
PET_DEFEATED_OUT_OF_BATTLE_HINT = "当前出场宠物已阵亡，可使用补充生命的道具复活。"
MY_PET_EMPTY_TEXT = (
    "当前没有出场宠物。\n"
    "可以使用 召唤宠物 [封印序号] 让封印中的宠物出场。\n"
    "也可以使用道具 召唤阵 召唤新的宠物。"
)
NO_ACTIVE_BATTLE_TEXT = "当前没有正在进行的异界裂痕战斗。"

_INT_RE = re.compile(r"^[+-]?[0-9]+$")
USER_PET_COLUMNS = (
    "id, group_id, qq_id, pet_key, rarity, xp, current_hp, active, "
    "caretaking, exiled, exiled_at, created_at, updated_at"
)
SUMMON_WEIGHTS: tuple[tuple[str, int], ...] = ((RARITY_C, 80), (RARITY_B, 20))


class PetError(ShopError):
    default_message = DEFAULT_ERROR_TEXT


class PetUnavailableError(PetError):
    default_message = "宠物系统暂不可用"


class InvalidDefinitionError(PetError):
    default_message = "宠物配置异常，请联系管理员。"


class DefinitionNotFoundError(PetError):
    default_message = "宠物配置异常，请联系管理员。"


class NoSummonablePetError(PetError):
    default_message = "当前没有可召唤宠物。"


class ActivePetExistsError(PetError):
    default_message = "当前有出场的宠物，请先封印。"


class PetSealFullError(PetError):
    default_message = "封印位已满，可以使用封印胶囊增加封印位。"


class NoActivePetError(PetError):
    default_message = "当前没有出场宠物。"


class InvalidSealIndexError(PetError):
    default_message = "没有这个封印序号。"


class PetNotFoundError(PetError):
    default_message = "没有这个封印序号。"


class InvalidExileIndexError(PetError):
    default_message = "没有这个放逐之地序号。"


class SkillLockedError(PetError):
    default_message = "你现在无法使出该技能。"


class SkillNotFoundError(PetError):
    default_message = "当前出场的宠物不会该技能。"


class InvalidSealDeltaError(PetError):
    default_message = DEFAULT_ERROR_TEXT


class PetDefeatedError(PetError):
    default_message = "宠物已阵亡，请使用补充生命的道具复活。"


class NoCaretakingPetError(PetError):
    default_message = DEFAULT_ERROR_TEXT


class RebirthStageLockedError(PetError):
    default_message = "当前出场宠物经验不足200，达到第三阶段后才能转生。"


class PetXPNotFullError(PetError):
    default_message = "当前出场宠物经验还没有达到400，暂时无法觉醒。"


class AwakeningLimitReachedError(PetError):
    default_message = "该宠物觉醒次数已达上限。"


class AwakeningSkillNotFoundError(PetError):
    default_message = "该宠物暂未注册觉醒技。"


class AwakeningNotFoundError(PetError):
    default_message = "当前出场宠物还未觉醒，无法恢复觉醒技使用次数。"


class AwakeningStageLockedError(PetError):
    default_message = "当前出场宠物需要达到第四阶段才能使用觉醒技。"


class AwakeningUseExhaustedError(PetError):
    default_message = "今日觉醒技使用次数已用完。"


class AwakeningUseNotConsumedError(PetError):
    default_message = "当前出场宠物今日的觉醒技使用次数还没有消耗，无法恢复。"


class InvalidXPDeltaError(PetError):
    default_message = DEFAULT_ERROR_TEXT


class InvalidHPDamageError(PetError):
    default_message = DEFAULT_ERROR_TEXT


class InvalidEffectDeltaError(PetError):
    default_message = DEFAULT_ERROR_TEXT


class UseConditionNotMetError(PetError):
    default_message = "道具使用条件不满足，请确认用法或当前状态。"


class InvalidPresetNameError(PetError):
    default_message = "装备方案参数请使用序号，例如：移形换影3 2。"


class PresetNotFoundError(PetError):
    default_message = "没有这个装备方案序号，移形换影未消耗。请先发送：装备方案"


class PresetUnavailableError(PetError):
    default_message = (
        "装备方案中的装备已失效、上架、在锻造台或封印中，"
        "移形换影未消耗。请重新保存方案。"
    )


class EquipmentUnavailableError(PetError):
    default_message = "装备方案暂时无法切换，移形换影未消耗。"


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    command: str
    description: str
    image: str
    fixed_damage: int = 0
    cooldown: int = 0
    effect_key: str = ""
    max_hp_damage_percent: int = 0
    shield_break_layers: int = 0
    unlock_stage: int = 0


@dataclass(frozen=True, slots=True)
class StageDefinition:
    name: str
    base_hp: int
    base_attack: int
    image: str
    skills: tuple[SkillDefinition, ...] = ()


@dataclass(frozen=True, slots=True)
class PetDefinition:
    key: str
    name: str
    rarity: str
    pet_type: str
    stages: tuple[StageDefinition, ...]
    series: str = ""


@dataclass(frozen=True, slots=True)
class UserPet:
    id: int
    group_id: int
    qq_id: int
    pet_key: str
    rarity: str
    xp: int
    current_hp: int
    active: bool
    caretaking: bool
    exiled: bool
    exiled_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PetView:
    pet: UserPet
    definition: PetDefinition
    stage_index: int
    stage: StageDefinition


def _skill(  # noqa: PLR0913
    command: str,
    description: str,
    image: str,
    *,
    fixed_damage: int = 0,
    cooldown: int = 0,
    effect_key: str = "",
    max_hp_damage_percent: int = 0,
    shield_break_layers: int = 0,
    unlock_stage: int = 0,
) -> SkillDefinition:
    return SkillDefinition(
        command=command,
        description=description,
        image=image,
        fixed_damage=fixed_damage,
        cooldown=cooldown,
        effect_key=effect_key,
        max_hp_damage_percent=max_hp_damage_percent,
        shield_break_layers=shield_break_layers,
        unlock_stage=unlock_stage,
    )


def _stage(
    name: str,
    base_hp: int,
    base_attack: int,
    image: str,
    *skills: SkillDefinition,
) -> StageDefinition:
    return StageDefinition(
        name=name,
        base_hp=base_hp,
        base_attack=base_attack,
        image=image,
        skills=skills,
    )


_GHOST_SKILL_DESC = "造成伤害"


def _sheep_skill(damage: int) -> SkillDefinition:
    return _skill(
        "低语诅咒",
        _GHOST_SKILL_DESC,
        "Sheep_jn1.gif",
        fixed_damage=damage,
        cooldown=7,
    )


_SHEEP_SKILL = _sheep_skill
_ROCK_THROW_DESC = "造成伤害；命中后使怪物眩晕3秒；命中眩晕状态的怪物时伤害翻倍。"
_CHIDORI_DESC = "造成伤害；感电期间造成额外伤害。"
_NARUTO_RASENGAN_DESC = (
    "造成伤害并附加最大生命值伤害；破除2层护盾；影分身存在时最终伤害翻倍并破除4层护盾。"
)
_OBITO_FIREBALL_DESC = (
    "造成伤害，命中后削减2层护盾并点燃怪物；每4秒造成1次灼烧，共3次，"
    "每次灼烧削减1层护盾。灼烧伤害随宠物阶段和角色攻击力提高。"
)

_PET_DEFINITIONS: tuple[PetDefinition, ...] = (
    PetDefinition(
        key="riftblade_ghost",
        name="裂刃",
        rarity=RARITY_C,
        pet_type="裂刃",
        stages=(
            _stage("雾影", 100, 16, "ghost1.gif"),
            _stage("夜行", 250, 50, "ghost2.gif"),
            _stage(
                "断魂",
                500,
                150,
                "ghost3.gif",
                _skill(
                    "断魂击",
                    _GHOST_SKILL_DESC,
                    "ghost_jn1.gif",
                    fixed_damage=250,
                    cooldown=17,
                ),
            ),
            _stage(
                "幽冥",
                850,
                320,
                "ghost4.gif",
                _skill(
                    "断魂击",
                    _GHOST_SKILL_DESC,
                    "ghost_jn1.gif",
                    fixed_damage=360,
                    cooldown=17,
                ),
            ),
        ),
    ),
    PetDefinition(
        key="hexspirit_sheep",
        name="咒灵",
        rarity=RARITY_C,
        pet_type="咒纹",
        stages=(
            _stage("绵眠", 75, 10, "Sheep1.gif"),
            _stage("低语", 120, 25, "Sheep2.gif", _SHEEP_SKILL(100)),
            _stage("月蚀", 350, 70, "Sheep3.gif", _SHEEP_SKILL(250)),
            _stage("灾厄", 600, 150, "Sheep4.gif", _SHEEP_SKILL(600)),
        ),
    ),
    PetDefinition(
        key="bulwark_rockgolem",
        name="磐守",
        rarity=RARITY_C,
        pet_type="磐守",
        stages=(
            _stage("碎岩", 150, 12, "rockgolem1.gif"),
            _stage("厚岩", 400, 35, "rockgolem2.gif"),
            _stage(
                "山脊",
                800,
                100,
                "rockgolem3.gif",
                _skill(
                    "投石",
                    _ROCK_THROW_DESC,
                    "rockgolem_jn1.gif",
                    fixed_damage=150,
                    cooldown=12,
                    effect_key="rockgolem_rock_throw",
                ),
            ),
            _stage(
                "峦岳",
                1200,
                200,
                "rockgolem4.gif",
                _skill(
                    "投石",
                    _ROCK_THROW_DESC,
                    "rockgolem_jn1.gif",
                    fixed_damage=260,
                    cooldown=12,
                    effect_key="rockgolem_rock_throw",
                ),
            ),
        ),
    ),
    PetDefinition(
        key=SHIPPUDEN_SASUKE_PET_KEY,
        name="疾风传佐助",
        rarity=RARITY_A,
        pet_type="咒纹",
        series="佐助系列",
        stages=(
            _stage("疾风传佐助", 80, 14, "shippuden_sasuke_stage12.gif"),
            _stage(
                "疾风传佐助",
                130,
                28,
                "shippuden_sasuke_stage12.gif",
                _skill(
                    "千鸟",
                    _CHIDORI_DESC,
                    "shippuden_sasuke_chidori_stage2.png",
                    fixed_damage=120,
                    cooldown=7,
                    effect_key="sasuke_chidori",
                ),
            ),
            _stage(
                "疾风传佐助",
                380,
                78,
                "shippuden_sasuke_stage34.gif",
                _skill(
                    "千鸟",
                    _CHIDORI_DESC,
                    "shippuden_sasuke_chidori_stage34.gif",
                    fixed_damage=280,
                    cooldown=7,
                    effect_key="sasuke_chidori",
                ),
            ),
            _stage(
                "疾风传佐助",
                640,
                160,
                "shippuden_sasuke_stage34.gif",
                _skill(
                    "千鸟",
                    _CHIDORI_DESC,
                    "shippuden_sasuke_chidori_stage34.gif",
                    fixed_damage=640,
                    cooldown=7,
                    effect_key="sasuke_chidori",
                ),
            ),
        ),
    ),
    PetDefinition(
        key=SHIPPUDEN_NARUTO_PET_KEY,
        name="疾风传鸣人",
        rarity=RARITY_A,
        pet_type="磐守",
        stages=(
            _stage("疾风传鸣人", 180, 13, "shippuden_naruto_stage12.gif"),
            _stage(
                "疾风传鸣人",
                420,
                38,
                "shippuden_naruto_stage12.gif",
                _skill(
                    "多重影分身",
                    "消耗最大生命值10%，召唤生命值为消耗量×（200%+赛季等级%）的"
                    "影分身，持续25秒；怪物普通攻击优先攻击全队最新影分身，"
                    "嘲讽时攻击嘲讽者的影分身，最多抵挡2次。",
                    "shippuden_naruto_shadow_clone.png",
                    cooldown=20,
                    effect_key="naruto_shadow_clone",
                ),
            ),
            _stage(
                "疾风传鸣人",
                850,
                120,
                "shippuden_naruto_stage34.gif",
                _skill(
                    "螺旋丸",
                    _NARUTO_RASENGAN_DESC,
                    "shippuden_naruto_rasengan.gif",
                    fixed_damage=130,
                    cooldown=12,
                    effect_key="naruto_rasengan",
                    max_hp_damage_percent=5,
                    shield_break_layers=2,
                ),
            ),
            _stage(
                "疾风传鸣人",
                1300,
                230,
                "shippuden_naruto_stage34.gif",
                _skill(
                    "螺旋丸",
                    _NARUTO_RASENGAN_DESC,
                    "shippuden_naruto_rasengan.gif",
                    fixed_damage=280,
                    cooldown=12,
                    effect_key="naruto_rasengan",
                    max_hp_damage_percent=10,
                    shield_break_layers=2,
                ),
            ),
        ),
    ),
    PetDefinition(
        key=SHIPPUDEN_OBITO_PET_KEY,
        name="疾风传带土",
        rarity=RARITY_A,
        pet_type="裂刃",
        stages=(
            _stage("疾风传带土", 110, 18, "shippuden_obito_stage12.gif"),
            _stage("疾风传带土", 260, 55, "shippuden_obito_stage12.gif"),
            _stage(
                "疾风传带土",
                520,
                160,
                "shippuden_obito_stage34.gif",
                _skill(
                    "豪火球之术",
                    _OBITO_FIREBALL_DESC,
                    "shippuden_obito_fireball.gif",
                    fixed_damage=200,
                    cooldown=25,
                    effect_key="obito_fireball",
                    shield_break_layers=2,
                ),
            ),
            _stage(
                "疾风传带土",
                880,
                330,
                "shippuden_obito_stage34.gif",
                _skill(
                    "豪火球之术",
                    _OBITO_FIREBALL_DESC,
                    "shippuden_obito_fireball.gif",
                    fixed_damage=350,
                    cooldown=25,
                    effect_key="obito_fireball",
                    shield_break_layers=2,
                ),
            ),
        ),
    ),
)

_PET_DEFINITIONS_BY_KEY = {
    definition.key: definition for definition in _PET_DEFINITIONS
}
_GM_TEST_PET_DEFINITION = PetDefinition(
    key=GM_TEST_PET_KEY,
    name=GM_TEST_PET_NAME,
    rarity=RARITY_S,
    pet_type="裂刃",
    stages=tuple(
        StageDefinition(
            name=GM_TEST_PET_NAME,
            base_hp=GM_TEST_PET_MAX_HP,
            base_attack=GM_TEST_PET_ATTACK,
            image="ghost1.gif",
        )
        for _ in range(STAGE_COUNT)
    ),
)

_AWAKENING_COMMAND_BY_PET_KEY = {
    "hexspirit_sheep": "灾厄降临",
    "riftblade_ghost": "幽冥爆斩",
    "bulwark_rockgolem": "钢岩束缚",
    SHIPPUDEN_SASUKE_PET_KEY: "麒麟",
    SHIPPUDEN_NARUTO_PET_KEY: "螺旋丸手里剑",
    SHIPPUDEN_OBITO_PET_KEY: "神威",
}


def pet_definitions() -> tuple[PetDefinition, ...]:
    return _PET_DEFINITIONS


def definition_for_key(pet_key: str) -> PetDefinition | None:
    return _PET_DEFINITIONS_BY_KEY.get(pet_key.strip())


def awakening_name_for_pet(pet_key: str) -> str:
    return _AWAKENING_COMMAND_BY_PET_KEY.get(pet_key.strip(), "")


def clamp_xp(xp: int) -> int:
    if xp < 0:
        return 0
    if xp > MAX_XP:
        return MAX_XP
    return xp


def stage_index_for_xp(xp: int) -> int:
    clamped = clamp_xp(xp)
    if clamped >= STAGE4_XP:
        return 3
    if clamped >= STAGE3_XP:
        return 2
    if clamped >= STAGE2_XP:
        return 1
    return 0


def stage_for_xp(definition: PetDefinition, xp: int) -> tuple[StageDefinition, int]:
    if len(definition.stages) != STAGE_COUNT:
        raise InvalidDefinitionError
    index = stage_index_for_xp(xp)
    return definition.stages[index], index


def stage_xp_cap(stage_index: int) -> int:
    if stage_index <= 0:
        return STAGE2_XP
    if stage_index == 1:
        return STAGE3_XP
    return MAX_XP


def _stage_skill(stage: StageDefinition, command: str) -> SkillDefinition | None:
    for skill in stage.skills:
        if skill.command == command:
            return skill
    return None


def available_skill(
    definition: PetDefinition, command: str, stage_index: int
) -> SkillDefinition | None:
    if len(definition.stages) != STAGE_COUNT or stage_index < 0:
        return None
    index = min(stage_index, len(definition.stages) - 1)
    current_stage = stage_index + 1
    while index >= 0:
        skill = _stage_skill(definition.stages[index], command)
        if skill is not None and skill.unlock_stage <= current_stage:
            return skill
        index -= 1
    return None


def has_future_skill(definition: PetDefinition, command: str, stage_index: int) -> bool:
    if len(definition.stages) != STAGE_COUNT:
        return False
    current_stage = stage_index + 1
    for index, stage in enumerate(definition.stages):
        skill = _stage_skill(stage, command)
        if skill is None:
            continue
        if index > stage_index or skill.unlock_stage > current_stage:
            return True
    return False


def available_skills(
    definition: PetDefinition, stage_index: int
) -> list[SkillDefinition]:
    if len(definition.stages) != STAGE_COUNT or stage_index < 0:
        return []
    index = min(stage_index, len(definition.stages) - 1)
    current_stage = stage_index + 1
    seen: set[str] = set()
    result: list[SkillDefinition] = []
    while index >= 0:
        for skill in definition.stages[index].skills:
            if skill.command in seen:
                continue
            if skill.unlock_stage > current_stage:
                continue
            seen.add(skill.command)
            result.append(skill)
        index -= 1
    return result


def skill_commands() -> list[str]:
    seen: set[str] = set()
    for definition in _PET_DEFINITIONS:
        for stage in definition.stages:
            for skill in stage.skills:
                command = skill.command.strip()
                if command:
                    seen.add(command)
    return sorted(seen)


def skill_definitions() -> list[SkillDefinition]:
    by_command: dict[str, SkillDefinition] = {}
    for definition in _PET_DEFINITIONS:
        for stage in definition.stages:
            for skill in stage.skills:
                if skill.command not in by_command:
                    by_command[skill.command] = skill
    return [by_command[command] for command in sorted(by_command)]


def random_summon_definition(rng: random.Random | None = None) -> PetDefinition:
    generator = rng or random
    available = [
        rarity
        for rarity, weight in SUMMON_WEIGHTS
        if weight > 0
        and any(definition.rarity == rarity for definition in _PET_DEFINITIONS)
    ]
    candidates_by_rarity = {
        rarity: [
            definition for definition in _PET_DEFINITIONS if definition.rarity == rarity
        ]
        for rarity, _ in SUMMON_WEIGHTS
    }
    weights = [
        (rarity, weight)
        for rarity, weight in SUMMON_WEIGHTS
        if rarity in available and candidates_by_rarity[rarity]
    ]
    total = sum(weight for _, weight in weights)
    if total <= 0:
        raise NoSummonablePetError
    roll = generator.randrange(total)
    accumulated = 0
    for rarity, weight in weights:
        accumulated += weight
        if roll < accumulated:
            candidates = candidates_by_rarity[rarity]
            return candidates[generator.randrange(len(candidates))]
    raise NoSummonablePetError


def _user_pet_from_row(row: Record) -> UserPet:
    return UserPet(
        id=int(row["id"]),
        group_id=int(row["group_id"]),
        qq_id=int(row["qq_id"]),
        pet_key=str(row["pet_key"]),
        rarity=str(row["rarity"] or ""),
        xp=int(row["xp"] or 0),
        current_hp=int(row["current_hp"] or 0),
        active=bool(row["active"]),
        caretaking=bool(row["caretaking"]),
        exiled=bool(row["exiled"]),
        exiled_at=row["exiled_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def view_from_pet(user_pet: UserPet) -> PetView:
    if user_pet.pet_key == GM_TEST_PET_KEY:
        definition = _GM_TEST_PET_DEFINITION
    else:
        definition = definition_for_key(user_pet.pet_key)
        if definition is None:
            raise DefinitionNotFoundError
    if len(definition.stages) != STAGE_COUNT:
        raise InvalidDefinitionError
    stage, stage_index = stage_for_xp(definition, user_pet.xp)
    if not user_pet.rarity:
        user_pet = replace(user_pet, rarity=definition.rarity)
    return PetView(
        pet=user_pet,
        definition=definition,
        stage_index=stage_index,
        stage=stage,
    )


def _views_from_pets(pets: Sequence[UserPet]) -> list[PetView]:
    return [view_from_pet(user_pet) for user_pet in pets]


def active_pet_image_bytes(view: PetView) -> bytes | None:
    filename = DEFEATED_IMAGE_NAME if view.pet.current_hp <= 0 else view.stage.image
    if not filename.strip():
        return None
    path: Path = PET_IMAGE_DIR / filename
    try:
        return path.read_bytes()
    except OSError:
        return None


def format_active_pet(
    view: PetView,
    max_hp: int | None = None,
    same_source_labels: Sequence[str] = (),
    defeated_hint: str = PET_DEFEATED_OUT_OF_BATTLE_HINT,
) -> str:
    effective_max_hp = view.stage.base_hp if max_hp is None else max_hp
    rarity = view.pet.rarity or view.definition.rarity
    lines = [f"当前出场宠物：{view.stage.name}"]
    if view.definition.pet_type:
        lines.append(f"类型：{view.definition.pet_type}")
    lines.extend(
        (
            f"稀有度：{rarity}",
            f"经验值：{clamp_xp(view.pet.xp)}/{stage_xp_cap(view.stage_index)}",
            f"生命：{view.pet.current_hp}/{effective_max_hp}",
        )
    )
    if view.pet.current_hp <= 0 and defeated_hint.strip():
        lines.append(defeated_hint.strip())
    if same_source_labels:
        lines.append(" ".join(same_source_labels))
    skills = available_skills(view.definition, view.stage_index)
    if not skills:
        skills = list(view.stage.skills)
    if skills:
        lines.append("")
        lines.append("技能：")
        lines.extend(
            f"{index}. {skill.command}" for index, skill in enumerate(skills, 1)
        )
    return "\n".join(lines)


def format_my_seals(sealed: Sequence[PetView], capacity: int) -> str:
    if not sealed:
        return f"封印中没有宠物。\n当前封印位：0/{capacity}。"
    lines = ["我的封印："]
    lines.extend(
        f"{index}. {view.stage.name} {view.pet.current_hp}/{view.stage.base_hp}"
        for index, view in enumerate(sealed, 1)
    )
    lines.extend(
        (
            "",
            f"当前封印位：{len(sealed)}/{capacity}。",
            "发送 召唤宠物 [序号] 让封印宠物出场。",
        )
    )
    return "\n".join(lines)


def format_exile_land(exiled: Sequence[PetView]) -> str:
    if not exiled:
        return "放逐之地暂时没有宠物。"
    lines = ["放逐之地："]
    lines.extend(
        f"{index}. {view.stage.name} 经验{clamp_xp(view.pet.xp)} "
        f"生命{view.pet.current_hp}/{view.stage.base_hp}"
        for index, view in enumerate(exiled, 1)
    )
    lines.extend(("", "发送 收养宠物 [序号] 收养。"))
    return "\n".join(lines)


def parse_seal_index(text: str) -> int:
    fields = text.strip().split()
    if not fields or not _INT_RE.match(fields[0]):
        return 0
    value = int(fields[0], 10)
    if value <= 0 or value > INT64_MAX:
        return 0
    return value


def reply_pet_error(error: Exception) -> str:
    if isinstance(error, PetError):
        return str(error)
    return DEFAULT_ERROR_TEXT


PET_DEFEATED_OUT_OF_BATTLE_HINT = "当前出场宠物已阵亡，可使用补充生命的道具复活。"


def pet_command_error_text(error: Exception) -> str:
    if isinstance(error, PetDefeatedError):
        return PET_DEFEATED_OUT_OF_BATTLE_HINT
    if isinstance(error, AwakeningNotFoundError):
        return "你还没有觉醒这个宠物技能。"
    if isinstance(error, AwakeningUseExhaustedError):
        return "今日该觉醒技使用次数已用完。"
    if isinstance(error, PetXPNotFullError):
        return "当前出场宠物经验还没有满。"
    return reply_pet_error(error)


async def _active_pet_row_tx(
    conn: Connection, group_id: int, qq_id: int
) -> Record | None:
    return await conn.fetchrow(
        f"SELECT {USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = true "
        "AND caretaking = false AND exiled = false ORDER BY id LIMIT 1",
        group_id,
        qq_id,
    )


async def _sealed_pets_tx(conn: Connection, group_id: int, qq_id: int) -> list[PetView]:
    rows = await conn.fetch(
        f"SELECT {USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = false "
        "AND caretaking = false AND exiled = false "
        "ORDER BY updated_at ASC, id ASC",
        group_id,
        qq_id,
    )
    return _views_from_pets([_user_pet_from_row(row) for row in rows])


async def _exiled_pets_tx(conn: Connection, group_id: int) -> list[PetView]:
    rows = await conn.fetch(
        f"SELECT {USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND exiled = true ORDER BY exiled_at, id",
        group_id,
    )
    return _views_from_pets([_user_pet_from_row(row) for row in rows])


async def active_pet_tx(conn: Connection, group_id: int, qq_id: int) -> PetView | None:
    row = await _active_pet_row_tx(conn, group_id, qq_id)
    if row is None:
        return None
    return view_from_pet(_user_pet_from_row(row))


async def active_pet(group_id: int, qq_id: int) -> PetView | None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await active_pet_tx(conn, group_id, qq_id)


async def caretaking_pet_tx(
    conn: Connection, group_id: int, qq_id: int
) -> PetView | None:
    row = await conn.fetchrow(
        f"SELECT {USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND caretaking = true "
        "AND exiled = false ORDER BY id LIMIT 1",
        group_id,
        qq_id,
    )
    if row is None:
        return None
    return view_from_pet(_user_pet_from_row(row))


async def start_caretaking_tx(
    conn: Connection, group_id: int, qq_id: int
) -> PetView | None:
    existing = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND caretaking = true "
        "AND exiled = false)",
        group_id,
        qq_id,
    )
    if existing:
        raise ActivePetExistsError
    try:
        row = await conn.fetchrow(
            f"UPDATE user_pets SET active = false, caretaking = true, "
            f"exiled = false, exiled_at = NULL, updated_at = now() "
            f"WHERE group_id = $1 AND qq_id = $2 AND active = true "
            f"AND caretaking = false AND exiled = false "
            f"RETURNING {USER_PET_COLUMNS}",
            group_id,
            qq_id,
        )
    except asyncpg.UniqueViolationError as e:
        raise ActivePetExistsError from e
    if row is None:
        raise NoActivePetError
    return view_from_pet(_user_pet_from_row(row))


async def swap_caretaking_tx(
    conn: Connection, group_id: int, qq_id: int
) -> PetView | None:
    active_row = await conn.fetchrow(
        f"SELECT {USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = true "
        "AND caretaking = false AND exiled = false "
        "ORDER BY id LIMIT 1 FOR UPDATE",
        group_id,
        qq_id,
    )
    if active_row is None:
        raise NoActivePetError
    caretaking_row = await conn.fetchrow(
        f"SELECT {USER_PET_COLUMNS} FROM user_pets "
        "WHERE group_id = $1 AND qq_id = $2 AND active = false "
        "AND caretaking = true AND exiled = false "
        "ORDER BY id LIMIT 1 FOR UPDATE",
        group_id,
        qq_id,
    )
    if caretaking_row is None:
        raise NoCaretakingPetError
    active_id = int(active_row["id"])
    caretaking_id = int(caretaking_row["id"])
    await conn.execute(
        "UPDATE user_pets SET active = false, caretaking = false, "
        "exiled = false, exiled_at = NULL, updated_at = now() "
        "WHERE id = ANY($1::bigint[]) AND group_id = $2 AND qq_id = $3",
        [active_id, caretaking_id],
        group_id,
        qq_id,
    )
    try:
        activated = await conn.fetchrow(
            f"UPDATE user_pets SET active = true, caretaking = false, "
            f"exiled = false, exiled_at = NULL, updated_at = now() "
            f"WHERE id = $1 AND group_id = $2 AND qq_id = $3 "
            f"RETURNING {USER_PET_COLUMNS}",
            caretaking_id,
            group_id,
            qq_id,
        )
        if activated is None:
            raise NoCaretakingPetError
        caretaker = await conn.fetchrow(
            f"UPDATE user_pets SET active = false, caretaking = true, "
            f"exiled = false, exiled_at = NULL, updated_at = now() "
            f"WHERE id = $1 AND group_id = $2 AND qq_id = $3 "
            f"RETURNING {USER_PET_COLUMNS}",
            active_id,
            group_id,
            qq_id,
        )
        if caretaker is None:
            raise NoActivePetError
    except asyncpg.UniqueViolationError as e:
        raise ActivePetExistsError from e
    return view_from_pet(_user_pet_from_row(caretaker))


async def recall_caretaking_tx(conn: Connection, group_id: int, qq_id: int) -> PetView:
    has_active = await has_active_pet_tx(conn, group_id, qq_id)
    if has_active:
        capacity = await _base_seal_capacity_tx(conn, group_id, qq_id)
        try:
            bonus = await _season_seal_capacity_bonus_tx(conn, group_id, qq_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"读取赛季封印位加成失败：{e}")
            bonus = 0
        capacity += max(0, bonus)
        sealed = await _sealed_pets_tx(conn, group_id, qq_id)
        if len(sealed) >= capacity:
            raise PetSealFullError
    try:
        row = await conn.fetchrow(
            f"UPDATE user_pets SET active = NOT $3, caretaking = false, "
            f"exiled = false, exiled_at = NULL, updated_at = now() "
            f"WHERE group_id = $1 AND qq_id = $2 AND active = false "
            f"AND caretaking = true AND exiled = false "
            f"RETURNING {USER_PET_COLUMNS}",
            group_id,
            qq_id,
            has_active,
        )
    except asyncpg.UniqueViolationError as e:
        raise ActivePetExistsError from e
    if row is None:
        raise NoCaretakingPetError
    return view_from_pet(_user_pet_from_row(row))


async def sealed_pets(group_id: int, qq_id: int) -> list[PetView]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await _sealed_pets_tx(conn, group_id, qq_id)


async def exiled_pets(group_id: int) -> list[PetView]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await _exiled_pets_tx(conn, group_id)


async def has_active_pet_tx(conn: Connection, group_id: int, qq_id: int) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM user_pets "
            "WHERE group_id = $1 AND qq_id = $2 AND active = true "
            "AND caretaking = false AND exiled = false)",
            group_id,
            qq_id,
        )
    )


async def _base_seal_capacity_tx(conn: Connection, group_id: int, qq_id: int) -> int:
    await ensure_account_tx(conn, qq_id, group_id)
    capacity = await conn.fetchval(
        "SELECT pet_seal_capacity FROM user_accounts "
        "WHERE group_id = $1 AND qq_id = $2",
        group_id,
        qq_id,
    )
    return max(DEFAULT_SEAL_CAPACITY, int(capacity or 0))


async def _season_seal_capacity_bonus_tx(
    conn: Connection, group_id: int, qq_id: int
) -> int:
    total_xp = await conn.fetchval(
        "SELECT p.total_xp FROM seasons s "
        "LEFT JOIN season_user_progress p ON p.season_id = s.id "
        "AND p.group_id = $1 AND p.qq_id = $2 "
        "WHERE s.status = 'active' "
        "ORDER BY s.starts_at DESC, s.id DESC LIMIT 1",
        group_id,
        qq_id,
    )
    if total_xp is None:
        return 0
    level = progress_from_total_xp(int(total_xp)).level
    for benefit in benefits_for_level(level):
        if benefit.key == BENEFIT_PET_SEAL_CAPACITY and benefit.value > 0:
            return benefit.value
    return 0


async def seal_capacity(group_id: int, qq_id: int) -> int:
    pool = await get_pool()
    async with pool.acquire() as conn:
        capacity = await _base_seal_capacity_tx(conn, group_id, qq_id)
        try:
            bonus = await _season_seal_capacity_bonus_tx(conn, group_id, qq_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"读取赛季封印位加成失败：{e}")
            bonus = 0
    return capacity + max(0, bonus)


async def increase_seal_capacity_tx(
    conn: Connection, group_id: int, qq_id: int, delta: int = 1
) -> int:
    if delta <= 0:
        raise InvalidSealDeltaError
    await ensure_account_tx(conn, qq_id, group_id)
    capacity = await conn.fetchval(
        "UPDATE user_accounts "
        "SET pet_seal_capacity = pet_seal_capacity + $1, updated_at = now() "
        "WHERE group_id = $2 AND qq_id = $3 RETURNING pet_seal_capacity",
        delta,
        group_id,
        qq_id,
    )
    if capacity is None:
        raise PetUnavailableError
    return max(DEFAULT_SEAL_CAPACITY, int(capacity))


async def add_active_pet_tx(  # noqa: PLR0913, PLR0917
    conn: Connection,
    group_id: int,
    qq_id: int,
    pet_key: str,
    rarity: str,
    current_hp: int,
) -> PetView:
    if not pet_key.strip() or current_hp <= 0:
        raise DefinitionNotFoundError
    await ensure_account_tx(conn, qq_id, group_id)
    if await has_active_pet_tx(conn, group_id, qq_id):
        raise ActivePetExistsError
    try:
        row = await conn.fetchrow(
            "INSERT INTO user_pets "
            "(group_id, qq_id, pet_key, rarity, xp, current_hp, active, updated_at) "
            f"VALUES ($1, $2, $3, $4, 0, $5, true, now()) "
            f"RETURNING {USER_PET_COLUMNS}",
            group_id,
            qq_id,
            pet_key,
            rarity,
            current_hp,
        )
    except asyncpg.UniqueViolationError as e:
        raise ActivePetExistsError from e
    if row is None:
        raise PetUnavailableError
    return view_from_pet(_user_pet_from_row(row))


async def seal_active_pet(group_id: int, qq_id: int) -> PetView:
    capacity = await seal_capacity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        sealed = await _sealed_pets_tx(conn, group_id, qq_id)
        if len(sealed) >= capacity:
            raise PetSealFullError
        row = await conn.fetchrow(
            f"UPDATE user_pets SET active = false, exiled = false, exiled_at = NULL, "
            f"updated_at = now() WHERE group_id = $1 AND qq_id = $2 "
            f"AND active = true AND caretaking = false AND exiled = false "
            f"RETURNING {USER_PET_COLUMNS}",
            group_id,
            qq_id,
        )
        if row is None:
            raise NoActivePetError
        return view_from_pet(_user_pet_from_row(row))


async def activate_sealed_pet(group_id: int, qq_id: int, index: int) -> PetView:
    if index <= 0:
        raise InvalidSealIndexError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        if await has_active_pet_tx(conn, group_id, qq_id):
            raise ActivePetExistsError
        sealed = await _sealed_pets_tx(conn, group_id, qq_id)
        if index > len(sealed):
            raise InvalidSealIndexError
        target_id = sealed[index - 1].pet.id
        try:
            row = await conn.fetchrow(
                f"UPDATE user_pets SET active = true, caretaking = false, "
                f"exiled = false, exiled_at = NULL, updated_at = now() "
                f"WHERE id = $1 AND group_id = $2 AND qq_id = $3 "
                f"AND active = false AND caretaking = false AND exiled = false "
                f"RETURNING {USER_PET_COLUMNS}",
                target_id,
                group_id,
                qq_id,
            )
        except asyncpg.UniqueViolationError as e:
            raise ActivePetExistsError from e
        if row is None:
            raise PetNotFoundError
        return view_from_pet(_user_pet_from_row(row))


async def exile_active_pet(group_id: int, qq_id: int) -> PetView:
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            f"UPDATE user_pets SET active = false, caretaking = false, "
            f"exiled = true, exiled_at = now(), updated_at = now() "
            f"WHERE group_id = $1 AND qq_id = $2 AND active = true "
            f"AND caretaking = false AND exiled = false "
            f"RETURNING {USER_PET_COLUMNS}",
            group_id,
            qq_id,
        )
        if row is None:
            raise NoActivePetError
        return view_from_pet(_user_pet_from_row(row))


async def adopt_exiled_pet(group_id: int, qq_id: int, index: int) -> PetView:
    if index <= 0:
        raise InvalidExileIndexError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        if await has_active_pet_tx(conn, group_id, qq_id):
            raise ActivePetExistsError
        exiled = await _exiled_pets_tx(conn, group_id)
        if index > len(exiled):
            raise InvalidExileIndexError
        target_id = exiled[index - 1].pet.id
        await ensure_account_tx(conn, qq_id, group_id)
        try:
            row = await conn.fetchrow(
                f"UPDATE user_pets SET qq_id = $1, "
                f"xp = LEAST({MAX_XP}, GREATEST(0, xp * $2 / 100)), "
                f"active = true, caretaking = false, exiled = false, "
                f"exiled_at = NULL, updated_at = now() "
                f"WHERE id = $3 AND group_id = $4 AND exiled = true "
                f"RETURNING {USER_PET_COLUMNS}",
                qq_id,
                EXILE_ADOPTION_XP_RETAIN_PERCENT,
                target_id,
                group_id,
            )
        except asyncpg.UniqueViolationError as e:
            raise ActivePetExistsError from e
        if row is None:
            raise PetNotFoundError
        return view_from_pet(_user_pet_from_row(row))


async def add_test_pet(group_id: int, qq_id: int) -> PetView:
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        return await add_active_pet_tx(
            conn,
            group_id,
            qq_id,
            GM_TEST_PET_KEY,
            RARITY_S,
            GM_TEST_PET_MAX_HP,
        )


async def clear_exiled_pets() -> int:
    pool = await get_pool()
    async with pool.acquire() as conn:
        cleared = await conn.fetchval(
            "WITH deleted AS (DELETE FROM user_pets WHERE exiled = true RETURNING id) "
            "SELECT count(*) FROM deleted"
        )
    return int(cleared or 0)


async def use_skill(group_id: int, qq_id: int, command: str) -> SkillDefinition:
    cleaned = command.strip()
    if not cleaned:
        raise SkillNotFoundError
    view = await active_pet(group_id, qq_id)
    if view is None:
        raise NoActivePetError
    skill = available_skill(view.definition, cleaned, view.stage_index)
    if skill is None:
        if has_future_skill(view.definition, cleaned, view.stage_index):
            raise SkillLockedError
        raise SkillNotFoundError
    return skill
