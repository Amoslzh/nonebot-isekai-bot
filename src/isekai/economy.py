from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from isekai.db import get_pool

if TYPE_CHECKING:
    from asyncpg import Connection, Record

TZ_SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_QUANTITY = 999
SHOP_ITEMS_PER_PAGE = 5
RANK_DEFAULT_LIMIT = 10
RANK_MAX_LIMIT = 50
INT64_MAX = 2**63 - 1

GOODS_COLUMNS = (
    "id, uuid, name, price, description, discount, limit_time, "
    "daily_limit, daily_use_limit, is_passive, partition, active, show_in_shop"
)
ON_SALE_WHERE = (
    "active = true AND show_in_shop = true "
    "AND (limit_time = 0 OR limit_time >= EXTRACT(EPOCH FROM now()))"
)


class ShopError(Exception):
    default_message = "商店系统出错了，请稍后再试"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)


class GoodsNotFoundError(ShopError):
    default_message = "道具名称或编号不存在..."


class ItemNotFoundError(ShopError):
    default_message = "没有找到道具或道具数量不足..."


class InsufficientGoldError(ShopError):
    default_message = "糟糕! 你的星尘好像不太够哦..."


class DailyLimitError(ShopError):
    default_message = "今天的购买已达限制了喔!"


class InvalidQuantityError(ShopError):
    default_message = "数量必须大于0"


class QuantityTooLargeError(ShopError):
    default_message = "单次数量不能超过999"


class MailNotFoundError(ShopError):
    default_message = "没有找到这封邮件，请发送 我的邮箱 查看未领取邮件。"


class InvalidTradeUserError(ShopError):
    default_message = "请在群里 @ 一个成员"


class CannotTradeSelfError(ShopError):
    default_message = "不能和自己交易"


class InvalidPriceError(ShopError):
    default_message = "单价必须大于0"


class ListingNotFoundError(ShopError):
    default_message = "没有找到这个上架道具或库存不足"


@dataclass(frozen=True, slots=True)
class Account:
    qq_id: int
    group_id: int
    gold: int
    earned_gold: int
    spent_gold: int


@dataclass(frozen=True, slots=True)
class Goods:
    id: int
    uuid: str
    name: str
    price: int
    description: str
    discount: float
    limit_time: int
    daily_limit: int
    daily_use_limit: int
    is_passive: bool
    partition: str
    active: bool
    show_in_shop: bool

    @property
    def unit_price(self) -> int:
        if self.discount <= 0:
            return 0
        return math.floor(self.price * self.discount + 0.5)


@dataclass(frozen=True, slots=True)
class InventoryItem:
    goods_id: int
    uuid: str
    name: str
    quantity: int
    description: str
    is_passive: bool


@dataclass(frozen=True, slots=True)
class MailItem:
    goods_id: int
    name: str
    quantity: int


@dataclass(frozen=True, slots=True)
class Mail:
    id: int
    title: str
    source: str
    items: list[MailItem]


@dataclass(frozen=True, slots=True)
class PurchaseResult:
    goods_name: str
    quantity: int
    cost: int
    balance_after: int


@dataclass(frozen=True, slots=True)
class MailClaimResult:
    mail: Mail


@dataclass(frozen=True, slots=True)
class GoldTransferResult:
    from_qq_id: int
    to_qq_id: int
    amount: int
    from_balance_after: int
    to_balance_after: int


@dataclass(frozen=True, slots=True)
class ItemTransferResult:
    from_qq_id: int
    to_qq_id: int
    goods_name: str
    quantity: int
    from_quantity_after: int
    to_quantity_after: int


@dataclass(frozen=True, slots=True)
class PlayerShopListing:
    id: int
    group_id: int
    seller_qq_id: int
    goods_id: int
    goods_uuid: str
    goods_name: str
    quantity: int
    price: int


@dataclass(frozen=True, slots=True)
class PlayerShopPurchaseResult:
    seller_qq_id: int
    buyer_qq_id: int
    goods_name: str
    quantity: int
    cost: int
    buyer_balance_after: int
    seller_balance_after: int


@dataclass(frozen=True, slots=True)
class RankEntry:
    qq_id: int
    gold: int


@dataclass(frozen=True, slots=True)
class RankResult:
    entries: list[RankEntry]
    my_rank: int


def goods_from_row(row: Record) -> Goods:
    return Goods(
        id=int(row["id"]),
        uuid=str(row["uuid"]),
        name=str(row["name"]),
        price=int(row["price"]),
        description=str(row["description"]),
        discount=float(row["discount"]),
        limit_time=int(row["limit_time"]),
        daily_limit=int(row["daily_limit"]),
        daily_use_limit=int(row["daily_use_limit"]),
        is_passive=bool(row["is_passive"]),
        partition=str(row["partition"]),
        active=bool(row["active"]),
        show_in_shop=bool(row["show_in_shop"]),
    )


def check_quantity(quantity: int) -> None:
    if quantity <= 0:
        raise InvalidQuantityError
    if quantity > MAX_QUANTITY:
        raise QuantityTooLargeError


def today_start_shanghai(now: datetime | None = None) -> datetime:
    current = now.astimezone(TZ_SHANGHAI) if now else datetime.now(TZ_SHANGHAI)
    return current.replace(hour=0, minute=0, second=0, microsecond=0)


async def ensure_account_tx(conn: Connection, qq_id: int, group_id: int) -> Account:
    row = await conn.fetchrow(
        "INSERT INTO user_accounts (group_id, qq_id) VALUES ($1, $2) "
        "ON CONFLICT (group_id, qq_id) DO UPDATE SET updated_at = now() "
        "RETURNING group_id, qq_id, gold, earned_gold, spent_gold",
        group_id,
        qq_id,
    )
    if group_id > 0:
        await conn.execute(
            "INSERT INTO account_groups (qq_id, group_id) VALUES ($1, $2) "
            "ON CONFLICT (qq_id, group_id) DO UPDATE SET last_seen_at = now()",
            qq_id,
            group_id,
        )
    return Account(
        qq_id=int(row["qq_id"]),
        group_id=int(row["group_id"]),
        gold=int(row["gold"]),
        earned_gold=int(row["earned_gold"]),
        spent_gold=int(row["spent_gold"]),
    )


async def change_gold_tx(  # noqa: PLR0913
    conn: Connection,
    group_id: int,
    qq_id: int,
    delta: int,
    *,
    kind: str,
    source: str = "shop",
) -> int:
    if delta < 0:
        row = await conn.fetchrow(
            "UPDATE user_accounts "
            "SET gold = gold + $1, spent_gold = spent_gold + $2, updated_at = now() "
            "WHERE group_id = $3 AND qq_id = $4 AND gold >= $2 RETURNING gold",
            delta,
            -delta,
            group_id,
            qq_id,
        )
    else:
        row = await conn.fetchrow(
            "UPDATE user_accounts "
            "SET gold = gold + $1, earned_gold = earned_gold + $1, updated_at = now() "
            "WHERE group_id = $2 AND qq_id = $3 RETURNING gold",
            delta,
            group_id,
            qq_id,
        )
    if row is None:
        raise InsufficientGoldError
    balance_after = int(row["gold"])
    await conn.execute(
        "INSERT INTO coin_ledger (group_id, qq_id, delta, balance_after, kind, source) "
        "VALUES ($1, $2, $3, $4, $5, $6)",
        group_id,
        qq_id,
        delta,
        balance_after,
        kind,
        source,
    )
    return balance_after


async def add_item_tx(  # noqa: PLR0913
    *,
    conn: Connection,
    group_id: int,
    qq_id: int,
    goods_id: int,
    quantity: int,
    kind: str,
    gold: int = 0,
) -> int:
    qty_after = await conn.fetchval(
        "INSERT INTO user_items (group_id, qq_id, goods_id, quantity) "
        "VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (group_id, qq_id, goods_id) "
        "DO UPDATE SET quantity = user_items.quantity + EXCLUDED.quantity, "
        "updated_at = now() RETURNING quantity",
        group_id,
        qq_id,
        goods_id,
        quantity,
    )
    await conn.execute(
        "INSERT INTO item_ledger (group_id, qq_id, goods_id, quantity, gold, kind) "
        "VALUES ($1, $2, $3, $4, $5, $6)",
        group_id,
        qq_id,
        goods_id,
        quantity,
        gold,
        kind,
    )
    return int(qty_after)


async def find_goods_by_name_tx(
    conn: Connection, target: str, *, on_sale_only: bool = False
) -> Goods | None:
    where = f"({ON_SALE_WHERE}) AND " if on_sale_only else ""
    row = await conn.fetchrow(
        f"SELECT {GOODS_COLUMNS} FROM goods WHERE {where}(name = $1 OR uuid = $1) "
        "ORDER BY (name = $1) DESC, id LIMIT 1",
        target.strip(),
    )
    return goods_from_row(row) if row else None


async def grant_item_tx(  # noqa: PLR0913
    *,
    conn: Connection,
    group_id: int,
    qq_id: int,
    target: str,
    quantity: int,
    kind: str,
) -> Goods:
    check_quantity(quantity)
    goods = await find_goods_by_name_tx(conn, target)
    if goods is None:
        raise GoodsNotFoundError
    await add_item_tx(
        conn=conn,
        group_id=group_id,
        qq_id=qq_id,
        goods_id=goods.id,
        quantity=quantity,
        kind=kind,
    )
    return goods


async def _list_shop_goods_tx(conn: Connection) -> list[Goods]:
    rows = await conn.fetch(
        f"SELECT {GOODS_COLUMNS} FROM goods WHERE {ON_SALE_WHERE} ORDER BY id"
    )
    return [goods_from_row(r) for r in rows]


async def list_shop_goods() -> list[Goods]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await _list_shop_goods_tx(conn)


async def get_account(qq_id: int, group_id: int) -> Account:
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        return await ensure_account_tx(conn, qq_id, group_id)


async def list_inventory(qq_id: int, group_id: int) -> list[InventoryItem]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT g.id, g.uuid, g.name, i.quantity, g.description, g.is_passive "
            "FROM user_items i JOIN goods g ON g.id = i.goods_id "
            "WHERE i.group_id = $1 AND i.qq_id = $2 AND i.quantity > 0 "
            "ORDER BY g.id",
            group_id,
            qq_id,
        )
    return [
        InventoryItem(
            goods_id=int(r["id"]),
            uuid=str(r["uuid"]),
            name=str(r["name"]),
            quantity=int(r["quantity"]),
            description=str(r["description"]),
            is_passive=bool(r["is_passive"]),
        )
        for r in rows
    ]


async def buy_item(
    qq_id: int, group_id: int, target: str, quantity: int = 1
) -> PurchaseResult:
    check_quantity(quantity)
    target = target.strip()
    if not target:
        raise GoodsNotFoundError

    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        shop_goods = await _list_shop_goods_tx(conn)
        goods: Goods | None = None
        if target.isdigit():
            index = int(target)
            if 1 <= index <= len(shop_goods):
                goods = shop_goods[index - 1]
        else:
            goods = next((g for g in shop_goods if target in (g.name, g.uuid)), None)
        if goods is None or not goods.active:
            raise GoodsNotFoundError

        if goods.daily_limit > 0:
            bought = await conn.fetchval(
                "SELECT COALESCE(SUM(quantity), 0) FROM item_ledger "
                "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3 "
                "AND kind = 'BUY' AND created_at >= $4",
                group_id,
                qq_id,
                goods.id,
                today_start_shanghai(),
            )
            if int(bought) + quantity > goods.daily_limit:
                raise DailyLimitError

        cost = goods.unit_price * quantity
        row = await conn.fetchrow(
            "UPDATE user_accounts "
            "SET gold = gold - $1, spent_gold = spent_gold + $1, updated_at = now() "
            "WHERE group_id = $2 AND qq_id = $3 AND gold >= $1 RETURNING gold",
            cost,
            group_id,
            qq_id,
        )
        if row is None:
            raise InsufficientGoldError
        balance_after = int(row["gold"])
        await add_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind="BUY",
            gold=cost,
        )
        await conn.execute(
            "INSERT INTO coin_ledger "
            "(group_id, qq_id, delta, balance_after, kind, source) "
            "VALUES ($1, $2, $3, $4, 'BUY', 'shop')",
            group_id,
            qq_id,
            -cost,
            balance_after,
        )
        return PurchaseResult(
            goods_name=goods.name,
            quantity=quantity,
            cost=cost,
            balance_after=balance_after,
        )


async def _mail_items_tx(conn: Connection, mail_id: int) -> list[MailItem]:
    rows = await conn.fetch(
        "SELECT g.id, g.name, mi.quantity FROM system_mail_items mi "
        "JOIN goods g ON g.id = mi.goods_id WHERE mi.mail_id = $1 ORDER BY mi.goods_id",
        mail_id,
    )
    return [
        MailItem(
            goods_id=int(r["id"]),
            name=str(r["name"]),
            quantity=int(r["quantity"]),
        )
        for r in rows
    ]


async def list_mails(qq_id: int, group_id: int) -> list[Mail]:
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        rows = await conn.fetch(
            "SELECT id, title, source FROM system_mails "
            "WHERE group_id = $1 AND qq_id = $2 AND claimed_at IS NULL "
            "ORDER BY created_at ASC, id ASC",
            group_id,
            qq_id,
        )
        return [
            Mail(
                id=int(r["id"]),
                title=str(r["title"]).strip() or "系统邮件",
                source=str(r["source"]),
                items=await _mail_items_tx(conn, int(r["id"])),
            )
            for r in rows
        ]


async def claim_mail(qq_id: int, group_id: int, index: int) -> MailClaimResult:
    if index <= 0:
        raise MailNotFoundError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        row = await conn.fetchrow(
            "SELECT id, title, source FROM system_mails "
            "WHERE group_id = $1 AND qq_id = $2 AND claimed_at IS NULL "
            "ORDER BY created_at ASC, id ASC OFFSET $3 LIMIT 1 FOR UPDATE",
            group_id,
            qq_id,
            index - 1,
        )
        if row is None:
            raise MailNotFoundError
        mail_id = int(row["id"])
        items = await _mail_items_tx(conn, mail_id)
        for item in items:
            await add_item_tx(
                conn=conn,
                group_id=group_id,
                qq_id=qq_id,
                goods_id=item.goods_id,
                quantity=item.quantity,
                kind=_mail_ledger_kind(str(row["source"])),
            )
        status = await conn.execute(
            "UPDATE system_mails SET claimed_at = now(), updated_at = now() "
            "WHERE id = $1 AND group_id = $2 AND qq_id = $3 AND claimed_at IS NULL",
            mail_id,
            group_id,
            qq_id,
        )
        if status != "UPDATE 1":
            raise MailNotFoundError
        mail = Mail(
            id=mail_id,
            title=str(row["title"]).strip() or "系统邮件",
            source=str(row["source"]),
            items=items,
        )
        return MailClaimResult(mail=mail)


def _mail_ledger_kind(source: str) -> str:
    source = source.strip()
    return f"{source}_CLAIM" if source else "SYSTEM_MAIL_CLAIM"


def _validate_trade_users(from_qq_id: int, to_qq_id: int, group_id: int) -> None:
    if from_qq_id <= 0 or to_qq_id <= 0 or group_id <= 0:
        raise InvalidTradeUserError
    if from_qq_id == to_qq_id:
        raise CannotTradeSelfError


async def _ensure_trade_accounts_tx(
    conn: Connection, from_qq_id: int, to_qq_id: int, group_id: int
) -> tuple[Account, Account]:
    _validate_trade_users(from_qq_id, to_qq_id, group_id)
    first_qq_id, second_qq_id = sorted((from_qq_id, to_qq_id))
    first = await ensure_account_tx(conn, first_qq_id, group_id)
    second = await ensure_account_tx(conn, second_qq_id, group_id)
    if first_qq_id == from_qq_id:
        return first, second
    return second, first


async def _find_bag_item_for_update_tx(
    conn: Connection, group_id: int, qq_id: int, target: str
) -> tuple[Goods, int]:
    row = await conn.fetchrow(
        f"SELECT {GOODS_COLUMNS}, i.quantity AS bag_quantity "
        "FROM user_items i JOIN goods g ON g.id = i.goods_id "
        "WHERE i.group_id = $1 AND i.qq_id = $2 AND i.quantity > 0 "
        "AND (g.name = $3 OR g.uuid = $3) "
        "ORDER BY (g.name = $3) DESC, g.id LIMIT 1 FOR UPDATE OF i",
        group_id,
        qq_id,
        target,
    )
    if row is None:
        raise ItemNotFoundError
    return goods_from_row(row), int(row["bag_quantity"])


async def decrement_item_tx(  # noqa: PLR0913
    *,
    conn: Connection,
    group_id: int,
    qq_id: int,
    goods_id: int,
    quantity: int,
    kind: str,
) -> int:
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
    remaining_int = int(remaining)
    if remaining_int == 0:
        await conn.execute(
            "DELETE FROM user_items "
            "WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3",
            group_id,
            qq_id,
            goods_id,
        )
    await conn.execute(
        "INSERT INTO item_ledger (group_id, qq_id, goods_id, quantity, gold, kind) "
        "VALUES ($1, $2, $3, $4, 0, $5)",
        group_id,
        qq_id,
        goods_id,
        -quantity,
        kind,
    )
    return remaining_int


def _listing_from_row(row: Record) -> PlayerShopListing:
    return PlayerShopListing(
        id=int(row["listing_id"]),
        group_id=int(row["group_id"]),
        seller_qq_id=int(row["seller_qq_id"]),
        goods_id=int(row["goods_id"]),
        goods_uuid=str(row["goods_uuid"]),
        goods_name=str(row["goods_name"]),
        quantity=int(row["quantity"]),
        price=int(row["price"]),
    )


def _player_shop_select_sql() -> str:
    return (
        "SELECT l.id AS listing_id, l.group_id, l.seller_qq_id, "
        "g.id AS goods_id, g.uuid AS goods_uuid, g.name AS goods_name, "
        "l.quantity, l.price "
        "FROM player_shop_listings l JOIN goods g ON g.id = l.goods_id "
    )


async def _find_listing_for_update_tx(
    conn: Connection, group_id: int, seller_qq_id: int, target: str
) -> PlayerShopListing:
    row = await conn.fetchrow(
        f"{_player_shop_select_sql()}WHERE l.group_id = $1 AND l.seller_qq_id = $2 "
        "AND l.active = true AND l.quantity > 0 AND (g.name = $3 OR g.uuid = $3) "
        "ORDER BY (g.name = $3) DESC, l.id LIMIT 1 FOR UPDATE OF l",
        group_id,
        seller_qq_id,
        target,
    )
    if row is None:
        raise ListingNotFoundError
    return _listing_from_row(row)


async def transfer_gold(
    from_qq_id: int, to_qq_id: int, group_id: int, amount: int
) -> GoldTransferResult:
    _validate_trade_users(from_qq_id, to_qq_id, group_id)
    if amount <= 0 or amount > INT64_MAX:
        raise InvalidQuantityError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        from_account, to_account = await _ensure_trade_accounts_tx(
            conn, from_qq_id, to_qq_id, group_id
        )
        from_balance_after = await change_gold_tx(
            conn,
            group_id,
            from_account.qq_id,
            -amount,
            kind="TRANSFER_OUT",
            source="player_trade",
        )
        to_balance_after = await change_gold_tx(
            conn,
            group_id,
            to_account.qq_id,
            amount,
            kind="TRANSFER_IN",
            source="player_trade",
        )
        return GoldTransferResult(
            from_qq_id=from_account.qq_id,
            to_qq_id=to_account.qq_id,
            amount=amount,
            from_balance_after=from_balance_after,
            to_balance_after=to_balance_after,
        )


async def transfer_item(
    from_qq_id: int, to_qq_id: int, group_id: int, target: str, quantity: int
) -> ItemTransferResult:
    _validate_trade_users(from_qq_id, to_qq_id, group_id)
    target = target.strip()
    if not target:
        raise ItemNotFoundError
    check_quantity(quantity)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        from_account, to_account = await _ensure_trade_accounts_tx(
            conn, from_qq_id, to_qq_id, group_id
        )
        goods, bag_quantity = await _find_bag_item_for_update_tx(
            conn, group_id, from_account.qq_id, target
        )
        if bag_quantity < quantity:
            raise ItemNotFoundError
        from_quantity_after = await decrement_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=from_account.qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind="TRANSFER_OUT",
        )
        to_quantity_after = await add_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=to_account.qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind="TRANSFER_IN",
        )
        return ItemTransferResult(
            from_qq_id=from_account.qq_id,
            to_qq_id=to_account.qq_id,
            goods_name=goods.name,
            quantity=quantity,
            from_quantity_after=from_quantity_after,
            to_quantity_after=to_quantity_after,
        )


async def list_player_shop(seller_qq_id: int, group_id: int) -> list[PlayerShopListing]:
    if seller_qq_id <= 0 or group_id <= 0:
        raise InvalidTradeUserError
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"{_player_shop_select_sql()}WHERE l.group_id = $1 "
            "AND l.seller_qq_id = $2 AND l.active = true "
            "AND l.quantity > 0 ORDER BY l.id",
            group_id,
            seller_qq_id,
        )
    return [_listing_from_row(r) for r in rows]


async def upsert_player_shop_listing(
    seller_qq_id: int, group_id: int, target: str, quantity: int, price: int
) -> PlayerShopListing:
    if seller_qq_id <= 0 or group_id <= 0:
        raise InvalidTradeUserError
    target = target.strip()
    if not target:
        raise ItemNotFoundError
    check_quantity(quantity)
    if price <= 0 or price > INT64_MAX:
        raise InvalidPriceError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, seller_qq_id, group_id)
        goods, bag_quantity = await _find_bag_item_for_update_tx(
            conn, group_id, seller_qq_id, target
        )
        if bag_quantity < quantity:
            raise ItemNotFoundError
        await decrement_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=seller_qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind="PLAYER_SHOP_LIST",
        )
        row = await conn.fetchrow(
            "INSERT INTO player_shop_listings "
            "(group_id, seller_qq_id, goods_id, quantity, price) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (group_id, seller_qq_id, goods_id) WHERE active = true "
            "DO UPDATE SET "
            "quantity = player_shop_listings.quantity + EXCLUDED.quantity, "
            "price = EXCLUDED.price, updated_at = now() "
            "RETURNING id AS listing_id, group_id, seller_qq_id, goods_id, "
            "quantity, price",
            group_id,
            seller_qq_id,
            goods.id,
            quantity,
            price,
        )
        return PlayerShopListing(
            id=int(row["listing_id"]),
            group_id=int(row["group_id"]),
            seller_qq_id=int(row["seller_qq_id"]),
            goods_id=int(row["goods_id"]),
            goods_uuid=goods.uuid,
            goods_name=goods.name,
            quantity=int(row["quantity"]),
            price=int(row["price"]),
        )


async def cancel_player_shop_listing(
    seller_qq_id: int, group_id: int, target: str
) -> PlayerShopListing:
    if seller_qq_id <= 0 or group_id <= 0:
        raise InvalidTradeUserError
    target = target.strip()
    if not target:
        raise ItemNotFoundError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, seller_qq_id, group_id)
        listing = await _find_listing_for_update_tx(
            conn, group_id, seller_qq_id, target
        )
        await conn.execute(
            "UPDATE player_shop_listings "
            "SET quantity = 0, active = false, updated_at = now() WHERE id = $1",
            listing.id,
        )
        await add_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=seller_qq_id,
            goods_id=listing.goods_id,
            quantity=listing.quantity,
            kind="PLAYER_SHOP_CANCEL",
        )
        return listing


async def buy_player_shop_item(
    buyer_qq_id: int, seller_qq_id: int, group_id: int, target: str, quantity: int
) -> PlayerShopPurchaseResult:
    _validate_trade_users(buyer_qq_id, seller_qq_id, group_id)
    target = target.strip()
    if not target:
        raise ListingNotFoundError
    check_quantity(quantity)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        buyer_account, seller_account = await _ensure_trade_accounts_tx(
            conn, buyer_qq_id, seller_qq_id, group_id
        )
        listing = await _find_listing_for_update_tx(
            conn, group_id, seller_account.qq_id, target
        )
        if listing.quantity < quantity:
            raise ListingNotFoundError
        if listing.price > INT64_MAX // quantity:
            raise InvalidPriceError
        cost = listing.price * quantity
        buyer_balance_after = await change_gold_tx(
            conn,
            group_id,
            buyer_account.qq_id,
            -cost,
            kind="PLAYER_SHOP_BUY",
            source="player_shop",
        )
        seller_balance_after = await change_gold_tx(
            conn,
            group_id,
            seller_account.qq_id,
            cost,
            kind="PLAYER_SHOP_SELL",
            source="player_shop",
        )
        remaining = listing.quantity - quantity
        await conn.execute(
            "UPDATE player_shop_listings "
            "SET quantity = $1, active = $2, updated_at = now() WHERE id = $3",
            remaining,
            remaining > 0,
            listing.id,
        )
        await add_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=buyer_account.qq_id,
            goods_id=listing.goods_id,
            quantity=quantity,
            kind="PLAYER_SHOP_BUY",
            gold=cost,
        )
        return PlayerShopPurchaseResult(
            seller_qq_id=seller_account.qq_id,
            buyer_qq_id=buyer_account.qq_id,
            goods_name=listing.goods_name,
            quantity=quantity,
            cost=cost,
            buyer_balance_after=buyer_balance_after,
            seller_balance_after=seller_balance_after,
        )


async def gold_rank(
    group_id: int, limit: int = RANK_DEFAULT_LIMIT, current_qq_id: int = 0
) -> RankResult:
    if limit <= 0:
        limit = RANK_DEFAULT_LIMIT
    limit = min(limit, RANK_MAX_LIMIT)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        if current_qq_id > 0:
            await ensure_account_tx(conn, current_qq_id, group_id)
        rows = await conn.fetch(
            "SELECT qq_id, gold FROM user_accounts WHERE group_id = $1 "
            "ORDER BY gold DESC, qq_id ASC",
            group_id,
        )
    entries: list[RankEntry] = []
    my_rank = 0
    for index, row in enumerate(rows, 1):
        qq_id = int(row["qq_id"])
        if current_qq_id > 0 and qq_id == current_qq_id:
            my_rank = index
        if len(entries) < limit:
            entries.append(RankEntry(qq_id=qq_id, gold=int(row["gold"])))
    return RankResult(entries=entries, my_rank=my_rank)
