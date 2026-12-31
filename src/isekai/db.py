import asyncpg
from nonebot import get_driver, get_plugin_config
from pydantic import BaseModel


class DatabaseConfig(BaseModel):
    isekai_database_url: str
    isekai_db_pool_min_size: int = 1
    isekai_db_pool_max_size: int = 10


_pool: asyncpg.Pool | None = None


async def get_pool() -> asyncpg.Pool:
    global _pool  # noqa: PLW0603
    if _pool is None:
        config = get_plugin_config(DatabaseConfig)
        _pool = await asyncpg.create_pool(
            dsn=config.isekai_database_url,
            min_size=config.isekai_db_pool_min_size,
            max_size=config.isekai_db_pool_max_size,
        )
        get_driver().on_shutdown(_close_pool)
    return _pool


async def _close_pool() -> None:
    global _pool  # noqa: PLW0603
    if _pool is not None:
        await _pool.close()
        _pool = None
