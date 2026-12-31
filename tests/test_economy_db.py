from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from isekai import economy, item_effects

TEST_GROUP_ID = 987654321
TEST_QQ = 990000001
TEST_QQ_B = 990000002
TEST_QQ_C = 990000003
TEST_QQ_D = 990000004


def _database_url() -> str:
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("ISEKAI_DATABASE_URL="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("ISEKAI_DATABASE_URL not configured")


async def _cleanup_test_rows(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM system_mail_items WHERE mail_id IN "
            "(SELECT id FROM system_mails WHERE group_id = $1)",
            TEST_GROUP_ID,
        )
        await conn.execute(
            "DELETE FROM system_mails WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM player_shop_listings WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute("DELETE FROM user_items WHERE group_id = $1", TEST_GROUP_ID)
        await conn.execute(
            "DELETE FROM user_item_daily_uses WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute("DELETE FROM coin_ledger WHERE group_id = $1", TEST_GROUP_ID)
        await conn.execute("DELETE FROM item_ledger WHERE group_id = $1", TEST_GROUP_ID)
        await conn.execute(
            "DELETE FROM user_accounts WHERE group_id = $1", TEST_GROUP_ID
        )
        await conn.execute(
            "DELETE FROM account_groups WHERE group_id = $1", TEST_GROUP_ID
        )


@pytest_asyncio.fixture(loop_scope="function")
async def db_pool(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncpg.Pool]:
    pool = await asyncpg.create_pool(dsn=_database_url(), min_size=1, max_size=3)

    async def fake_pool():
        return pool

    monkeypatch.setattr(economy, "get_pool", fake_pool)
    monkeypatch.setattr(item_effects, "get_pool", fake_pool)
    await _cleanup_test_rows(pool)
    try:
        yield pool
    finally:
        await _cleanup_test_rows(pool)
        await pool.close()


async def _set_gold_for(pool: asyncpg.Pool, qq_id: int, gold: int) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_accounts SET gold = $1 WHERE group_id = $2 AND qq_id = $3",
            gold,
            TEST_GROUP_ID,
            qq_id,
        )


async def _set_gold(pool: asyncpg.Pool, gold: int) -> None:
    await _set_gold_for(pool, TEST_QQ, gold)


async def _give_item(
    pool: asyncpg.Pool, qq_id: int, goods_name: str, quantity: int
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO user_items (group_id, qq_id, goods_id, quantity) "
            "SELECT $1, $2, id, $3 FROM goods WHERE name = $4 "
            "ON CONFLICT (group_id, qq_id, goods_id) DO UPDATE "
            "SET quantity = user_items.quantity + EXCLUDED.quantity",
            TEST_GROUP_ID,
            qq_id,
            quantity,
            goods_name,
        )


async def test_buy_item_persists_gold_bag_ledger_and_daily_limit(
    db_pool: asyncpg.Pool,
) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    await _set_gold(db_pool, 5000)

    result = await economy.buy_item(TEST_QQ, TEST_GROUP_ID, "1", 2)
    assert result.goods_name == "异界种子"
    assert result.cost == 40
    assert result.balance_after == 4960

    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert [(i.name, i.quantity) for i in inv] == [("异界种子", 2)]

    # 星辉南瓜 daily_limit = 1，按数据库流水持久化限购
    pumpkin = await economy.buy_item(TEST_QQ, TEST_GROUP_ID, "星辉南瓜", 1)
    assert pumpkin.cost == 1000
    with pytest.raises(economy.DailyLimitError):
        await economy.buy_item(TEST_QQ, TEST_GROUP_ID, "星辉南瓜", 1)

    with pytest.raises(economy.InsufficientGoldError):
        await economy.buy_item(TEST_QQ, TEST_GROUP_ID, "转生之石", 999)

    with pytest.raises(economy.InvalidQuantityError):
        await economy.buy_item(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 0)
    with pytest.raises(economy.QuantityTooLargeError):
        await economy.buy_item(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1000)

    account = await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    assert account.gold == 3960
    assert account.spent_gold == 1040


async def test_use_passive_goods_returns_hint_before_reject(
    db_pool: asyncpg.Pool,
) -> None:
    from isekai import season

    season.register_season_item_effects()
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO user_items (group_id, qq_id, goods_id, quantity) "
            "SELECT $1, $2, id, 2 FROM goods WHERE uuid = ANY($3::text[])",
            TEST_GROUP_ID,
            TEST_QQ,
            [season.EXPEDITION_MARK_GOODS_UUID, season.RIFT_DUST_GOODS_UUID],
        )

    mark = await item_effects.use_item(
        TEST_QQ, TEST_GROUP_ID, season.EXPEDITION_MARK_GOODS_UUID, 1
    )
    assert mark.message == season.EXPEDITION_MARK_USE_HINT
    dust = await item_effects.use_item(
        TEST_QQ, TEST_GROUP_ID, season.RIFT_DUST_GOODS_UUID, 1
    )
    assert dust.message == season.RIFT_DUST_USE_HINT

    with pytest.raises(economy.ShopError, match="被动道具"):
        await item_effects.use_item(
            TEST_QQ,
            TEST_GROUP_ID,
            season.EXPEDITION_MARK_GOODS_UUID,
            1,
            "赛季商店",
        )

    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert (
        next(i.quantity for i in inv if i.uuid == season.EXPEDITION_MARK_GOODS_UUID)
        == 2
    )
    assert next(i.quantity for i in inv if i.uuid == season.RIFT_DUST_GOODS_UUID) == 2


async def test_use_item_unregistered_passive_and_rollback(
    db_pool: asyncpg.Pool,
) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO user_items (group_id, qq_id, goods_id, quantity) "
            "SELECT $1, $2, id, CASE WHEN name = '异界萝卜' THEN 3 ELSE 1 END "
            "FROM goods WHERE name IN ('异界萝卜', '异界种子')",
            TEST_GROUP_ID,
            TEST_QQ,
        )

    # 未注册效果：不扣道具
    res = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1)
    assert "未消耗道具" in res.message
    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert next(i.quantity for i in inv if i.name == "异界萝卜") == 3

    # 被动道具拒绝主动使用
    with pytest.raises(economy.ShopError, match="被动道具"):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "异界种子", 1)

    uuid_radish = "farm-crop-isekai-radish"
    original = item_effects._REGISTRY.get(uuid_radish)

    @item_effects.register_item_effect(uuid_radish, max_quantity=2, supports_batch=True)
    async def failing_handler(ctx: item_effects.UseContext) -> str:
        await economy.change_gold_tx(
            ctx.conn, ctx.group_id, ctx.qq_id, 50, kind="USE_BONUS"
        )
        raise RuntimeError("模拟道具效果执行失败")

    try:
        with pytest.raises(RuntimeError):
            await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2)
        # 异常回滚：道具与星尘均不变
        inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
        assert next(i.quantity for i in inv if i.name == "异界萝卜") == 3
        assert (await economy.get_account(TEST_QQ, TEST_GROUP_ID)).gold == 100
    finally:
        item_effects._REGISTRY.pop(uuid_radish, None)
        if original is not None:
            item_effects._REGISTRY[uuid_radish] = original

    @item_effects.register_item_effect(uuid_radish, max_quantity=2, supports_batch=True)
    async def ok_handler(ctx: item_effects.UseContext) -> str:
        await economy.change_gold_tx(
            ctx.conn, ctx.group_id, ctx.qq_id, 50 * ctx.quantity, kind="USE_BONUS"
        )
        return f"成功使用 {ctx.quantity} 个萝卜"

    try:
        bag_now = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
        radish_seq = next(
            str(i) for i, item in enumerate(bag_now, 1) if item.name == "异界萝卜"
        )
        res2 = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, radish_seq, 2)
        assert res2.message == "成功使用 2 个萝卜"
        assert (await economy.list_inventory(TEST_QQ, TEST_GROUP_ID))[1].quantity == 1
        account = await economy.get_account(TEST_QQ, TEST_GROUP_ID)
        assert account.gold == 200
        assert account.earned_gold == 100
    finally:
        item_effects._REGISTRY.pop(uuid_radish, None)
        if original is not None:
            item_effects._REGISTRY[uuid_radish] = original


async def test_mailbox_claim_idempotent_and_sequential(db_pool: asyncpg.Pool) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    async with db_pool.acquire() as conn:
        for title in ("邮件甲", "邮件乙"):
            mail_id = await conn.fetchval(
                "INSERT INTO system_mails (group_id, qq_id, title, source) "
                "VALUES ($1, $2, $3, 'TEST_MAIL') RETURNING id",
                TEST_GROUP_ID,
                TEST_QQ,
                title,
            )
            await conn.execute(
                "INSERT INTO system_mail_items (mail_id, goods_id, quantity) "
                "VALUES ($1, 2, 2)",
                mail_id,
            )

    mails = await economy.list_mails(TEST_QQ, TEST_GROUP_ID)
    assert [m.title for m in mails] == ["邮件甲", "邮件乙"]

    first = await economy.claim_mail(TEST_QQ, TEST_GROUP_ID, 1)
    assert first.mail.title == "邮件甲"
    # 再领序号 1 时，此时未领取列表里只剩「邮件乙」
    second = await economy.claim_mail(TEST_QQ, TEST_GROUP_ID, 1)
    assert second.mail.title == "邮件乙"

    with pytest.raises(economy.MailNotFoundError):
        await economy.claim_mail(TEST_QQ, TEST_GROUP_ID, 1)
    assert await economy.list_mails(TEST_QQ, TEST_GROUP_ID) == []

    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert [(i.name, i.quantity) for i in inv] == [("异界萝卜", 4)]


async def test_transfer_gold(db_pool: asyncpg.Pool) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)
    await _set_gold_for(db_pool, TEST_QQ, 500)
    await _set_gold_for(db_pool, TEST_QQ_B, 100)

    gold_res = await economy.transfer_gold(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, 120)
    assert (gold_res.from_balance_after, gold_res.to_balance_after) == (380, 220)
    from_account = await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    to_account = await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)
    assert (from_account.gold, from_account.spent_gold) == (380, 120)
    assert (to_account.gold, to_account.earned_gold) == (220, 120)
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT qq_id, delta, balance_after, kind, source FROM coin_ledger "
            "WHERE group_id = $1 AND source = 'player_trade' ORDER BY id",
            TEST_GROUP_ID,
        )
    assert [
        (
            r["qq_id"],
            r["delta"],
            r["balance_after"],
            r["kind"],
            r["source"],
        )
        for r in rows
    ] == [
        (TEST_QQ, -120, 380, "TRANSFER_OUT", "player_trade"),
        (TEST_QQ_B, 120, 220, "TRANSFER_IN", "player_trade"),
    ]

    with pytest.raises(economy.CannotTradeSelfError):
        await economy.transfer_gold(TEST_QQ, TEST_QQ, TEST_GROUP_ID, 10)
    with pytest.raises(economy.InvalidTradeUserError):
        await economy.transfer_gold(0, TEST_QQ, TEST_GROUP_ID, 10)
    with pytest.raises(economy.InvalidQuantityError):
        await economy.transfer_gold(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, 0)
    with pytest.raises(economy.InsufficientGoldError):
        await economy.transfer_gold(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, 99999)
    assert (await economy.get_account(TEST_QQ, TEST_GROUP_ID)).gold == 380
    assert (await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)).gold == 220


async def test_transfer_item(db_pool: asyncpg.Pool) -> None:
    await _give_item(db_pool, TEST_QQ, "异界萝卜", 3)
    item_res = await economy.transfer_item(
        TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, "异界萝卜", 2
    )
    assert item_res.goods_name == "异界萝卜"
    assert item_res.quantity == 2
    assert (item_res.from_quantity_after, item_res.to_quantity_after) == (1, 2)
    from_inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    to_inv = await economy.list_inventory(TEST_QQ_B, TEST_GROUP_ID)
    assert [(i.name, i.quantity) for i in from_inv] == [("异界萝卜", 1)]
    assert [(i.name, i.quantity) for i in to_inv] == [("异界萝卜", 2)]

    with pytest.raises(economy.CannotTradeSelfError):
        await economy.transfer_item(TEST_QQ, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1)
    with pytest.raises(economy.InvalidQuantityError):
        await economy.transfer_item(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, "异界萝卜", 0)
    with pytest.raises(economy.QuantityTooLargeError):
        await economy.transfer_item(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, "异界萝卜", 1000)
    with pytest.raises(economy.ItemNotFoundError):
        await economy.transfer_item(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, "异界萝卜", 5)
    with pytest.raises(economy.ItemNotFoundError):
        await economy.transfer_item(TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, "月光番茄", 1)
    from_inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    to_inv = await economy.list_inventory(TEST_QQ_B, TEST_GROUP_ID)
    assert next(i.quantity for i in from_inv if i.name == "异界萝卜") == 1
    assert next(i.quantity for i in to_inv if i.name == "异界萝卜") == 2

    radish_uuid = from_inv[0].uuid
    item_res2 = await economy.transfer_item(
        TEST_QQ, TEST_QQ_B, TEST_GROUP_ID, radish_uuid, 1
    )
    assert item_res2.from_quantity_after == 0
    assert await economy.list_inventory(TEST_QQ, TEST_GROUP_ID) == []
    to_inv = await economy.list_inventory(TEST_QQ_B, TEST_GROUP_ID)
    assert next(i.quantity for i in to_inv if i.name == "异界萝卜") == 3
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT qq_id, quantity, gold, kind FROM item_ledger "
            "WHERE group_id = $1 AND kind IN ('TRANSFER_OUT', 'TRANSFER_IN') "
            "ORDER BY id",
            TEST_GROUP_ID,
        )
    assert [(r["qq_id"], r["quantity"], r["gold"], r["kind"]) for r in rows] == [
        (TEST_QQ, -2, 0, "TRANSFER_OUT"),
        (TEST_QQ_B, 2, 0, "TRANSFER_IN"),
        (TEST_QQ, -1, 0, "TRANSFER_OUT"),
        (TEST_QQ_B, 1, 0, "TRANSFER_IN"),
    ]


async def test_player_shop_list_and_buy(db_pool: asyncpg.Pool) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)
    await _set_gold_for(db_pool, TEST_QQ_B, 1000)
    await _give_item(db_pool, TEST_QQ, "异界萝卜", 6)

    first = await economy.upsert_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2, 150
    )
    assert (first.goods_name, first.quantity, first.price) == ("异界萝卜", 2, 150)
    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert next(i.quantity for i in inv if i.name == "异界萝卜") == 4

    merged = await economy.upsert_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1, 120
    )
    assert merged.id == first.id
    assert (merged.quantity, merged.price) == (3, 120)
    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert next(i.quantity for i in inv if i.name == "异界萝卜") == 3

    listings = await economy.list_player_shop(TEST_QQ, TEST_GROUP_ID)
    assert [
        (listing.goods_name, listing.quantity, listing.price) for listing in listings
    ] == [("异界萝卜", 3, 120)]

    buy1 = await economy.buy_player_shop_item(
        TEST_QQ_B, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2
    )
    assert (buy1.goods_name, buy1.quantity, buy1.cost) == ("异界萝卜", 2, 240)
    assert (buy1.buyer_balance_after, buy1.seller_balance_after) == (760, 340)
    buyer_account = await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)
    seller_account = await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    assert (buyer_account.gold, buyer_account.spent_gold) == (760, 240)
    assert (seller_account.gold, seller_account.earned_gold) == (340, 240)
    buyer_inv = await economy.list_inventory(TEST_QQ_B, TEST_GROUP_ID)
    assert next(i.quantity for i in buyer_inv if i.name == "异界萝卜") == 2
    async with db_pool.acquire() as conn:
        coin_rows = await conn.fetch(
            "SELECT qq_id, delta, balance_after, kind, source FROM coin_ledger "
            "WHERE group_id = $1 AND source = 'player_shop' ORDER BY id",
            TEST_GROUP_ID,
        )
        item_rows = await conn.fetch(
            "SELECT qq_id, quantity, gold, kind FROM item_ledger "
            "WHERE group_id = $1 AND kind IN "
            "('PLAYER_SHOP_LIST', 'PLAYER_SHOP_BUY') ORDER BY id",
            TEST_GROUP_ID,
        )
    assert [
        (
            r["qq_id"],
            r["delta"],
            r["balance_after"],
            r["kind"],
            r["source"],
        )
        for r in coin_rows
    ] == [
        (TEST_QQ_B, -240, 760, "PLAYER_SHOP_BUY", "player_shop"),
        (TEST_QQ, 240, 340, "PLAYER_SHOP_SELL", "player_shop"),
    ]
    assert [(r["qq_id"], r["quantity"], r["gold"], r["kind"]) for r in item_rows] == [
        (TEST_QQ, -2, 0, "PLAYER_SHOP_LIST"),
        (TEST_QQ, -1, 0, "PLAYER_SHOP_LIST"),
        (TEST_QQ_B, 2, 240, "PLAYER_SHOP_BUY"),
    ]


async def test_player_shop_buy_out_deactivate_relist_cancel(
    db_pool: asyncpg.Pool,
) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)
    await _set_gold_for(db_pool, TEST_QQ_B, 1000)
    await _give_item(db_pool, TEST_QQ, "异界萝卜", 6)

    first = await economy.upsert_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜", 3, 120
    )
    with pytest.raises(economy.ListingNotFoundError):
        await economy.buy_player_shop_item(
            TEST_QQ_B, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 4
        )
    assert (await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)).gold == 1000

    buy = await economy.buy_player_shop_item(
        TEST_QQ_B, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 3
    )
    assert buy.cost == 360
    assert (buy.buyer_balance_after, buy.seller_balance_after) == (640, 460)
    assert await economy.list_player_shop(TEST_QQ, TEST_GROUP_ID) == []
    buyer_inv = await economy.list_inventory(TEST_QQ_B, TEST_GROUP_ID)
    assert next(i.quantity for i in buyer_inv if i.name == "异界萝卜") == 3
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT quantity, active FROM player_shop_listings WHERE id = $1",
            first.id,
        )
    assert row is not None
    assert (row["quantity"], row["active"]) == (0, False)

    relisted = await economy.upsert_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜", 3, 50
    )
    assert relisted.id != first.id
    assert all(
        item.name != "异界萝卜"
        for item in await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    )
    canceled = await economy.cancel_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜"
    )
    assert (canceled.goods_name, canceled.quantity) == ("异界萝卜", 3)
    assert await economy.list_player_shop(TEST_QQ, TEST_GROUP_ID) == []
    inv = await economy.list_inventory(TEST_QQ, TEST_GROUP_ID)
    assert next(i.quantity for i in inv if i.name == "异界萝卜") == 3
    async with db_pool.acquire() as conn:
        cancel_rows = await conn.fetch(
            "SELECT qq_id, quantity, gold FROM item_ledger "
            "WHERE group_id = $1 AND kind = 'PLAYER_SHOP_CANCEL'",
            TEST_GROUP_ID,
        )
    assert [(r["qq_id"], r["quantity"], r["gold"]) for r in cancel_rows] == [
        (TEST_QQ, 3, 0)
    ]


async def test_player_shop_validation_and_rollback(db_pool: asyncpg.Pool) -> None:
    await economy.get_account(TEST_QQ, TEST_GROUP_ID)
    await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)
    await _set_gold_for(db_pool, TEST_QQ_B, 640)
    await _give_item(db_pool, TEST_QQ, "异界萝卜", 5)

    with pytest.raises(economy.InvalidPriceError):
        await economy.upsert_player_shop_listing(
            TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1, 0
        )
    with pytest.raises(economy.InvalidPriceError):
        await economy.upsert_player_shop_listing(
            TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1, economy.INT64_MAX + 1
        )
    with pytest.raises(economy.QuantityTooLargeError):
        await economy.upsert_player_shop_listing(
            TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1000, 10
        )
    with pytest.raises(economy.InvalidTradeUserError):
        await economy.list_player_shop(0, TEST_GROUP_ID)
    with pytest.raises(economy.CannotTradeSelfError):
        await economy.buy_player_shop_item(
            TEST_QQ, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1
        )
    with pytest.raises(economy.ListingNotFoundError):
        await economy.cancel_player_shop_listing(TEST_QQ, TEST_GROUP_ID, "异界萝卜")

    await economy.upsert_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1, 5000
    )
    with pytest.raises(economy.InsufficientGoldError):
        await economy.buy_player_shop_item(
            TEST_QQ_B, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 1
        )
    assert (await economy.get_account(TEST_QQ_B, TEST_GROUP_ID)).gold == 640
    remaining = await economy.list_player_shop(TEST_QQ, TEST_GROUP_ID)
    assert [(listing.quantity, listing.price) for listing in remaining] == [(1, 5000)]
    assert await economy.list_inventory(TEST_QQ_B, TEST_GROUP_ID) == []

    await economy.cancel_player_shop_listing(TEST_QQ, TEST_GROUP_ID, "异界萝卜")
    await economy.upsert_player_shop_listing(
        TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2, economy.INT64_MAX
    )
    with pytest.raises(economy.InvalidPriceError):
        await economy.buy_player_shop_item(
            TEST_QQ_B, TEST_QQ, TEST_GROUP_ID, "异界萝卜", 2
        )


async def test_gold_rank_orders_ties_and_ensures_current_account(
    db_pool: asyncpg.Pool,
) -> None:
    for qq_id in (TEST_QQ, TEST_QQ_B, TEST_QQ_C):
        await economy.get_account(qq_id, TEST_GROUP_ID)
    await _set_gold_for(db_pool, TEST_QQ, 500)
    await _set_gold_for(db_pool, TEST_QQ_B, 900)
    await _set_gold_for(db_pool, TEST_QQ_C, 500)

    result = await economy.gold_rank(TEST_GROUP_ID, 2, TEST_QQ)
    assert [(e.qq_id, e.gold) for e in result.entries] == [
        (TEST_QQ_B, 900),
        (TEST_QQ, 500),
    ]
    assert result.my_rank == 2

    all_result = await economy.gold_rank(TEST_GROUP_ID, 10, TEST_QQ_C)
    assert [(e.qq_id, e.gold) for e in all_result.entries] == [
        (TEST_QQ_B, 900),
        (TEST_QQ, 500),
        (TEST_QQ_C, 500),
    ]
    assert all_result.my_rank == 3

    new_result = await economy.gold_rank(TEST_GROUP_ID, 10, TEST_QQ_D)
    assert [(e.qq_id, e.gold) for e in new_result.entries][-1] == (TEST_QQ_D, 100)
    assert new_result.my_rank == 4

    default_result = await economy.gold_rank(TEST_GROUP_ID, 0, TEST_QQ)
    assert len(default_result.entries) == 4
    clamped_result = await economy.gold_rank(TEST_GROUP_ID, 100, TEST_QQ)
    assert len(clamped_result.entries) == 4
