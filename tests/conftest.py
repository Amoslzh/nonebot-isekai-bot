from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from nonebug import NONEBOT_INIT_KWARGS, NONEBOT_START_LIFESPAN

if TYPE_CHECKING:
    from collections.abc import Callable

    from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message


def pytest_configure(config: pytest.Config) -> None:
    config.stash[NONEBOT_INIT_KWARGS] = {"driver": "~none", "command_start": {""}}
    config.stash[NONEBOT_START_LIFESPAN] = False


@pytest.fixture(scope="session", autouse=True)
def load_plugins(nonebug_init: None) -> None:  # noqa: ARG001
    import nonebot

    nonebot.load_plugins("src/plugins")


@pytest.fixture
def group_event() -> Callable[[str | Message], GroupMessageEvent]:
    from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message

    def make(text: str | Message) -> GroupMessageEvent:
        message = Message(text) if isinstance(text, str) else text
        raw_message = text if isinstance(text, str) else message.extract_plain_text()
        return GroupMessageEvent(
            time=1000000,
            self_id=1,
            post_type="message",
            sub_type="normal",
            user_id=10,
            group_id=100,
            message_type="group",
            message_id=1,
            message=message,
            raw_message=raw_message,
            font=1,
            sender={"user_id": 10, "nickname": "tester"},
        )

    return make
