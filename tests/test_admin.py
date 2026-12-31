from collections.abc import Callable
from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    Event,
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)
from nonebot.matcher import Matcher
from nonebug import App

EventFactory = Callable[[str], GroupMessageEvent]


def _private_event(
    user_id: int = 10, text: str = "开启模块 ping"
) -> PrivateMessageEvent:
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


def _fake_plugin(
    plugin_id: str,
    *,
    name: str = "模块",
    plugin_type: str = "application",
    has_metadata: bool = True,
    matchers: list[object] | None = None,
) -> SimpleNamespace:
    metadata = SimpleNamespace(name=name, type=plugin_type) if has_metadata else None
    return SimpleNamespace(
        id_=plugin_id,
        metadata=metadata,
        matcher=[object()] if matchers is None else matchers,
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


async def test_set_module_enabled_subject_and_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    class FakeService:
        def __init__(self, *, result: bool) -> None:
            self.result = result
            self.calls: list[tuple[str, bool]] = []

        async def set_permission(
            self,
            subject: str,
            allow: bool,  # noqa: FBT001
        ) -> bool:
            self.calls.append((subject, allow))
            return self.result

    service = FakeService(result=True)
    monkeypatch.setattr(admin_plugin, "_plugin_service", lambda _plugin_id: service)
    await admin_plugin.set_module_enabled("ping", 100, enabled=False)
    assert service.calls == [("qq:g100", False)]

    denied = FakeService(result=False)
    monkeypatch.setattr(admin_plugin, "_plugin_service", lambda _plugin_id: denied)
    with pytest.raises(admin_plugin.ModuleSwitchError):
        await admin_plugin.set_module_enabled("ping", 100, enabled=True)

    monkeypatch.setattr(admin_plugin, "_plugin_service", lambda _plugin_id: None)
    with pytest.raises(admin_plugin.ModuleSwitchError):
        await admin_plugin.set_module_enabled("ping", 100, enabled=True)


def test_module_name_parsing_and_formatting() -> None:
    from src.plugins import admin as admin_plugin

    assert admin_plugin.normalize_module_name("  Ping ") == "ping"
    assert admin_plugin.parse_module_name("  ping  ") == "ping"
    assert admin_plugin.parse_module_name("(ping)") == "ping"
    assert admin_plugin.parse_module_name("（签到）") == "签到"
    assert admin_plugin.parse_module_name(" ( 商店 ) ") == "商店"
    assert admin_plugin.format_module_status(admin_plugin.ModuleInfo("ping", "")) == (
        "ping"
    )
    assert (
        admin_plugin.format_module_status(admin_plugin.ModuleInfo("ping", "ping"))
        == "ping"
    )
    assert (
        admin_plugin.format_module_status(admin_plugin.ModuleInfo("ping", "乒乓"))
        == "乒乓(ping)"
    )


def test_list_modules_filters_system_and_library_plugins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    plugins = [
        _fake_plugin("admin", name="管理员"),
        _fake_plugin("nonebot_plugin_apscheduler", name="定时任务"),
        _fake_plugin("gm", has_metadata=False),
        _fake_plugin("library", name="库", plugin_type="library"),
        _fake_plugin("nomatch", name="空", matchers=[]),
        _fake_plugin("shop", name="商店"),
        _fake_plugin("signin", name="签到"),
        _fake_plugin("z", name=""),
    ]
    monkeypatch.setattr(admin_plugin, "get_loaded_plugins", lambda: plugins)
    modules = admin_plugin.list_modules()
    assert modules == sorted(
        modules, key=lambda module: (module.name, module.plugin_id)
    )
    assert {module.plugin_id for module in modules} == {"shop", "signin", "z"}
    assert next(module for module in modules if module.plugin_id == "z").name == "z"
    assert admin_plugin.resolve_module("admin") == admin_plugin.ModuleInfo(
        "admin", "管理员"
    )
    assert admin_plugin.resolve_module("管理员") == admin_plugin.ModuleInfo(
        "admin", "管理员"
    )
    assert admin_plugin.resolve_module("SHOP") == admin_plugin.ModuleInfo(
        "shop", "商店"
    )
    assert admin_plugin.resolve_module("签到") == admin_plugin.ModuleInfo(
        "signin", "签到"
    )
    assert admin_plugin.resolve_module("unknown") is None
    assert admin_plugin.resolve_module("  ") is None


def test_admin_rules(
    group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)

    group = group_event("关闭模块 ping")
    private = _private_event(user_id=10)
    non_admin_private = _private_event(user_id=99)
    assert admin_plugin._admin_switch_rule(group) is True
    assert admin_plugin._admin_switch_rule(private) is True
    assert admin_plugin._admin_switch_rule(non_admin_private) is False
    assert admin_plugin._admin_private_rule(group) is False
    assert admin_plugin._admin_private_rule(private) is True
    assert admin_plugin._admin_private_rule(non_admin_private) is False

    other_group = group.model_copy(update={"group_id": 200})
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", lambda: frozenset({100}))
    assert admin_plugin._admin_switch_rule(group) is True
    assert admin_plugin._admin_switch_rule(other_group) is False
    assert admin_plugin._admin_switch_rule(private) is True
    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({99}))
    assert admin_plugin._admin_switch_rule(group) is False
    assert admin_plugin._admin_private_rule(private) is False


async def test_disable_all_and_enable_all_modules(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)
    monkeypatch.setattr(
        admin_plugin,
        "list_modules",
        lambda: [
            admin_plugin.ModuleInfo("ping", "Ping"),
            admin_plugin.ModuleInfo("shop", "商店"),
        ],
    )
    calls: list[tuple[str, int, bool]] = []

    async def fake_set(plugin_id: str, group_id: int, *, enabled: bool) -> None:
        calls.append((plugin_id, group_id, enabled))

    monkeypatch.setattr(admin_plugin, "set_module_enabled", fake_set)
    await _expect_reply(
        app,
        admin_plugin.disable_all_matcher,
        group_event("关闭全部模块"),
        "已关闭本群全部可关闭模块，共 2 个。管理员模块保持开启。",
    )
    assert calls == [("ping", 100, False), ("shop", 100, False)]
    calls.clear()
    await _expect_reply(
        app,
        admin_plugin.enable_all_matcher,
        group_event("开启全部模块"),
        "已开启本群全部模块，共 2 个。",
    )
    assert calls == [("ping", 100, True), ("shop", 100, True)]
    await _expect_reply(
        app,
        admin_plugin.disable_all_matcher,
        _private_event(text="关闭全部模块"),
        admin_plugin._GROUP_CONTEXT_MESSAGE,
    )


async def test_bulk_switch_failure(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)
    monkeypatch.setattr(
        admin_plugin,
        "list_modules",
        lambda: [admin_plugin.ModuleInfo("ping", "Ping")],
    )

    async def failing_set(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("access control down")

    monkeypatch.setattr(admin_plugin, "set_module_enabled", failing_set)
    await _expect_reply(
        app,
        admin_plugin.enable_all_matcher,
        group_event("开启全部模块"),
        admin_plugin._SWITCH_FAILED_MESSAGE,
    )


async def test_enable_disable_module_commands(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)
    monkeypatch.setattr(
        admin_plugin,
        "list_modules",
        lambda: [admin_plugin.ModuleInfo("ping", "Ping")],
    )
    calls: list[tuple[str, int, bool]] = []

    async def fake_set(plugin_id: str, group_id: int, *, enabled: bool) -> None:
        calls.append((plugin_id, group_id, enabled))

    monkeypatch.setattr(admin_plugin, "set_module_enabled", fake_set)

    await _expect_reply(
        app,
        admin_plugin.disable_module_matcher,
        group_event("关闭模块"),
        admin_plugin._SWITCH_USAGE_MESSAGE,
    )
    await _expect_reply(
        app,
        admin_plugin.disable_module_matcher,
        group_event("关闭模块 (PING)"),
        "已关闭本群模块：Ping(ping)。",
    )
    assert calls == [("ping", 100, False)]
    calls.clear()
    await _expect_reply(
        app,
        admin_plugin.enable_module_matcher,
        group_event("开启模块 ping"),
        "已开启本群模块：Ping(ping)。",
    )
    assert calls == [("ping", 100, True)]
    await _expect_reply(
        app,
        admin_plugin.disable_module_matcher,
        group_event("关闭模块 不存在"),
        "没有找到模块：不存在。",
    )
    await _expect_reply(
        app,
        admin_plugin.disable_module_matcher,
        _private_event(text="关闭模块 ping"),
        admin_plugin._GROUP_CONTEXT_MESSAGE,
    )


async def test_admin_module_cannot_be_disabled(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)
    monkeypatch.setattr(admin_plugin, "list_modules", list)

    async def unexpected_set(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("admin module must not be switched")

    monkeypatch.setattr(admin_plugin, "set_module_enabled", unexpected_set)
    await _expect_reply(
        app,
        admin_plugin.disable_module_matcher,
        group_event("关闭模块 管理员"),
        "管理员模块不能关闭。",
    )
    await _expect_reply(
        app,
        admin_plugin.enable_module_matcher,
        group_event("开启模块 admin"),
        "已开启本群模块：管理员(admin)。",
    )


async def test_single_switch_failure_message(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)
    monkeypatch.setattr(
        admin_plugin,
        "list_modules",
        lambda: [admin_plugin.ModuleInfo("ping", "Ping")],
    )

    async def failing_set(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(admin_plugin, "set_module_enabled", failing_set)
    await _expect_reply(
        app,
        admin_plugin.disable_module_matcher,
        group_event("关闭模块 ping"),
        admin_plugin._SWITCH_FAILED_MESSAGE,
    )


async def test_placeholder_commands(
    app: App,
    group_event: EventFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import admin as admin_plugin

    monkeypatch.setattr(admin_plugin, "admin_user_ids", lambda: frozenset({10}))
    monkeypatch.setattr(admin_plugin, "allowed_group_ids", frozenset)
    await _expect_reply(
        app,
        admin_plugin.reset_monsters_matcher,
        group_event("重置怪物"),
        "怪物数量重置暂不可用。",
    )
    await _expect_reply(
        app,
        admin_plugin.reset_action_power_matcher,
        _private_event(text="重置行动力"),
        "秘境行动力重置暂不可用。",
    )
