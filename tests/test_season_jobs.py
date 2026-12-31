from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from isekai import season
from isekai.economy import TZ_SHANGHAI

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _now() -> datetime:
    return datetime(2026, 8, 3, 12, 0, tzinfo=SHANGHAI)


async def test_mark_season_reset_warning_sent_deduplicates() -> None:
    from src.plugins import season_jobs

    key = "test-season|2026-09-01T00:00:00Z"
    season_jobs._warning_sent.discard(key)
    assert season_jobs.mark_season_reset_warning_sent("  ") is False
    assert season_jobs.mark_season_reset_warning_sent(key) is True
    assert season_jobs.mark_season_reset_warning_sent(key) is False
    season_jobs._warning_sent.discard(key)


def test_unique_positive_group_ids_and_shanghai_helper() -> None:
    from src.plugins import season_jobs

    assert season_jobs._unique_positive_group_ids([100, 0, -1, 100, 200]) == [
        100,
        200,
    ]
    assert season_jobs._unique_positive_group_ids([]) == []

    naive = datetime(2026, 8, 3, 12, 0)  # noqa: DTZ001
    assert season_jobs._as_shanghai(naive).tzinfo == TZ_SHANGHAI
    utc = datetime(2026, 8, 3, 4, 0, tzinfo=ZoneInfo("UTC"))
    assert season_jobs._as_shanghai(utc).hour == 12
    assert season_jobs._as_shanghai(None).tzinfo == TZ_SHANGHAI


async def test_weekly_theme_rotation_job(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins import season_jobs

    season_obj = season.ActiveSeason("season_0", "异界远征 S1")
    notified: list[tuple[tuple[int, ...], str]] = []

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_groups(_season_id: str) -> tuple[int, ...]:
        return (100, 200)

    async def fake_notify(group_ids: list[int], message: str) -> None:
        notified.append((tuple(group_ids), message))

    monkeypatch.setattr(season_jobs, "get_active_season", fake_active)
    monkeypatch.setattr(season_jobs, "get_notification_group_ids", fake_groups)
    monkeypatch.setattr(season_jobs, "notify_group_ids", fake_notify)
    await season_jobs.run_weekly_theme_rotation_job(_now())
    assert len(notified) == 1
    assert notified[0][0] == (100, 200)
    assert "本周主题已轮换：" in notified[0][1]
    assert "本周轮到：裂刃周" in notified[0][1]

    notified.clear()

    async def no_season() -> None:
        return None

    monkeypatch.setattr(season_jobs, "get_active_season", no_season)
    await season_jobs.run_weekly_theme_rotation_job(_now())
    assert notified == []


async def test_reset_warning_job_window_and_dedup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import season_jobs

    now = _now()
    season_obj = season.ActiveSeason(
        "season_0",
        "异界远征 S1",
        ends_at=now + timedelta(minutes=5),
    )
    notified: list[tuple[tuple[int, ...], str]] = []

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_groups(_season_id: str) -> tuple[int, ...]:
        return (100,)

    async def fake_notify(group_ids: list[int], message: str) -> None:
        notified.append((tuple(group_ids), message))

    monkeypatch.setattr(season_jobs, "get_active_season", fake_active)
    monkeypatch.setattr(season_jobs, "get_notification_group_ids", fake_groups)
    monkeypatch.setattr(season_jobs, "notify_group_ids", fake_notify)
    monkeypatch.setattr(season_jobs, "_warning_sent", set())

    await season_jobs.run_season_reset_warning_job(now)
    assert len(notified) == 1
    assert notified[0][0] == (100,)
    assert notified[0][1].startswith("赛季将在 10 分钟后重置。")
    assert "下赛季主题：咒纹赛季" in notified[0][1]

    await season_jobs.run_season_reset_warning_job(now)
    assert len(notified) == 1

    outside = season.ActiveSeason(
        "season_0",
        "异界远征 S1",
        ends_at=now + timedelta(minutes=11),
    )

    async def fake_outside() -> season.ActiveSeason:
        return outside

    monkeypatch.setattr(season_jobs, "get_active_season", fake_outside)
    notified.clear()
    await season_jobs.run_season_reset_warning_job(now)
    assert notified == []

    ended = season.ActiveSeason(
        "season_0",
        "异界远征 S1",
        ends_at=now - timedelta(minutes=1),
    )

    async def fake_ended() -> season.ActiveSeason:
        return ended

    monkeypatch.setattr(season_jobs, "get_active_season", fake_ended)
    await season_jobs.run_season_reset_warning_job(now)
    assert notified == []


async def test_auto_reset_job_disabled_by_default_and_skips_not_due(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import season_jobs

    async def unexpected_active() -> season.ActiveSeason:
        raise AssertionError("disabled job should return before querying season")

    monkeypatch.setattr(season_jobs, "season_auto_reset_enabled", lambda: False)
    monkeypatch.setattr(season_jobs, "get_active_season", unexpected_active)
    await season_jobs.run_season_auto_reset_job(_now())

    notified: list[str] = []

    async def fake_active() -> season.ActiveSeason:
        return season.ActiveSeason(
            "season_0",
            "异界远征 S1",
            ends_at=_now() + timedelta(hours=1),
        )

    async def unexpected_reset(_now_arg: datetime | None = None) -> None:
        raise AssertionError("reset should not run before season end")

    async def fake_notify(_group_ids: list[int], message: str) -> None:
        notified.append(message)

    monkeypatch.setattr(season_jobs, "season_auto_reset_enabled", lambda: True)
    monkeypatch.setattr(season_jobs, "get_active_season", fake_active)
    monkeypatch.setattr(season_jobs, "reset_to_next_season", unexpected_reset)
    monkeypatch.setattr(season_jobs, "notify_group_ids", fake_notify)
    await season_jobs.run_season_auto_reset_job(_now())
    assert notified == []


async def test_auto_reset_job_runs_when_due(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins import season_jobs

    now = _now()
    ends_at = now - timedelta(minutes=1)
    season_obj = season.ActiveSeason("season_0", "异界远征 S1", ends_at=ends_at)
    previous = season.ActiveSeason("season_0", "异界远征 S1", ends_at=ends_at)
    current = season.ActiveSeason("season_1", "异界远征 S2", starts_at=now)
    result = season.ResetSeasonResult(
        previous_season=previous,
        current_season=current,
        reset_equipment_count=0,
        rewarded_player_count=1,
        season_reward_mail_count=1,
        expedition_mark_count=20,
        blessing_fire_count=1,
        breakthrough_rift_dust_count=100,
        breakthrough_experience_capsule_count=1,
        notification_group_ids=(100, 200),
    )
    notified: list[tuple[tuple[int, ...], str]] = []
    reset_calls: list[datetime | None] = []

    async def fake_active() -> season.ActiveSeason:
        return season_obj

    async def fake_reset(now_arg: datetime | None = None) -> season.ResetSeasonResult:
        reset_calls.append(now_arg)
        return result

    async def fake_notify(group_ids: list[int], message: str) -> None:
        notified.append((tuple(group_ids), message))

    monkeypatch.setattr(season_jobs, "season_auto_reset_enabled", lambda: True)
    monkeypatch.setattr(season_jobs, "get_active_season", fake_active)
    monkeypatch.setattr(season_jobs, "reset_to_next_season", fake_reset)
    monkeypatch.setattr(season_jobs, "notify_group_ids", fake_notify)

    await season_jobs.run_season_auto_reset_job(now)
    assert reset_calls == [now]
    assert len(notified) == 1
    assert notified[0][0] == (100, 200)
    assert notified[0][1].startswith("赛季重置完成，结算奖励已发送到邮箱。")
    assert "本赛季轮换到：咒纹赛季" in notified[0][1]


async def test_notify_group_ids_filters_and_continues_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import season_jobs

    class FakeBot:
        def __init__(self, fail_group: int | None = None) -> None:
            self.sent: list[tuple[int, str]] = []
            self.fail_group = fail_group

        async def send_group_msg(self, *, group_id: int, message: str) -> None:
            if group_id == self.fail_group:
                raise RuntimeError("send failed")
            self.sent.append((group_id, message))

    async def call_with_bot(
        bot: FakeBot | None, group_ids: list[int], message: str
    ) -> None:
        monkeypatch.setattr(season_jobs, "_group_message_bot", lambda: bot)
        await season_jobs.notify_group_ids(group_ids, message)

    bot = FakeBot(fail_group=100)
    await call_with_bot(bot, [100, 200, 200, 0, -5], "通知内容")
    assert bot.sent == [(200, "通知内容")]

    no_send_bot = FakeBot()
    await call_with_bot(no_send_bot, [100], "   ")
    await call_with_bot(no_send_bot, [0, -1], "通知内容")
    await call_with_bot(None, [100], "通知内容")
    assert no_send_bot.sent == []


async def test_job_entry_wrappers_swallow_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import season_jobs

    async def failing(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(season_jobs, "run_weekly_theme_rotation_job", failing)
    monkeypatch.setattr(season_jobs, "run_season_reset_warning_job", failing)
    monkeypatch.setattr(season_jobs, "run_season_auto_reset_job", failing)
    await season_jobs._weekly_theme_job_entry()
    await season_jobs._season_reset_warning_job_entry()
    await season_jobs._season_auto_reset_job_entry()


def test_register_season_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins import season_jobs

    calls: list[tuple[object, dict[str, object]]] = []

    def fake_add_job(func: object, **kwargs: object) -> None:
        calls.append((func, kwargs))

    fake_scheduler = SimpleNamespace(add_job=fake_add_job)
    monkeypatch.setattr(season_jobs, "scheduler", fake_scheduler)
    season_jobs.register_season_jobs()
    assert [call[1]["id"] for call in calls] == [
        season_jobs.JOB_ID_SEASON_RESET,
        season_jobs.JOB_ID_SEASON_RESET_WARNING,
        season_jobs.JOB_ID_WEEKLY_THEME_ROTATION,
    ]
    for _, kwargs in calls:
        assert kwargs["max_instances"] == 1
        assert kwargs["coalesce"] is True
        assert kwargs["replace_existing"] is True
    for _, kwargs in calls[:2]:
        assert "minute='*'" in str(kwargs["trigger"])
    weekly = calls[2][1]["trigger"]
    assert "mon" in str(weekly)
    assert "hour='0'" in str(weekly)
    assert "minute='0'" in str(weekly)
