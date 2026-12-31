import pytest

from isekai import season


def test_xp_curve_and_level_progress() -> None:
    assert season.xp_required_for_next_level(1) == 10
    assert season.xp_required_for_next_level(9) == 10
    assert season.xp_required_for_next_level(10) == 30
    assert season.xp_required_for_next_level(89) == 30
    assert season.xp_required_for_next_level(90) == 120
    assert season.xp_required_for_next_level(99) == 120
    assert season.xp_required_for_next_level(100) == 0
    assert season.xp_required_for_next_level(101) == 0
    assert season.MAX_TOTAL_XP == 3690

    assert season.progress_from_total_xp(-5) == season.SeasonProgress(1, 0, 10)
    assert season.progress_from_total_xp(0) == season.SeasonProgress(1, 0, 10)
    assert season.progress_from_total_xp(9) == season.SeasonProgress(1, 9, 10)
    assert season.progress_from_total_xp(10) == season.SeasonProgress(2, 0, 10)
    assert season.progress_from_total_xp(90) == season.SeasonProgress(10, 0, 30)
    assert season.progress_from_total_xp(3690) == season.SeasonProgress(100, 0, 0)
    assert season.progress_from_total_xp(99999) == season.SeasonProgress(100, 0, 0)


def _grant_result(
    *,
    awarded: int = 10,
    level_before: int = 1,
    level_after: int = 2,
) -> season.SeasonXPGrantResult:
    return season.SeasonXPGrantResult(
        season_id="season_0",
        season_name="异界远征 S1",
        base_xp_awarded=awarded,
        base_xp_capped=False,
        daily_base_xp_after=awarded,
        level_before=level_before,
        level_after=level_after,
        total_xp_after=10,
        capped=False,
    )


def test_format_season_xp_text_base_and_fallback_name() -> None:
    result = _grant_result()
    assert season.format_season_xp_text("老船长", result) == "老船长赛季经验 + 10"
    assert season.format_season_xp_text("  ", result) == "旅人赛季经验 + 10"
    assert season.format_season_xp_text("老船长", None) == ""
    zero = _grant_result(awarded=0, level_before=10, level_after=10)
    assert season.format_season_xp_text("老船长", zero) == ""


def test_format_season_xp_text_adds_artifact_unlock_notice() -> None:
    result = _grant_result(level_before=49, level_after=50)
    assert season.format_season_xp_text("旅人", result) == (
        "旅人赛季经验 + 10\n" + season.SEASON_ARTIFACT_UNLOCK_NOTICE
    )
    already_unlocked = _grant_result(level_before=50, level_after=51)
    assert season.format_season_xp_text("旅人", already_unlocked) == "旅人赛季经验 + 10"


async def test_grant_season_xp_rejects_negative_xp() -> None:
    with pytest.raises(ValueError):
        await season.grant_season_xp(
            season.ActiveSeason("season_0", "异界远征 S1"),
            100,
            10,
            -1,
        )


def test_registered_benefit_tiers_and_level_benefits() -> None:
    tiers = season.registered_benefit_tiers()
    assert len(tiers) >= 30
    assert tiers == tuple(sorted(tiers, key=lambda tier: (tier.min_level, tier.key)))
    assert tiers[0].min_level == 5
    assert season.benefits_for_level(1) == ()
    level_5 = season.benefits_for_level(5)
    assert [(benefit.key, benefit.value) for benefit in level_5] == [
        (season.BENEFIT_MAX_STAMINA, 1)
    ]
    level_12 = season.benefits_for_level(12)
    max_stamina = next(
        benefit for benefit in level_12 if benefit.key == season.BENEFIT_MAX_STAMINA
    )
    assert max_stamina.value == 2
    assert max_stamina.description == "最大体力 +2"

    stats_50 = season.role_stats_for_level_benefits(50)
    assert stats_50.crit_rate == 500
    assert stats_50.skill_damage_bonus == 1500
    assert stats_50.max_hp_bonus == 2000
    level_50_keys = {benefit.key for benefit in season.benefits_for_level(50)}
    assert season.BENEFIT_DAILY_TASK_COUNT in level_50_keys
    assert season.BENEFIT_SEASON_ARTIFACT in level_50_keys
    assert season.daily_task_count_for_level(48) == 3
    assert season.daily_task_count_for_level(49) == 4
    assert season.daily_task_count_for_level(65) == 5
    assert season.daily_task_rift_dust_reward_for_level(49) == 0
    assert season.daily_task_rift_dust_reward_for_level(50) == 2
    assert season.daily_task_rift_dust_reward_for_level(52) == 4
    assert season.daily_task_rift_dust_reward_for_level(54) == 6
    assert season.daily_task_rift_dust_reward_for_level(56) == 8
    assert season.isekai_tree_harvest_total_bonus_for_level(25) == 0
    assert season.isekai_tree_harvest_total_bonus_for_level(26) == 1
    assert season.isekai_tree_harvest_total_bonus_for_level(57) == 2
    assert season.season_reset_blessing_fire_reward_for_level(94) == 0
    assert season.season_reset_blessing_fire_reward_for_level(95) == 1
    assert season.season_reset_blessing_fire_reward_for_level(100) == 2
    assert season.artifact_reset_blessing_fire_reward(27) == 0
    assert season.artifact_reset_blessing_fire_reward(28) == 1
    assert season.artifact_reset_blessing_fire_reward(29) == 2
    assert season.artifact_reset_blessing_fire_reward(30) == 3
    assert season.reset_blessing_fire_reward(50, 28) == 1
    assert season.reset_blessing_fire_reward(95, 30) == 1 + 3
    assert season.reset_blessing_fire_reward(100, 30) == 2 + 3
    assert season.expedition_marks_for_level(0) == 0
    assert season.expedition_marks_for_level(50) == 100
    assert season.expedition_marks_for_level(-3) == 0


def test_breakthrough_reward_helpers() -> None:
    assert season.artifact_breakthrough_reward_quantity_checked(0, 100) == (0, True)
    assert season.artifact_breakthrough_reward_quantity_checked(3, 100) == (
        300,
        True,
    )
    assert season.artifact_breakthrough_reward_quantity_checked(3, 0) == (0, True)
    assert season.artifact_breakthrough_rift_dust_reward_quantity(3) == 300
    assert season.artifact_breakthrough_capsule_reward_quantity(3) == 3
    assert season.add_artifact_breakthrough_levels(2, 3) == (5, True)
    assert season.add_artifact_breakthrough_levels(-1, 1) == (0, False)
    assert season.add_artifact_breakthrough_levels(season.MAX_INT64, 1) == (
        0,
        False,
    )


def test_season_passive_goods_hints_registered() -> None:
    from isekai import item_effects

    season.register_season_item_effects()
    mark = item_effects.find_item_effect(season.EXPEDITION_MARK_GOODS_UUID)
    dust = item_effects.find_item_effect(season.RIFT_DUST_GOODS_UUID)
    assert mark is not None
    assert dust is not None
    assert mark.use_hint == season.EXPEDITION_MARK_USE_HINT
    assert dust.use_hint == season.RIFT_DUST_USE_HINT
    assert "赛季商店" in mark.use_hint
    assert "赛季神器" in dust.use_hint


def test_daily_task_catalog_selection_and_rewards() -> None:
    catalog = season.task_catalog()
    assert len(catalog) == 14
    assert all(not task.key.startswith("stock.") for task in catalog)
    assert season.find_task_definition("stock.star_domain.observe") is None
    assert season.find_task_definition("stock.contract.buy") is None
    assert season.find_task_definition(" signin.daily ") is catalog[0]
    assert season.find_task_definition("not.exists") is None

    first = season.pick_daily_tasks("season_0", 100, 10, "2026-12-30", 3)
    again = season.pick_daily_tasks("season_0", 100, 10, "2026-12-30", 3)
    assert first == again
    assert len(first) == 3
    assert len({task.key for task in first}) == 3
    assert all(task in catalog for task in first)
    assert len(season.pick_daily_tasks("season_0", 100, 10, "2026-12-30", 0)) == len(
        catalog
    )
    assert len(season.pick_daily_tasks("season_0", 100, 10, "2026-12-30", 999)) == len(
        catalog
    )

    summary = season.daily_task_reward_summary("完成签到", "signin.daily", 30, 2, "", 0)
    assert summary == "「完成签到」赛季经验 + 30，秘境行动力 + 2，断界辉尘 + 2"
    with_item = season.daily_task_reward_summary(
        "完成签到", "signin.daily", 30, 0, "经验果实", 1
    )
    assert with_item == "「完成签到」赛季经验 + 30，经验果实 ×1，秘境行动力 + 2"
    assert (
        season.daily_task_reward_summary(" ", "", 0, 2, "", 0)
        == "「今日赛季任务」秘境行动力 + 2，断界辉尘 + 2"
    )
    from dataclasses import replace

    result = replace(
        _grant_result(),
        task_claimed=True,
        task_title="完成签到",
        task_key="signin.daily",
        bonus_xp_awarded=30,
        rift_dust_awarded=2,
    )
    assert season.daily_task_reward_notice(result) == (
        "你已完成「完成签到」赛季经验 + 30，秘境行动力 + 2，断界辉尘 + 2"
    )
    assert season.daily_task_reward_notice(_grant_result()) == ""
    assert season.daily_task_reward_notice(None) == ""


def test_format_daily_tasks() -> None:
    task = season.DailyTask(
        season_id="season_0",
        task_date="2026-12-30",
        group_id=100,
        qq_id=10,
        slot=1,
        key="signin.daily",
        title="完成签到",
        description="发送 签到 完成一次每日签到",
        base_xp=10,
        bonus_xp=30,
        claimed=False,
    )
    result = season.DailyTasksResult(
        season_id="season_0",
        season_name="异界远征 S1",
        date="2026-12-30",
        created=True,
        level=10,
        rift_dust_reward=0,
        tasks=(task,),
    )
    text = season.format_daily_tasks(result)
    assert text.splitlines() == [
        "你领取了今日任务",
        "今日赛季任务：",
        "1. 完成签到 +30 赛季经验 +2 秘境行动力 [未完成]",
    ]
    max_level_result = season.DailyTasksResult(
        season_id="season_0",
        date="2026-12-30",
        created=False,
        level=100,
        rift_dust_reward=2,
        tasks=(task,),
    )
    max_text = season.format_daily_tasks(max_level_result)
    assert "赛季已满级，每日任务的赛季经验奖励已替换为经验果实 ×1。" in max_text
    assert "1. 完成签到 经验果实 ×1 +2 秘境行动力 +2 断界辉尘 [未完成]" in (max_text)
    assert "你领取了今日任务" not in max_text
    assert season.format_daily_tasks(None) == "今日赛季任务为空"
    empty = season.DailyTasksResult(
        season_id="season_0",
        date="2026-12-30",
        created=False,
        level=1,
        rift_dust_reward=0,
        tasks=(),
    )
    assert season.format_daily_tasks(empty) == "今日赛季任务为空"


def test_theme_helpers_and_notices() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    shanghai = ZoneInfo("Asia/Shanghai")
    assert season.theme_for_season_id("season_0") == 0
    assert season.theme_for_season_id("season_1") == 1
    assert season.theme_for_season_id("season_2") == 2
    assert season.theme_for_season_id("season_3") == 0
    assert season.theme_for_season_id("custom") == 0
    assert season.theme_for_season_id("season_x") == 0

    anchor = datetime(2026, 8, 3, 12, 0, tzinfo=shanghai)
    assert season.theme_for_week(anchor) == 0
    assert season.theme_for_week(anchor.replace(day=10)) == 1
    assert season.theme_for_week(anchor.replace(day=17)) == 2
    assert season.theme_for_week(anchor.replace(day=24)) == 0
    naive = datetime(2026, 8, 3, 12, 0)  # noqa: DTZ001
    assert season.theme_for_week(naive) == 0

    matching = season.theme_status_at("season_0", anchor, "riftblade")
    assert matching.season.theme_name == "裂刃赛季"
    assert matching.season.stats.crit_rate == 2000
    assert matching.season.doubled
    assert matching.week.theme_name == "裂刃周"
    assert matching.week.active
    assert matching.week.stats.crit_rate == 500
    combined = season.theme_role_stats_at("season_0", anchor, "riftblade")
    assert combined.crit_rate == 2500
    other = season.theme_role_stats_at("season_0", anchor, "hexspirit")
    assert other.crit_rate == 1000

    overview = season.format_theme_overview(matching)
    assert "\n当前主题：裂刃赛季" in overview
    assert "赛季增益：暴击率 +20.00%" in overview
    assert "同类型加成：裂刃宠物出场时，赛季增益翻倍" in overview
    assert "本周主题：裂刃周" in overview
    assert "周增益：裂刃宠物出场时，暴击率 +5.00%" in overview
    assert season.format_theme_overview(None) == ""

    base_theme = season.theme_status_at("season_0", anchor, "").season
    assert season.format_season_theme_bonus(base_theme) == (
        "全体宠物暴击率 +10%，裂刃宠物出场时翻倍。"
    )
    assert season.format_season_theme_bonus(None) == (
        "全体宠物暂无，同主题宠物出场时翻倍。"
    )
    notice = season.format_weekly_theme_rotation_notice(anchor, "season_0")
    assert "本周主题已轮换：" in notice
    assert "本周轮到：裂刃周" in notice
    assert "增益：裂刃宠物出场时，暴击率 +5.00%" in notice
    assert "发送 赛季 或 我的属性 可查看当前主题生效状态。" in notice


def test_season_date_and_reset_warning_helpers() -> None:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    shanghai = ZoneInfo("Asia/Shanghai")
    start = datetime(2026, 1, 31, 10, 30, tzinfo=shanghai)
    assert season.default_season_end_at(start) == datetime(
        2026, 3, 31, 10, 30, tzinfo=shanghai
    )
    assert season.default_season_end_at(None) is None

    assert season.next_season_reset_at(
        datetime(2026, 8, 3, 12, tzinfo=shanghai)
    ) == datetime(2026, 9, 1, tzinfo=shanghai)
    assert season.next_season_reset_at(
        datetime(2026, 12, 15, 12, tzinfo=shanghai)
    ) == datetime(2027, 1, 1, tzinfo=shanghai)

    explicit = season.ActiveSeason(
        "season_0",
        "异界远征 S1",
        starts_at=start,
        ends_at=start + timedelta(days=10),
    )
    assert season.season_end_at(explicit, start) == explicit.ends_at
    without_end = season.ActiveSeason("season_0", "异界远征 S1", starts_at=start)
    assert season.season_end_at(without_end, start) == datetime(
        2026, 3, 31, 10, 30, tzinfo=shanghai
    )
    empty_season = season.ActiveSeason("season_0", "异界远征 S1")
    assert season.season_end_at(empty_season, start) == datetime(
        2026, 3, 1, tzinfo=shanghai
    )

    end = datetime(2026, 9, 1, 0, 0, tzinfo=shanghai)
    assert season.season_reset_warning_window_for_end(end - timedelta(minutes=10), end)
    assert not season.season_reset_warning_window_for_end(
        end - timedelta(minutes=10, seconds=1), end
    )
    assert not season.season_reset_warning_window_for_end(end, end)
    assert not season.season_reset_warning_window_for_end(
        end + timedelta(seconds=1), end
    )
    assert season.season_reset_warning_window(end - timedelta(minutes=5))
    assert season.season_reset_due_at(end, end)
    assert not season.season_reset_due_at(end - timedelta(seconds=1), end)

    assert season.next_season_id("season_0") == "season_1"
    assert season.next_season_id("season_12") == "season_13"
    assert season.next_season_id("invalid") == "season_1"
    assert season.next_season_name("异界远征 S1", "season_0") == "异界远征 S2"
    assert season.next_season_name("S9 / 赛季 S2", "season_0") == "S9 / 赛季 S3"
    assert season.next_season_name("", "season_0") == "异界远征 S2"
    assert season.default_season_name_for_id("season_4") == "异界远征 S5"
    assert season.default_season_name_for_id("custom") == "custom"

    season_obj = season.ActiveSeason("season_0", "异界远征 S1", ends_at=end)
    assert season.season_reset_warning_key(season_obj, end) == (
        "season_0|2026-08-31T16:00:00Z"
    )
    fractional_end = end + timedelta(microseconds=500000)
    assert season.season_reset_warning_key(season_obj, fractional_end) == (
        "season_0|2026-08-31T16:00:00.5Z"
    )

    warning = season.format_season_reset_warning_notice(
        season_obj, end - timedelta(minutes=5)
    )
    assert warning.startswith("赛季将在 10 分钟后重置。")
    assert "下赛季主题：咒纹赛季" in warning
    assert "赛季增益：全体宠物技能伤害 +15%，咒纹宠物出场时翻倍。" in warning


def test_format_reset_season_and_progress_texts() -> None:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    shanghai = ZoneInfo("Asia/Shanghai")
    previous = season.ActiveSeason(
        "season_0", "异界远征 S1", ends_at=datetime(2026, 9, 1, tzinfo=shanghai)
    )
    current = season.ActiveSeason(
        "season_1", "异界远征 S2", starts_at=datetime(2026, 9, 1, tzinfo=shanghai)
    )
    result = season.ResetSeasonResult(
        previous_season=previous,
        current_season=current,
        reset_equipment_count=3,
        rewarded_player_count=2,
        season_reward_mail_count=2,
        expedition_mark_count=120,
        blessing_fire_count=4,
        breakthrough_rift_dust_count=300,
        breakthrough_experience_capsule_count=3,
        notification_group_ids=(100, 200),
    )
    text = season.format_reset_season_result(result)
    assert text == (
        "赛季重置完成：season_0 / 异界远征 S1 -> season_1 / 异界远征 S2。\n"
        "赛季等级和天赋点已切换到新赛季重新开始。\n"
        "已重置属性装备附魔：3 件。\n"
        "结算奖励已发送到玩家邮箱：2 封（2 名玩家）。\n"
        "邮箱附件统计：远征印记 120 枚，祝福火种 4 个。\n"
        "神器突破返还：断界辉尘 300 个，经验胶囊 3 个。\n"
        "已回收旧赛季道具：破封石、断界辉尘、深渊碎片，以及 C/B/A/S 级装备宝箱。"
    )
    nameless = season.ResetSeasonResult(
        previous_season=season.ActiveSeason("season_0", ""),
        current_season=season.ActiveSeason("season_1", ""),
        reset_equipment_count=0,
        rewarded_player_count=0,
        season_reward_mail_count=0,
        expedition_mark_count=0,
        blessing_fire_count=0,
        breakthrough_rift_dust_count=0,
        breakthrough_experience_capsule_count=0,
        notification_group_ids=(),
    )
    assert "season_0 -> season_1" in season.format_reset_season_result(nameless)
    assert season.format_reset_season_result(None) == "赛季重置完成。"

    complete = season.format_season_reset_complete_notice(result, previous.ends_at)
    assert complete.startswith("赛季重置完成，结算奖励已发送到邮箱。")
    assert "本赛季轮换到：咒纹赛季" in complete
    assert "发送 我的邮箱 领取奖励" in complete
    assert season.format_season_reset_complete_notice(None, previous.ends_at) == (
        "赛季重置完成。"
    )

    progress = season.Progress(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        total_xp=120,
        level=12,
        current_xp=10,
        required_xp=30,
        daily_base_xp=40,
    )
    assert season.format_progress(progress) == (
        "当前赛季：season_0\n"
        "赛季等级：Lv.12 / 100\n"
        "当前赛季经验：10/30\n"
        "今日普通经验：40/90"
    )
    assert season.format_progress(None) == "赛季系统暂不可用"
    zero_required = season.Progress(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        total_xp=3690,
        level=100,
        current_xp=0,
        required_xp=0,
        daily_base_xp=0,
    )
    assert "当前赛季经验：0/30" in season.format_progress(zero_required)

    benefit = season.Benefit(
        key=season.BENEFIT_MAX_STAMINA,
        name="最大体力",
        description="",
        min_level=5,
        value=2,
    )
    assert season.format_benefit_value("最大体力", "", 2) == "最大体力 +2"
    assert season.format_benefit_value("最大体力", "", -2) == "最大体力 -2"
    assert season.format_benefit_value("最大体力", "", 0) == "最大体力"
    benefits = season.BenefitsResult(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        level=12,
        benefits=(benefit,),
    )
    my_progress = season.format_my_progress(progress, benefits)
    assert "当前赛季增益：\n1. 最大体力 +2" in my_progress
    assert season.format_my_progress(progress, None).endswith("\n\n当前赛季增益：暂无")

    now = datetime(2026, 8, 29, 12, tzinfo=shanghai)
    registered = season.RegisteredBenefitsResult(
        season=previous,
        benefits=(
            season.BenefitTier(
                season.BENEFIT_MAX_STAMINA,
                "最大体力",
                "最大体力 +1",
                5,
                1,
            ),
        ),
    )
    registered_text = season.format_registered_benefits_at(registered, now, 20)
    assert "当前主题：裂刃赛季" in registered_text
    assert "距离赛季结束还剩3天。当前结算奖励：20个远征印记" in registered_text
    assert "Lv.5 最大体力 +1" in registered_text
    assert season.format_registered_benefits_at(None, now, 0) == "赛季系统暂不可用"
    empty_registered = season.RegisteredBenefitsResult(previous, ())
    assert "已注册赛季增益：暂无" in season.format_registered_benefits_at(
        empty_registered, now, 0
    )
    assert season.season_remaining_days(now, now) == 0
    assert season.season_remaining_days(now, now + timedelta(seconds=1)) == 1
