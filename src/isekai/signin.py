from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from isekai.db import get_pool
from isekai.economy import (
    TZ_SHANGHAI,
    add_item_tx,
    change_gold_tx,
    ensure_account_tx,
    find_goods_by_name_tx,
)

if TYPE_CHECKING:
    from asyncpg import Connection

SIGNIN_REWARD_GOLD = 100
SIGNIN_NEWBIE_GIFT_GOLD = 3000
SIGNIN_NEWBIE_GIFT_SOURCE = "SIGNIN_NEWBIE_GIFT"
SIGNIN_NEWBIE_GIFT_CLAIM_KEY = "signin.newbie_gift_claimed"


class SigninError(Exception):
    default_message = "签到失败了，请稍后再试"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)


@dataclass(frozen=True, slots=True)
class NewbieGiftSpec:
    goods_uuid: str
    quantity: int


SIGNIN_NEWBIE_GIFT_ITEMS = (
    NewbieGiftSpec("isekai-summon-circle", 2),
    NewbieGiftSpec("farm-crop-isekai-radish", 5),
    NewbieGiftSpec("farm-crop-moon-tomato", 3),
    NewbieGiftSpec("farm-crop-star-pumpkin", 1),
    NewbieGiftSpec("isekai-double-xp-card-4", 3),
    NewbieGiftSpec("isekai-stamina-potion", 5),
)


@dataclass(frozen=True, slots=True)
class NewbieGiftItem:
    goods_uuid: str
    goods_name: str
    quantity: int


@dataclass(frozen=True, slots=True)
class NewbieGiftResult:
    gold: int
    items: tuple[NewbieGiftItem, ...]


@dataclass(frozen=True, slots=True)
class SignInResult:
    group_id: int
    qq_id: int
    reward_gold: int
    signin_days: int
    balance_after: int
    already_signed: bool
    newbie_gift: NewbieGiftResult | None


def format_signin_text(result: SignInResult) -> str:
    if result.already_signed:
        return (
            f"今日已经签到过啦，已签到 {result.signin_days} 天，"
            f"当前星尘: {result.balance_after}"
        )
    return (
        f"签到成功，获得 {result.reward_gold} 星尘，已签到 {result.signin_days} 天，"
        f"当前星尘: {result.balance_after}"
    )


def format_newbie_gift_text(gift: NewbieGiftResult | None) -> str:
    if gift is None:
        return ""
    rewards: list[str] = []
    if gift.gold > 0:
        rewards.append(f"星尘 ×{gift.gold}")
    for item in gift.items:
        name = item.goods_name.strip() or item.goods_uuid.strip()
        if not name or item.quantity <= 0:
            continue
        rewards.append(f"{name} ×{item.quantity}")
    if not rewards:
        return ""
    return (
        f"欢迎来到异世界！已为你发放新手大礼包：{'、'.join(rewards)}。\n"
        "发送“我的道具”查看背包；发送“使用道具 召唤阵”可以马上召唤宠物开始体验。"
        "更多指令可发送“帮助”。"
    )


def format_signin_post_text(result: SignInResult, season_text: str) -> str:
    lines: list[str] = []
    gift_text = format_newbie_gift_text(result.newbie_gift)
    if gift_text:
        lines.append(gift_text)
    if season_text.strip():
        lines.append(season_text)
    return "\n".join(lines)


async def _grant_newbie_gift_tx(
    conn: Connection, group_id: int, qq_id: int, balance_after: int
) -> tuple[NewbieGiftResult | None, int]:
    gold = 0
    if SIGNIN_NEWBIE_GIFT_GOLD > 0:
        balance_after = await change_gold_tx(
            conn,
            group_id,
            qq_id,
            SIGNIN_NEWBIE_GIFT_GOLD,
            kind="GET",
            source=SIGNIN_NEWBIE_GIFT_SOURCE,
        )
        gold = SIGNIN_NEWBIE_GIFT_GOLD
    items: list[NewbieGiftItem] = []
    for spec in SIGNIN_NEWBIE_GIFT_ITEMS:
        if spec.quantity <= 0:
            continue
        goods = await find_goods_by_name_tx(conn, spec.goods_uuid)
        if goods is None:
            raise SigninError
        await add_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=qq_id,
            goods_id=goods.id,
            quantity=spec.quantity,
            kind=SIGNIN_NEWBIE_GIFT_SOURCE,
            gold=0,
        )
        items.append(
            NewbieGiftItem(
                goods_uuid=goods.uuid,
                goods_name=goods.name,
                quantity=spec.quantity,
            )
        )
    if gold <= 0 and not items:
        return None, balance_after
    return NewbieGiftResult(gold=gold, items=tuple(items)), balance_after


async def _claim_newbie_gift_tx(
    conn: Connection, group_id: int, qq_id: int, balance_after: int
) -> tuple[NewbieGiftResult | None, int]:
    claimed = bool(
        await conn.fetchval(
            "SELECT "
            "EXISTS (SELECT 1 FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = $3) "
            "OR EXISTS (SELECT 1 FROM coin_ledger "
            "WHERE group_id = $1 AND qq_id = $2 AND source = $4) "
            "OR EXISTS (SELECT 1 FROM item_ledger "
            "WHERE group_id = $1 AND qq_id = $2 AND kind = $4)",
            group_id,
            qq_id,
            SIGNIN_NEWBIE_GIFT_CLAIM_KEY,
            SIGNIN_NEWBIE_GIFT_SOURCE,
        )
    )
    await conn.execute(
        "INSERT INTO user_item_effects (group_id, qq_id, effect_key, remaining) "
        "VALUES ($1, $2, $3, 1) "
        "ON CONFLICT (group_id, qq_id, effect_key) DO NOTHING",
        group_id,
        qq_id,
        SIGNIN_NEWBIE_GIFT_CLAIM_KEY,
    )
    if claimed:
        return None, balance_after
    return await _grant_newbie_gift_tx(conn, group_id, qq_id, balance_after)


async def sign_in(
    qq_id: int, group_id: int, *, today: date | None = None
) -> SignInResult:
    sign_day = today or datetime.now(TZ_SHANGHAI).date()
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        row = await conn.fetchrow(
            "SELECT signin_days, gold, "
            "COALESCE(last_signin_date = $3::date, false) AS already_signed "
            "FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2 FOR UPDATE",
            group_id,
            qq_id,
            sign_day,
        )
        current_days = int(row["signin_days"])
        current_balance = int(row["gold"])
        if bool(row["already_signed"]):
            gift, balance_after = await _claim_newbie_gift_tx(
                conn, group_id, qq_id, current_balance
            )
            return SignInResult(
                group_id=group_id,
                qq_id=qq_id,
                reward_gold=0,
                signin_days=current_days,
                balance_after=balance_after,
                already_signed=True,
                newbie_gift=gift,
            )
        signin_days = int(
            await conn.fetchval(
                "UPDATE user_accounts "
                "SET signin_days = signin_days + 1, "
                "last_signin_date = $3::date, updated_at = now() "
                "WHERE group_id = $1 AND qq_id = $2 RETURNING signin_days",
                group_id,
                qq_id,
                sign_day,
            )
        )
        balance_after = await change_gold_tx(
            conn,
            group_id,
            qq_id,
            SIGNIN_REWARD_GOLD,
            kind="GET",
            source="signin",
        )
        gift, balance_after = await _claim_newbie_gift_tx(
            conn, group_id, qq_id, balance_after
        )
    return SignInResult(
        group_id=group_id,
        qq_id=qq_id,
        reward_gold=SIGNIN_REWARD_GOLD,
        signin_days=signin_days,
        balance_after=balance_after,
        already_signed=False,
        newbie_gift=gift,
    )


async def list_week_signin_dates(qq_id: int, group_id: int, today: date) -> set[date]:
    week_start = today - timedelta(days=today.weekday())
    start = datetime.combine(week_start, time.min, tzinfo=TZ_SHANGHAI)
    end = start + timedelta(days=7)
    pool = await get_pool()
    rows = await pool.fetch(
        "SELECT DISTINCT (created_at AT TIME ZONE 'Asia/Shanghai')::date AS day "
        "FROM coin_ledger "
        "WHERE group_id = $1 AND qq_id = $2 AND kind = 'GET' "
        "AND source = 'signin' AND created_at >= $3 AND created_at < $4",
        group_id,
        qq_id,
        start,
        end,
    )
    return {row["day"] for row in rows}
