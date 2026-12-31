from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from isekai.db import get_pool
from isekai.economy import (
    GOODS_COLUMNS,
    DailyLimitError,
    Goods,
    ItemNotFoundError,
    ShopError,
    check_quantity,
    ensure_account_tx,
    goods_from_row,
    today_start_shanghai,
)

if TYPE_CHECKING:
    from datetime import date

    from asyncpg import Connection, Record


@dataclass(slots=True)
class UseContext:
    conn: Connection
    group_id: int
    qq_id: int
    goods: Goods
    quantity: int
    text: str = ""
    extra: dict[str, object] = field(default_factory=dict)


UseHandler = Callable[[UseContext], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class ItemEffectSpec:
    handler: UseHandler
    max_quantity: int = 1
    supports_batch: bool = False
    use_hint: str = ""


@dataclass(frozen=True, slots=True)
class BagItem:
    goods: Goods
    bag_quantity: int


@dataclass(frozen=True, slots=True)
class UseResult:
    goods_name: str
    quantity: int
    message: str


_REGISTRY: dict[str, ItemEffectSpec] = {}


def register_item_effect(
    uuid: str,
    *,
    max_quantity: int = 1,
    supports_batch: bool = False,
    use_hint: str = "",
) -> Callable[[UseHandler], UseHandler]:
    def decorator(handler: UseHandler) -> UseHandler:
        _REGISTRY[uuid] = ItemEffectSpec(
            handler=handler,
            max_quantity=max_quantity,
            supports_batch=supports_batch,
            use_hint=use_hint,
        )
        return handler

    return decorator


def find_item_effect(uuid: str) -> ItemEffectSpec | None:
    return _REGISTRY.get(uuid)


def _bag_item_from_row(row: Record) -> BagItem:
    return BagItem(
        goods=goods_from_row(row),
        bag_quantity=int(row["bag_quantity"]),
    )


async def _find_bag_item_tx(
    conn: Connection, group_id: int, qq_id: int, target: str
) -> BagItem:
    base_sql = (
        f"SELECT {GOODS_COLUMNS}, i.quantity AS bag_quantity "
        "FROM user_items i JOIN goods g ON g.id = i.goods_id "
        "WHERE i.group_id = $1 AND i.qq_id = $2 AND i.quantity > 0 "
    )
    if target.isdigit():
        rows = await conn.fetch(f"{base_sql}ORDER BY g.id", group_id, qq_id)
        index = int(target)
        if 1 <= index <= len(rows):
            return _bag_item_from_row(rows[index - 1])
        raise ItemNotFoundError

    row = await conn.fetchrow(
        f"{base_sql}AND (g.name = $3 OR g.uuid = $3) "
        "ORDER BY (g.name = $3) DESC, g.id LIMIT 1",
        group_id,
        qq_id,
        target,
    )
    if row is None:
        raise ItemNotFoundError
    return _bag_item_from_row(row)


async def _reserve_daily_use_tx(  # noqa: PLR0913
    *,
    conn: Connection,
    group_id: int,
    qq_id: int,
    goods_id: int,
    quantity: int,
    limit: int,
    use_date: date,
) -> None:
    await conn.execute(
        "INSERT INTO user_item_daily_uses "
        "(group_id, qq_id, goods_id, use_date, used_count) "
        "VALUES ($1, $2, $3, $4, 0) "
        "ON CONFLICT (group_id, qq_id, goods_id, use_date) DO NOTHING",
        group_id,
        qq_id,
        goods_id,
        use_date,
    )
    used_before = await conn.fetchval(
        "SELECT used_count FROM user_item_daily_uses "
        "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3 AND use_date = $4 "
        "FOR UPDATE",
        group_id,
        qq_id,
        goods_id,
        use_date,
    )
    if int(used_before) + quantity > limit:
        raise DailyLimitError("今天的道具使用次数已达限制了喔!")
    await conn.execute(
        "UPDATE user_item_daily_uses SET used_count = used_count + $5, "
        "updated_at = now() "
        "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3 AND use_date = $4",
        group_id,
        qq_id,
        goods_id,
        use_date,
        quantity,
    )


async def _consume_bag_item_tx(
    conn: Connection, group_id: int, qq_id: int, goods_id: int, quantity: int
) -> None:
    remaining = await conn.fetchval(
        "UPDATE user_items SET quantity = quantity - $1, updated_at = now() "
        "WHERE group_id = $2 AND qq_id = $3 AND goods_id = $4 AND quantity >= $1 "
        "RETURNING quantity",
        quantity,
        group_id,
        qq_id,
        goods_id,
    )
    if remaining is None:
        raise ItemNotFoundError
    if int(remaining) == 0:
        await conn.execute(
            "DELETE FROM user_items "
            "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3",
            group_id,
            qq_id,
            goods_id,
        )
    await conn.execute(
        "INSERT INTO item_ledger (group_id, qq_id, goods_id, quantity, gold, kind) "
        "VALUES ($1, $2, $3, $4, 0, 'USE')",
        group_id,
        qq_id,
        goods_id,
        quantity,
    )


def _check_use_spec(spec: ItemEffectSpec, quantity: int, text: str) -> str | None:
    if spec.use_hint and not text.strip():
        return spec.use_hint
    if quantity > spec.max_quantity or (quantity > 1 and not spec.supports_batch):
        raise ShopError("这个道具单次使用数量超过限制了...")
    return None


async def use_item(
    qq_id: int, group_id: int, target: str, quantity: int = 1, text: str = ""
) -> UseResult:
    check_quantity(quantity)
    target = target.strip()
    if not target:
        raise ItemNotFoundError

    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        bag_item = await _find_bag_item_tx(conn, group_id, qq_id, target)
        goods = bag_item.goods
        if bag_item.bag_quantity < quantity:
            raise ItemNotFoundError
        if not goods.active:
            raise ShopError("该道具已停用")
        if goods.is_passive:
            raise ShopError("该道具是被动道具，无法主动使用")

        spec = find_item_effect(goods.uuid)
        if spec is None:
            return UseResult(
                goods_name=goods.name,
                quantity=quantity,
                message=(
                    f"「{goods.name}」的使用效果将在后续玩法模块上线后开放，"
                    "本次未消耗道具。"
                ),
            )

        early_message = _check_use_spec(spec, quantity, text)
        if early_message is not None:
            return UseResult(
                goods_name=goods.name, quantity=quantity, message=early_message
            )
        if goods.daily_use_limit > 0:
            await _reserve_daily_use_tx(
                conn=conn,
                group_id=group_id,
                qq_id=qq_id,
                goods_id=goods.id,
                quantity=quantity,
                limit=goods.daily_use_limit,
                use_date=today_start_shanghai().date(),
            )

        await _consume_bag_item_tx(conn, group_id, qq_id, goods.id, quantity)
        use_ctx = UseContext(
            conn=conn,
            group_id=group_id,
            qq_id=qq_id,
            goods=goods,
            quantity=quantity,
            text=text.strip(),
        )
        message = await spec.handler(use_ctx)
        return UseResult(
            goods_name=goods.name,
            quantity=quantity,
            message=message or f"使用道具 {goods.name} ×{quantity} 成功！",
        )
