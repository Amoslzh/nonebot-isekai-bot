from __future__ import annotations

from apscheduler.triggers.cron import CronTrigger
from nonebot.log import logger
from nonebot_plugin_apscheduler import scheduler

from isekai import pet
from isekai.economy import TZ_SHANGHAI

JOB_ID_PET_EXILED_CLEANUP = "isekai.pet.exiled_cleanup"


async def run_exiled_pet_cleanup_job() -> None:
    cleared = await pet.clear_exiled_pets()
    if cleared > 0:
        logger.info(f"每日放逐宠物清理完成：清理 {cleared} 只。")


async def _exiled_pet_cleanup_job_entry() -> None:
    try:
        await run_exiled_pet_cleanup_job()
    except Exception as e:  # noqa: BLE001
        logger.opt(exception=True).warning(f"每日放逐宠物清理任务失败：{e}")


def register_pet_jobs() -> None:
    scheduler.add_job(
        _exiled_pet_cleanup_job_entry,
        trigger=CronTrigger(hour=0, minute=0, second=0, timezone=TZ_SHANGHAI),
        id=JOB_ID_PET_EXILED_CLEANUP,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )


register_pet_jobs()
