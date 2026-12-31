from dataclasses import replace

from isekai import artifact
from isekai.character import PERCENT_SCALE, RoleStats


def test_artifact_definitions_and_text_aliases() -> None:
    definitions = artifact.artifact_definitions()
    assert [definition.artifact_type for definition in definitions] == [
        "裂刃",
        "咒纹",
        "磐守",
    ]
    assert [definition.name for definition in definitions] == [
        "幽焰断魂刃",
        "星翼双咒杖",
        "磐晶守誓斧",
    ]
    assert artifact.artifact_definition_by_type(" 裂刃 ") == definitions[0]
    assert artifact.artifact_definition_by_type("不存在") is None
    assert artifact.artifact_definition_by_text("1") == definitions[0]
    assert artifact.artifact_definition_by_text("2") == definitions[1]
    assert artifact.artifact_definition_by_text("3") == definitions[2]
    assert artifact.artifact_definition_by_text("RiftBlade") == definitions[0]
    assert artifact.artifact_definition_by_text("hexspirit神器") == definitions[1]
    assert artifact.artifact_definition_by_text("Bulwark") == definitions[2]
    assert artifact.artifact_definition_by_text("裂刃") == definitions[0]
    assert artifact.artifact_definition_by_text("4") is None
    assert artifact.artifact_definition_by_text("") is None


def test_artifact_normalization() -> None:
    assert artifact.normalize_artifact_type(" 咒纹 ") == "咒纹"
    assert artifact.normalize_artifact_type("unknown") == ""
    assert artifact.normalize_affix_quality(" s ") == "S"
    assert artifact.normalize_affix_quality("x") == "C"
    assert artifact.normalize_artifact_level(-1) == 0
    assert artifact.normalize_artifact_level(31) == 30

    normalized = artifact.normalize_user_artifact(
        artifact.UserArtifact(
            artifact_type=" 裂刃 ",
            level=99,
            fail_bonus_percent=-5,
            breakthrough_level=-2,
            breakthrough_fail_bonus_percent=-3,
            affixes=(artifact.AffixInstance("attack_power", "b", 10),),
        )
    )
    assert normalized.artifact_type == "裂刃"
    assert normalized.level == 30
    assert normalized.fail_bonus_percent == 0
    assert normalized.breakthrough_level == 0
    assert normalized.breakthrough_fail_bonus_percent == 0
    assert normalized.affixes[0].quality == "B"


def test_artifact_fixed_stats_growth() -> None:
    assert artifact.raw_artifact_fixed_stats("裂刃", 0) == RoleStats(
        attack_power=50, crit_damage=2500
    )
    assert artifact.raw_artifact_fixed_stats("裂刃", 1) == RoleStats(
        attack_power=54, crit_damage=2600
    )
    assert artifact.raw_artifact_fixed_stats("咒纹", 1) == RoleStats(
        skill_attack_power=88, skill_damage_bonus=1100
    )
    assert artifact.raw_artifact_fixed_stats("磐守", 1) == RoleStats(
        attack_power=84, max_hp_bonus=2100
    )
    level_30 = artifact.raw_artifact_fixed_stats("裂刃", 30)
    assert level_30.attack_power == 50 + 3 * sum((4, 6, 8, 11, 15, 21, 29, 39, 51, 66))
    assert level_30.crit_damage == 2500 + 3 * 3200
    assert artifact.artifact_fixed_stats("裂刃", 30).crit_damage == 12100

    assert artifact.artifact_total_damage_bonus(0) == 1000
    assert artifact.artifact_total_damage_bonus(30) == 4000
    assert artifact.artifact_total_damage_bonus_with_breakthrough(30, 3) == 5500
    assert (
        artifact.artifact_total_damage_bonus_with_breakthrough(30, 2**62) == 2**63 - 1
    )


def test_artifact_breakthrough_and_enhance_requirements() -> None:
    assert artifact.artifact_breakthrough_success_chance(0) == 10
    assert artifact.artifact_breakthrough_success_chance(50) == 60
    assert artifact.artifact_breakthrough_success_chance(200) == 100
    assert artifact.artifact_breakthrough_success_chance(-5) == 10
    assert artifact.artifact_breakthrough_next_fail_bonus(0) == 1
    assert artifact.artifact_breakthrough_next_fail_bonus(89) == 90
    assert artifact.artifact_breakthrough_next_fail_bonus(90) == 90

    assert artifact.artifact_affix_count(0) == 1
    assert artifact.artifact_affix_count(2) == 1
    assert artifact.artifact_affix_count(3) == 2
    assert artifact.artifact_affix_count(30) == 11

    first = artifact.artifact_enhance_requirement(1)
    assert first == artifact.ArtifactEnhanceRequirementResult(1, 70, 5, 10, 1000)
    third = artifact.artifact_enhance_requirement(3)
    assert third == artifact.ArtifactEnhanceRequirementResult(3, 70, 5, 10, 1000)
    assert artifact.artifact_enhance_requirement(4) == (
        artifact.ArtifactEnhanceRequirementResult(4, 50, 5, 10, 1000)
    )
    assert artifact.artifact_enhance_requirement(10) == (
        artifact.ArtifactEnhanceRequirementResult(10, 30, 3, 12, 1000)
    )
    assert artifact.artifact_enhance_requirement(25) == (
        artifact.ArtifactEnhanceRequirementResult(25, 8, 3, 30, 3000)
    )
    assert artifact.artifact_enhance_requirement(28) == (
        artifact.ArtifactEnhanceRequirementResult(28, 5, 3, 40, 4000)
    )
    assert artifact.artifact_enhance_requirement(30) == (
        artifact.ArtifactEnhanceRequirementResult(30, 5, 3, 40, 4000)
    )
    assert artifact.artifact_enhance_requirement(0) is None
    assert artifact.artifact_enhance_requirement(31) is None

    assert artifact.artifact_success_chance(70, 5) == 75
    assert artifact.artifact_success_chance(90, 30) == 100
    assert artifact.artifact_next_fail_bonus(70, 0, 5) == 5
    assert artifact.artifact_next_fail_bonus(70, 28, 5) == 30
    assert artifact.artifact_next_fail_bonus(70, 30, 5) == 30
    assert artifact.artifact_next_fail_bonus(100, 0, 5) == 0


def test_artifact_random_affixes_and_stats() -> None:
    import random

    pool = artifact.artifact_random_affix_pool()
    assert len(pool) == 11
    assert all(definition.stat_key != "total_damage_bonus" for definition in pool)
    for seed in range(10):
        rolled = artifact.new_artifact_random_affix(random.Random(seed))
        assert rolled.key
        assert rolled.quality in {"C", "B", "A", "S"}
        definition = next(item for item in pool if item.key == rolled.key)
        assert rolled.value == definition.values[rolled.quality]

    affixes = (
        artifact.AffixInstance("max_hp", "S", 0),
        artifact.AffixInstance("crit_rate", "S", 0),
        artifact.AffixInstance("attack_power", "B", 30),
        artifact.AffixInstance("", "C", 99),
        artifact.AffixInstance("unknown", "C", 5),
    )
    raw = artifact.raw_artifact_affix_stats(affixes)
    assert raw.max_hp == 100
    assert raw.crit_rate == 500
    assert raw.attack_power == 30
    assert artifact.artifact_affix_stats(affixes).crit_rate == 500
    assert (
        artifact.artifact_affix_stats(
            (artifact.AffixInstance("crit_rate", "S", 20000),)
        ).crit_rate
        == PERCENT_SCALE
    )

    assert artifact.raw_artifact_role_stats_for_pet_type(None, "裂刃") == RoleStats()
    user_artifact = artifact.UserArtifact(
        season_id="season_0",
        artifact_type="裂刃",
        level=10,
        breakthrough_level=1,
        affixes=(artifact.AffixInstance("attack_power", "B", 10),),
    )
    assert (
        artifact.raw_artifact_role_stats_for_pet_type(user_artifact, "咒纹")
        == RoleStats()
    )
    matching = artifact.raw_artifact_role_stats_for_pet_type(user_artifact, "裂刃")
    fixed = artifact.raw_artifact_fixed_stats("裂刃", 10)
    assert matching.attack_power == fixed.attack_power + 10
    assert matching.crit_damage == fixed.crit_damage
    assert matching.total_damage_bonus == 2500


def test_build_artifact_status_and_formatters() -> None:
    locked = artifact.build_artifact_status_from_artifact(49, None)
    assert not locked.unlocked
    assert artifact.format_artifact_status(locked) == "赛季神器将在赛季等级 Lv50 开放。"

    unselected = artifact.build_artifact_status_from_artifact(50, None)
    assert unselected.unlocked
    assert not unselected.selected
    assert (
        artifact.format_artifact_status(unselected)
        == artifact.format_artifact_selection_prompt()
    )

    user_artifact = artifact.UserArtifact(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        artifact_type="裂刃",
        level=10,
        fail_bonus_percent=5,
        breakthrough_level=1,
        breakthrough_fail_bonus_percent=2,
        affixes=(artifact.AffixInstance("attack_power", "B", 0),),
    )
    status = artifact.build_artifact_status_from_artifact(50, user_artifact)
    assert status.selected
    assert status.definition.name == "幽焰断魂刃"
    assert status.total_damage_bonus == 2500
    assert status.next_requirement is not None
    assert status.next_requirement.target_level == 11
    assert status.effective_success_percent == 35
    assert status.breakthrough_success_percent == 12

    text = artifact.format_artifact_status(status)
    assert "赛季神器：幽焰断魂刃（裂刃）" in text
    assert "等级：Lv.10/30" in text
    assert "同类型宠物登场：总伤害 +25.00%" in text
    assert "下次强化：Lv.11，成功率 35%（基础 30% + 失败加成 5%）" in text
    assert "消耗断界辉尘 x12，星尘 x1000" in text
    assert "突破：Lv.30 后开启" in text
    assert "1. 攻击力 B +10" in text
    assert "发送：强化神器" in text
    assert "发送：突破神器" not in text
    assert "Lv28 起可获得祝福火种奖励" in text

    maxed_artifact = artifact.UserArtifact(
        season_id="season_0",
        artifact_type="裂刃",
        level=30,
        breakthrough_level=2,
        affixes=(artifact.AffixInstance("max_hp", "C", 0),),
    )
    maxed = artifact.build_artifact_status_from_artifact(60, maxed_artifact)
    assert maxed.next_requirement is None
    maxed_text = artifact.format_artifact_status(maxed)
    assert "下次强化：已满级" in maxed_text
    assert "突破：+2（额外总伤害 +10.00%）" in maxed_text
    assert "下次突破：成功率10%" in maxed_text
    assert "断界辉尘 x200、经验胶囊 x2" in maxed_text
    assert "发送：突破神器" in maxed_text
    assert "预计至少获得祝福火种 x3" in maxed_text

    assert "赛季神器已开启，请选择神器类型：" in (
        artifact.format_artifact_selection_prompt()
    )
    assert "30秒内回复序号或类型" in artifact.format_artifact_conversation_prompt()
    switch_prompt = artifact.format_artifact_switch_prompt(maxed)
    assert "当前生效：幽焰断魂刃（裂刃）" in switch_prompt
    assert "（当前生效）" in switch_prompt
    assert "（未解锁，首次解锁需断界辉尘 x200、星尘 x10000）" in switch_prompt

    assert artifact.format_artifact_status(None) == "赛季系统暂不可用"


def test_artifact_selection_and_switch_formatters() -> None:
    status = artifact.build_artifact_status_from_artifact(
        50,
        artifact.UserArtifact(
            season_id="season_0",
            artifact_type="裂刃",
            level=10,
        ),
    )
    selected_text = artifact.format_artifact_selected(status)
    assert selected_text.startswith("已选择赛季神器：幽焰断魂刃（裂刃）")
    assert "首次选择免费" in selected_text

    maxed = artifact.build_artifact_status_from_artifact(
        60,
        artifact.UserArtifact(
            season_id="season_0",
            artifact_type="裂刃",
            level=30,
            breakthrough_level=2,
        ),
    )
    free_switch = replace(
        maxed,
        switch_info=artifact.ArtifactSwitchInfo(
            newly_unlocked=False, dust_cost=0, star_dust_cost=0
        ),
    )
    assert "本次切换免费：目标神器已解锁。" in artifact.format_artifact_switched(
        free_switch
    )
    paid_switch = replace(
        maxed,
        switch_info=artifact.ArtifactSwitchInfo(
            newly_unlocked=True, dust_cost=200, star_dust_cost=10000
        ),
    )
    paid_text = artifact.format_artifact_switched(paid_switch)
    assert "首次解锁消耗：断界辉尘 x200，星尘 x10000。" in paid_text


def test_artifact_affix_and_result_formatters() -> None:
    assert (
        artifact.format_artifact_affix(artifact.AffixInstance("max_hp", "C", 0))
        == "生命值 C +10"
    )
    assert (
        artifact.format_artifact_affix(artifact.AffixInstance("crit_rate", "S", 0))
        == "暴击率 S +5.00%"
    )
    assert (
        artifact.format_artifact_affix(
            artifact.AffixInstance("basic_attack_interval_reduction", "C", 50)
        )
        == "普攻间隔缩减 C +0.05s"
    )
    assert (
        artifact.format_artifact_affix(artifact.AffixInstance("mystery", "B", 7))
        == "mystery B +7"
    )
    assert artifact.format_artifact_affix(artifact.AffixInstance("", "C", 0)) == " C +0"

    assert artifact.format_artifact_reset_reward_text(27) == (
        "赛季结束结算：Lv28 起可获得祝福火种奖励。"
        "Lv28 x1，Lv29 x2，Lv30 x3；按本赛季最高神器等级发放，不累计，"
        "赛季结束后发送到邮箱。"
    )
    assert "预计至少获得祝福火种 x1" in artifact.format_artifact_reset_reward_text(28)
    assert "预计至少获得祝福火种 x2" in artifact.format_artifact_reset_reward_text(29)
    assert "预计至少获得祝福火种 x3" in artifact.format_artifact_reset_reward_text(30)

    status = artifact.build_artifact_status_from_artifact(
        50,
        artifact.UserArtifact(
            season_id="season_0",
            artifact_type="裂刃",
            level=2,
            fail_bonus_percent=5,
            affixes=(artifact.AffixInstance("attack_power", "B", 0),),
        ),
    )
    assert status.next_requirement is not None
    success_text = artifact.format_enhance_artifact_result(
        artifact.EnhanceArtifactResult(
            artifact=status,
            requirement=status.next_requirement,
            chance_percent=75,
            success=True,
            added_affix=artifact.AffixInstance("max_hp", "C", 0),
        )
    )
    assert "强化成功：幽焰断魂刃 Lv.2" in success_text
    assert "本次成功率：75%" in success_text
    assert "新增附魔词条：生命值 C +10" in success_text
    failure_text = artifact.format_enhance_artifact_result(
        artifact.EnhanceArtifactResult(
            artifact=status,
            requirement=status.next_requirement,
            chance_percent=75,
            success=False,
        )
    )
    assert "强化失败：幽焰断魂刃 Lv.2" in failure_text
    assert "失败加成：5%" in failure_text
    assert (
        artifact.format_enhance_artifact_result(None)
        == "赛季神器暂时无法回应，请稍后再试。"
    )

    maxed = artifact.build_artifact_status_from_artifact(
        50,
        artifact.UserArtifact(
            season_id="season_0",
            artifact_type="裂刃",
            level=30,
            breakthrough_level=1,
        ),
    )
    breakthrough_success = artifact.format_breakthrough_artifact_result(
        artifact.BreakthroughArtifactResult(
            artifact=maxed, chance_percent=10, success=True
        )
    )
    assert "突破成功：幽焰断魂刃，突破第1次" in breakthrough_success
    assert "赛季结束时邮箱奖励：断界辉尘 x100、经验胶囊 x1" in (breakthrough_success)
    breakthrough_failure = artifact.format_breakthrough_artifact_result(
        artifact.BreakthroughArtifactResult(
            artifact=maxed, chance_percent=10, success=False
        )
    )
    assert "突破失败：幽焰断魂刃" in breakthrough_failure
    assert "下次成功率：10%" in breakthrough_failure
    assert (
        artifact.format_breakthrough_artifact_result(None)
        == "赛季神器暂时无法回应，请稍后再试。"
    )

    reroll = artifact.format_reroll_artifact_affix_result(status, 1)
    assert "洗练完成：第1个词条" in reroll
    assert "消耗：断界辉尘 x10，星尘 x1000" in reroll
    assert "1. 攻击力 B +10" in reroll
    assert "1." not in artifact.format_reroll_artifact_affix_result(None, 1)

    assert artifact.artifact_image_filename("裂刃") == "sq_lieren.jpg"
    assert artifact.artifact_image_filename("咒纹") == "sq_zhouwen.jpg"
    assert artifact.artifact_image_filename("磐守") == "sq_panshou.jpg"
    assert artifact.artifact_image_filename("unknown") is None
    assert artifact.artifact_image_filename(" 裂刃 ") == "sq_lieren.jpg"
