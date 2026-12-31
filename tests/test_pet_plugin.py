from collections.abc import Callable
from datetime import datetime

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

from isekai import pet
from isekai.economy import TZ_SHANGHAI

EventFactory = Callable[[str | Message], GroupMessageEvent]


def _user_pet(
    key: str,
    *,
    xp: int = 0,
    current_hp: int = 80,
    rarity: str = "C",
    pet_id: int = 1,
) -> pet.UserPet:
    now = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    return pet.UserPet(
        id=pet_id,
        group_id=100,
        qq_id=10,
        pet_key=key,
        rarity=rarity,
        xp=xp,
        current_hp=current_hp,
        active=True,
        caretaking=False,
        exiled=False,
        exiled_at=None,
        created_at=now,
        updated_at=now,
    )


def _view(
    key: str,
    *,
    xp: int = 0,
    current_hp: int = 80,
    rarity: str = "C",
    pet_id: int = 1,
) -> pet.PetView:
    return pet.view_from_pet(
        _user_pet(
            key,
            xp=xp,
            current_hp=current_hp,
            rarity=rarity,
            pet_id=pet_id,
        )
    )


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


async def _expect_no_reply(
    app: App,
    matcher: Matcher,
    event: Event,
) -> None:
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        ctx.receive_event(bot, event)


async def test_my_pet_empty_image_and_fallback(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    async def no_pet(_group_id: int, _qq_id: int) -> None:
        return None

    monkeypatch.setattr(pet_plugin.pet, "active_pet", no_pet)
    await _expect_reply(
        app,
        pet_plugin.my_pet_matcher,
        group_event("我的宠物"),
        pet.MY_PET_EMPTY_TEXT,
    )

    view = _view("riftblade_ghost", xp=250, current_hp=300)
    calls: list[tuple[int, int]] = []

    async def has_pet(group_id: int, qq_id: int) -> pet.PetView:
        calls.append((group_id, qq_id))
        return view

    monkeypatch.setattr(pet_plugin.pet, "active_pet", has_pet)
    monkeypatch.setattr(
        pet_plugin.pet, "active_pet_image_bytes", lambda _view: b"pet-image"
    )
    text = pet.format_active_pet(view)
    await _expect_reply(
        app,
        pet_plugin.my_pet_matcher,
        group_event("我的宠物"),
        Message(
            [
                MessageSegment.image(b"pet-image"),
                MessageSegment.text("\n" + text),
            ]
        ),
    )
    assert calls == [(100, 10)]

    monkeypatch.setattr(pet_plugin.pet, "active_pet_image_bytes", lambda _view: None)
    await _expect_reply(
        app,
        pet_plugin.my_pet_matcher,
        group_event("我的宠物"),
        text,
    )


async def test_my_pet_errors(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    async def pet_error(_group_id: int, _qq_id: int) -> None:
        raise pet.PetUnavailableError

    monkeypatch.setattr(pet_plugin.pet, "active_pet", pet_error)
    await _expect_reply(
        app,
        pet_plugin.my_pet_matcher,
        group_event("我的宠物"),
        "宠物系统暂不可用",
    )

    async def db_error(_group_id: int, _qq_id: int) -> None:
        raise OSError("db down")

    monkeypatch.setattr(pet_plugin.pet, "active_pet", db_error)
    await _expect_reply(
        app,
        pet_plugin.my_pet_matcher,
        group_event("我的宠物"),
        pet_plugin._PET_DB_ERROR,
    )


async def test_pet_codex_and_skill_codex(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    pages: list[int] = []

    def fake_render_page(page: int = 1) -> bytes:
        pages.append(page)
        return f"pet-codex-{page}".encode()

    monkeypatch.setattr(pet_plugin.pet_codex, "render_pet_codex_page", fake_render_page)
    cases = [
        ("宠物图鉴", 1),
        ("宠物图鉴 2", 2),
        ("宠物图鉴 99", 99),
        ("宠物图鉴 0", 1),
        ("宠物图鉴 abc", 1),
        ("宠物图鉴 -3", 1),
    ]
    for text, expected_page in cases:
        await _expect_reply(
            app,
            pet_plugin.pet_codex_matcher,
            group_event(text),
            Message(MessageSegment.image(f"pet-codex-{expected_page}".encode())),
        )
    assert pages == [expected for _, expected in cases]

    def failing_page(_page: int = 1) -> bytes:
        raise RuntimeError("render failed")

    monkeypatch.setattr(pet_plugin.pet_codex, "render_pet_codex_page", failing_page)
    await _expect_reply(
        app,
        pet_plugin.pet_codex_matcher,
        group_event("宠物图鉴"),
        "宠物图鉴生成失败，请稍后再试。",
    )

    monkeypatch.setattr(
        pet_plugin.pet_codex,
        "render_skill_codex",
        lambda: b"skill-codex-png",
    )
    await _expect_reply(
        app,
        pet_plugin.skill_codex_matcher,
        group_event("技能图鉴"),
        Message(MessageSegment.image(b"skill-codex-png")),
    )

    def failing_skill_codex() -> bytes:
        raise RuntimeError("render failed")

    monkeypatch.setattr(pet_plugin.pet_codex, "render_skill_codex", failing_skill_codex)
    await _expect_reply(
        app,
        pet_plugin.skill_codex_matcher,
        group_event("技能图鉴"),
        "技能图鉴生成失败，请稍后再试。",
    )


async def test_my_seals(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    sealed = [_view("riftblade_ghost"), _view("hexspirit_sheep", pet_id=2)]
    calls: list[tuple[int, int]] = []

    async def fake_sealed(group_id: int, qq_id: int) -> list[pet.PetView]:
        calls.append((group_id, qq_id))
        return sealed

    async def fake_capacity(_group_id: int, _qq_id: int) -> int:
        return 5

    monkeypatch.setattr(pet_plugin.pet, "sealed_pets", fake_sealed)
    monkeypatch.setattr(pet_plugin.pet, "seal_capacity", fake_capacity)
    await _expect_reply(
        app,
        pet_plugin.my_seals_matcher,
        group_event("我的封印"),
        pet.format_my_seals(sealed, 5),
    )
    assert calls == [(100, 10)]

    async def empty_sealed(_group_id: int, _qq_id: int) -> list[pet.PetView]:
        return []

    async def default_capacity(_group_id: int, _qq_id: int) -> int:
        return 3

    monkeypatch.setattr(pet_plugin.pet, "sealed_pets", empty_sealed)
    monkeypatch.setattr(pet_plugin.pet, "seal_capacity", default_capacity)
    await _expect_reply(
        app,
        pet_plugin.my_seals_matcher,
        group_event("我的封印"),
        "封印中没有宠物。\n当前封印位：0/3。",
    )

    async def failing_sealed(_group_id: int, _qq_id: int) -> list[pet.PetView]:
        raise OSError("db down")

    monkeypatch.setattr(pet_plugin.pet, "sealed_pets", failing_sealed)
    await _expect_reply(
        app,
        pet_plugin.my_seals_matcher,
        group_event("我的封印"),
        pet_plugin._PET_DB_ERROR,
    )


async def test_summon_seal_and_exile(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    usage_calls: list[object] = []

    async def unexpected_activate(*args: object) -> pet.PetView:
        usage_calls.append(args)
        raise AssertionError("usage error should not call service")

    monkeypatch.setattr(pet_plugin.pet, "activate_sealed_pet", unexpected_activate)
    for text in ("召唤宠物", "召唤宠物 0", "召唤宠物 abc", "召唤宠物 -1"):
        await _expect_reply(
            app,
            pet_plugin.summon_pet_matcher,
            group_event(text),
            "请发送：召唤宠物 [封印序号]",
        )
    assert usage_calls == []

    calls: list[tuple[int, int, int]] = []
    summoned = _view("riftblade_ghost", xp=200, current_hp=500)

    async def fake_activate(group_id: int, qq_id: int, index: int) -> pet.PetView:
        calls.append((group_id, qq_id, index))
        return summoned

    monkeypatch.setattr(pet_plugin.pet, "activate_sealed_pet", fake_activate)
    await _expect_reply(
        app,
        pet_plugin.summon_pet_matcher,
        group_event("召唤宠物 2"),
        "断魂 已出场。",
    )
    assert calls == [(100, 10, 2)]

    async def summon_error(*_args: object) -> None:
        raise pet.InvalidSealIndexError

    monkeypatch.setattr(pet_plugin.pet, "activate_sealed_pet", summon_error)
    await _expect_reply(
        app,
        pet_plugin.summon_pet_matcher,
        group_event("召唤宠物 2"),
        "没有这个封印序号。",
    )

    async def summon_db_error(*_args: object) -> None:
        raise OSError("db down")

    monkeypatch.setattr(pet_plugin.pet, "activate_sealed_pet", summon_db_error)
    await _expect_reply(
        app,
        pet_plugin.summon_pet_matcher,
        group_event("召唤宠物 2"),
        pet_plugin._PET_DB_ERROR,
    )

    seal_calls: list[tuple[int, int]] = []

    async def fake_seal(group_id: int, qq_id: int) -> pet.PetView:
        seal_calls.append((group_id, qq_id))
        return _view("riftblade_ghost")

    monkeypatch.setattr(pet_plugin.pet, "seal_active_pet", fake_seal)
    await _expect_reply(
        app,
        pet_plugin.seal_pet_matcher,
        group_event("封印宠物"),
        "已封印 雾影。",
    )
    assert seal_calls == [(100, 10)]

    async def seal_error(*_args: object) -> None:
        raise pet.NoActivePetError

    monkeypatch.setattr(pet_plugin.pet, "seal_active_pet", seal_error)
    await _expect_reply(
        app,
        pet_plugin.seal_pet_matcher,
        group_event("封印宠物"),
        "当前没有出场宠物。",
    )

    exile_calls: list[tuple[int, int]] = []

    async def fake_exile(group_id: int, qq_id: int) -> pet.PetView:
        exile_calls.append((group_id, qq_id))
        return _view("hexspirit_sheep", current_hp=75)

    monkeypatch.setattr(pet_plugin.pet, "exile_active_pet", fake_exile)
    await _expect_reply(
        app,
        pet_plugin.exile_pet_matcher,
        group_event("放逐宠物"),
        "已将 绵眠 放逐到放逐之地。",
    )
    assert exile_calls == [(100, 10)]

    async def exile_error(*_args: object) -> None:
        raise pet.NoActivePetError

    monkeypatch.setattr(pet_plugin.pet, "exile_active_pet", exile_error)
    await _expect_reply(
        app,
        pet_plugin.exile_pet_matcher,
        group_event("放逐宠物"),
        "当前没有出场宠物。",
    )


async def test_exile_land_and_adopt(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    exiled = [_view("riftblade_ghost", xp=399, current_hp=50)]

    async def fake_exiled(_group_id: int) -> list[pet.PetView]:
        return exiled

    monkeypatch.setattr(pet_plugin.pet, "exiled_pets", fake_exiled)
    await _expect_reply(
        app,
        pet_plugin.exile_land_matcher,
        group_event("放逐之地"),
        pet.format_exile_land(exiled),
    )

    async def empty_exiled(_group_id: int) -> list[pet.PetView]:
        return []

    monkeypatch.setattr(pet_plugin.pet, "exiled_pets", empty_exiled)
    await _expect_reply(
        app,
        pet_plugin.exile_land_matcher,
        group_event("放逐之地"),
        "放逐之地暂时没有宠物。",
    )

    async def failing_exiled(_group_id: int) -> list[pet.PetView]:
        raise OSError("db down")

    monkeypatch.setattr(pet_plugin.pet, "exiled_pets", failing_exiled)
    await _expect_reply(
        app,
        pet_plugin.exile_land_matcher,
        group_event("放逐之地"),
        pet_plugin._PET_DB_ERROR,
    )

    for text in ("收养宠物", "收养宠物 0", "收养宠物 abc", "收养宠物 -1"):
        await _expect_reply(
            app,
            pet_plugin.adopt_pet_matcher,
            group_event(text),
            "请发送：收养宠物 [放逐之地序号]",
        )

    calls: list[tuple[int, int, int]] = []
    adopted = _view("riftblade_ghost", xp=240, current_hp=50)

    async def fake_adopt(group_id: int, qq_id: int, index: int) -> pet.PetView:
        calls.append((group_id, qq_id, index))
        return adopted

    monkeypatch.setattr(pet_plugin.pet, "adopt_exiled_pet", fake_adopt)
    await _expect_reply(
        app,
        pet_plugin.adopt_pet_matcher,
        group_event("收养宠物 2"),
        "已收养 断魂，经验损失40%，当前经验240。",
    )
    assert calls == [(100, 10, 2)]

    async def adopt_not_found(*_args: object) -> None:
        raise pet.PetNotFoundError

    monkeypatch.setattr(pet_plugin.pet, "adopt_exiled_pet", adopt_not_found)
    await _expect_reply(
        app,
        pet_plugin.adopt_pet_matcher,
        group_event("收养宠物 2"),
        "没有这个放逐之地序号。",
    )

    async def adopt_seal_full(*_args: object) -> None:
        raise pet.PetSealFullError

    monkeypatch.setattr(pet_plugin.pet, "adopt_exiled_pet", adopt_seal_full)
    await _expect_reply(
        app,
        pet_plugin.adopt_pet_matcher,
        group_event("收养宠物 2"),
        "封印位已满，可以使用封印胶囊增加封印位。",
    )

    async def adopt_db_error(*_args: object) -> None:
        raise OSError("db down")

    monkeypatch.setattr(pet_plugin.pet, "adopt_exiled_pet", adopt_db_error)
    await _expect_reply(
        app,
        pet_plugin.adopt_pet_matcher,
        group_event("收养宠物 2"),
        pet_plugin._PET_DB_ERROR,
    )


async def test_dynamic_skill_matchers(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import pet as pet_plugin

    expected_commands = [
        "低语诅咒",
        "千鸟",
        "多重影分身",
        "投石",
        "断魂击",
        "螺旋丸",
        "豪火球之术",
    ]
    assert list(pet_plugin.skill_matchers) == expected_commands
    assert len(pet_plugin.skill_matchers) == 7

    calls: list[tuple[int, int, str]] = []

    async def fake_use_skill(group_id: int, qq_id: int, command: str) -> None:
        calls.append((group_id, qq_id, command))

    monkeypatch.setattr(pet_plugin.pet, "use_skill", fake_use_skill)
    for command in expected_commands:
        await _expect_reply(
            app,
            pet_plugin.skill_matchers[command],
            group_event(command),
            pet.NO_ACTIVE_BATTLE_TEXT,
        )
    assert calls == [(100, 10, command) for command in expected_commands]

    error_cases: list[tuple[Exception, str]] = [
        (pet.SkillLockedError(), "你现在无法使出该技能。"),
        (pet.SkillNotFoundError(), "当前出场的宠物不会该技能。"),
        (pet.NoActivePetError(), "当前没有出场宠物。"),
        (OSError("db down"), pet_plugin._PET_DB_ERROR),
    ]
    matcher = pet_plugin.skill_matchers["断魂击"]
    for error, expected in error_cases:

        async def failing_use_skill(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(pet_plugin.pet, "use_skill", failing_use_skill)
        await _expect_reply(app, matcher, group_event("断魂击"), expected)


async def test_gm_get_test_pet(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import gm as gm_plugin

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: False)

    async def unexpected_add(*_args: object) -> None:
        raise AssertionError("non-admin should not reach service")

    monkeypatch.setattr(gm_plugin.pet, "add_test_pet", unexpected_add)
    await _expect_no_reply(
        app,
        gm_plugin.test_pet_matcher,
        group_event("GM获取测试宠物"),
    )

    monkeypatch.setattr(gm_plugin, "is_admin", lambda _event: True)
    await _expect_reply(
        app,
        gm_plugin.test_pet_matcher,
        _private_event("GM获取测试宠物"),
        gm_plugin._TEST_PET_GROUP_ONLY,
    )

    calls: list[tuple[int, int]] = []
    test_view = pet.view_from_pet(
        _user_pet(
            pet.GM_TEST_PET_KEY,
            xp=0,
            current_hp=10000,
            rarity="S",
        )
    )

    async def fake_add(group_id: int, qq_id: int) -> pet.PetView:
        calls.append((group_id, qq_id))
        return test_view

    monkeypatch.setattr(gm_plugin.pet, "add_test_pet", fake_add)
    await _expect_reply(
        app,
        gm_plugin.test_pet_matcher,
        group_event("GM获取测试宠物"),
        "GM获取测试宠物成功：GM测试宠物，生命10000/10000，普通攻击50000。",
    )
    assert calls == [(100, 10)]

    error_cases: list[tuple[Exception, str]] = [
        (pet.ActivePetExistsError(), gm_plugin._TEST_PET_ACTIVE),
        (pet.PetUnavailableError(), gm_plugin._TEST_PET_UNAVAILABLE),
        (RuntimeError("boom"), gm_plugin._TEST_PET_FAILED),
    ]
    for error, expected in error_cases:

        async def failing_add(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(gm_plugin.pet, "add_test_pet", failing_add)
        await _expect_reply(
            app,
            gm_plugin.test_pet_matcher,
            group_event("GM获取测试宠物"),
            expected,
        )


async def test_awakening_codex_and_my_awakenings_blessings(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from isekai import pet_progression
    from src.plugins import pet as pet_plugin

    monkeypatch.setattr(
        pet_plugin.pet_codex,
        "render_awakening_codex",
        lambda: b"awakening-codex-png",
    )
    await _expect_reply(
        app,
        pet_plugin.awakening_codex_matcher,
        group_event("觉醒图鉴"),
        Message(MessageSegment.image(b"awakening-codex-png")),
    )

    def failing_awakening_codex() -> bytes:
        raise RuntimeError("render failed")

    monkeypatch.setattr(
        pet_plugin.pet_codex,
        "render_awakening_codex",
        failing_awakening_codex,
    )
    await _expect_reply(
        app,
        pet_plugin.awakening_codex_matcher,
        group_event("觉醒图鉴"),
        "觉醒图鉴生成失败，请稍后再试。",
    )

    awakening_calls: list[tuple[int, int]] = []

    async def empty_awakenings(_group_id: int, _qq_id: int) -> list[object]:
        return []

    monkeypatch.setattr(pet_plugin.pet_progression, "get_awakenings", empty_awakenings)
    await _expect_reply(
        app,
        pet_plugin.my_awakening_matcher,
        group_event("我的觉醒"),
        "当前没有已觉醒宠物技能。\n"
        "满级宠物使用觉醒之石后，可以获得觉醒技每日使用次数。",
    )

    definition = pet_progression.awakening_definition_for_pet("hexspirit_sheep")
    assert definition is not None
    views = [
        pet_progression.AwakeningView(definition, count=2, used=1),
    ]

    async def has_awakenings(
        group_id: int, qq_id: int
    ) -> list[pet_progression.AwakeningView]:
        awakening_calls.append((group_id, qq_id))
        return views

    monkeypatch.setattr(pet_plugin.pet_progression, "get_awakenings", has_awakenings)
    await _expect_reply(
        app,
        pet_plugin.my_awakening_matcher,
        group_event("我的觉醒"),
        pet_progression.format_my_awakenings(views),
    )
    assert awakening_calls == [(100, 10)]

    for error, expected in (
        (pet.AwakeningNotFoundError(), "你还没有觉醒这个宠物技能。"),
        (pet.PetDefeatedError(), pet.PET_DEFEATED_OUT_OF_BATTLE_HINT),
        (OSError("db down"), pet_plugin._PET_DB_ERROR),
    ):

        async def failing_awakenings(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(
            pet_plugin.pet_progression, "get_awakenings", failing_awakenings
        )
        await _expect_reply(
            app,
            pet_plugin.my_awakening_matcher,
            group_event("我的觉醒"),
            expected,
        )

    blessing_calls: list[tuple[int, int]] = []
    counts = {"裂刃": 15, "咒纹": 0, "磐守": 100}

    async def has_blessings(group_id: int, qq_id: int) -> dict[str, int]:
        blessing_calls.append((group_id, qq_id))
        return counts

    monkeypatch.setattr(
        pet_plugin.pet_progression, "get_blessing_counts", has_blessings
    )
    expected_blessings = pet_progression.format_my_blessings(counts)
    assert "我的祝福：" in expected_blessings
    await _expect_reply(
        app,
        pet_plugin.my_blessing_matcher,
        group_event("我的祝福"),
        expected_blessings,
    )
    assert blessing_calls == [(100, 10)]

    for error, expected in (
        (pet.NoActivePetError(), "当前没有出场宠物。"),
        (pet.PetUnavailableError(), "宠物系统暂不可用"),
        (OSError("db down"), pet_plugin._PET_DB_ERROR),
    ):

        async def failing_blessings(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(
            pet_plugin.pet_progression, "get_blessing_counts", failing_blessings
        )
        await _expect_reply(
            app,
            pet_plugin.my_blessing_matcher,
            group_event("我的祝福"),
            expected,
        )


async def test_awakening_skill_matchers(app: App, group_event: EventFactory) -> None:
    from isekai import pet_progression
    from src.plugins import pet as pet_plugin

    expected_commands = pet_progression.awakening_skill_commands()
    assert expected_commands == sorted(expected_commands)
    assert set(expected_commands) == {
        "幽冥爆斩",
        "灾厄降临",
        "钢岩束缚",
        "麒麟",
        "螺旋丸手里剑",
        "神威",
    }
    assert list(pet_plugin.awakening_skill_matchers) == expected_commands
    assert not set(pet_plugin.awakening_skill_matchers) & set(pet_plugin.skill_matchers)
    for command in expected_commands:
        await _expect_reply(
            app,
            pet_plugin.awakening_skill_matchers[command],
            group_event(command),
            pet.NO_ACTIVE_BATTLE_TEXT,
        )

    usage = pet_plugin.__plugin_meta__.usage or ""
    for command in expected_commands:
        assert command in usage
    assert "觉醒图鉴" in usage
    assert "我的觉醒" in usage
    assert "我的祝福" in usage
    assert "移形换影" in usage


async def test_shadow_shift_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from isekai import pet_items, pet_progression
    from isekai.economy import ItemNotFoundError, ShopError
    from src.plugins import pet as pet_plugin

    usage_calls: list[tuple[object, ...]] = []

    async def unexpected_use_item(*args: object) -> object:
        usage_calls.append(args)
        raise AssertionError("invalid args should not call use_item")

    monkeypatch.setattr(pet_plugin, "use_item", unexpected_use_item)
    for text in (
        "移形换影",
        "移形换影 abc",
        "移形换影 0",
        "移形换影 1 0",
        "移形换影 abc 1",
        "移形换影 1 abc",
        "移形换影 1 2 3",
    ):
        await _expect_reply(
            app,
            pet_plugin.shadow_shift_matcher,
            group_event(text),
            pet_progression.SHADOW_SHIFT_USAGE_PROMPT,
        )
    assert usage_calls == []

    calls: list[tuple[object, ...]] = []
    message = "移形换影发动，已封印当前出场宠物，并召唤封印序号 3 的宠物出场。"

    async def fake_use_item(*args: object) -> SimpleNamespace:
        calls.append(args)
        return SimpleNamespace(message=message)

    monkeypatch.setattr(pet_plugin, "use_item", fake_use_item)
    await _expect_reply(
        app,
        pet_plugin.shadow_shift_matcher,
        group_event("移形换影03"),
        message,
    )
    assert calls[-1] == (
        10,
        100,
        pet_items.SHADOW_SHIFT_GOODS_UUID,
        1,
        "3",
    )
    await _expect_reply(
        app,
        pet_plugin.shadow_shift_matcher,
        group_event("移形换影 01 02"),
        message,
    )
    assert calls[-1] == (
        10,
        100,
        pet_items.SHADOW_SHIFT_GOODS_UUID,
        1,
        "1 2",
    )
    assert len(calls) == 2

    error_cases: list[tuple[Exception, str]] = [
        (ItemNotFoundError(), "移形换影不足。"),
        (
            pet.UseConditionNotMetError(pet_progression.SHADOW_SHIFT_USE_HINT),
            pet_progression.SHADOW_SHIFT_USAGE_PROMPT,
        ),
        (pet.InvalidPresetNameError(), str(pet.InvalidPresetNameError())),
        (pet.PresetNotFoundError(), str(pet.PresetNotFoundError())),
        (pet.PresetUnavailableError(), str(pet.PresetUnavailableError())),
        (pet.NoActivePetError(), "当前没有出场宠物。"),
        (pet.PetDefeatedError(), pet.PET_DEFEATED_OUT_OF_BATTLE_HINT),
        (ShopError("该道具已停用"), "该道具已停用"),
        (OSError("db down"), pet_plugin._PET_DB_ERROR),
    ]
    for error, expected in error_cases:

        async def failing_use_item(*_args: object, _error: Exception = error) -> None:
            raise _error

        monkeypatch.setattr(pet_plugin, "use_item", failing_use_item)
        await _expect_reply(
            app,
            pet_plugin.shadow_shift_matcher,
            group_event("移形换影 4 2"),
            expected,
        )
