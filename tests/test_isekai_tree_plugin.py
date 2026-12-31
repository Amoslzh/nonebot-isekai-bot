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
    MessageSegment,
)
from nonebot.matcher import Matcher
from nonebug import App

from isekai import isekai_tree as tree
from isekai import pet
from isekai.economy import TZ_SHANGHAI

EventFactory = Callable[[str | Message], GroupMessageEvent]
FIXED_NOW = datetime(2026, 8, 3, 12, 0, tzinfo=TZ_SHANGHAI)


def _at_message(prefix: str, qq: int, suffix: str = "") -> Message:
    segments: list[MessageSegment] = [
        MessageSegment.text(prefix),
        MessageSegment.at(qq),
    ]
    if suffix:
        segments.append(MessageSegment.text(suffix))
    return Message(segments)


def _group_event(
    text: str | Message,
    *,
    user_id: int = 10,
    group_id: int = 100,
    card: str = "",
    nickname: str = "tester",
) -> GroupMessageEvent:
    message = Message(text) if isinstance(text, str) else text
    raw_message = text if isinstance(text, str) else message.extract_plain_text()
    return GroupMessageEvent(
        time=1000000,
        self_id=1,
        post_type="message",
        sub_type="normal",
        user_id=user_id,
        group_id=group_id,
        message_type="group",
        message_id=1,
        message=message,
        raw_message=raw_message,
        font=1,
        sender={
            "user_id": user_id,
            "nickname": nickname,
            "card": card,
        },
    )


def _pet_view(
    key: str,
    *,
    active: bool = True,
    caretaking: bool = False,
    pet_id: int = 1,
) -> pet.PetView:
    return pet.view_from_pet(
        pet.UserPet(
            id=pet_id,
            group_id=100,
            qq_id=10,
            pet_key=key,
            rarity="C",
            xp=0,
            current_hp=100,
            active=active,
            caretaking=caretaking,
            exiled=False,
            exiled_at=None,
            created_at=FIXED_NOW,
            updated_at=FIXED_NOW,
        )
    )


def _tree_view(
    *,
    qq_id: int = 10,
    slot_limit: int = 1,
    caretaker: pet.PetView | None = None,
    growth_stopped: bool = False,
) -> tree.TreeView:
    slots = tuple(
        tree.SlotView(
            slot=tree.Slot(
                season_id=tree.DEFAULT_SEASON_ID,
                group_id=100,
                qq_id=qq_id,
                slot_index=index,
            ),
            locked=index > slot_limit,
        )
        for index in range(1, tree.MAX_SLOTS + 1)
    )
    return tree.TreeView(
        group_id=100,
        qq_id=qq_id,
        slot_limit=slot_limit,
        slots=slots,
        caretaker_state=None,
        caretaker=caretaker,
        growth_stopped=growth_stopped,
    )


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


def test_parse_optional_index_and_first_at_target() -> None:
    from src.plugins import isekai_tree as tree_plugin

    assert tree_plugin.parse_optional_index("") == 0
    assert tree_plugin.parse_optional_index("   ") == 0
    assert tree_plugin.parse_optional_index("2") == 2
    assert tree_plugin.parse_optional_index("#3") == 3
    assert tree_plugin.parse_optional_index("(4)") == 4
    assert tree_plugin.parse_optional_index("（5）") == 5
    assert tree_plugin.parse_optional_index("2号位") == 2
    assert tree_plugin.parse_optional_index("abc 7") == 7
    assert tree_plugin.parse_optional_index("0") == 0
    assert tree_plugin.parse_optional_index("-2") == 0
    assert tree_plugin.parse_optional_index("abc") == 0
    assert tree_plugin.parse_optional_index("第2位") == 0

    no_at = _group_event("偷果 2")
    assert tree_plugin.first_at_target(no_at) == 0
    all_at = _group_event(Message(MessageSegment.at("all")))
    assert tree_plugin.first_at_target(all_at) == 0
    zero_at = _group_event(Message(MessageSegment.at(0)))
    assert tree_plugin.first_at_target(zero_at) == 0
    invalid_at = _group_event(Message(MessageSegment("at", {"qq": "abc"})))
    assert tree_plugin.first_at_target(invalid_at) == 0
    target = _group_event(
        Message(
            [
                MessageSegment.text("偷果 "),
                MessageSegment.at("all"),
                MessageSegment.at(0),
                MessageSegment.at(200),
                MessageSegment.at(300),
            ]
        )
    )
    assert tree_plugin.first_at_target(target) == 200


def test_sender_display_name() -> None:
    from src.plugins import isekai_tree as tree_plugin

    assert (
        tree_plugin.sender_display_name(
            _group_event("异界之树", card=" 群名片 ", nickname="昵称")
        )
        == "群名片"
    )
    assert (
        tree_plugin.sender_display_name(
            _group_event("异界之树", card="  ", nickname=" 昵称 ")
        )
        == "昵称"
    )
    assert (
        tree_plugin.sender_display_name(
            _group_event("异界之树", user_id=42, card="", nickname="  ")
        )
        == "42"
    )


async def test_resolve_member_display_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins import isekai_tree as tree_plugin

    class FakeBot:
        def __init__(
            self,
            result: object = None,
            error: Exception | None = None,
        ) -> None:
            self.result = result
            self.error = error
            self.calls: list[tuple[int, int]] = []

        async def get_group_member_info(self, *, group_id: int, user_id: int) -> object:
            self.calls.append((group_id, user_id))
            if self.error is not None:
                raise self.error
            return self.result

    event = _group_event("异界之树")

    card_bot = FakeBot({"card": " 群名片 ", "nickname": "昵称"})
    monkeypatch.setattr(tree_plugin, "get_bot", lambda _self_id: card_bot)
    assert await tree_plugin.resolve_member_display_name(event, 100, 200) == "群名片"
    assert card_bot.calls == [(100, 200)]

    nickname_bot = FakeBot({"card": "  ", "nickname": " 昵称 "})
    monkeypatch.setattr(tree_plugin, "get_bot", lambda _self_id: nickname_bot)
    assert await tree_plugin.resolve_member_display_name(event, 100, 200) == "昵称"

    empty_bot = FakeBot({})
    monkeypatch.setattr(tree_plugin, "get_bot", lambda _self_id: empty_bot)
    assert await tree_plugin.resolve_member_display_name(event, 100, 200) == "200"

    non_mapping_bot = FakeBot("invalid")
    monkeypatch.setattr(tree_plugin, "get_bot", lambda _self_id: non_mapping_bot)
    assert await tree_plugin.resolve_member_display_name(event, 100, 200) == "200"

    error_bot = FakeBot(error=RuntimeError("api down"))
    monkeypatch.setattr(tree_plugin, "get_bot", lambda _self_id: error_bot)
    assert await tree_plugin.resolve_member_display_name(event, 100, 200) == "200"

    def missing_bot(_self_id: int) -> object:
        raise ValueError("bot not found")

    monkeypatch.setattr(tree_plugin, "get_bot", missing_bot)
    assert await tree_plugin.resolve_member_display_name(event, 100, 200) == "200"


async def test_tree_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import isekai_tree as tree_plugin

    calls: list[tuple[int, int]] = []
    view = _tree_view()

    async def fake_view(group_id: int, qq_id: int) -> tree.TreeView:
        calls.append((group_id, qq_id))
        return view

    monkeypatch.setattr(tree_plugin.tree, "view_tree", fake_view)
    monkeypatch.setattr(
        tree_plugin.tree, "render_tree_image", lambda _view, _title: b"tree-image"
    )
    title = "tester 的异界之树"
    text = tree.format_tree_text(title, view)
    await _expect_reply(
        app,
        tree_plugin.tree_matcher,
        group_event("异界之树"),
        Message(
            [
                MessageSegment.image(b"tree-image"),
                MessageSegment.text("\n" + text),
            ]
        ),
    )
    assert calls == [(100, 10)]

    async def fake_name(_event: GroupMessageEvent, group_id: int, qq_id: int) -> str:
        assert (group_id, qq_id) == (100, 200)
        return "阿明"

    monkeypatch.setattr(tree_plugin, "resolve_member_display_name", fake_name)
    target_view = _tree_view(qq_id=200, slot_limit=2)
    monkeypatch.setattr(
        tree_plugin.tree,
        "view_tree",
        lambda _group_id, _qq_id: _async(target_view),
    )
    target_title = "阿明 的异界之树"
    await _expect_reply(
        app,
        tree_plugin.tree_matcher,
        group_event(_at_message("异界之树 ", 200)),
        Message(
            [
                MessageSegment.image(b"tree-image"),
                MessageSegment.text(
                    "\n" + tree.format_tree_text(target_title, target_view)
                ),
            ]
        ),
    )

    def failing_render(_view: tree.TreeView, _title: str) -> bytes:
        raise RuntimeError("render failed")

    monkeypatch.setattr(tree_plugin.tree, "render_tree_image", failing_render)
    monkeypatch.setattr(tree_plugin.tree, "view_tree", fake_view)
    await _expect_reply(
        app,
        tree_plugin.tree_matcher,
        group_event("异界之树"),
        text,
    )

    async def tree_error(_group_id: int, _qq_id: int) -> None:
        raise tree.TreeUnavailableError

    monkeypatch.setattr(tree_plugin.tree, "view_tree", tree_error)
    await _expect_reply(
        app,
        tree_plugin.tree_matcher,
        group_event("异界之树"),
        "异界之树系统暂时不可用。",
    )

    async def pet_error(_group_id: int, _qq_id: int) -> None:
        raise pet.NoActivePetError

    monkeypatch.setattr(tree_plugin.tree, "view_tree", pet_error)
    await _expect_reply(
        app,
        tree_plugin.tree_matcher,
        group_event("异界之树"),
        "当前没有出场宠物。",
    )

    async def db_error(_group_id: int, _qq_id: int) -> None:
        raise OSError("db down")

    monkeypatch.setattr(tree_plugin.tree, "view_tree", db_error)
    await _expect_reply(
        app,
        tree_plugin.tree_matcher,
        group_event("异界之树"),
        tree_plugin._TREE_DB_ERROR,
    )


async def _async(value: object) -> object:
    return value


async def test_start_caretaking_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import isekai_tree as tree_plugin

    calls: list[tuple[int, int]] = []
    caretaker = _pet_view("riftblade_ghost", caretaking=True, active=False)

    async def fake_start(group_id: int, qq_id: int) -> pet.PetView:
        calls.append((group_id, qq_id))
        return caretaker

    monkeypatch.setattr(tree_plugin.tree, "start_caretaking", fake_start)
    await _expect_reply(
        app,
        tree_plugin.start_caretaking_matcher,
        group_event("照看异界之树"),
        "雾影 开始照看异界之树。照看期间不会作为出场宠物参与战斗。",
    )
    assert calls == [(100, 10)]

    error_cases: list[tuple[Exception, str]] = [
        (
            tree.TreeCaretakerExistsError(),
            "当前已有宠物在出场或照看中，请先处理后再操作。",
        ),
        (
            pet.ActivePetExistsError(),
            "当前已有宠物在出场或照看中，请先处理后再操作。",
        ),
        (OSError("db down"), tree_plugin._TREE_DB_ERROR),
    ]
    for error, expected in error_cases:

        async def failing_start(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(tree_plugin.tree, "start_caretaking", failing_start)
        await _expect_reply(
            app,
            tree_plugin.start_caretaking_matcher,
            group_event("照看异界之树"),
            expected,
        )


async def test_recall_caretaking_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import isekai_tree as tree_plugin

    calls: list[tuple[int, int]] = []

    async def fake_recall(group_id: int, qq_id: int) -> pet.PetView:
        calls.append((group_id, qq_id))
        return _pet_view("hexspirit_sheep", active=True)

    monkeypatch.setattr(tree_plugin.tree, "recall_caretaking", fake_recall)
    await _expect_reply(
        app,
        tree_plugin.recall_caretaking_matcher,
        group_event("召回照看宠物"),
        "已召回照看宠物：绵眠。",
    )
    assert calls == [(100, 10)]

    async def fake_recall_sealed(_group_id: int, _qq_id: int) -> pet.PetView:
        return _pet_view("riftblade_ghost", active=False, caretaking=False)

    monkeypatch.setattr(tree_plugin.tree, "recall_caretaking", fake_recall_sealed)
    await _expect_reply(
        app,
        tree_plugin.recall_caretaking_matcher,
        group_event("召回照看宠物"),
        "已召回照看宠物：雾影，已放入封印。",
    )

    error_cases: list[tuple[Exception, str]] = [
        (pet.ActivePetExistsError(), "当前已有宠物出场或封印位已满。"),
        (pet.PetSealFullError(), "当前已有宠物出场或封印位已满。"),
        (
            tree.TreeNoCaretakerError(),
            "异界之树需要宠物照看才能操作，请先发送：照看异界之树",
        ),
        (pet.NoActivePetError(), "当前没有出场宠物。"),
        (OSError("db down"), tree_plugin._TREE_DB_ERROR),
    ]
    for error, expected in error_cases:

        async def failing_recall(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(tree_plugin.tree, "recall_caretaking", failing_recall)
        await _expect_reply(
            app,
            tree_plugin.recall_caretaking_matcher,
            group_event("召回照看宠物"),
            expected,
        )


async def test_plant_and_plant_all_commands(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import isekai_tree as tree_plugin

    calls: list[tuple[int, int, int]] = []
    planted = SimpleNamespace(slot_index=2)

    async def fake_plant(group_id: int, qq_id: int, index: int) -> object:
        calls.append((group_id, qq_id, index))
        return planted

    monkeypatch.setattr(tree_plugin.tree, "plant", fake_plant)
    for text, expected_index in (
        ("撒下精华 2", 2),
        ("撒下精华 #3", 3),
        ("撒下精华", 0),
        ("撒下精华 abc", 0),
    ):
        await _expect_reply(
            app,
            tree_plugin.plant_matcher,
            group_event(text),
            "已在 2 号结果位撒下异界精华，果实将在照看下成长。",
        )
        assert calls[-1] == (100, 10, expected_index)
    assert len(calls) == 4

    plant_errors: list[tuple[Exception, str]] = [
        (
            tree.TreeNoCaretakerError(),
            "异界之树需要宠物照看才能操作，请先发送：照看异界之树",
        ),
        (tree.TreeItemNotEnoughError(), "异界精华不足，请先在商店购买。"),
        (tree.TreeSlotNotEmptyError(), "这个结果位不是空的。"),
        (OSError("db down"), tree_plugin._TREE_DB_ERROR),
    ]
    for error, expected in plant_errors:

        async def failing_plant(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(tree_plugin.tree, "plant", failing_plant)
        await _expect_reply(
            app,
            tree_plugin.plant_matcher,
            group_event("撒下精华 1"),
            expected,
        )

    all_calls: list[tuple[int, int]] = []

    async def fake_plant_all(group_id: int, qq_id: int) -> tree.PlantAllResult:
        all_calls.append((group_id, qq_id))
        return tree.PlantAllResult(slots=(1, 3), amount=2)

    monkeypatch.setattr(tree_plugin.tree, "plant_all", fake_plant_all)
    await _expect_reply(
        app,
        tree_plugin.plant_all_matcher,
        group_event("一键撒下精华"),
        "已向 2 个空结果位撒下异界精华：1、3 号结果位，果实将在照看下成长。",
    )
    assert all_calls == [(100, 10)]

    async def empty_plant_all(_group_id: int, _qq_id: int) -> None:
        return None

    monkeypatch.setattr(tree_plugin.tree, "plant_all", empty_plant_all)
    await _expect_reply(
        app,
        tree_plugin.plant_all_matcher,
        group_event("一键撒下精华"),
        "当前没有空结果位可以撒下精华。",
    )

    async def no_slots_plant_all(_group_id: int, _qq_id: int) -> tree.PlantAllResult:
        return tree.PlantAllResult(slots=(), amount=0)

    monkeypatch.setattr(tree_plugin.tree, "plant_all", no_slots_plant_all)
    await _expect_reply(
        app,
        tree_plugin.plant_all_matcher,
        group_event("一键撒下精华"),
        "当前没有空结果位可以撒下精华。",
    )

    async def no_empty_slot_error(_group_id: int, _qq_id: int) -> None:
        raise tree.TreeNoEmptySlotError

    monkeypatch.setattr(tree_plugin.tree, "plant_all", no_empty_slot_error)
    await _expect_reply(
        app,
        tree_plugin.plant_all_matcher,
        group_event("一键撒下精华"),
        "当前没有空结果位可以撒下精华。",
    )

    async def plant_all_db_error(_group_id: int, _qq_id: int) -> None:
        raise OSError("db down")

    monkeypatch.setattr(tree_plugin.tree, "plant_all", plant_all_db_error)
    await _expect_reply(
        app,
        tree_plugin.plant_all_matcher,
        group_event("一键撒下精华"),
        tree_plugin._TREE_DB_ERROR,
    )


async def test_harvest_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import isekai_tree as tree_plugin

    calls: list[tuple[int, int, int]] = []

    async def fake_harvest(group_id: int, qq_id: int, index: int) -> tree.HarvestResult:
        calls.append((group_id, qq_id, index))
        return tree.HarvestResult(
            amount=3,
            pet_harvests_used=0,
            pet_harvests_remaining=1,
            pet_harvest_limit=1,
            total_harvests_used=1,
            total_harvests_remaining=4,
            total_harvest_limit=5,
            slots=(2,),
        )

    monkeypatch.setattr(tree_plugin.tree, "harvest", fake_harvest)
    await _expect_reply(
        app,
        tree_plugin.harvest_matcher,
        group_event("收获果实 2"),
        "收获成功：2 号结果位获得经验果实 x3，已放入道具。"
        "该宠物今日还可收获 1 次，今日总收获果实次数还剩 4 次。",
    )
    assert calls[-1] == (100, 10, 2)

    for text, expected_index in (
        ("收获果实", 0),
        ("收获果实 abc", 0),
        ("收获果实 #2", 2),
    ):
        await _expect_reply(
            app,
            tree_plugin.harvest_matcher,
            group_event(text),
            (
                "收获成功：2 号结果位获得经验果实 x3，已放入道具。"
                if expected_index > 0
                else "收获成功：共获得经验果实 x3，已放入道具。"
            )
            + "该宠物今日还可收获 1 次，今日总收获果实次数还剩 4 次。",
        )
        assert calls[-1] == (100, 10, expected_index)
    assert len(calls) == 4

    harvest_errors: list[tuple[Exception, str]] = [
        (tree.TreeSlotEmptyError(), "结果位是空的。"),
        (tree.TreeSlotNotMatureError(), "果实还没有成熟。"),
        (OSError("db down"), tree_plugin._TREE_DB_ERROR),
    ]
    for error, expected in harvest_errors:

        async def failing_harvest(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(tree_plugin.tree, "harvest", failing_harvest)
        await _expect_reply(
            app,
            tree_plugin.harvest_matcher,
            group_event("收获果实 1"),
            expected,
        )


async def test_steal_command(  # noqa: C901
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import isekai_tree as tree_plugin

    async def unexpected_steal(*_args: object) -> None:
        raise AssertionError("missing @ should not call service")

    monkeypatch.setattr(tree_plugin.tree, "steal", unexpected_steal)
    for event in (
        group_event("偷果"),
        group_event("偷果 2"),
        _group_event(Message([MessageSegment.text("偷果 "), MessageSegment.at("all")])),
    ):
        await _expect_reply(
            app,
            tree_plugin.steal_matcher,
            event,
            "请发送：偷果 @成员 [结果位序号]",
        )

    calls: list[tuple[int, int, int, int]] = []
    result = tree.StealResult(
        stolen=True,
        amount=1,
        remaining=2,
        attack_triggered=False,
        attack_damage=0,
        thief_hp_after=1000,
        caretaker_pet_name="幽冥",
        thief_pet_name="绵眠",
    )

    async def fake_steal(
        group_id: int, thief_qq_id: int, target_qq_id: int, index: int
    ) -> tree.StealResult:
        calls.append((group_id, thief_qq_id, target_qq_id, index))
        return result

    name_calls: list[tuple[int, int]] = []

    async def fake_name(_event: GroupMessageEvent, group_id: int, qq_id: int) -> str:
        name_calls.append((group_id, qq_id))
        return {10: "小偷", 200: "主人"}[qq_id]

    monkeypatch.setattr(tree_plugin.tree, "steal", fake_steal)
    monkeypatch.setattr(tree_plugin, "resolve_member_display_name", fake_name)

    await _expect_reply(
        app,
        tree_plugin.steal_matcher,
        group_event(_at_message("偷果 ", 200)),
        "小偷 偷走了 主人 的经验果实 x1。该结果位剩余 2 个。",
    )
    assert calls[-1] == (100, 10, 200, 1)
    assert name_calls == [(100, 10), (100, 200)]

    await _expect_reply(
        app,
        tree_plugin.steal_matcher,
        group_event(_at_message("偷果 ", 200, " 3")),
        "小偷 偷走了 主人 的经验果实 x1。该结果位剩余 2 个。",
    )
    assert calls[-1] == (100, 10, 200, 3)

    attack_result = tree.StealResult(
        stolen=True,
        amount=1,
        remaining=2,
        attack_triggered=True,
        attack_damage=336,
        thief_hp_after=664,
        caretaker_pet_name="幽冥",
        thief_pet_name="绵眠",
    )

    async def fake_attack_steal(*_args: object) -> tree.StealResult:
        return attack_result

    monkeypatch.setattr(tree_plugin.tree, "steal", fake_attack_steal)
    await _expect_reply(
        app,
        tree_plugin.steal_matcher,
        group_event(_at_message("偷果 ", 200, " 2")),
        "小偷 偷走了 主人 的经验果实 x1，但被幽冥发现，受到 336 点伤害。"
        "该结果位剩余 2 个。",
    )

    lethal_result = tree.StealResult(
        stolen=False,
        amount=0,
        remaining=3,
        attack_triggered=True,
        attack_damage=100,
        thief_hp_after=0,
        caretaker_pet_name="幽冥",
        thief_pet_name="绵眠",
    )

    async def fake_lethal_steal(*_args: object) -> tree.StealResult:
        return lethal_result

    monkeypatch.setattr(tree_plugin.tree, "steal", fake_lethal_steal)
    await _expect_reply(
        app,
        tree_plugin.steal_matcher,
        group_event(_at_message("偷果 ", 200)),
        "小偷 偷果时被 主人 的幽冥发现，受到 100 点伤害，偷果失败。",
    )

    async def no_caretaker(*_args: object) -> None:
        raise tree.TreeNoCaretakerError

    async def unexpected_name(
        *_args: object,
    ) -> str:
        raise AssertionError("no caretaker should not resolve names")

    monkeypatch.setattr(tree_plugin.tree, "steal", no_caretaker)
    monkeypatch.setattr(tree_plugin, "resolve_member_display_name", unexpected_name)
    await _expect_reply(
        app,
        tree_plugin.steal_matcher,
        group_event(_at_message("偷果 ", 200)),
        "对方异界之树当前没有照看宠物，不能偷果。",
    )

    steal_errors: list[tuple[Exception, str]] = [
        (
            tree.TreeAlreadyStolenError(),
            "你已经偷过这个结果位的果实了，等对方收获后再来。",
        ),
        (tree.TreeCannotStealSelfError(), "不能偷自己的异界之树果实。"),
        (pet.NoActivePetError(), "当前没有出场宠物。"),
        (pet.PetDefeatedError(), "当前出场宠物生命值为 0，不能偷果。"),
        (OSError("db down"), tree_plugin._TREE_DB_ERROR),
    ]
    for error, expected in steal_errors:

        async def failing_steal(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(tree_plugin.tree, "steal", failing_steal)
        await _expect_reply(
            app,
            tree_plugin.steal_matcher,
            group_event(_at_message("偷果 ", 200, " 1")),
            expected,
        )


def test_tree_plugin_metadata_and_matchers() -> None:
    from src.plugins import isekai_tree as tree_plugin

    usage = tree_plugin.__plugin_meta__.usage or ""
    for command in (
        "异界之树",
        "异界之树 @成员",
        "照看异界之树",
        "召回照看宠物",
        "撒下精华",
        "一键撒下精华",
        "收获果实",
        "偷果 @成员",
    ):
        assert command in usage
    assert tree_plugin.tree_matcher is not None
    assert tree_plugin.start_caretaking_matcher is not None
    assert tree_plugin.recall_caretaking_matcher is not None
    assert tree_plugin.plant_matcher is not None
    assert tree_plugin.plant_all_matcher is not None
    assert tree_plugin.harvest_matcher is not None
    assert tree_plugin.steal_matcher is not None
