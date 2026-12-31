from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from isekai.artifact import format_artifact_selection_prompt
from isekai.db import get_pool
from isekai.economy import (
    GoodsNotFoundError,
    InsufficientGoldError,
    ItemNotFoundError,
    ensure_account_tx,
)
from isekai.season import (
    BLESSING_FIRE_GOODS_NAME,
    BLESSING_FIRE_GOODS_UUID,
    EXPEDITION_MARK_GOODS_NAME,
    EXPEDITION_MARK_GOODS_UUID,
    RIFT_DUST_GOODS_NAME,
    RIFT_DUST_GOODS_UUID,
    ArtifactAlreadySelectedError,
    ArtifactBreakthroughOverflowError,
    ArtifactBreakthroughRequiresMaxLevelError,
    ArtifactInvalidAffixSlotError,
    ArtifactInvalidTypeError,
    ArtifactLockedError,
    ArtifactMaxedError,
    ArtifactNotSelectedError,
    ArtifactStateChangedError,
    InvalidIdentityError,
    SeasonError,
    SeasonUnavailableError,
)

if TYPE_CHECKING:
    import asyncpg

SEASON_EXCHANGE_SOURCE = "SEASON_SHOP_EXCHANGE"
SEASON_EXCHANGE_MAX_QUANTITY = 999
SEASON_EXCHANGE_LEDGER_COST = f"{SEASON_EXCHANGE_SOURCE}_COST"
SEASON_EXCHANGE_LEDGER_REWARD = f"{SEASON_EXCHANGE_SOURCE}_REWARD"
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1


class SeasonLimitError(SeasonError):
    pass


@dataclass(frozen=True, slots=True)
class SeasonExchangeEntry:
    key: str
    name: str
    reward_name: str
    cost_marks: int
    reward_uuid: str
    reward_quantity: int
    limit: int


@dataclass(frozen=True, slots=True)
class SeasonExchangeResult:
    cost_goods_name: str
    cost_quantity: int
    cost_quantity_after: int
    reward_goods_name: str
    reward_quantity: int
    reward_quantity_after: int
    season_id: str
    entry_key: str
    limit: int
    used: int
    remaining: int


SEASON_EXCHANGE_CATALOG: tuple[SeasonExchangeEntry, ...] = (
    SeasonExchangeEntry(
        "season_xp_card_10",
        "赛季经验卡(+10)",
        "赛季经验卡(+10)",
        4,
        "isekai-season-xp-card-10",
        1,
        10,
    ),
    SeasonExchangeEntry(
        "rift_dust",
        f"{RIFT_DUST_GOODS_NAME} x20",
        RIFT_DUST_GOODS_NAME,
        5,
        RIFT_DUST_GOODS_UUID,
        20,
        10,
    ),
    SeasonExchangeEntry(
        "experience_empty_capsule",
        "经验空胶囊",
        "经验空胶囊",
        10,
        "isekai-experience-empty-capsule",
        1,
        3,
    ),
    SeasonExchangeEntry(
        "double_xp_card_2",
        "双倍经验卡(2次)",
        "双倍经验卡(2次)",
        4,
        "isekai-double-xp-card-2",
        1,
        3,
    ),
    SeasonExchangeEntry(
        "double_xp_card_4",
        "双倍经验卡(4次)",
        "双倍经验卡(4次)",
        8,
        "isekai-double-xp-card-4",
        1,
        2,
    ),
    SeasonExchangeEntry(
        "star_pumpkin",
        "星辉南瓜 x3",
        "星辉南瓜",
        3,
        "farm-crop-star-pumpkin",
        3,
        5,
    ),
    SeasonExchangeEntry(
        "isekai_tree_essence",
        "异界精华 x3",
        "异界精华",
        3,
        "isekai-tree-essence",
        3,
        5,
    ),
    SeasonExchangeEntry(
        "equipment_chest_c",
        "C级装备宝箱",
        "C级装备宝箱",
        8,
        "isekai-abyss-equipment-chest-c",
        1,
        3,
    ),
    SeasonExchangeEntry(
        "equipment_chest_b",
        "B级装备宝箱",
        "B级装备宝箱",
        16,
        "isekai-abyss-equipment-chest-b",
        1,
        2,
    ),
    SeasonExchangeEntry(
        "equipment_chest_a",
        "A级装备宝箱",
        "A级装备宝箱",
        30,
        "isekai-abyss-equipment-chest-a",
        1,
        1,
    ),
    SeasonExchangeEntry(
        "forgetting_potion",
        "遗忘药水",
        "遗忘药水",
        24,
        "isekai-forgetting-potion",
        1,
        1,
    ),
    SeasonExchangeEntry(
        "seal_capsule",
        "封印胶囊",
        "封印胶囊",
        30,
        "isekai-seal-capsule",
        1,
        1,
    ),
    SeasonExchangeEntry(
        "blessing_fire",
        BLESSING_FIRE_GOODS_NAME,
        BLESSING_FIRE_GOODS_NAME,
        70,
        BLESSING_FIRE_GOODS_UUID,
        1,
        2,
    ),
)


def season_exchange_catalog() -> tuple[SeasonExchangeEntry, ...]:
    return SEASON_EXCHANGE_CATALOG


def _parse_int64(token: str) -> int | None:
    if not token:
        return None
    body = token[1:] if token[0] in "+-" else token
    if not body or not body.isascii() or not body.isdigit():
        return None
    value = int(token)
    if value < _INT64_MIN or value > _INT64_MAX:
        return None
    return value


def parse_season_exchange_args(text: str) -> tuple[str, int]:
    stripped = text.strip()
    if not stripped:
        return "", 1
    fields = stripped.split()
    if not fields:
        return "", 1
    quantity = 1
    if len(fields) > 1:
        parsed = _parse_int64(fields[-1])
        if parsed is not None:
            quantity = parsed
            fields = fields[:-1]
    return " ".join(fields).strip(), quantity


def season_exchange_entry_by_target(
    target: str,
) -> SeasonExchangeEntry | None:
    cleaned = target.strip()
    if not cleaned:
        return None
    try:
        index = int(cleaned)
    except ValueError:
        index = 0
    if cleaned.isascii() and cleaned.lstrip("+-").isdigit():
        if 1 <= index <= len(SEASON_EXCHANGE_CATALOG):
            return SEASON_EXCHANGE_CATALOG[index - 1]
        return None
    normalized = cleaned.lower()
    for entry in SEASON_EXCHANGE_CATALOG:
        if normalized in {
            entry.key.lower(),
            entry.name.lower(),
            entry.reward_name.lower(),
            entry.reward_uuid.lower(),
        }:
            return entry
    return None


def parse_artifact_affix_slot(text: str) -> int | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    parsed = _parse_int64(cleaned)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def expedition_mark_balance(items: list[Any]) -> int:
    for item in items:
        if (
            getattr(item, "uuid", "") == EXPEDITION_MARK_GOODS_UUID
            or getattr(item, "name", "") == EXPEDITION_MARK_GOODS_NAME
        ):
            return int(getattr(item, "quantity", 0))
    return 0


async def _active_season_id_tx(conn: asyncpg.Connection) -> str:
    season_id = await conn.fetchval(
        "SELECT id FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC, id DESC LIMIT 1"
    )
    if season_id is None:
        raise SeasonUnavailableError
    return str(season_id)


async def _delete_zero_inventory_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int, goods_id: int
) -> None:
    await conn.execute(
        "DELETE FROM user_items WHERE group_id = $1 AND qq_id = $2 AND goods_id = $3",
        group_id,
        qq_id,
        goods_id,
    )


async def exchange_season_item(
    group_id: int,
    qq_id: int,
    entry: SeasonExchangeEntry,
    quantity: int,
) -> SeasonExchangeResult:
    cost_quantity = entry.cost_marks * quantity
    reward_quantity = entry.reward_quantity * quantity
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await ensure_account_tx(conn, qq_id, group_id)
        season_id = await _active_season_id_tx(conn)
        await conn.execute(
            "INSERT INTO season_exchange_counts "
            "(season_id, group_id, qq_id, entry_key, quantity) "
            "VALUES ($1, $2, $3, $4, 0) "
            "ON CONFLICT (season_id, group_id, qq_id, entry_key) DO NOTHING",
            season_id,
            group_id,
            qq_id,
            entry.key,
        )
        used_before = int(
            await conn.fetchval(
                "SELECT quantity FROM season_exchange_counts "
                "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3 "
                "AND entry_key = $4 FOR UPDATE",
                season_id,
                group_id,
                qq_id,
                entry.key,
            )
        )
        if used_before + quantity > entry.limit:
            raise SeasonLimitError
        cost_row = await conn.fetchrow(
            "SELECT g.id, g.name, i.quantity FROM user_items i "
            "JOIN goods g ON g.id = i.goods_id "
            "WHERE i.group_id = $1 AND i.qq_id = $2 AND i.quantity > 0 "
            "AND (g.name = $3 OR g.uuid = $3) "
            "ORDER BY g.id LIMIT 1 FOR UPDATE OF i",
            group_id,
            qq_id,
            EXPEDITION_MARK_GOODS_UUID,
        )
        if cost_row is None:
            raise ItemNotFoundError
        reward_row = await conn.fetchrow(
            "SELECT id, name FROM goods WHERE active = true "
            "AND (uuid = $1 OR name = $1) ORDER BY id LIMIT 1",
            entry.reward_uuid,
        )
        if reward_row is None:
            raise GoodsNotFoundError
        cost_goods_id = int(cost_row["id"])
        cost_after = int(
            await conn.fetchval(
                "UPDATE user_items SET quantity = quantity - $4, "
                "updated_at = now() WHERE group_id = $1 AND qq_id = $2 "
                "AND goods_id = $3 AND quantity >= $4 RETURNING quantity",
                group_id,
                qq_id,
                cost_goods_id,
                cost_quantity,
            )
        )
        if cost_after == 0:
            await _delete_zero_inventory_tx(conn, group_id, qq_id, cost_goods_id)
        reward_goods_id = int(reward_row["id"])
        reward_after = int(
            await conn.fetchval(
                "INSERT INTO user_items (group_id, qq_id, goods_id, quantity) "
                "VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (group_id, qq_id, goods_id) "
                "DO UPDATE SET quantity = user_items.quantity + EXCLUDED.quantity, "
                "updated_at = now() RETURNING quantity",
                group_id,
                qq_id,
                reward_goods_id,
                reward_quantity,
            )
        )
        used_after = int(
            await conn.fetchval(
                "UPDATE season_exchange_counts SET quantity = quantity + $5, "
                "updated_at = now() WHERE season_id = $1 AND group_id = $2 "
                "AND qq_id = $3 AND entry_key = $4 RETURNING quantity",
                season_id,
                group_id,
                qq_id,
                entry.key,
                quantity,
            )
        )
        await conn.execute(
            "INSERT INTO item_ledger "
            "(group_id, qq_id, goods_id, quantity, gold, kind) "
            "VALUES ($1, $2, $3, $4, 0, $5)",
            group_id,
            qq_id,
            cost_goods_id,
            -cost_quantity,
            SEASON_EXCHANGE_LEDGER_COST,
        )
        await conn.execute(
            "INSERT INTO item_ledger "
            "(group_id, qq_id, goods_id, quantity, gold, kind) "
            "VALUES ($1, $2, $3, $4, 0, $5)",
            group_id,
            qq_id,
            reward_goods_id,
            reward_quantity,
            SEASON_EXCHANGE_LEDGER_REWARD,
        )
    remaining = max(entry.limit - used_after, 0)
    return SeasonExchangeResult(
        cost_goods_name=str(cost_row["name"]),
        cost_quantity=cost_quantity,
        cost_quantity_after=cost_after,
        reward_goods_name=str(reward_row["name"]),
        reward_quantity=reward_quantity,
        reward_quantity_after=reward_after,
        season_id=season_id,
        entry_key=entry.key,
        limit=entry.limit,
        used=used_after,
        remaining=remaining,
    )


def _format_shop_item_missing(
    entry: SeasonExchangeEntry | None, quantity: int, cost: int
) -> str:
    quantity = quantity if quantity > 0 else 1
    if cost <= 0 and entry is not None and entry.cost_marks > 0:
        cost = entry.cost_marks * quantity
    if entry is not None and entry.name.strip() and cost > 0:
        return (
            f"{EXPEDITION_MARK_GOODS_NAME}不足，兑换 {entry.name} x{quantity} "
            f"需要 {EXPEDITION_MARK_GOODS_NAME} x{cost}。"
        )
    return f"{EXPEDITION_MARK_GOODS_NAME}不足。"


def format_season_shop_error(
    error: Exception,
    entry: SeasonExchangeEntry | None,
    quantity: int,
    cost: int,
) -> str:
    if isinstance(error, SeasonUnavailableError):
        return "赛季系统暂不可用"
    if isinstance(error, ItemNotFoundError):
        return _format_shop_item_missing(entry, quantity, cost)
    if isinstance(error, SeasonLimitError):
        if entry is not None and entry.name.strip():
            return f"{entry.name} 本赛季已达兑换上限。"
        return "该兑换项本赛季已达兑换上限。"
    if isinstance(error, GoodsNotFoundError):
        return "赛季商店配置异常，请联系管理员。"
    return "赛季商店暂时无法回应，请稍后再试。"


def format_season_exchange_success(
    entry: SeasonExchangeEntry, quantity: int, result: SeasonExchangeResult | None
) -> str:
    cost = entry.cost_marks * quantity
    reward_quantity = entry.reward_quantity * quantity
    reward_name = entry.reward_name
    remaining_marks = 0
    used = quantity
    limit = entry.limit
    remaining_limit = entry.limit - quantity
    if result is not None:
        if result.reward_goods_name.strip():
            reward_name = result.reward_goods_name
        remaining_marks = result.cost_quantity_after
        used = result.used
        limit = result.limit
        remaining_limit = result.remaining
        cost = result.cost_quantity
        reward_quantity = result.reward_quantity
    message = (
        f"兑换成功：{reward_name} x{reward_quantity}\n"
        f"消耗：{EXPEDITION_MARK_GOODS_NAME} x{cost}\n"
        f"剩余{EXPEDITION_MARK_GOODS_NAME}：{remaining_marks}\n"
        f"本赛季限购：{used}/{limit}，剩余 {remaining_limit} 次"
    )
    if entry.reward_uuid == BLESSING_FIRE_GOODS_UUID:
        message += f"\n使用：使用道具 {BLESSING_FIRE_GOODS_NAME}（随机获得一层祝福）"
    return message


_ARTIFACT_ERROR_MESSAGES: tuple[tuple[type[Exception], str], ...] = (
    (SeasonUnavailableError, "赛季系统暂不可用"),
    (InvalidIdentityError, "只能在群内使用赛季神器"),
    (ArtifactLockedError, "赛季神器将在赛季等级 Lv50 开放。"),
    (ArtifactNotSelectedError, "请先发送 赛季神器 选择神器类型。"),
    (ArtifactMaxedError, "赛季神器已满级。可发送：突破神器。"),
    (ArtifactBreakthroughRequiresMaxLevelError, "神器达到 Lv30 后才可突破。"),
    (ArtifactStateChangedError, "神器状态已变化，请重新发送 赛季神器 查看后再试。"),
    (ArtifactBreakthroughOverflowError, "神器突破次数已达到系统可存储上限。"),
    (ArtifactInvalidAffixSlotError, "神器词条序号不存在，请发送 赛季神器 查看。"),
)
_ARTIFACT_DUST_MESSAGES = {
    "switch": "断界辉尘不足，首次解锁该神器需要断界辉尘 x200。",
    "reroll": "断界辉尘不足，无法洗练神器词条。",
    "breakthrough": "断界辉尘不足，突破神器需要断界辉尘 x100。",
}
_ARTIFACT_GOLD_MESSAGES = {
    "switch": "星尘不足，首次解锁该神器需要10000星尘。",
    "enhance": "星尘不足，强化神器需要1000星尘。",
    "breakthrough": "星尘不足，突破神器需要5000星尘。",
}


def format_season_artifact_error(error: Exception, action: str) -> str:  # noqa: PLR0911
    if isinstance(error, ArtifactAlreadySelectedError):
        if action == "switch":
            return "当前已在使用该神器，无需切换。"
        return "当前赛季已选择神器。需要更换请发送：切换神器。"
    if isinstance(error, ArtifactInvalidTypeError):
        return format_artifact_selection_prompt()
    if isinstance(error, ItemNotFoundError):
        return _ARTIFACT_DUST_MESSAGES.get(action, "断界辉尘不足，无法强化赛季神器。")
    if isinstance(error, InsufficientGoldError):
        return _ARTIFACT_GOLD_MESSAGES.get(
            action, "星尘不足，洗练神器词条需要1000星尘。"
        )
    for error_type, message in _ARTIFACT_ERROR_MESSAGES:
        if isinstance(error, error_type):
            return message
    return "赛季神器暂时无法回应，请稍后再试。"
