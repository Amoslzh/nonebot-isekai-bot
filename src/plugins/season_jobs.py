from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from apscheduler.triggers.cron import CronTrigger
from nonebot import get_bots
from nonebot.adapters.onebot.v11 import Bot as OneBotV11Bot
from nonebot.log import logger
from nonebot_plugin_apscheduler import scheduler

from isekai.economy import TZ_SHANGHAI
from isekai.season import (
    format_season_reset_complete_notice,
    format_season_reset_warning_notice,
    format_weekly_theme_rotation_notice,
    get_active_season,
    season_end_at,
    season_reset_due_at,
    season_reset_warning_key,
    season_reset_warning_window_for_end,
)
from isekai.season_reset import get_notification_group_ids, reset_to_next_season
from isekai.settings import season_auto_reset_enabled

if TYPE_CHECKING:
    from collections.abc import Iterable

JOB_ID_SEASON_RESET = "isekai.season.reset"
JOB_ID_SEASON_RESET_WARNING = "isekai.season.reset_warning"
JOB_ID_WEEKLY_THEME_ROTATION = "isekai.season.weekly_theme_rotation"

_warning_sent: set[str] = set()


def _as_shanghai(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(TZ_SHANGHAI)
    if now.tzinfo is None:
        return now.replace(tzinfo=TZ_SHANGHAI)
    return now.astimezone(TZ_SHANGHAI)


def mark_season_reset_warning_sent(key: str) -> bool:
    cleaned = key.strip()
    if not cleaned or cleaned in _warning_sent:
        return False
    _warning_sent.add(cleaned)
    return True


def _unique_positive_group_ids(group_ids: Iterable[int]) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for group_id in group_ids:
        if group_id <= 0 or group_id in seen:
            continue
        seen.add(group_id)
        result.append(group_id)
    return result


def _group_message_bot() -> OneBotV11Bot | None:
    for bot in get_bots().values():
        if isinstance(bot, OneBotV11Bot):
            return bot
    return None


async def notify_group_ids(group_ids: Iterable[int], message: str) -> None:
    if not message.strip():
        return
    targets = _unique_positive_group_ids(group_ids)
    if not targets:
        return
    bot = _group_message_bot()
    if bot is None:
        logger.warning("群通知跳过：当前没有已连接的 OneBot V11 机器人")
        return
    for group_id in targets:
        try:
            await bot.send_group_msg(group_id=group_id, message=message)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"群 {group_id} 定时通知发送失败：{e}")


async def run_weekly_theme_rotation_job(now: datetime | None = None) -> None:
    current = _as_shanghai(now)
    season = await get_active_season()
    if season is None:
        return
    notice = format_weekly_theme_rotation_notice(current, season.id)
    if not notice:
        return
    group_ids = await get_notification_group_ids(season.id)
    await notify_group_ids(group_ids, notice)


async def run_season_reset_warning_job(now: datetime | None = None) -> None:
    current = _as_shanghai(now)
    season = await get_active_season()
    if season is None:
        return
    ends_at = season_end_at(season, current)
    if not season_reset_warning_window_for_end(current, ends_at):
        return
    group_ids = await get_notification_group_ids(season.id)
    if not mark_season_reset_warning_sent(season_reset_warning_key(season, ends_at)):
        return
    await notify_group_ids(
        group_ids, format_season_reset_warning_notice(season, current)
    )


async def run_season_auto_reset_job(now: datetime | None = None) -> None:
    if not season_auto_reset_enabled():
        return
    current = _as_shanghai(now)
    season = await get_active_season()
    if season is None:
        return
    if not season_reset_due_at(current, season_end_at(season, current)):
        return
    result = await reset_to_next_season(current)
    await notify_group_ids(
        result.notification_group_ids,
        format_season_reset_complete_notice(result, current),
    )


async def _weekly_theme_job_entry() -> None:
    try:
        await run_weekly_theme_rotation_job()
    except Exception as e:  # noqa: BLE001
        logger.opt(exception=True).warning(f"每周主题轮换通知任务失败：{e}")


async def _season_reset_warning_job_entry() -> None:
    try:
        await run_season_reset_warning_job()
    except Exception as e:  # noqa: BLE001
        logger.opt(exception=True).warning(f"赛季重置预警任务失败：{e}")


async def _season_auto_reset_job_entry() -> None:
    try:
        await run_season_auto_reset_job()
    except Exception as e:  # noqa: BLE001
        logger.opt(exception=True).warning(f"赛季自动重置任务失败：{e}")


def register_season_jobs() -> None:
    scheduler.add_job(
        _season_auto_reset_job_entry,
        trigger=CronTrigger(minute="*", timezone=TZ_SHANGHAI),
        id=JOB_ID_SEASON_RESET,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        _season_reset_warning_job_entry,
        trigger=CronTrigger(minute="*", timezone=TZ_SHANGHAI),
        id=JOB_ID_SEASON_RESET_WARNING,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        _weekly_theme_job_entry,
        trigger=CronTrigger(day_of_week="mon", hour=0, minute=0, timezone=TZ_SHANGHAI),
        id=JOB_ID_WEEKLY_THEME_ROTATION,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )


register_season_jobs()
