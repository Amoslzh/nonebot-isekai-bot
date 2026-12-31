from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from isekai import gm
from isekai.economy import (
    GoodsNotFoundError,
    InvalidQuantityError,
    ItemNotFoundError,
    QuantityTooLargeError,
)
from isekai.gm import (
    GM_ADJUST_LEDGER_KIND,
    GM_SOURCE,
    UNREGISTERED_GOODS_PARTITION,
    GoldAdjustResult,
    InvalidCoinAmountError,
    ItemChangeResult,
)

TEST_GROUP_ID = 987654322
TEST_QQ = 990000101
TEST_QQ_B = 990000102
TEST_UNREGISTERED_NAME = "GM测试未注册道具_990000101"
TEST_UNREGISTERED_UUID = f"unregistered:{TEST_UNREGISTERED_NAME}"


def _database_url() -> str:
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("ISEKAI_DATABASE_URL="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("ISEKAI_DATABASE_URL not configured")


async def _cleanup_test_rows(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM season_user_daily_xp WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM season_user_progress WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM season_xp_ledger WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM user_item_effects WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute("DELETE FROM user_items WHERE group_id = $1", TEST_GROUP_ID)
        await conn.execute("DELETE FROM item_ledger WHERE group_id = $1", TEST_GROUP_ID)
        await conn.execute("DELETE FROM coin_ledger WHERE group_id = $1", TEST_GROUP_ID)
        await conn.execute(
            "DELETE FROM user_accounts WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM account_groups WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM goods WHERE uuid = $1 AND name = $2",
            TEST_UNREGISTERED_UUID,
            TEST_UNREGISTERED_NAME,
        )


@pytest_asyncio.fixture(loop_scope="function")
async def db_pool(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncpg.Pool]:
    pool = await asyncpg.create_pool(dsn=_database_url(), min_size=1, max_size=3)

    async def fake_pool() -> asyncpg.Pool:
        return pool

    monkeypatch.setattr(gm, "get_pool", fake_pool)
    await _cleanup_test_rows(pool)
    try:
        yield pool
    finally:
        await _cleanup_test_rows(pool)
        await pool.close()


async def test_adjust_gold_creates_account_and_ledger(
    db_pool: asyncpg.Pool,
) -> None:
    added = await gm.adjust_gold(TEST_QQ, TEST_GROUP_ID, 300)
    assert added == GoldAdjustResult(TEST_QQ, TEST_GROUP_ID, 400)

    async with db_pool.acquire() as conn:
        account = await conn.fetchrow(
            "SELECT gold, earned_gold, spent_gold FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert (
            account["gold"],
            account["earned_gold"],
            account["spent_gold"],
        ) == (400, 300, 0)

    deducted = await gm.adjust_gold(TEST_QQ, TEST_GROUP_ID, -500, source=GM_SOURCE)
    assert deducted == GoldAdjustResult(TEST_QQ, TEST_GROUP_ID, -100)

    async with db_pool.acquire() as conn:
        account = await conn.fetchrow(
            "SELECT gold, earned_gold, spent_gold FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert (
            account["gold"],
            account["earned_gold"],
            account["spent_gold"],
        ) == (-100, 300, 500)
        rows = await conn.fetch(
            "SELECT delta, balance_after, kind, source FROM coin_ledger "
            "WHERE group_id = $1 AND qq_id = $2 ORDER BY id",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [
            (row["delta"], row["balance_after"], row["kind"], row["source"])
            for row in rows
        ] == [
            (300, 400, GM_ADJUST_LEDGER_KIND, GM_SOURCE),
            (-500, -100, GM_ADJUST_LEDGER_KIND, GM_SOURCE),
        ]

    with pytest.raises(InvalidCoinAmountError):
        await gm.adjust_gold(TEST_QQ, TEST_GROUP_ID, 0)

    async with db_pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT count(*) FROM coin_ledger WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert count == 2


async def test_adjust_gold_custom_source_and_account_group(
    db_pool: asyncpg.Pool,
) -> None:
    result = await gm.adjust_gold(TEST_QQ_B, TEST_GROUP_ID, 25, source="  admin  ")
    assert result == GoldAdjustResult(TEST_QQ_B, TEST_GROUP_ID, 125)

    async with db_pool.acquire() as conn:
        ledger = await conn.fetchrow(
            "SELECT delta, balance_after, kind, source FROM coin_ledger "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ_B,
        )
        assert (
            ledger["delta"],
            ledger["balance_after"],
            ledger["kind"],
            ledger["source"],
        ) == (25, 125, GM_ADJUST_LEDGER_KIND, "admin")
        membership = await conn.fetchrow(
            "SELECT qq_id FROM account_groups WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ_B,
        )
        assert membership["qq_id"] == TEST_QQ_B


async def test_add_item_known_goods(db_pool: asyncpg.Pool) -> None:
    first = await gm.add_item_allow_unregistered(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 3)
    assert first == ItemChangeResult("异界萝卜", 3, 3)
    second = await gm.add_item_allow_unregistered(
        TEST_QQ, TEST_GROUP_ID, " 异界萝卜 ", 2
    )
    assert second == ItemChangeResult("异界萝卜", 2, 5)

    async with db_pool.acquire() as conn:
        bag = await conn.fetchrow(
            "SELECT g.uuid, ui.quantity FROM user_items ui "
            "JOIN goods g ON g.id = ui.goods_id "
            "WHERE ui.group_id = $1 AND ui.qq_id = $2 AND g.name = $3",
            TEST_GROUP_ID,
            TEST_QQ,
            "异界萝卜",
        )
        assert bag["uuid"] == "farm-crop-isekai-radish"
        assert bag["quantity"] == 5
        ledger = await conn.fetch(
            "SELECT il.quantity, il.gold, il.kind FROM item_ledger il "
            "JOIN goods g ON g.id = il.goods_id "
            "WHERE il.group_id = $1 AND il.qq_id = $2 AND g.name = $3 "
            "ORDER BY il.id",
            TEST_GROUP_ID,
            TEST_QQ,
            "异界萝卜",
        )
        assert [(row["quantity"], row["gold"], row["kind"]) for row in ledger] == [
            (3, 0, GM_SOURCE),
            (2, 0, GM_SOURCE),
        ]


async def test_add_item_unregistered_creates_and_reuses_goods(
    db_pool: asyncpg.Pool,
) -> None:
    first = await gm.add_item_allow_unregistered(
        TEST_QQ, TEST_GROUP_ID, TEST_UNREGISTERED_NAME, 5
    )
    assert first == ItemChangeResult(TEST_UNREGISTERED_NAME, 5, 5)
    second = await gm.add_item_allow_unregistered(
        TEST_QQ_B, TEST_GROUP_ID, TEST_UNREGISTERED_NAME, 1
    )
    assert second == ItemChangeResult(TEST_UNREGISTERED_NAME, 1, 1)

    async with db_pool.acquire() as conn:
        goods_rows = await conn.fetch(
            "SELECT id, uuid, name, price, discount, partition, "
            "show_in_shop, active FROM goods WHERE name = $1",
            TEST_UNREGISTERED_NAME,
        )
        assert len(goods_rows) == 1
        goods = goods_rows[0]
        assert goods["uuid"] == TEST_UNREGISTERED_UUID
        assert goods["price"] == 0
        assert float(goods["discount"]) == 1.0
        assert goods["partition"] == UNREGISTERED_GOODS_PARTITION
        assert goods["show_in_shop"] is False
        assert goods["active"] is False

        bag = await conn.fetch(
            "SELECT qq_id, quantity FROM user_items "
            "WHERE group_id = $1 AND goods_id = $2 ORDER BY qq_id",
            TEST_GROUP_ID,
            goods["id"],
        )
        assert [(row["qq_id"], row["quantity"]) for row in bag] == [
            (TEST_QQ, 5),
            (TEST_QQ_B, 1),
        ]
        ledger = await conn.fetch(
            "SELECT qq_id, quantity, gold, kind FROM item_ledger "
            "WHERE group_id = $1 AND goods_id = $2 ORDER BY id",
            TEST_GROUP_ID,
            goods["id"],
        )
        assert [
            (row["qq_id"], row["quantity"], row["gold"], row["kind"]) for row in ledger
        ] == [(TEST_QQ, 5, 0, GM_SOURCE), (TEST_QQ_B, 1, 0, GM_SOURCE)]


async def test_consume_item_by_name_removes_empty_bag_row(
    db_pool: asyncpg.Pool,
) -> None:
    await gm.add_item_allow_unregistered(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 5)
    first = await gm.consume_item(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2)
    assert first == ItemChangeResult("异界萝卜", -2, 3)
    second = await gm.consume_item(TEST_QQ, TEST_GROUP_ID, " 异界萝卜 ", 3)
    assert second == ItemChangeResult("异界萝卜", -3, 0)

    with pytest.raises(ItemNotFoundError):
        await gm.consume_item(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1)

    async with db_pool.acquire() as conn:
        bag_count = await conn.fetchval(
            "SELECT count(*) FROM user_items ui "
            "JOIN goods g ON g.id = ui.goods_id "
            "WHERE ui.group_id = $1 AND ui.qq_id = $2 AND g.name = $3",
            TEST_GROUP_ID,
            TEST_QQ,
            "异界萝卜",
        )
        assert bag_count == 0
        ledger = await conn.fetch(
            "SELECT il.quantity, il.gold, il.kind FROM item_ledger il "
            "JOIN goods g ON g.id = il.goods_id "
            "WHERE il.group_id = $1 AND il.qq_id = $2 AND g.name = $3 "
            "ORDER BY il.id",
            TEST_GROUP_ID,
            TEST_QQ,
            "异界萝卜",
        )
        assert [(row["quantity"], row["gold"], row["kind"]) for row in ledger] == [
            (5, 0, GM_SOURCE),
            (-2, 0, GM_SOURCE),
            (-3, 0, GM_SOURCE),
        ]


async def test_consume_item_by_one_based_index_and_quantity_errors(
    db_pool: asyncpg.Pool,
) -> None:
    await gm.add_item_allow_unregistered(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2)
    await gm.add_item_allow_unregistered(
        TEST_QQ, TEST_GROUP_ID, TEST_UNREGISTERED_NAME, 3
    )
    first = await gm.consume_item(TEST_QQ, TEST_GROUP_ID, "1", 1)
    assert first == ItemChangeResult("异界萝卜", -1, 1)
    second = await gm.consume_item(TEST_QQ, TEST_GROUP_ID, "2", 1)
    assert second == ItemChangeResult(TEST_UNREGISTERED_NAME, -1, 2)

    for target in ("0", "3", "  "):
        with pytest.raises(ItemNotFoundError):
            await gm.consume_item(TEST_QQ, TEST_GROUP_ID, target, 1)
    with pytest.raises(InvalidQuantityError):
        await gm.consume_item(TEST_QQ, TEST_GROUP_ID, "1", 0)
    with pytest.raises(QuantityTooLargeError):
        await gm.consume_item(TEST_QQ, TEST_GROUP_ID, "1", 1000)

    with pytest.raises(GoodsNotFoundError):
        await gm.add_item_allow_unregistered(TEST_QQ, TEST_GROUP_ID, "  ", 1)
    with pytest.raises(InvalidQuantityError):
        await gm.add_item_allow_unregistered(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 0)
    with pytest.raises(QuantityTooLargeError):
        await gm.add_item_allow_unregistered(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1000)

    async with db_pool.acquire() as conn:
        bag = await conn.fetch(
            "SELECT g.name, ui.quantity FROM user_items ui "
            "JOIN goods g ON g.id = ui.goods_id "
            "WHERE ui.group_id = $1 AND ui.qq_id = $2 ORDER BY g.id",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [(row["name"], row["quantity"]) for row in bag] == [
            ("异界萝卜", 1),
            (TEST_UNREGISTERED_NAME, 2),
        ]
