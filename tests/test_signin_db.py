from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from isekai import economy, season, signin
from isekai.economy import TZ_SHANGHAI

TEST_GROUP_ID = 987654322
TEST_QQ = 990000101
TEST_QQ_B = 990000102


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

    async def fake_pool() -> asyncpg.Pool:
        return pool

    monkeypatch.setattr(signin, "get_pool", fake_pool)
    monkeypatch.setattr(season, "get_pool", fake_pool)
    await _cleanup_test_rows(pool)
    try:
        yield pool
    finally:
        await _cleanup_test_rows(pool)
        await pool.close()


@pytest_asyncio.fixture(loop_scope="function")
async def active_season(db_pool: asyncpg.Pool) -> season.ActiveSeason:
    row = await db_pool.fetchrow(
        "SELECT id, name FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC, id DESC LIMIT 1"
    )
    assert row is not None
    return season.ActiveSeason(id=str(row["id"]), name=str(row["name"]))


async def _create_account(
    pool: asyncpg.Pool,
    qq_id: int,
    *,
    gold: int,
    signin_days: int,
    last_signin_date: date | None,
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, qq_id, TEST_GROUP_ID)
        await conn.execute(
            "UPDATE user_accounts SET gold = $1, earned_gold = $1, "
            "signin_days = $2, last_signin_date = $3 "
            "WHERE group_id = $4 AND qq_id = $5",
            gold,
            signin_days,
            last_signin_date,
            TEST_GROUP_ID,
            qq_id,
        )


async def test_sign_in_first_time_awards_gold_and_newbie_gift(
    db_pool: asyncpg.Pool,
) -> None:
    today = date(2026, 12, 30)
    result = await signin.sign_in(TEST_QQ, TEST_GROUP_ID, today=today)

    assert result.already_signed is False
    assert result.reward_gold == 100
    assert result.signin_days == 1
    assert result.balance_after == 3200
    assert result.newbie_gift is not None
    assert result.newbie_gift.gold == 3000
    expected_gift = [
        ("isekai-summon-circle", "召唤阵", 2),
        ("farm-crop-isekai-radish", "异界萝卜", 5),
        ("farm-crop-moon-tomato", "月光番茄", 3),
        ("farm-crop-star-pumpkin", "星辉南瓜", 1),
        ("isekai-double-xp-card-4", "双倍经验卡(4次)", 3),
        ("isekai-stamina-potion", "体力药水", 5),
    ]
    assert [
        (item.goods_uuid, item.goods_name, item.quantity)
        for item in result.newbie_gift.items
    ] == expected_gift

    async with db_pool.acquire() as conn:
        account = await conn.fetchrow(
            "SELECT gold, earned_gold, signin_days, last_signin_date "
            "FROM user_accounts WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert account["gold"] == 3200
        assert account["earned_gold"] == 3100
        assert account["signin_days"] == 1
        assert account["last_signin_date"] == today
        coin_rows = await conn.fetch(
            "SELECT delta, balance_after, kind, source FROM coin_ledger "
            "WHERE group_id = $1 AND qq_id = $2 ORDER BY id",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [
            (row["delta"], row["balance_after"], row["kind"], row["source"])
            for row in coin_rows
        ] == [
            (100, 200, "GET", "signin"),
            (3000, 3200, "GET", "SIGNIN_NEWBIE_GIFT"),
        ]
        item_rows = await conn.fetch(
            "SELECT g.uuid, g.name, il.quantity, il.gold, il.kind "
            "FROM item_ledger il JOIN goods g ON g.id = il.goods_id "
            "WHERE il.group_id = $1 AND il.qq_id = $2 ORDER BY il.id",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [
            (row["uuid"], row["name"], row["quantity"], row["gold"], row["kind"])
            for row in item_rows
        ] == [
            (uuid, name, qty, 0, "SIGNIN_NEWBIE_GIFT")
            for uuid, name, qty in expected_gift
        ]
        bag_rows = await conn.fetch(
            "SELECT g.uuid, ui.quantity FROM user_items ui "
            "JOIN goods g ON g.id = ui.goods_id "
            "WHERE ui.group_id = $1 AND ui.qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert {row["uuid"]: row["quantity"] for row in bag_rows} == {
            uuid: qty for uuid, _name, qty in expected_gift
        }
        markers = await conn.fetch(
            "SELECT effect_key, remaining FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [(row["effect_key"], row["remaining"]) for row in markers] == [
            ("signin.newbie_gift_claimed", 1)
        ]


async def test_sign_in_same_day_is_idempotent(db_pool: asyncpg.Pool) -> None:
    today = date(2026, 12, 30)
    first = await signin.sign_in(TEST_QQ, TEST_GROUP_ID, today=today)
    assert first.balance_after == 3200

    second = await signin.sign_in(TEST_QQ, TEST_GROUP_ID, today=today)
    assert second.already_signed is True
    assert second.reward_gold == 0
    assert second.signin_days == 1
    assert second.balance_after == 3200
    assert second.newbie_gift is None

    async with db_pool.acquire() as conn:
        account = await conn.fetchrow(
            "SELECT gold, signin_days FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert (account["gold"], account["signin_days"]) == (3200, 1)
        coin_count = await conn.fetchval(
            "SELECT count(*) FROM coin_ledger WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        item_count = await conn.fetchval(
            "SELECT count(*) FROM item_ledger WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        marker_count = await conn.fetchval(
            "SELECT count(*) FROM user_item_effects WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert (coin_count, item_count, marker_count) == (2, 6, 1)


async def test_already_signed_existing_player_claims_newbie_gift(
    db_pool: asyncpg.Pool,
) -> None:
    today = date(2026, 12, 30)
    await _create_account(
        db_pool, TEST_QQ, gold=500, signin_days=3, last_signin_date=today
    )

    result = await signin.sign_in(TEST_QQ, TEST_GROUP_ID, today=today)

    assert result.already_signed is True
    assert result.reward_gold == 0
    assert result.signin_days == 3
    assert result.balance_after == 3500
    assert result.newbie_gift is not None
    assert result.newbie_gift.gold == 3000
    assert len(result.newbie_gift.items) == 6

    async with db_pool.acquire() as conn:
        account = await conn.fetchrow(
            "SELECT gold, signin_days FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert (account["gold"], account["signin_days"]) == (3500, 3)
        coin_rows = await conn.fetch(
            "SELECT delta, balance_after, kind, source FROM coin_ledger "
            "WHERE group_id = $1 AND qq_id = $2 ORDER BY id",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [
            (row["delta"], row["balance_after"], row["kind"], row["source"])
            for row in coin_rows
        ] == [(3000, 3500, "GET", "SIGNIN_NEWBIE_GIFT")]
        item_count = await conn.fetchval(
            "SELECT count(*) FROM item_ledger WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        marker = await conn.fetchval(
            "SELECT remaining FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3",
            TEST_GROUP_ID,
            TEST_QQ,
            signin.SIGNIN_NEWBIE_GIFT_CLAIM_KEY,
        )
        assert (item_count, marker) == (6, 1)


async def test_newbie_gift_claim_detected_by_coin_ledger(
    db_pool: asyncpg.Pool,
) -> None:
    today = date(2026, 12, 30)
    await _create_account(
        db_pool,
        TEST_QQ,
        gold=500,
        signin_days=2,
        last_signin_date=today - timedelta(days=1),
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO coin_ledger "
            "(group_id, qq_id, delta, balance_after, kind, source) "
            "VALUES ($1, $2, 1, 500, 'GET', $3)",
            TEST_GROUP_ID,
            TEST_QQ,
            signin.SIGNIN_NEWBIE_GIFT_SOURCE,
        )

    result = await signin.sign_in(TEST_QQ, TEST_GROUP_ID, today=today)

    assert result.already_signed is False
    assert result.balance_after == 600
    assert result.newbie_gift is None
    async with db_pool.acquire() as conn:
        item_count = await conn.fetchval(
            "SELECT count(*) FROM item_ledger WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        marker = await conn.fetchval(
            "SELECT remaining FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3",
            TEST_GROUP_ID,
            TEST_QQ,
            signin.SIGNIN_NEWBIE_GIFT_CLAIM_KEY,
        )
        assert (item_count, marker) == (0, 1)


async def test_newbie_gift_claim_detected_by_item_ledger(
    db_pool: asyncpg.Pool,
) -> None:
    today = date(2026, 12, 30)
    await _create_account(
        db_pool, TEST_QQ, gold=500, signin_days=2, last_signin_date=today
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO item_ledger "
            "(group_id, qq_id, goods_id, quantity, gold, kind) "
            "SELECT $1, $2, id, 1, 0, $3 FROM goods WHERE uuid = $4",
            TEST_GROUP_ID,
            TEST_QQ,
            signin.SIGNIN_NEWBIE_GIFT_SOURCE,
            "farm-crop-isekai-radish",
        )

    result = await signin.sign_in(TEST_QQ, TEST_GROUP_ID, today=today)

    assert result.already_signed is True
    assert result.balance_after == 500
    assert result.newbie_gift is None
    async with db_pool.acquire() as conn:
        coin_count = await conn.fetchval(
            "SELECT count(*) FROM coin_ledger WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        marker = await conn.fetchval(
            "SELECT remaining FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3",
            TEST_GROUP_ID,
            TEST_QQ,
            signin.SIGNIN_NEWBIE_GIFT_CLAIM_KEY,
        )
        assert (coin_count, marker) == (0, 1)


async def test_grant_season_xp_level_curve_and_daily_limit(
    db_pool: asyncpg.Pool, active_season: season.ActiveSeason
) -> None:
    day = date(2026, 12, 30)
    results = [
        await season.grant_season_xp(
            active_season,
            TEST_GROUP_ID,
            TEST_QQ,
            10,
            key="signin.daily",
            source="signin.daily",
            task_date=day,
        )
        for _ in range(9)
    ]
    assert [item.base_xp_awarded for item in results] == [10] * 9
    assert results[0].level_before == 1
    assert results[0].level_after == 2
    last = results[-1]
    assert last.daily_base_xp_after == 90
    assert last.level_before == 9
    assert last.level_after == 10
    assert last.total_xp_after == 90

    capped = await season.grant_season_xp(
        active_season,
        TEST_GROUP_ID,
        TEST_QQ,
        10,
        key="signin.daily",
        source="signin.daily",
        task_date=day,
    )
    assert capped.base_xp_awarded == 0
    assert capped.base_xp_capped is True
    assert capped.capped is False
    assert capped.daily_base_xp_after == 90
    assert capped.level_before == 10
    assert capped.level_after == 10
    assert capped.total_xp_after == 90

    next_day = await season.grant_season_xp(
        active_season,
        TEST_GROUP_ID,
        TEST_QQ,
        10,
        key="signin.daily",
        source="signin.daily",
        task_date=day + timedelta(days=1),
    )
    assert next_day.base_xp_awarded == 10
    assert next_day.daily_base_xp_after == 10
    assert next_day.total_xp_after == 100
    assert next_day.level_after == 10

    async with db_pool.acquire() as conn:
        progress = await conn.fetchrow(
            "SELECT total_xp FROM season_user_progress "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
            active_season.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert progress["total_xp"] == 100
        daily_rows = await conn.fetch(
            "SELECT xp_date, base_xp FROM season_user_daily_xp "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
            "ORDER BY xp_date",
            active_season.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [(row["xp_date"], row["base_xp"]) for row in daily_rows] == [
            (day, 90),
            (day + timedelta(days=1), 10),
        ]
        ledger_rows = await conn.fetch(
            "SELECT delta_xp, base_xp, level_before, level_after, "
            "total_xp_after, source, task_key FROM season_xp_ledger "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 ORDER BY id",
            active_season.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert len(ledger_rows) == 11
        last_ledger = ledger_rows[-1]
        assert (
            last_ledger["delta_xp"],
            last_ledger["base_xp"],
            last_ledger["source"],
            last_ledger["task_key"],
        ) == (10, 10, "signin.daily", "signin.daily")
        capped_ledger = ledger_rows[9]
        assert (
            capped_ledger["delta_xp"],
            capped_ledger["base_xp"],
            capped_ledger["total_xp_after"],
        ) == (0, 0, 90)


async def test_grant_season_xp_caps_at_max_level(
    db_pool: asyncpg.Pool, active_season: season.ActiveSeason
) -> None:
    day = date(2026, 12, 30)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO season_user_progress "
            "(season_id, group_id, qq_id, total_xp) VALUES ($1, $2, $3, 3685)",
            active_season.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )

    result = await season.grant_season_xp(
        active_season,
        TEST_GROUP_ID,
        TEST_QQ,
        10,
        key="signin.daily",
        source="signin.daily",
        task_date=day,
    )
    assert result.base_xp_awarded == 5
    assert result.base_xp_capped is True
    assert result.capped is True
    assert result.daily_base_xp_after == 5
    assert result.level_before == 99
    assert result.level_after == 100
    assert result.total_xp_after == season.MAX_TOTAL_XP

    again = await season.grant_season_xp(
        active_season,
        TEST_GROUP_ID,
        TEST_QQ,
        10,
        key="signin.daily",
        source="signin.daily",
        task_date=day,
    )
    assert again.base_xp_awarded == 0
    assert again.base_xp_capped is True
    assert again.capped is True
    assert again.level_before == 100
    assert again.level_after == 100
    assert again.total_xp_after == season.MAX_TOTAL_XP

    async with db_pool.acquire() as conn:
        ledger_rows = await conn.fetch(
            "SELECT delta_xp, base_xp, level_before, level_after, total_xp_after "
            "FROM season_xp_ledger "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 ORDER BY id",
            active_season.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
        assert [
            (
                row["delta_xp"],
                row["base_xp"],
                row["level_before"],
                row["level_after"],
                row["total_xp_after"],
            )
            for row in ledger_rows
        ] == [(5, 5, 99, 100, 3690), (0, 0, 100, 100, 3690)]


async def test_grant_season_xp_crossing_artifact_level_formats_notice(
    db_pool: asyncpg.Pool, active_season: season.ActiveSeason
) -> None:
    day = date(2026, 12, 30)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO season_user_progress "
            "(season_id, group_id, qq_id, total_xp) VALUES ($1, $2, $3, 1285)",
            active_season.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )

    result = await season.grant_season_xp(
        active_season,
        TEST_GROUP_ID,
        TEST_QQ,
        10,
        key="signin.daily",
        source="signin.daily",
        task_date=day,
    )

    assert result.level_before == 49
    assert result.level_after == 50
    assert result.total_xp_after == 1295
    assert season.format_season_xp_text("旅人", result) == (
        "旅人赛季经验 + 10\n" + season.SEASON_ARTIFACT_UNLOCK_NOTICE
    )


async def test_list_week_signin_dates_filters_current_week_and_source(
    db_pool: asyncpg.Pool,
) -> None:
    today = date(2026, 12, 30)
    week_start = today - timedelta(days=today.weekday())
    rows = [
        (week_start, "GET", "signin"),
        (week_start + timedelta(days=2), "GET", "signin"),
        (week_start - timedelta(days=1), "GET", "signin"),
        (week_start + timedelta(days=3), "BUY", "signin"),
        (week_start + timedelta(days=4), "GET", "shop"),
        (week_start + timedelta(days=7), "GET", "signin"),
    ]
    async with db_pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, TEST_QQ, TEST_GROUP_ID)
        for day, kind, source in rows:
            created_at = datetime.combine(day, time(9, 0), tzinfo=TZ_SHANGHAI)
            await conn.execute(
                "INSERT INTO coin_ledger "
                "(group_id, qq_id, delta, balance_after, kind, source, created_at) "
                "VALUES ($1, $2, 100, 100, $3, $4, $5)",
                TEST_GROUP_ID,
                TEST_QQ,
                kind,
                source,
                created_at,
            )

    result = await signin.list_week_signin_dates(TEST_QQ, TEST_GROUP_ID, today)

    assert result == {week_start, week_start + timedelta(days=2)}
