from types import SimpleNamespace

import pytest
from apscheduler.triggers.cron import CronTrigger

from isekai.economy import TZ_SHANGHAI


class _FakeLogger:
    def __init__(self) -> None:
        self.infos: list[str] = []
        self.warnings: list[str] = []
        self.opt_kwargs: list[dict[str, object]] = []

    def info(self, message: str) -> None:
        self.infos.append(message)

    def opt(self, **kwargs: object) -> "_FakeLogger":
        self.opt_kwargs.append(kwargs)
        return self

    def warning(self, message: str) -> None:
        self.warnings.append(message)


async def test_exiled_pet_cleanup_job_logs_only_when_cleared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import pet_jobs

    fake_logger = _FakeLogger()
    monkeypatch.setattr(pet_jobs, "logger", fake_logger)
    cleared_values = iter((0, 3))

    async def fake_clear() -> int:
        return next(cleared_values)

    monkeypatch.setattr(pet_jobs.pet, "clear_exiled_pets", fake_clear)
    await pet_jobs.run_exiled_pet_cleanup_job()
    assert fake_logger.infos == []
    await pet_jobs.run_exiled_pet_cleanup_job()
    assert fake_logger.infos == ["每日放逐宠物清理完成：清理 3 只。"]


async def test_exiled_pet_cleanup_entry_swallows_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.plugins import pet_jobs

    fake_logger = _FakeLogger()
    monkeypatch.setattr(pet_jobs, "logger", fake_logger)

    async def failing_clear() -> int:
        raise RuntimeError("db down")

    monkeypatch.setattr(pet_jobs.pet, "clear_exiled_pets", failing_clear)
    await pet_jobs._exiled_pet_cleanup_job_entry()
    assert fake_logger.opt_kwargs == [{"exception": True}]
    assert fake_logger.warnings == ["每日放逐宠物清理任务失败：db down"]

    async def cleared_clear() -> int:
        return 0

    monkeypatch.setattr(pet_jobs.pet, "clear_exiled_pets", cleared_clear)
    fake_logger.warnings.clear()
    fake_logger.opt_kwargs.clear()
    await pet_jobs._exiled_pet_cleanup_job_entry()
    assert fake_logger.warnings == []
    assert fake_logger.opt_kwargs == []


def test_register_pet_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins import pet_jobs

    calls: list[tuple[object, dict[str, object]]] = []

    def fake_add_job(func: object, **kwargs: object) -> None:
        calls.append((func, kwargs))

    fake_scheduler = SimpleNamespace(add_job=fake_add_job)
    monkeypatch.setattr(pet_jobs, "scheduler", fake_scheduler)
    pet_jobs.register_pet_jobs()
    assert len(calls) == 1
    func, kwargs = calls[0]
    assert func is pet_jobs._exiled_pet_cleanup_job_entry
    assert kwargs["id"] == pet_jobs.JOB_ID_PET_EXILED_CLEANUP
    assert kwargs["id"] == "isekai.pet.exiled_cleanup"
    assert kwargs["max_instances"] == 1
    assert kwargs["coalesce"] is True
    assert kwargs["replace_existing"] is True
    trigger = kwargs["trigger"]
    assert isinstance(trigger, CronTrigger)
    assert str(trigger) == "cron[hour='0', minute='0', second='0']"
    assert trigger.timezone == TZ_SHANGHAI
