from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from isekai.db import get_pool
from isekai.economy import (
    GOODS_COLUMNS,
    Goods,
    GoodsNotFoundError,
    ItemNotFoundError,
    add_item_tx,
    check_quantity,
    ensure_account_tx,
    goods_from_row,
)

if TYPE_CHECKING:
    from asyncpg import Connection

GM_SOURCE = "gm"
GM_ADJUST_LEDGER_KIND = "GM_ADJUST"
UNREGISTERED_GOODS_UUID_PREFIX = "unregistered:"
UNREGISTERED_GOODS_PARTITION = "未注册道具"


class GMError(Exception):
    pass


class GMUnavailableError(GMError):
    pass


class InvalidCoinAmountError(GMError):
    pass


@dataclass(frozen=True, slots=True)
class GoldAdjustResult:
    qq_id: int
    group_id: int
    balance_after: int


@dataclass(frozen=True, slots=True)
class ItemChangeResult:
    goods_name: str
    quantity_delta: int
    quantity_after: int


def _normalize_source(source: str) -> str:
    cleaned = source.strip()
    return cleaned or "item"


async def _find_active_goods_tx(conn: Connection, target: str) -> Goods | None:
    row = await conn.fetchrow(
        f"SELECT {GOODS_COLUMNS} FROM goods "
        "WHERE active = true AND (uuid = $1 OR name = $1) "
        "ORDER BY id LIMIT 1",
        target,
    )
    return goods_from_row(row) if row else None


async def _find_any_goods_tx(conn: Connection, target: str) -> Goods | None:
    row = await conn.fetchrow(
        f"SELECT {GOODS_COLUMNS} FROM goods "
        "WHERE uuid = $1 OR name = $1 "
        "ORDER BY active DESC, id LIMIT 1",
        target,
    )
    return goods_from_row(row) if row else None


async def _find_or_create_unregistered_goods_tx(conn: Connection, target: str) -> Goods:
    existing = await _find_any_goods_tx(conn, target)
    if existing is not None:
        return existing
    row = await conn.fetchrow(
        "INSERT INTO goods ("
        "uuid, name, price, description, discount, limit_time, daily_limit, "
        "daily_use_limit, is_passive, partition, icon, show_in_shop, active, "
        "updated_at"
        ") VALUES ($1, $2, 0, '', 1, 0, 0, 0, false, $3, '', false, false, now()) "
        "ON CONFLICT (name) DO UPDATE SET updated_at = now() "
        f"RETURNING {GOODS_COLUMNS}",
        f"{UNREGISTERED_GOODS_UUID_PREFIX}{target}",
        target,
        UNREGISTERED_GOODS_PARTITION,
    )
    return goods_from_row(row)


async def _find_inventory_item_tx(
    conn: Connection, group_id: int, qq_id: int, target: str
) -> tuple[int, str]:
    if target.isdigit():
        rows = await conn.fetch(
            "SELECT g.id, g.name FROM user_items i "
            "JOIN goods g ON g.id = i.goods_id "
            "WHERE i.group_id = $1 AND i.qq_id = $2 AND i.quantity > 0 "
            "ORDER BY g.id",
            group_id,
            qq_id,
        )
        index = int(target)
        if index < 1 or index > len(rows):
            raise ItemNotFoundError
        row = rows[index - 1]
        return int(row["id"]), str(row["name"])

    row = await conn.fetchrow(
        "SELECT g.id, g.name FROM user_items i "
        "JOIN goods g ON g.id = i.goods_id "
        "WHERE i.group_id = $1 AND i.qq_id = $2 AND i.quantity > 0 "
        "AND g.name = $3",
        group_id,
        qq_id,
        target,
    )
    if row is None:
        raise ItemNotFoundError
    return int(row["id"]), str(row["name"])


async def adjust_gold(
    qq_id: int,
    group_id: int,
    delta: int,
    *,
    source: str = GM_SOURCE,
) -> GoldAdjustResult:
    if delta == 0:
        raise InvalidCoinAmountError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        account = await ensure_account_tx(conn, qq_id, group_id)
        row = await conn.fetchrow(
            "UPDATE user_accounts "
            "SET gold = gold + $1, "
            "earned_gold = earned_gold + CASE WHEN $1 > 0 THEN $1 ELSE 0 END, "
            "spent_gold = spent_gold + CASE WHEN $1 < 0 THEN -$1 ELSE 0 END, "
            "updated_at = now() "
            "WHERE group_id = $2 AND qq_id = $3 RETURNING gold",
            delta,
            account.group_id,
            account.qq_id,
        )
        if row is None:
            raise GMUnavailableError
        balance_after = int(row["gold"])
        await conn.execute(
            "INSERT INTO coin_ledger "
            "(group_id, qq_id, delta, balance_after, kind, source) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            account.group_id,
            account.qq_id,
            delta,
            balance_after,
            GM_ADJUST_LEDGER_KIND,
            source.strip() or GM_SOURCE,
        )
    return GoldAdjustResult(
        qq_id=account.qq_id,
        group_id=account.group_id,
        balance_after=balance_after,
    )


async def add_item_allow_unregistered(
    qq_id: int,
    group_id: int,
    target: str,
    quantity: int,
    *,
    source: str = GM_SOURCE,
) -> ItemChangeResult:
    cleaned = target.strip()
    if not cleaned:
        raise GoodsNotFoundError
    check_quantity(quantity)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        account = await ensure_account_tx(conn, qq_id, group_id)
        goods = await _find_active_goods_tx(conn, cleaned)
        if goods is None:
            goods = await _find_or_create_unregistered_goods_tx(conn, cleaned)
        quantity_after = await add_item_tx(
            conn=conn,
            group_id=account.group_id,
            qq_id=account.qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind=_normalize_source(source),
        )
    return ItemChangeResult(
        goods_name=goods.name,
        quantity_delta=quantity,
        quantity_after=quantity_after,
    )


async def consume_item(
    qq_id: int,
    group_id: int,
    target: str,
    quantity: int,
    *,
    source: str = GM_SOURCE,
) -> ItemChangeResult:
    cleaned = target.strip()
    if not cleaned:
        raise ItemNotFoundError
    check_quantity(quantity)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        account = await ensure_account_tx(conn, qq_id, group_id)
        goods_id, goods_name = await _find_inventory_item_tx(
            conn, account.group_id, account.qq_id, cleaned
        )
        row = await conn.fetchrow(
            "UPDATE user_items SET quantity = quantity - $1, updated_at = now() "
            "WHERE group_id = $2 AND qq_id = $3 AND goods_id = $4 AND quantity >= $1 "
            "RETURNING quantity",
            quantity,
            account.group_id,
            account.qq_id,
            goods_id,
        )
        if row is None:
            raise ItemNotFoundError
        quantity_after = int(row["quantity"])
        if quantity_after == 0:
            await conn.execute(
                "DELETE FROM user_items "
                "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3",
                account.group_id,
                account.qq_id,
                goods_id,
            )
        await conn.execute(
            "INSERT INTO item_ledger "
            "(group_id, qq_id, goods_id, quantity, gold, kind) "
            "VALUES ($1, $2, $3, $4, 0, $5)",
            account.group_id,
            account.qq_id,
            goods_id,
            -quantity,
            _normalize_source(source),
        )
    return ItemChangeResult(
        goods_name=goods_name,
        quantity_delta=-quantity,
        quantity_after=quantity_after,
    )
