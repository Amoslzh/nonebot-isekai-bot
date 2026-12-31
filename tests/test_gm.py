from collections.abc import Callable

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    Event,
    GroupMessageEvent,
    Message,
    MessageSegment,
    PrivateMessageEvent,
)
from nonebot.matcher import Matcher
from nonebug import App

from isekai.economy import (
    INT64_MAX,
    GoodsNotFoundError,
    InvalidQuantityError,
    ItemNotFoundError,
    QuantityTooLargeError,
)
from isekai.gm import (
    GM_ADJUST_LEDGER_KIND,
    GM_SOURCE,
    GMUnavailableError,
    GoldAdjustResult,
    InvalidCoinAmountError,
    ItemChangeResult,
)
from isekai.season import (
    ActiveSeason,
    InvalidSeasonError,
    ResetSeasonRequest,
    ResetSeasonResult,
    SeasonAlreadyActiveError,
    SeasonAlreadyExistsError,
    SeasonUnavailableError,
    format_reset_season_result,
)

EventFactory = Callable[[str | Message], GroupMessageEvent]


def _at_message(prefix: str, qq: int, suffix: str = "") -> Message:
    segments = [MessageSegment.text(prefix), MessageSegment.at(qq)]
    if suffix:
        segments.append(MessageSegment.text(suffix))
    return Message(segments)


def _private_event(text: str, *, user_id: int = 10) -> PrivateMessageEvent:
    return PrivateMessageEvent(
        time=1000000,
        self_id=1,
        post_type="message",
        sub_type="friend",
        user_id=user_id,
        message_type="private",
        message_id=1,
        message=Message(text),
        raw_message=text,
        font=1,
        sender={"user_id": user_id, "nickname": "tester"},
    )


def _sample_reset_result() -> ResetSeasonResult:
    return ResetSeasonResult(
        previous_season=ActiveSeason("season_0", "异界远征 S1"),
        current_season=ActiveSeason("season_1", "异界远征 S2"),
        reset_equipment_count=2,
        rewarded_player_count=1,
        season_reward_mail_count=1,
        expedition_mark_count=20,
        blessing_fire_count=1,
        breakthrough_rift_dust_count=100,
        breakthrough_experience_capsule_count=1,
        notification_group_ids=(100,),
    )


async def _expect_reply(
    app: App,
    matcher: Matcher,
    event: Event,
    expected: str,
) -> None:
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, expected, result=True)


async def _expect_no_reply(
    app: App,
    matcher: Matcher,
    event: Event,
) -> None:
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        ctx.receive_event(bot, event)


def test_gm_parsers_and_constants() -> None:
    from src.plugins import gm as gm_plugin

    assert GM_SOURCE == "gm"
    assert GM_ADJUST_LEDGER_KIND == "GM_ADJUST"
    assert gm_plugin.parse_nonzero_int64(" 300 ") == 300
    assert gm_plugin.parse_nonzero_int64("-50") == -50
    assert gm_plugin.parse_nonzero_int64("+3") == 3
    assert gm_plugin.parse_nonzero_int64(str(INT64_MAX)) == INT64_MAX
    assert gm_plugin.parse_nonzero_int64(str(INT64_MAX + 1)) is None
    assert gm_plugin.parse_nonzero_int64("0") is None
    assert gm_plugin.parse_nonzero_int64("1 2") is None
    assert gm_plugin.parse_nonzero_int64("") is None
    assert gm_plugin.parse_nonzero_int64("abc") is None
    assert gm_plugin.parse_nonzero_int64("１２") is None  # noqa: RUF001

    assert gm_plugin.parse_grant_item_args("异界萝卜 2") == ("异界萝卜", 2, True)
    assert gm_plugin.parse_grant_item_args(" 星辉 南瓜 5 ") == (
        "星辉 南瓜",
        5,
        True,
    )
    assert gm_plugin.parse_grant_item_args("异界萝卜 1000") == (
        "异界萝卜",
        1000,
        True,
    )
    assert gm_plugin.parse_grant_item_args("异界萝卜 0") == ("", 0, False)
    assert gm_plugin.parse_grant_item_args("异界萝卜 -1") == ("", 0, False)
    assert gm_plugin.parse_grant_item_args("异界萝卜") == ("", 0, False)
    assert gm_plugin.parse_grant_item_args("300") == ("", 0, False)
    assert gm_plugin.parse_grant_item_args("") == ("", 0, False)

    assert gm_plugin.parse_reset_season_args("") == (None, False, True)
    assert gm_plugin.parse_reset_season_args("   ") == (None, False, True)
    request, explicit, ok = gm_plugin.parse_reset_season_args("season_9 新 赛季")
    assert explicit is True
    assert ok is True
    assert request == ResetSeasonRequest(
        new_season_id="season_9", new_season_name="新 赛季"
    )
    only_id, explicit_id, ok_id = gm_plugin.parse_reset_season_args("season_9")
    assert only_id == ResetSeasonRequest(new_season_id="season_9", new_season_name="")
    assert explicit_id is True
    assert ok_id is True


def test_gm_at_target_and_admin_helpers(
    group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    message = _at_message("GM赠送星尘 ", 20001, " 300")
    assert gm_plugin.first_at_target(message) == 20001
    assert gm_plugin.first_at_target(Message("GM赠送星尘 300")) is None
    invalid_at = Message(MessageSegment.at("all"))
    assert gm_plugin.first_at_target(invalid_at) is None
    zero_at = Message(MessageSegment.at(0))
    assert gm_plugin.first_at_target(zero_at) is None

    group = group_event("GM赠送星尘 300")
    assert gm_plugin._event_target(message, group) == 20001
    assert gm_plugin._event_target(Message("300"), group) is None
    assert gm_plugin._event_group_id(group) == 100
    private = _private_event("GM重置赛季")
    assert gm_plugin._event_target(message, private) is None
    assert gm_plugin._event_group_id(private) == 0

    monkeypatch.setattr(gm_plugin, "admin_user_ids", lambda: frozenset({10}))
    assert gm_plugin.is_admin(group) is True
    assert gm_plugin.is_admin(private) is True
    assert gm_plugin.is_admin(_private_event("x", user_id=99)) is False


async def test_fetch_member_display_name() -> None:
    from src.plugins import gm as gm_plugin

    class FakeBot:
        def __init__(
            self, result: object = None, error: Exception | None = None
        ) -> None:
            self.result = result
            self.error = error
            self.calls: list[tuple[int, int]] = []

        async def get_group_member_info(self, *, group_id: int, user_id: int) -> object:
            self.calls.append((group_id, user_id))
            if self.error is not None:
                raise self.error
            return self.result

    assert await gm_plugin.fetch_member_display_name(FakeBot(), 0, 20) == "20"

    card_bot = FakeBot({"card": " 群名片 ", "nickname": "昵称"})
    assert await gm_plugin.fetch_member_display_name(card_bot, 100, 20) == "群名片"
    assert card_bot.calls == [(100, 20)]

    nickname_bot = FakeBot({"card": "  ", "nickname": " 昵称 "})
    assert await gm_plugin.fetch_member_display_name(nickname_bot, 100, 20) == "昵称"

    empty_bot = FakeBot({})
    assert await gm_plugin.fetch_member_display_name(empty_bot, 100, 20) == "20"
    non_mapping_bot = FakeBot("invalid")
    assert await gm_plugin.fetch_member_display_name(non_mapping_bot, 100, 20) == ("20")
    error_bot = FakeBot(error=RuntimeError("api error"))
    assert await gm_plugin.fetch_member_display_name(error_bot, 100, 20) == "20"


async def test_grant_gold_success_and_alias(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)
    calls: list[tuple[int, int, int, str]] = []
    balances = iter((400, -20))

    async def fake_adjust(
        qq_id: int,
        group_id: int,
        delta: int,
        *,
        source: str = GM_SOURCE,
    ) -> GoldAdjustResult:
        calls.append((qq_id, group_id, delta, source))
        return GoldAdjustResult(qq_id, group_id, next(balances))

    async def fake_name(_bot: Bot, _group_id: int, qq_id: int) -> str:
        assert qq_id == 20001
        return "阿明"

    monkeypatch.setattr(gm_plugin, "adjust_gold", fake_adjust)
    monkeypatch.setattr(gm_plugin, "fetch_member_display_name", fake_name)
    await _expect_reply(
        app,
        gm_plugin.grant_gold_matcher,
        group_event(_at_message("GM赠送星尘 ", 20001, " 300")),
        "GM调整星尘成功：已给 阿明 增加300星尘，当前星尘：400。",
    )
    await _expect_reply(
        app,
        gm_plugin.grant_gold_matcher,
        group_event(_at_message("GM赠送金币 ", 20001, " -100")),
        "GM调整星尘成功：已给 阿明 扣除100星尘，当前星尘：-20。",
    )
    assert calls == [
        (20001, 100, 300, GM_SOURCE),
        (20001, 100, -100, GM_SOURCE),
    ]


async def test_grant_gold_usage_and_errors(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)

    async def unexpected_adjust(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("adjust_gold should not run for usage errors")

    monkeypatch.setattr(gm_plugin, "adjust_gold", unexpected_adjust)
    await _expect_reply(
        app,
        gm_plugin.grant_gold_matcher,
        group_event("GM赠送星尘 300"),
        gm_plugin._GOLD_USAGE,
    )
    await _expect_reply(
        app,
        gm_plugin.grant_gold_matcher,
        group_event(_at_message("GM赠送星尘 ", 20001, " 0")),
        gm_plugin._GOLD_USAGE,
    )

    error_cases: list[tuple[Exception, str]] = [
        (GMUnavailableError(), gm_plugin._GOLD_UNAVAILABLE),
        (InvalidCoinAmountError(), gm_plugin._GOLD_ZERO),
        (RuntimeError("boom"), gm_plugin._GOLD_FAILED),
    ]

    for error, expected in error_cases:

        async def fake_adjust(
            *_args: object, _error: Exception = error, **_kwargs: object
        ) -> None:
            raise _error

        monkeypatch.setattr(gm_plugin, "adjust_gold", fake_adjust)
        await _expect_reply(
            app,
            gm_plugin.grant_gold_matcher,
            group_event(_at_message("GM赠送星尘 ", 20001, " 300")),
            expected,
        )


async def test_grant_gold_non_admin_is_silent(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: False)

    async def unexpected_adjust(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("non-admin should not reach service")

    monkeypatch.setattr(gm_plugin, "adjust_gold", unexpected_adjust)
    await _expect_no_reply(
        app,
        gm_plugin.grant_gold_matcher,
        group_event(_at_message("GM赠送星尘 ", 20001, " 300")),
    )


async def test_grant_item_success_and_errors(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)
    calls: list[tuple[int, int, str, int, str]] = []

    async def fake_add(
        qq_id: int,
        group_id: int,
        target: str,
        quantity: int,
        *,
        source: str = GM_SOURCE,
    ) -> ItemChangeResult:
        calls.append((qq_id, group_id, target, quantity, source))
        return ItemChangeResult(target, quantity, 12)

    async def fake_name(_bot: Bot, _group_id: int, qq_id: int) -> str:
        assert qq_id == 20001
        return "阿明"

    monkeypatch.setattr(gm_plugin, "add_item_allow_unregistered", fake_add)
    monkeypatch.setattr(gm_plugin, "fetch_member_display_name", fake_name)
    await _expect_reply(
        app,
        gm_plugin.grant_item_matcher,
        group_event(_at_message("GM赠送道具 ", 20001, " 星辉 南瓜 5")),
        "GM赠送道具成功：已给 阿明 赠送星辉 南瓜 ×5，当前数量：12。",
    )
    assert calls == [(20001, 100, "星辉 南瓜", 5, GM_SOURCE)]

    await _expect_reply(
        app,
        gm_plugin.grant_item_matcher,
        group_event("GM赠送道具 仙豆 5"),
        gm_plugin._GRANT_ITEM_USAGE,
    )
    await _expect_reply(
        app,
        gm_plugin.grant_item_matcher,
        group_event(_at_message("GM赠送道具 ", 20001, " 仙豆 0")),
        gm_plugin._GRANT_ITEM_USAGE,
    )

    error_cases: list[tuple[Exception, str]] = [
        (GMUnavailableError(), gm_plugin._ITEM_UNAVAILABLE),
        (GoodsNotFoundError(), gm_plugin._GRANT_ITEM_GOODS_NOT_FOUND),
        (InvalidQuantityError(), gm_plugin._ITEM_QUANTITY_INVALID),
        (QuantityTooLargeError(), gm_plugin._ITEM_QUANTITY_INVALID),
        (RuntimeError("boom"), gm_plugin._GRANT_ITEM_FAILED),
    ]
    for error, expected in error_cases:

        async def failing_add(
            *_args: object, _error: Exception = error, **_kwargs: object
        ) -> None:
            raise _error

        monkeypatch.setattr(gm_plugin, "add_item_allow_unregistered", failing_add)
        await _expect_reply(
            app,
            gm_plugin.grant_item_matcher,
            group_event(_at_message("GM赠送道具 ", 20001, " 仙豆 5")),
            expected,
        )


async def test_recycle_item_success_and_errors(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)
    calls: list[tuple[int, int, str, int, str]] = []

    async def fake_consume(
        qq_id: int,
        group_id: int,
        target: str,
        quantity: int,
        *,
        source: str = GM_SOURCE,
    ) -> ItemChangeResult:
        calls.append((qq_id, group_id, target, quantity, source))
        return ItemChangeResult(target, -quantity, 3)

    async def fake_name(_bot: Bot, _group_id: int, qq_id: int) -> str:
        assert qq_id == 20001
        return "阿明"

    monkeypatch.setattr(gm_plugin, "consume_item", fake_consume)
    monkeypatch.setattr(gm_plugin, "fetch_member_display_name", fake_name)
    await _expect_reply(
        app,
        gm_plugin.recycle_item_matcher,
        group_event(_at_message("GM回收道具 ", 20001, " 仙豆 2")),
        "GM回收道具成功：已从 阿明 回收仙豆 ×2，当前数量：3。",
    )
    assert calls == [(20001, 100, "仙豆", 2, GM_SOURCE)]
    await _expect_reply(
        app,
        gm_plugin.recycle_item_matcher,
        group_event("GM回收道具 仙豆 2"),
        gm_plugin._RECYCLE_ITEM_USAGE,
    )

    error_cases: list[tuple[Exception, str]] = [
        (GMUnavailableError(), gm_plugin._ITEM_UNAVAILABLE),
        (GoodsNotFoundError(), gm_plugin._RECYCLE_ITEM_NOT_FOUND),
        (ItemNotFoundError(), gm_plugin._RECYCLE_ITEM_NOT_FOUND),
        (InvalidQuantityError(), gm_plugin._ITEM_QUANTITY_INVALID),
        (QuantityTooLargeError(), gm_plugin._ITEM_QUANTITY_INVALID),
        (RuntimeError("boom"), gm_plugin._RECYCLE_ITEM_FAILED),
    ]
    for error, expected in error_cases:

        async def failing_consume(
            *_args: object, _error: Exception = error, **_kwargs: object
        ) -> None:
            raise _error

        monkeypatch.setattr(gm_plugin, "consume_item", failing_consume)
        await _expect_reply(
            app,
            gm_plugin.recycle_item_matcher,
            group_event(_at_message("GM回收道具 ", 20001, " 仙豆 2")),
            expected,
        )


async def test_reset_season_commands_and_errors(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)
    result = _sample_reset_result()
    calls: list[tuple[str, object]] = []

    async def fake_next(now: object = None) -> ResetSeasonResult:
        calls.append(("next", now))
        return result

    async def fake_reset(request: ResetSeasonRequest) -> ResetSeasonResult:
        calls.append(("request", request))
        return result

    monkeypatch.setattr(gm_plugin, "reset_to_next_season", fake_next)
    monkeypatch.setattr(gm_plugin, "reset_season", fake_reset)
    expected_text = format_reset_season_result(result)
    await _expect_reply(
        app,
        gm_plugin.reset_season_matcher,
        _private_event("GM重置赛季"),
        expected_text,
    )
    await _expect_reply(
        app,
        gm_plugin.reset_season_matcher,
        _private_event("GM重置赛季 season_9 新 赛季"),
        expected_text,
    )
    assert calls == [
        ("next", None),
        (
            "request",
            ResetSeasonRequest(new_season_id="season_9", new_season_name="新 赛季"),
        ),
    ]

    error_cases: list[tuple[Exception, str]] = [
        (SeasonUnavailableError(), gm_plugin._RESET_SEASON_UNAVAILABLE),
        (InvalidSeasonError(), gm_plugin._RESET_SEASON_INVALID),
        (SeasonAlreadyActiveError(), gm_plugin._RESET_SEASON_ACTIVE),
        (SeasonAlreadyExistsError(), gm_plugin._RESET_SEASON_EXISTS),
        (RuntimeError("boom"), gm_plugin._RESET_SEASON_FAILED),
    ]
    for error, expected in error_cases:

        async def failing_next(
            *_args: object, _error: Exception = error, **_kwargs: object
        ) -> None:
            raise _error

        monkeypatch.setattr(gm_plugin, "reset_to_next_season", failing_next)
        await _expect_reply(
            app,
            gm_plugin.reset_season_matcher,
            _private_event("GM重置赛季"),
            expected,
        )


async def test_reset_season_ignores_group_and_non_admin(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    async def unexpected_reset(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("reset should not run")

    monkeypatch.setattr(gm_plugin, "reset_to_next_season", unexpected_reset)
    monkeypatch.setattr(gm_plugin, "reset_season", unexpected_reset)
    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)
    group = GroupMessageEvent(
        time=1000000,
        self_id=1,
        post_type="message",
        sub_type="normal",
        user_id=10,
        group_id=100,
        message_type="group",
        message_id=1,
        message=Message("GM重置赛季"),
        raw_message="GM重置赛季",
        font=1,
        sender={"user_id": 10, "nickname": "tester"},
    )
    await _expect_no_reply(app, gm_plugin.reset_season_matcher, group)

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: False)
    await _expect_no_reply(
        app,
        gm_plugin.reset_season_matcher,
        _private_event("GM重置赛季"),
    )
