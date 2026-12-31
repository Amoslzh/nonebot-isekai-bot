from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    Event,
    GroupMessageEvent,
    Message,
)
from nonebot.matcher import Matcher
from nonebug import App

from isekai import artifact, season, season_shop
from isekai.economy import TZ_SHANGHAI, ItemNotFoundError

EventFactory = Callable[[str], GroupMessageEvent]


@pytest.fixture(autouse=True)
def _reset_conversations() -> None:
    from src.plugins import season as season_plugin

    season_plugin._conversations.clear()
    yield
    season_plugin._conversations.clear()


async def _expect_reply(
    app: App,
    matcher: Matcher,
    event: Event,
    expected: str | Message,
) -> None:
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, expected, result=True)


def _season() -> season.ActiveSeason:
    return season.ActiveSeason(
        "season_0",
        "异界远征 S1",
        starts_at=datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI),
        ends_at=datetime(2026, 9, 1, tzinfo=TZ_SHANGHAI),
    )


def _progress(level: int = 12) -> season.Progress:
    return season.Progress(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        total_xp=1200,
        level=level,
        current_xp=40,
        required_xp=100,
        daily_base_xp=20,
    )


async def test_season_overview_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import season as season_plugin

    fixed_now = datetime(2026, 8, 3, 12, 0, tzinfo=TZ_SHANGHAI)
    monkeypatch.setattr(
        season_plugin, "datetime", SimpleNamespace(now=lambda _tz=None: fixed_now)
    )
    season_obj = _season()
    progress = _progress()
    calls: list[tuple[object, int, int]] = []

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_progress(
        active: season.ActiveSeason, group_id: int, qq_id: int
    ) -> season.Progress:
        calls.append((active, group_id, qq_id))
        return progress

    monkeypatch.setattr(season_plugin, "get_active_season", fake_active)
    monkeypatch.setattr(season_plugin, "get_progress", fake_progress)
    result = season.RegisteredBenefitsResult(
        season=season_obj, benefits=season.registered_benefit_tiers()
    )
    expected = season.format_registered_benefits_at(
        result, fixed_now, season.expedition_marks_for_level(progress.level)
    )
    await _expect_reply(
        app,
        season_plugin.season_matcher,
        group_event("赛季"),
        expected,
    )
    assert calls == [(season_obj, 100, 10)]
    assert expected.startswith("当前赛季：season_0")
    assert "已注册赛季增益：" in expected


async def test_my_season_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import season as season_plugin

    season_obj = _season()
    progress = _progress(level=12)
    benefits = season.BenefitsResult(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        level=12,
        benefits=(season.Benefit("stamina.max", "体力上限", "体力上限 +50", 10, 50),),
    )

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_progress(*_args: object) -> season.Progress:
        return progress

    async def fake_benefits(
        active: season.ActiveSeason, group_id: int, qq_id: int
    ) -> season.BenefitsResult:
        assert (active, group_id, qq_id) == (season_obj, 100, 10)
        return benefits

    monkeypatch.setattr(season_plugin, "get_active_season", fake_active)
    monkeypatch.setattr(season_plugin, "get_progress", fake_progress)
    monkeypatch.setattr(season_plugin, "get_benefits", fake_benefits)
    await _expect_reply(
        app,
        season_plugin.my_season_matcher,
        group_event("我的赛季"),
        season.format_my_progress(progress, benefits),
    )

    async def unavailable() -> None:
        return None

    monkeypatch.setattr(season_plugin, "get_active_season", unavailable)
    await _expect_reply(
        app,
        season_plugin.my_season_matcher,
        group_event("我的赛季"),
        season_plugin._SEASON_UNAVAILABLE_TEXT,
    )


async def test_daily_tasks_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import season as season_plugin

    season_obj = _season()
    tasks = season.DailyTasksResult(
        season_id="season_0",
        date="2026-08-03",
        created=True,
        level=12,
        rift_dust_reward=4,
        tasks=(
            season.DailyTask(
                "season_0",
                "2026-08-03",
                100,
                10,
                1,
                "battle",
                "完成战斗",
                "完成一场战斗",
                30,
                50,
                claimed=False,
            ),
            season.DailyTask(
                "season_0",
                "2026-08-03",
                100,
                10,
                2,
                "farm",
                "农场收获",
                "收获作物",
                30,
                50,
                claimed=True,
            ),
        ),
        season_name="异界远征 S1",
    )
    calls: list[tuple[object, int, int]] = []

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_claim(
        active: season.ActiveSeason, group_id: int, qq_id: int
    ) -> season.DailyTasksResult:
        calls.append((active, group_id, qq_id))
        return tasks

    monkeypatch.setattr(season_plugin, "get_active_season", fake_active)
    monkeypatch.setattr(season_plugin, "claim_today_tasks", fake_claim)
    await _expect_reply(
        app,
        season_plugin.daily_tasks_matcher,
        group_event("今日任务"),
        season.format_daily_tasks(tasks),
    )
    assert calls == [(season_obj, 100, 10)]


async def test_season_shop_and_exchange_commands(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import season as season_plugin

    inventory_items = [
        SimpleNamespace(
            uuid=season.EXPEDITION_MARK_GOODS_UUID,
            name=season.EXPEDITION_MARK_GOODS_NAME,
            quantity=12,
        )
    ]

    async def fake_inventory(qq_id: int, group_id: int) -> list[object]:
        assert (qq_id, group_id) == (10, 100)
        return inventory_items

    monkeypatch.setattr(season_plugin, "list_inventory", fake_inventory)
    await _expect_reply(
        app,
        season_plugin.season_shop_matcher,
        group_event("赛季商店"),
        season.format_season_shop_text(12, season_shop.season_exchange_catalog()),
    )
    await _expect_reply(
        app,
        season_plugin.season_shop_matcher,
        group_event("赛季商店 额外参数"),
        season_plugin._SHOP_USAGE_TEXT,
    )

    entry = season_shop.season_exchange_catalog()[0]
    result = season_shop.SeasonExchangeResult(
        cost_goods_name=season.EXPEDITION_MARK_GOODS_NAME,
        cost_quantity=8,
        cost_quantity_after=4,
        reward_goods_name=entry.reward_name,
        reward_quantity=2,
        reward_quantity_after=2,
        season_id="season_0",
        entry_key=entry.key,
        limit=entry.limit,
        used=2,
        remaining=entry.limit - 2,
    )
    calls: list[tuple[int, int, object, int]] = []

    async def fake_exchange(
        group_id: int, qq_id: int, exchange_entry: object, quantity: int
    ) -> season_shop.SeasonExchangeResult:
        calls.append((group_id, qq_id, exchange_entry, quantity))
        return result

    monkeypatch.setattr(season_plugin, "exchange_season_item", fake_exchange)
    await _expect_reply(
        app,
        season_plugin.season_exchange_matcher,
        group_event("赛季兑换 1 2"),
        season_shop.format_season_exchange_success(entry, 2, result),
    )
    assert calls == [(100, 10, entry, 2)]

    await _expect_reply(
        app,
        season_plugin.season_exchange_matcher,
        group_event("赛季兑换"),
        season_plugin._EXCHANGE_USAGE_TEXT,
    )
    await _expect_reply(
        app,
        season_plugin.season_exchange_matcher,
        group_event("赛季兑换 1 0"),
        season_plugin._EXCHANGE_USAGE_TEXT,
    )
    await _expect_reply(
        app,
        season_plugin.season_exchange_matcher,
        group_event("赛季兑换 1 1000"),
        "兑换数量需要在 1-999 之间。",
    )
    await _expect_reply(
        app,
        season_plugin.season_exchange_matcher,
        group_event("赛季兑换 不存在"),
        season_plugin._EXCHANGE_UNKNOWN_TEXT,
    )

    async def failing_exchange(*_args: object) -> None:
        raise ItemNotFoundError

    monkeypatch.setattr(season_plugin, "exchange_season_item", failing_exchange)
    await _expect_reply(
        app,
        season_plugin.season_exchange_matcher,
        group_event("赛季兑换 1 2"),
        season_shop.format_season_shop_error(
            ItemNotFoundError(), entry, 2, entry.cost_marks * 2
        ),
    )


async def test_artifact_status_and_selection_conversation(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import season as season_plugin

    season_obj = _season()
    selected_artifact = artifact.UserArtifact(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        artifact_type="裂刃",
        level=0,
    )
    selected_status = artifact.build_artifact_status_from_artifact(
        50, selected_artifact
    )
    locked_status = artifact.build_artifact_status_from_artifact(10, None)
    unselected_status = artifact.build_artifact_status_from_artifact(50, None)
    statuses = iter((locked_status, unselected_status))
    select_calls: list[tuple[object, int, int, str]] = []

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_status(
        active: season.ActiveSeason, group_id: int, qq_id: int
    ) -> artifact.ArtifactStatus:
        assert (active, group_id, qq_id) == (season_obj, 100, 10)
        return next(statuses)

    async def fake_select(
        active: season.ActiveSeason,
        group_id: int,
        qq_id: int,
        text: str,
    ) -> artifact.ArtifactStatus:
        select_calls.append((active, group_id, qq_id, text))
        return selected_status

    monkeypatch.setattr(season_plugin, "get_active_season", fake_active)
    monkeypatch.setattr(season_plugin, "get_artifact_status", fake_status)
    monkeypatch.setattr(season_plugin, "select_artifact", fake_select)
    await _expect_reply(
        app,
        season_plugin.artifact_matcher,
        group_event("赛季神器"),
        "赛季神器将在赛季等级 Lv50 开放。",
    )
    await _expect_reply(
        app,
        season_plugin.artifact_matcher,
        group_event("赛季神器"),
        artifact.format_artifact_conversation_prompt(),
    )
    assert season_plugin._pending_conversation(group_event("x")) is not None
    expected = season_plugin._artifact_message(
        selected_status, artifact.format_artifact_selected(selected_status)
    )
    assert isinstance(expected, Message)
    await _expect_reply(
        app,
        season_plugin.conversation_matcher,
        group_event("裂刃"),
        expected,
    )
    assert select_calls == [(season_obj, 100, 10, "裂刃")]
    assert season_plugin._pending_conversation(group_event("x")) is None


async def test_artifact_cancel_and_switch_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import season as season_plugin

    season_obj = _season()
    user_artifact = artifact.UserArtifact(
        season_id="season_0",
        group_id=100,
        qq_id=10,
        artifact_type="裂刃",
        level=10,
    )
    status = artifact.build_artifact_status_from_artifact(50, user_artifact)

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_status(
        active: season.ActiveSeason, group_id: int, qq_id: int
    ) -> artifact.ArtifactStatus:
        assert (active, group_id, qq_id) == (season_obj, 100, 10)
        return status

    monkeypatch.setattr(season_plugin, "get_active_season", fake_active)
    monkeypatch.setattr(season_plugin, "get_artifact_status", fake_status)
    await _expect_reply(
        app,
        season_plugin.switch_artifact_matcher,
        group_event("切换神器"),
        artifact.format_artifact_switch_prompt(status),
    )
    pending = season_plugin._pending_conversation(group_event("x"))
    assert pending is not None
    assert pending.action == "switch"
    await _expect_reply(
        app,
        season_plugin.conversation_matcher,
        group_event("取消"),
        season_plugin._SWITCH_CANCEL_MESSAGE,
    )
    assert season_plugin._pending_conversation(group_event("x")) is None

    await _expect_reply(
        app,
        season_plugin.switch_artifact_matcher,
        group_event("切换神器 裂刃"),
        "请直接发送：切换神器，根据提示选择目标神器。",
    )
