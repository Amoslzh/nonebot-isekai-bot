from collections.abc import Callable
from datetime import date, datetime

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebug import App

from isekai import signin as signin_service
from isekai.season import ActiveSeason, SeasonXPGrantResult
from isekai.signin import (
    NewbieGiftItem,
    NewbieGiftResult,
    SigninError,
    SignInResult,
)

EventFactory = Callable[[str], GroupMessageEvent]


def _sample_gift() -> NewbieGiftResult:
    return NewbieGiftResult(
        gold=3000,
        items=(
            NewbieGiftItem("isekai-summon-circle", "召唤阵", 2),
            NewbieGiftItem("farm-crop-isekai-radish", "异界萝卜", 5),
        ),
    )


def _sample_result(
    *,
    already_signed: bool = False,
    gift: NewbieGiftResult | None = None,
) -> SignInResult:
    return SignInResult(
        group_id=100,
        qq_id=10,
        reward_gold=0 if already_signed else 100,
        signin_days=1 if not already_signed else 5,
        balance_after=3100,
        already_signed=already_signed,
        newbie_gift=gift,
    )


def _sample_season_result() -> SeasonXPGrantResult:
    return SeasonXPGrantResult(
        season_id="season_0",
        season_name="异界远征 S1",
        base_xp_awarded=10,
        base_xp_capped=False,
        daily_base_xp_after=10,
        level_before=1,
        level_after=2,
        total_xp_after=10,
        capped=False,
    )


def test_format_signin_text_success_and_already_signed() -> None:
    assert signin_service.format_signin_text(_sample_result()) == (
        "签到成功，获得 100 星尘，已签到 1 天，当前星尘: 3100"
    )
    already = _sample_result(already_signed=True)
    assert signin_service.format_signin_text(already) == (
        "今日已经签到过啦，已签到 5 天，当前星尘: 3100"
    )


def test_format_newbie_gift_text_lists_rewards_and_fallbacks() -> None:
    text = signin_service.format_newbie_gift_text(_sample_gift())
    assert text == (
        "欢迎来到异世界！已为你发放新手大礼包：星尘 ×3000、召唤阵 ×2、异界萝卜 ×5。\n"
        "发送“我的道具”查看背包；发送“使用道具 召唤阵”可以马上召唤宠物开始体验。"
        "更多指令可发送“帮助”。"
    )
    empty = signin_service.format_newbie_gift_text(None)
    assert empty == ""
    fallback = signin_service.format_newbie_gift_text(
        NewbieGiftResult(
            gold=0,
            items=(
                NewbieGiftItem("goods-uuid", "  ", 1),
                NewbieGiftItem("ignored", "无效数量", 0),
            ),
        )
    )
    assert "goods-uuid ×1" in fallback
    assert "无效数量" not in fallback


def test_format_signin_post_text_joins_gift_and_season() -> None:
    result = _sample_result(gift=_sample_gift())
    post_text = signin_service.format_signin_post_text(result, "tester赛季经验 + 10")
    assert post_text.startswith("欢迎来到异世界！已为你发放新手大礼包：")
    assert post_text.endswith("\ntester赛季经验 + 10")
    assert signin_service.format_signin_post_text(_sample_result(), "  ") == ""


def test_week_dots_html_marks_signed_days_and_today() -> None:
    from src.plugins import signin as signin_plugin

    html = signin_plugin._week_dots_html(frozenset({0, 2}), today_weekday=2)
    assert html.count('class="day-dot done"') == 1
    assert html.count('class="day-dot today"') == 1
    assert html.count('class="day-dot"') == 5
    assert '<div class="day-dot done">一</div>' in html
    assert '<div class="day-dot today">三</div>' in html


def test_build_signin_html_fills_real_signin_data() -> None:
    from src.plugins import signin as signin_plugin

    now = datetime(2026, 12, 30, 12, 0)  # noqa: DTZ001
    html = signin_plugin.build_signin_html(
        signin_plugin.SigninCardData(
            nickname="<老船长>",
            gold=12580,
            signin_days=7,
            reward_gold=100,
            season_name="异界远征 S1",
            season_xp_awarded=10,
            week_signed=frozenset({0, 2}),
            avatar_data_uri="data:image/jpeg;base64,QUJD",
        ),
        now=now,
        background="signin-bg-2.jpg",
    )
    assert "&lt;老船长&gt;" in html
    assert "<老船长>" not in html
    assert "12,580" in html
    assert "异界远征 S1" in html
    assert "签到成功" in html
    assert "今日已签到" not in html
    assert "星尘 +100" in html
    assert "赛季经验 +10" in html
    assert "当前星尘余额 12,580" in html
    assert "2/7" in html
    assert "每日签到点亮一格" in html
    assert "data:image/jpeg;base64,QUJD" in html
    assert signin_plugin._bg_data_uri("signin-bg-2.jpg") in html
    assert "预览" not in html
    assert "__" not in html


def test_build_signin_html_already_signed_state() -> None:
    from src.plugins import signin as signin_plugin

    now = datetime(2026, 12, 30, 12, 0)  # noqa: DTZ001
    html = signin_plugin.build_signin_html(
        signin_plugin.SigninCardData(
            nickname="老船长",
            gold=3500,
            signin_days=5,
            already_signed=True,
            reward_gold=0,
            season_name="",
            week_signed=frozenset({2}),
        ),
        now=now,
    )
    assert "今日已签到" in html
    assert "今日已经签到过啦，当前星尘" in html
    assert "3,500" in html
    assert "已签到 5 天 · 明天再来领取签到奖励吧" in html
    assert "星尘 +" not in html
    assert "赛季经验 +" not in html
    assert "异世界" in html
    assert "1/7" in html
    assert "__" not in html


def test_pick_signin_background_selects_from_three_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import signin as signin_plugin

    assert signin_plugin.SIGNIN_BACKGROUNDS == (
        "signin-bg-1.jpg",
        "signin-bg-2.jpg",
        "signin-bg-3.jpg",
    )
    seen: list[tuple[str, ...]] = []

    def fake_choice(options: tuple[str, ...]) -> str:
        seen.append(options)
        return options[1]

    monkeypatch.setattr(signin_plugin.random, "choice", fake_choice)
    assert signin_plugin.pick_signin_background() == "signin-bg-2.jpg"
    assert seen == [signin_plugin.SIGNIN_BACKGROUNDS]


async def test_signin_command_sends_image_and_post_text(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import signin as signin_plugin

    sign_calls: list[tuple[int, int, date | None]] = []

    async def fake_sign_in(
        qq_id: int, group_id: int, *, today: date | None = None
    ) -> SignInResult:
        sign_calls.append((qq_id, group_id, today))
        return _sample_result(gift=_sample_gift())

    async def fake_season() -> ActiveSeason:
        return ActiveSeason("season_0", "异界远征 S1")

    season_calls: list[tuple[ActiveSeason, int, int, int, str, str]] = []

    async def fake_grant(
        season: ActiveSeason,
        group_id: int,
        qq_id: int,
        base_xp: int,
        *,
        key: str = "",
        source: str = "",
    ) -> SeasonXPGrantResult:
        season_calls.append((season, group_id, qq_id, base_xp, key, source))
        return _sample_season_result()

    async def fake_avatar(_qq_id: int) -> str | None:
        return None

    async def fake_week(_qq_id: int, _group_id: int, _today: date) -> set[date]:
        return {date(2026, 12, 30)}

    rendered: list[str] = []

    async def fake_render(html: str) -> bytes:
        rendered.append(html)
        return b"fake-signin-image"

    monkeypatch.setattr(signin_plugin, "sign_in", fake_sign_in)
    monkeypatch.setattr(signin_plugin, "get_active_season", fake_season)
    monkeypatch.setattr(signin_plugin, "grant_season_xp", fake_grant)
    monkeypatch.setattr(signin_plugin, "fetch_avatar_data_uri", fake_avatar)
    monkeypatch.setattr(signin_plugin, "list_week_signin_dates", fake_week)
    monkeypatch.setattr(
        signin_plugin, "pick_signin_background", lambda: "signin-bg-2.jpg"
    )
    monkeypatch.setattr(signin_plugin, "render_signin_card", fake_render)

    expected_post = (
        signin_service.format_newbie_gift_text(_sample_gift())
        + "\n"
        + "tester赛季经验 + 10"
    )
    async with app.test_matcher(signin_plugin.signin_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("签到")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(b"fake-signin-image")), result=True
        )
        ctx.should_call_send(event, expected_post, result=True)

    assert sign_calls[0][0:2] == (10, 100)
    assert sign_calls[0][2] is not None
    assert season_calls[0][1:] == (
        100,
        10,
        10,
        "signin.daily",
        "signin.daily",
    )
    html = rendered[0]
    assert "异界远征 S1" in html
    assert "星尘 +100" in html
    assert "赛季经验 +10" in html
    assert signin_plugin._bg_data_uri("signin-bg-2.jpg") in html


async def test_signin_command_already_signed_skips_season_xp(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import signin as signin_plugin

    async def fake_sign_in(
        _qq_id: int, _group_id: int, *, today: date | None = None
    ) -> SignInResult:
        assert today is not None
        return _sample_result(already_signed=True)

    async def fake_season() -> ActiveSeason:
        return ActiveSeason("season_0", "异界远征 S1")

    async def fail_if_granted(*_args: object, **_kwargs: object) -> SeasonXPGrantResult:
        raise AssertionError("already signed should not grant season xp")

    async def fake_avatar(_qq_id: int) -> str | None:
        return None

    async def fake_week(_qq_id: int, _group_id: int, _today: date) -> set[date]:
        return set()

    rendered: list[str] = []

    async def fake_render(html: str) -> bytes:
        rendered.append(html)
        return b"fake-signin-image"

    monkeypatch.setattr(signin_plugin, "sign_in", fake_sign_in)
    monkeypatch.setattr(signin_plugin, "get_active_season", fake_season)
    monkeypatch.setattr(signin_plugin, "grant_season_xp", fail_if_granted)
    monkeypatch.setattr(signin_plugin, "fetch_avatar_data_uri", fake_avatar)
    monkeypatch.setattr(signin_plugin, "list_week_signin_dates", fake_week)
    monkeypatch.setattr(signin_plugin, "render_signin_card", fake_render)

    async with app.test_matcher(signin_plugin.signin_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("签到")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(b"fake-signin-image")), result=True
        )

    html = rendered[0]
    assert "今日已签到" in html
    assert "今日已经签到过啦" in html
    assert "异界远征 S1" in html
    assert "赛季经验 +" not in html


async def test_signin_command_text_fallback_includes_gift_and_season(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import signin as signin_plugin

    async def fake_sign_in(
        _qq_id: int, _group_id: int, *, today: date | None = None
    ) -> SignInResult:
        assert today is not None
        return _sample_result(gift=_sample_gift())

    async def fake_season() -> ActiveSeason:
        return ActiveSeason("season_0", "异界远征 S1")

    async def fake_grant(
        _season: ActiveSeason,
        _group_id: int,
        _qq_id: int,
        _base_xp: int,
        *,
        key: str = "",
        source: str = "",
    ) -> SeasonXPGrantResult:
        assert (key, source) == ("signin.daily", "signin.daily")
        return _sample_season_result()

    async def fake_avatar(_qq_id: int) -> str | None:
        return None

    async def fake_week(_qq_id: int, _group_id: int, _today: date) -> set[date]:
        return set()

    async def failing_render(_html: str) -> bytes:
        raise RuntimeError

    monkeypatch.setattr(signin_plugin, "sign_in", fake_sign_in)
    monkeypatch.setattr(signin_plugin, "get_active_season", fake_season)
    monkeypatch.setattr(signin_plugin, "grant_season_xp", fake_grant)
    monkeypatch.setattr(signin_plugin, "fetch_avatar_data_uri", fake_avatar)
    monkeypatch.setattr(signin_plugin, "list_week_signin_dates", fake_week)
    monkeypatch.setattr(signin_plugin, "render_signin_card", failing_render)

    expected = (
        "签到成功，获得 100 星尘，已签到 1 天，当前星尘: 3100\n\n"
        "欢迎来到异世界！已为你发放新手大礼包："
        "星尘 ×3000、召唤阵 ×2、异界萝卜 ×5。\n"
        "发送“我的道具”查看背包；发送“使用道具 召唤阵”可以马上召唤宠物开始体验。"
        "更多指令可发送“帮助”。\n"
        "tester赛季经验 + 10"
    )
    async with app.test_matcher(signin_plugin.signin_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("签到")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, expected, result=True)


async def test_signin_command_handles_signin_error(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import signin as signin_plugin

    async def fake_sign_in(
        _qq_id: int, _group_id: int, *, today: date | None = None
    ) -> SignInResult:
        assert today is not None
        raise SigninError

    monkeypatch.setattr(signin_plugin, "sign_in", fake_sign_in)

    async with app.test_matcher(signin_plugin.signin_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("签到")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "签到失败了，请稍后再试", result=True)


async def test_signin_command_survives_week_query_and_season_errors(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import signin as signin_plugin

    async def fake_sign_in(
        _qq_id: int, _group_id: int, *, today: date | None = None
    ) -> SignInResult:
        assert today is not None
        return _sample_result()

    async def failing_season() -> ActiveSeason:
        raise OSError("season db down")

    async def failing_week(_qq_id: int, _group_id: int, _today: date) -> set[date]:
        raise OSError("week db down")

    async def fake_avatar(_qq_id: int) -> str | None:
        return None

    rendered: list[str] = []

    async def fake_render(html: str) -> bytes:
        rendered.append(html)
        return b"fake-signin-image"

    monkeypatch.setattr(signin_plugin, "sign_in", fake_sign_in)
    monkeypatch.setattr(signin_plugin, "get_active_season", failing_season)
    monkeypatch.setattr(signin_plugin, "fetch_avatar_data_uri", fake_avatar)
    monkeypatch.setattr(signin_plugin, "list_week_signin_dates", failing_week)
    monkeypatch.setattr(signin_plugin, "render_signin_card", fake_render)

    async with app.test_matcher(signin_plugin.signin_matcher) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = group_event("签到")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(b"fake-signin-image")), result=True
        )

    html = rendered[0]
    assert "异世界" in html
    assert "1/7" in html
    assert "赛季经验 +" not in html
