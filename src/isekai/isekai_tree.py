from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from isekai import artifact as artifact_mod
from isekai import character, economy, pet, pet_progression, season
from isekai.character import PERCENT_SCALE, RoleStats
from isekai.db import get_pool
from isekai.economy import TZ_SHANGHAI, ShopError
from isekai.render import ASSETS_DIR, load_font, png_bytes, wrap_text

if TYPE_CHECKING:
    from pathlib import Path

    import asyncpg

DEFAULT_SEASON_ID = "season_0"
BASE_SLOT_LIMIT = 1
MAX_SLOTS = 4
DEFAULT_PET_HARVEST_LIMIT = 1
DEFAULT_TOTAL_HARVEST_LIMIT = 5
FRUIT_MATURE_DURATION_SECONDS = 3600
FRUIT_MATURE_DURATION = timedelta(hours=1)
ESSENCE_GOODS_UUID = "isekai-tree-essence"
ESSENCE_GOODS_NAME = "异界精华"
EXPERIENCE_FRUIT_GOODS_UUID = season.EXPERIENCE_FRUIT_GOODS_UUID
EXPERIENCE_FRUIT_GOODS_NAME = season.EXPERIENCE_FRUIT_GOODS_NAME
PLANT_SOURCE = "ISEKAI_TREE_PLANT"
HARVEST_SOURCE = "ISEKAI_TREE_HARVEST"
STEAL_SOURCE = "ISEKAI_TREE_STEAL"
STEAL_ATTACK_SOURCE = "ISEKAI_TREE_STEAL_ATTACK"
STEAL_ATTACK_PERCENT = 50

TREE_IMAGE_DIR = ASSETS_DIR / "modules" / "isekai-tree" / "images"
TREE_BASE_IMAGE_NAME = "isekai-tree.png"
FRUIT_GROWING_IMAGE_NAME = "experience-fruit-growing.png"
FRUIT_MATURE_IMAGE_NAME = "experience-fruit-mature.png"
TREE_IMAGE_SIZE = (900, 720)
TREE_BACKGROUND = (232, 241, 229)
TREE_TITLE_COLOR = (39, 76, 57)
TREE_STATUS_COLOR = (74, 98, 81)
TREE_LABEL_COLOR = (39, 76, 57)
TREE_LOCKED_COLOR = (105, 121, 105)
TREE_CARETAKER_FILL = (244, 250, 241, 250)
TREE_CARETAKER_STROKE = (142, 174, 132)
TREE_CARETAKER_IMAGE_BG = (232, 242, 226)
TREE_CARETAKER_TITLE_COLOR = (35, 70, 50)
TREE_CARETAKER_DETAIL_COLOR = (74, 98, 81)

_SLOT_FRUIT_POSITIONS = {
    1: (430, 184),
    2: (540, 286),
    3: (350, 360),
    4: (500, 470),
}
_SLOT_LABEL_POSITIONS = {
    1: (42, 132),
    2: (705, 238),
    3: (42, 354),
    4: (705, 458),
}
_PET_TYPE_TO_ENGLISH = {
    "裂刃": "riftblade",
    "咒纹": "hexspirit",
    "磐守": "bulwark",
}
_TALENT_STAT_PER_POINT = {
    "1-1": ("attack_power", 1),
    "1-2": ("crit_rate", 100),
    "1-3": ("crit_damage", 200),
    "2-1": ("skill_attack_power", 5),
    "2-2": ("skill_damage_bonus", 100),
    "2-3": ("skill_cooldown_reduction", 100),
    "3-1": ("max_hp", 10),
    "3-2": ("damage_reduction", 100),
}


class IsekaiTreeError(ShopError):
    default_message = "异界之树操作失败，请稍后再试。"


class TreeUnavailableError(IsekaiTreeError):
    default_message = "异界之树系统暂时不可用。"


class TreeInvalidIdentityError(IsekaiTreeError):
    default_message = "异界之树操作失败，请稍后再试。"


class TreeInvalidSlotIndexError(IsekaiTreeError):
    default_message = "没有这个结果位。"


class TreeSlotLockedError(IsekaiTreeError):
    default_message = "这个结果位还没有开放。"


class TreeSlotNotEmptyError(IsekaiTreeError):
    default_message = "这个结果位不是空的。"


class TreeNoEmptySlotError(IsekaiTreeError):
    default_message = "当前没有空结果位可以撒下精华。"


class TreeSlotEmptyError(IsekaiTreeError):
    default_message = "结果位是空的。"


class TreeSlotNotMatureError(IsekaiTreeError):
    default_message = "果实还没有成熟。"


class TreeNoCaretakerError(IsekaiTreeError):
    default_message = "异界之树需要宠物照看才能操作，请先发送：照看异界之树"


class TreeCaretakerExistsError(IsekaiTreeError):
    default_message = "当前已有宠物在出场或照看中，请先处理后再操作。"


class TreeItemNotEnoughError(IsekaiTreeError):
    default_message = "异界精华不足，请先在商店购买。"


class TreePetHarvestLimitReachedError(IsekaiTreeError):
    default_message = "该照看宠物今天已经收获 1 次果实，请更换其他照看宠物。"


class TreeTotalHarvestLimitReachedError(IsekaiTreeError):
    default_message = "今日总收获果实次数已用完，请明天再来。"


class TreeCannotStealSelfError(IsekaiTreeError):
    default_message = "不能偷自己的异界之树果实。"


class TreeAlreadyStolenError(IsekaiTreeError):
    default_message = "你已经偷过这个结果位的果实了，等对方收获后再来。"


class TreeNothingToStealError(IsekaiTreeError):
    default_message = "这个结果位只剩 1 个果实，不能再偷。"


class TreeThiefPetUnavailableError(IsekaiTreeError):
    default_message = "异界之树操作失败，请稍后再试。"


class TreeTargetPetUnavailableError(IsekaiTreeError):
    default_message = "异界之树操作失败，请稍后再试。"


@dataclass(frozen=True, slots=True)
class CaretakerState:
    group_id: int
    qq_id: int
    caretaker_pet_id: int
    started_at: datetime
    last_settled_at: datetime
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Slot:
    season_id: str
    group_id: int
    qq_id: int
    slot_index: int
    status: str = "empty"
    growth_seconds: int = 0
    planted_at: datetime | None = None
    matured_at: datetime | None = None
    fruit_count: int = 0
    stolen_qq_ids: tuple[int, ...] = ()
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SlotView:
    slot: Slot
    locked: bool


@dataclass(frozen=True, slots=True)
class TreeView:
    group_id: int
    qq_id: int
    slot_limit: int
    slots: tuple[SlotView, ...]
    caretaker_state: CaretakerState | None
    caretaker: pet.PetView | None
    growth_stopped: bool


@dataclass(frozen=True, slots=True)
class PlantAllResult:
    slots: tuple[int, ...]
    amount: int


@dataclass(frozen=True, slots=True)
class HarvestResult:
    amount: int
    pet_harvests_used: int
    pet_harvests_remaining: int
    pet_harvest_limit: int
    total_harvests_used: int
    total_harvests_remaining: int
    total_harvest_limit: int
    slots: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class StealResult:
    stolen: bool
    amount: int
    remaining: int
    attack_triggered: bool
    attack_damage: int
    thief_hp_after: int
    caretaker_pet_name: str
    thief_pet_name: str


def _now() -> datetime:
    return datetime.now(TZ_SHANGHAI)


def _normalize_now(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=TZ_SHANGHAI)
    return value.astimezone(TZ_SHANGHAI)


def _rand_intn(n: int) -> int:
    return random.randrange(n)


def _roll_percent(percent: int) -> bool:
    return _rand_intn(100) < percent


def roll_fruit_count() -> int:
    roll = _rand_intn(100)
    if roll < 30:  # noqa: PLR2004
        return 1
    if roll < 70:  # noqa: PLR2004
        return 2
    return 3


def _validate_identity(group_id: int, qq_id: int) -> None:
    if group_id <= 0 or qq_id <= 0:
        raise TreeInvalidIdentityError


def slot_limit_for_level(level: int) -> int:
    limit = BASE_SLOT_LIMIT
    if level >= 11:  # noqa: PLR2004
        limit += 1
    if level >= 20:  # noqa: PLR2004
        limit += 1
    if level >= 30:  # noqa: PLR2004
        limit += 1
    return min(limit, MAX_SLOTS)


def total_harvest_limit_for_level(level: int) -> int:
    return (
        DEFAULT_TOTAL_HARVEST_LIMIT
        + season.isekai_tree_harvest_total_bonus_for_level(level)
    )


def _slot_from_row(
    row: asyncpg.Record,
) -> Slot:
    stolen_raw = row["stolen_qq_ids"]
    return Slot(
        season_id=str(row["season_id"]),
        group_id=int(row["group_id"]),
        qq_id=int(row["qq_id"]),
        slot_index=int(row["slot_index"]),
        status=str(row["status"] or "empty"),
        growth_seconds=max(0, int(row["growth_seconds"] or 0)),
        planted_at=row["planted_at"],
        matured_at=row["matured_at"],
        fruit_count=max(0, int(row["fruit_count"] or 0)),
        stolen_qq_ids=tuple(int(value) for value in (stolen_raw or ())),
        updated_at=row["updated_at"],
    )


def _empty_slot(group_id: int, qq_id: int, slot_index: int) -> Slot:
    return Slot(
        season_id=DEFAULT_SEASON_ID,
        group_id=group_id,
        qq_id=qq_id,
        slot_index=slot_index,
    )


def _empty_slot_view(index: int, *, locked: bool) -> SlotView:
    return SlotView(
        slot=Slot(
            season_id=DEFAULT_SEASON_ID,
            group_id=0,
            qq_id=0,
            slot_index=index,
        ),
        locked=locked,
    )


async def _slot_limit_tx(conn: asyncpg.Connection, group_id: int, qq_id: int) -> int:
    total_xp = await conn.fetchval(
        "SELECT p.total_xp FROM seasons s "
        "LEFT JOIN season_user_progress p ON p.season_id = s.id "
        "AND p.group_id = $1 AND p.qq_id = $2 "
        "WHERE s.status = 'active' "
        "ORDER BY s.starts_at DESC, s.id DESC LIMIT 1",
        group_id,
        qq_id,
    )
    if total_xp is None:
        return BASE_SLOT_LIMIT
    level = season.progress_from_total_xp(int(total_xp)).level
    return slot_limit_for_level(level)


async def _total_harvest_limit_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int
) -> int:
    total_xp = await conn.fetchval(
        "SELECT p.total_xp FROM seasons s "
        "LEFT JOIN season_user_progress p ON p.season_id = s.id "
        "AND p.group_id = $1 AND p.qq_id = $2 "
        "WHERE s.status = 'active' "
        "ORDER BY s.starts_at DESC, s.id DESC LIMIT 1",
        group_id,
        qq_id,
    )
    if total_xp is None:
        return DEFAULT_TOTAL_HARVEST_LIMIT
    level = season.progress_from_total_xp(int(total_xp)).level
    return total_harvest_limit_for_level(level)


async def _get_caretaker_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int
) -> CaretakerState | None:
    row = await conn.fetchrow(
        "SELECT group_id, qq_id, caretaker_pet_id, started_at, last_settled_at, "
        "updated_at FROM isekai_tree_caretakers "
        "WHERE group_id = $1 AND qq_id = $2",
        group_id,
        qq_id,
    )
    if row is None:
        return None
    return CaretakerState(
        group_id=int(row["group_id"]),
        qq_id=int(row["qq_id"]),
        caretaker_pet_id=int(row["caretaker_pet_id"]),
        started_at=row["started_at"],
        last_settled_at=row["last_settled_at"],
        updated_at=row["updated_at"],
    )


async def _save_caretaker_tx(conn: asyncpg.Connection, state: CaretakerState) -> None:
    await conn.execute(
        "INSERT INTO isekai_tree_caretakers "
        "(group_id, qq_id, caretaker_pet_id, started_at, last_settled_at, "
        "updated_at) VALUES ($1, $2, $3, $4, $5, now()) "
        "ON CONFLICT (group_id, qq_id) DO UPDATE SET "
        "caretaker_pet_id = EXCLUDED.caretaker_pet_id, "
        "started_at = EXCLUDED.started_at, "
        "last_settled_at = EXCLUDED.last_settled_at, updated_at = now()",
        state.group_id,
        state.qq_id,
        state.caretaker_pet_id,
        state.started_at,
        state.last_settled_at,
    )


async def _clear_caretaker_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int
) -> None:
    await conn.execute(
        "DELETE FROM isekai_tree_caretakers WHERE group_id = $1 AND qq_id = $2",
        group_id,
        qq_id,
    )


async def _list_slots_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int, limit: int
) -> list[Slot]:
    rows = await conn.fetch(
        "SELECT season_id, group_id, qq_id, slot_index, status, growth_seconds, "
        "planted_at, matured_at, fruit_count, stolen_qq_ids, updated_at "
        "FROM isekai_tree_slots WHERE season_id = $1 AND group_id = $2 "
        "AND qq_id = $3 AND slot_index <= $4 ORDER BY slot_index ASC",
        DEFAULT_SEASON_ID,
        group_id,
        qq_id,
        limit,
    )
    by_index = {int(row["slot_index"]): _slot_from_row(row) for row in rows}
    return [
        by_index.get(index, _empty_slot(group_id, qq_id, index))
        for index in range(1, limit + 1)
    ]


async def _save_slot_tx(conn: asyncpg.Connection, slot: Slot) -> None:
    await conn.execute(
        "INSERT INTO isekai_tree_slots "
        "(season_id, group_id, qq_id, slot_index, status, growth_seconds, "
        "planted_at, matured_at, fruit_count, stolen_qq_ids, updated_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, now()) "
        "ON CONFLICT (season_id, group_id, qq_id, slot_index) DO UPDATE SET "
        "status = EXCLUDED.status, growth_seconds = EXCLUDED.growth_seconds, "
        "planted_at = EXCLUDED.planted_at, matured_at = EXCLUDED.matured_at, "
        "fruit_count = EXCLUDED.fruit_count, "
        "stolen_qq_ids = EXCLUDED.stolen_qq_ids, updated_at = now()",
        slot.season_id or DEFAULT_SEASON_ID,
        slot.group_id,
        slot.qq_id,
        slot.slot_index,
        slot.status,
        max(0, slot.growth_seconds),
        slot.planted_at,
        slot.matured_at,
        max(0, slot.fruit_count),
        list(slot.stolen_qq_ids),
    )


def _advance_growing_slots_between(
    slots: list[Slot], from_time: datetime, to_time: datetime
) -> list[Slot]:
    if to_time <= from_time:
        return slots
    advanced: list[Slot] = []
    for slot in slots:
        if slot.status != "growing":
            advanced.append(slot)
            continue
        start = from_time
        if slot.planted_at is not None and slot.planted_at > start:
            start = slot.planted_at
        if to_time <= start:
            advanced.append(slot)
            continue
        seconds = int((to_time - start).total_seconds())
        if seconds <= 0:
            advanced.append(slot)
            continue
        growth = max(0, slot.growth_seconds)
        needed = FRUIT_MATURE_DURATION_SECONDS - growth
        if needed <= 0:
            advanced.append(
                replace(
                    slot,
                    status="mature",
                    growth_seconds=FRUIT_MATURE_DURATION_SECONDS,
                    matured_at=start,
                    fruit_count=roll_fruit_count(),
                    stolen_qq_ids=(),
                )
            )
        elif seconds < needed:
            advanced.append(
                replace(
                    slot,
                    growth_seconds=min(FRUIT_MATURE_DURATION_SECONDS, growth + seconds),
                )
            )
        else:
            advanced.append(
                replace(
                    slot,
                    status="mature",
                    growth_seconds=FRUIT_MATURE_DURATION_SECONDS,
                    matured_at=start + timedelta(seconds=needed),
                    fruit_count=roll_fruit_count(),
                    stolen_qq_ids=(),
                )
            )
    return advanced


async def _settle_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int
) -> tuple[CaretakerState | None, pet.PetView | None]:
    caretaker = await _get_caretaker_tx(conn, group_id, qq_id)
    if caretaker is None:
        return None, None
    caretaker_pet = await pet.caretaking_pet_tx(conn, group_id, qq_id)
    if caretaker_pet is None:
        raise pet.NoActivePetError
    now = _normalize_now(_now())
    last_raw = caretaker.last_settled_at or caretaker.started_at
    last = now if last_raw is None else min(_normalize_now(last_raw), now)
    limit = await _slot_limit_tx(conn, group_id, qq_id)
    slots = await _list_slots_tx(conn, group_id, qq_id, limit)
    if any(slot.status == "growing" for slot in slots):
        slots = _advance_growing_slots_between(slots, last, now)
    changed_at = _normalize_now(_now())
    for slot in slots:
        await _save_slot_tx(conn, replace(slot, updated_at=changed_at))
    updated_state = replace(
        caretaker,
        last_settled_at=now,
        updated_at=changed_at,
    )
    await _save_caretaker_tx(conn, updated_state)
    return updated_state, caretaker_pet


async def _require_caretaker_tx(
    conn: asyncpg.Connection, group_id: int, qq_id: int
) -> tuple[CaretakerState, pet.PetView]:
    state, caretaker_pet = await _settle_tx(conn, group_id, qq_id)
    if state is None or caretaker_pet is None:
        raise TreeNoCaretakerError
    return state, caretaker_pet


async def view_tree(group_id: int, qq_id: int) -> TreeView:
    _validate_identity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        state, caretaker_pet = await _settle_tx(conn, group_id, qq_id)
        limit = await _slot_limit_tx(conn, group_id, qq_id)
        slots = await _list_slots_tx(conn, group_id, qq_id, limit)
        slot_views = [SlotView(slot=slot, locked=False) for slot in slots] + [
            _empty_slot_view(index, locked=True)
            for index in range(limit + 1, MAX_SLOTS + 1)
        ]
        has_growing = any(slot.status == "growing" for slot in slots)
        growth_stopped = state is None and has_growing
        return TreeView(
            group_id=group_id,
            qq_id=qq_id,
            slot_limit=limit,
            slots=tuple(slot_views),
            caretaker_state=state,
            caretaker=caretaker_pet,
            growth_stopped=growth_stopped,
        )


async def start_caretaking(group_id: int, qq_id: int) -> pet.PetView:
    _validate_identity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        existing = await _get_caretaker_tx(conn, group_id, qq_id)
        if existing is not None:
            await _settle_tx(conn, group_id, qq_id)
            view = await pet.swap_caretaking_tx(conn, group_id, qq_id)
            if view is None:
                raise pet.NoActivePetError
        else:
            view = await pet.start_caretaking_tx(conn, group_id, qq_id)
            if view is None:
                raise pet.NoActivePetError
        timestamp = _normalize_now(_now())
        await _save_caretaker_tx(
            conn,
            CaretakerState(
                group_id=group_id,
                qq_id=qq_id,
                caretaker_pet_id=view.pet.id,
                started_at=timestamp,
                last_settled_at=timestamp,
            ),
        )
        return view


async def recall_caretaking(group_id: int, qq_id: int) -> pet.PetView:
    _validate_identity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await _settle_tx(conn, group_id, qq_id)
        state = await _get_caretaker_tx(conn, group_id, qq_id)
        if state is None:
            raise TreeNoCaretakerError
        view = await pet.recall_caretaking_tx(conn, group_id, qq_id)
        await _clear_caretaker_tx(conn, group_id, qq_id)
        return view


async def _consume_item_tx(  # noqa: PLR0913, PLR0917
    conn: asyncpg.Connection,
    group_id: int,
    qq_id: int,
    target: str,
    quantity: int,
    kind: str,
) -> None:
    goods = await economy.find_goods_by_name_tx(conn, target)
    if goods is None:
        raise TreeItemNotEnoughError
    try:
        await economy.decrement_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind=kind,
        )
    except economy.ItemNotFoundError as e:
        raise TreeItemNotEnoughError from e


def _select_plant_slot(slots: list[Slot], slot_index: int) -> Slot:
    if slot_index > 0:
        if slot_index > len(slots):
            raise TreeInvalidSlotIndexError
        target = slots[slot_index - 1]
        if target.status not in ("", "empty"):
            raise TreeSlotNotEmptyError
        return target
    for slot in slots:
        if slot.status in ("", "empty"):
            return slot
    raise TreeSlotNotEmptyError


def _planted_slot(slot: Slot, now: datetime) -> Slot:
    return replace(
        slot,
        season_id=DEFAULT_SEASON_ID,
        status="growing",
        growth_seconds=0,
        planted_at=now,
        matured_at=None,
        fruit_count=0,
        stolen_qq_ids=(),
        updated_at=now,
    )


async def plant(group_id: int, qq_id: int, slot_index: int = 0) -> Slot:
    _validate_identity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await _require_caretaker_tx(conn, group_id, qq_id)
        limit = await _slot_limit_tx(conn, group_id, qq_id)
        slots = await _list_slots_tx(conn, group_id, qq_id, limit)
        selected = _select_plant_slot(slots, slot_index)
        await _consume_item_tx(
            conn,
            group_id,
            qq_id,
            ESSENCE_GOODS_UUID,
            1,
            PLANT_SOURCE,
        )
        now = _normalize_now(_now())
        planted = _planted_slot(selected, now)
        await _save_slot_tx(conn, planted)
        return planted


async def plant_all(group_id: int, qq_id: int) -> PlantAllResult:
    _validate_identity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await _require_caretaker_tx(conn, group_id, qq_id)
        limit = await _slot_limit_tx(conn, group_id, qq_id)
        slots = await _list_slots_tx(conn, group_id, qq_id, limit)
        empty_slots = [slot for slot in slots if slot.status in ("", "empty")]
        if not empty_slots:
            raise TreeNoEmptySlotError
        await _consume_item_tx(
            conn,
            group_id,
            qq_id,
            ESSENCE_GOODS_UUID,
            len(empty_slots),
            PLANT_SOURCE,
        )
        now = _normalize_now(_now())
        for slot in empty_slots:
            await _save_slot_tx(conn, _planted_slot(slot, now))
        return PlantAllResult(
            slots=tuple(slot.slot_index for slot in empty_slots),
            amount=len(empty_slots),
        )


async def _consume_harvest_tx(  # noqa: PLR0913, PLR0917
    conn: asyncpg.Connection,
    group_id: int,
    qq_id: int,
    pet_id: int,
    harvest_time: datetime,
    total_limit: int,
) -> tuple[int, int]:
    harvest_date = _normalize_now(harvest_time).date()
    pet_used = await conn.fetchval(
        "INSERT INTO isekai_tree_pet_harvest_counts "
        "(group_id, qq_id, pet_id, harvest_date, used_count, updated_at) "
        "VALUES ($1, $2, $3, $4::date, 1, now()) "
        "ON CONFLICT (group_id, qq_id, pet_id, harvest_date) DO UPDATE SET "
        "used_count = isekai_tree_pet_harvest_counts.used_count + 1, "
        "updated_at = now() "
        "WHERE isekai_tree_pet_harvest_counts.used_count < $5 "
        "RETURNING used_count",
        group_id,
        qq_id,
        pet_id,
        harvest_date,
        DEFAULT_PET_HARVEST_LIMIT,
    )
    if pet_used is None:
        raise TreePetHarvestLimitReachedError
    total_used = await conn.fetchval(
        "INSERT INTO isekai_tree_harvest_counts "
        "(group_id, qq_id, harvest_date, used_count, updated_at) "
        "VALUES ($1, $2, $3::date, 1, now()) "
        "ON CONFLICT (group_id, qq_id, harvest_date) DO UPDATE SET "
        "used_count = isekai_tree_harvest_counts.used_count + 1, "
        "updated_at = now() "
        "WHERE isekai_tree_harvest_counts.used_count < $4 "
        "RETURNING used_count",
        group_id,
        qq_id,
        harvest_date,
        total_limit,
    )
    if total_used is None:
        raise TreeTotalHarvestLimitReachedError
    return int(pet_used), int(total_used)


async def harvest(group_id: int, qq_id: int, slot_index: int = 0) -> HarvestResult:
    _validate_identity(group_id, qq_id)
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        _, caretaker_pet = await _require_caretaker_tx(conn, group_id, qq_id)
        limit = await _slot_limit_tx(conn, group_id, qq_id)
        slots = await _list_slots_tx(conn, group_id, qq_id, limit)
        if slot_index > 0:
            if slot_index > len(slots):
                raise TreeInvalidSlotIndexError
            target = slots[slot_index - 1]
            if target.status in ("", "empty"):
                raise TreeSlotEmptyError
            if target.status != "mature":
                raise TreeSlotNotMatureError
            selected = [target]
        else:
            selected = [
                slot
                for slot in slots
                if slot.status == "mature" and slot.fruit_count > 0
            ]
            if not selected:
                if any(slot.status not in ("", "empty") for slot in slots):
                    raise TreeSlotNotMatureError
                raise TreeSlotEmptyError
        amount = sum(max(0, slot.fruit_count) for slot in selected)
        if amount <= 0:
            raise TreeSlotEmptyError
        now = _normalize_now(_now())
        total_limit = await _total_harvest_limit_tx(conn, group_id, qq_id)
        pet_used, total_used = await _consume_harvest_tx(
            conn,
            group_id,
            qq_id,
            caretaker_pet.pet.id,
            now,
            total_limit,
        )
        await economy.grant_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=qq_id,
            target=EXPERIENCE_FRUIT_GOODS_UUID,
            quantity=amount,
            kind=HARVEST_SOURCE,
        )
        for slot in selected:
            await _save_slot_tx(
                conn,
                replace(
                    _empty_slot(group_id, qq_id, slot.slot_index),
                    updated_at=now,
                ),
            )
        return HarvestResult(
            amount=amount,
            pet_harvests_used=pet_used,
            pet_harvests_remaining=max(0, DEFAULT_PET_HARVEST_LIMIT - pet_used),
            pet_harvest_limit=DEFAULT_PET_HARVEST_LIMIT,
            total_harvests_used=total_used,
            total_harvests_remaining=max(0, total_limit - total_used),
            total_harvest_limit=total_limit,
            slots=tuple(slot.slot_index for slot in selected),
        )


def _apply_percent(value: int, multiplier: int) -> int:
    if value <= 0 or multiplier <= 0:
        return 0
    return value * multiplier // PERCENT_SCALE


def calculate_basic_attack_damage(
    stage: pet.StageDefinition,
    stats: RoleStats,
    *,
    critical: bool = False,
    ignore_total_bonus: bool = False,
) -> int:
    normalized = stats.normalize()
    base = stage.base_attack + normalized.attack_power
    damage = _apply_percent(base, PERCENT_SCALE + normalized.basic_attack_damage_bonus)
    if critical and normalized.crit_rate > 0:
        damage = _apply_percent(damage, normalized.crit_damage)
    if not ignore_total_bonus:
        damage = _apply_percent(damage, PERCENT_SCALE + normalized.total_damage_bonus)
    return damage


def calculate_skill_damage(
    skill: pet.SkillDefinition,
    stats: RoleStats,
    *,
    ignore_total_bonus: bool = False,
) -> int:
    normalized = stats.normalize()
    base = skill.fixed_damage + normalized.skill_attack_power
    damage = _apply_percent(base, PERCENT_SCALE + normalized.skill_damage_bonus)
    if not ignore_total_bonus:
        damage = _apply_percent(damage, PERCENT_SCALE + normalized.total_damage_bonus)
    return damage


def calculate_taken_damage(incoming: int, stats: RoleStats) -> int:
    if incoming <= 0:
        return 0
    normalized = stats.normalize()
    return incoming * (PERCENT_SCALE - normalized.damage_reduction) // PERCENT_SCALE


async def _talent_role_stats_tx(
    conn: asyncpg.Connection,
    season_id: str,
    group_id: int,
    qq_id: int,
) -> RoleStats:
    rows = await conn.fetch(
        "SELECT talent_key, points FROM season_user_talents "
        "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
        season_id,
        group_id,
        qq_id,
    )
    stats = RoleStats()
    for row in rows:
        points = int(row["points"] or 0)
        spec = _TALENT_STAT_PER_POINT.get(str(row["talent_key"]))
        if points > 0 and spec is not None:
            key, per_point = spec
            stats = stats.with_stat(key, points * per_point)
    return stats


async def _role_stats_for_pet_tx(
    conn: asyncpg.Connection,
    group_id: int,
    qq_id: int,
    pet_type: str,
    now: datetime,
) -> RoleStats:
    base = character.default_role_stats()
    season_id = await conn.fetchval(
        "SELECT id FROM seasons WHERE status = 'active' "
        "ORDER BY starts_at DESC, id DESC LIMIT 1"
    )
    if season_id is None:
        return base.normalize()
    season_id_text = str(season_id)
    total_xp = await conn.fetchval(
        "SELECT total_xp FROM season_user_progress "
        "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
        season_id_text,
        group_id,
        qq_id,
    )
    level = season.progress_from_total_xp(int(total_xp or 0)).level
    english_type = _PET_TYPE_TO_ENGLISH.get(pet_type.strip(), "")
    try:
        theme_stats = season.theme_role_stats_at(
            season_id_text, _normalize_now(now), english_type
        )
    except Exception:  # noqa: BLE001
        theme_stats = RoleStats()
    stats = (
        base.add(season.raw_role_stats_for_level_benefits(level))
        .add(theme_stats)
        .add(await _talent_role_stats_tx(conn, season_id_text, group_id, qq_id))
    )
    user_artifact = await artifact_mod._get_artifact_tx(
        conn, season_id_text, group_id, qq_id
    )
    if user_artifact is not None:
        stats = stats.add(
            artifact_mod.artifact_role_stats_for_pet_type(user_artifact, pet_type)
        )
    return stats.normalize()


async def caretaker_attack_damage_tx(  # noqa: PLR0913, PLR0917
    conn: asyncpg.Connection,
    group_id: int,
    owner_qq_id: int,
    thief_qq_id: int,
    caretaker_pet: pet.PetView,
    thief_pet: pet.PetView,
    now: datetime,
) -> int:
    attacker_stats = await _role_stats_for_pet_tx(
        conn,
        group_id,
        owner_qq_id,
        caretaker_pet.definition.pet_type,
        now,
    )
    victim_stats = await _role_stats_for_pet_tx(
        conn,
        group_id,
        thief_qq_id,
        thief_pet.definition.pet_type,
        now,
    )
    basic_damage = calculate_basic_attack_damage(
        caretaker_pet.stage,
        attacker_stats,
        critical=False,
    )
    incoming = basic_damage
    for skill in caretaker_pet.stage.skills:
        if skill.fixed_damage <= 0:
            continue
        skill_damage = calculate_skill_damage(skill, attacker_stats)
        if skill_damage > 0:
            incoming = (basic_damage * 60 + skill_damage * 40) // 100
        break
    damage = calculate_taken_damage(incoming, victim_stats)
    if damage <= 0 and incoming > 0:
        return 1
    return damage


async def steal(  # noqa: C901, PLR0912
    group_id: int,
    thief_qq_id: int,
    owner_qq_id: int,
    slot_index: int = 1,
) -> StealResult:
    _validate_identity(group_id, thief_qq_id)
    if owner_qq_id <= 0:
        raise TreeInvalidIdentityError
    if thief_qq_id == owner_qq_id:
        raise TreeCannotStealSelfError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        state, caretaker_pet = await _settle_tx(conn, group_id, owner_qq_id)
        limit = await _slot_limit_tx(conn, group_id, owner_qq_id)
        if slot_index <= 0 or slot_index > limit:
            raise TreeInvalidSlotIndexError
        slots = await _list_slots_tx(conn, group_id, owner_qq_id, limit)
        target = slots[slot_index - 1]
        if target.status in ("", "empty"):
            raise TreeSlotEmptyError
        if target.status != "mature":
            raise TreeSlotNotMatureError
        if state is None or caretaker_pet is None:
            raise TreeNoCaretakerError
        if thief_qq_id in target.stolen_qq_ids:
            raise TreeAlreadyStolenError
        if target.fruit_count <= 1:
            raise TreeNothingToStealError
        thief_pet = await pet.active_pet_tx(conn, group_id, thief_qq_id)
        if thief_pet is None:
            raise pet.NoActivePetError
        if thief_pet.pet.current_hp <= 0:
            raise pet.PetDefeatedError
        now = _normalize_now(_now())
        caretaker_name = caretaker_pet.stage.name
        thief_name = thief_pet.stage.name
        attack_triggered = False
        attack_damage = 0
        thief_hp_after = thief_pet.pet.current_hp
        if _roll_percent(STEAL_ATTACK_PERCENT):
            attack_triggered = True
            damage = await caretaker_attack_damage_tx(
                conn,
                group_id,
                owner_qq_id,
                thief_qq_id,
                caretaker_pet,
                thief_pet,
                now,
            )
            if damage <= 0:
                damage = 1
            damage_result = await pet_progression.damage_active_pet_hp_tx(
                conn, group_id, thief_qq_id, damage
            )
            attack_damage = damage_result.damaged
            thief_hp_after = damage_result.after
            if damage_result.after <= 0:
                return StealResult(
                    stolen=False,
                    amount=0,
                    remaining=target.fruit_count,
                    attack_triggered=True,
                    attack_damage=attack_damage,
                    thief_hp_after=thief_hp_after,
                    caretaker_pet_name=caretaker_name,
                    thief_pet_name=thief_name,
                )
        await economy.grant_item_tx(
            conn=conn,
            group_id=group_id,
            qq_id=thief_qq_id,
            target=EXPERIENCE_FRUIT_GOODS_UUID,
            quantity=1,
            kind=STEAL_SOURCE,
        )
        updated_slot = replace(
            target,
            fruit_count=target.fruit_count - 1,
            stolen_qq_ids=(*target.stolen_qq_ids, thief_qq_id),
            updated_at=now,
        )
        await _save_slot_tx(conn, updated_slot)
        return StealResult(
            stolen=True,
            amount=1,
            remaining=updated_slot.fruit_count,
            attack_triggered=attack_triggered,
            attack_damage=attack_damage,
            thief_hp_after=thief_hp_after,
            caretaker_pet_name=caretaker_name,
            thief_pet_name=thief_name,
        )


def format_tree_text(title: str, view: TreeView) -> str:
    lines = [title or "异界之树", f"结果位：{view.slot_limit}/{MAX_SLOTS}"]
    if view.caretaker is not None:
        lines.append(f"照看宠物：{view.caretaker.stage.name}")
    else:
        has_growing = any(
            not slot_view.locked and slot_view.slot.status == "growing"
            for slot_view in view.slots
        )
        if view.growth_stopped or has_growing:
            lines.append("当前无照看宠物，果实停止成长了")
        else:
            lines.append("当前无照看宠物")
    lines.append("发送：撒下精华 [结果位序号] / 一键撒下精华 / 收获果实 [结果位序号]")
    lines.append("发送：偷果 @成员 [结果位序号]")
    return "\n".join(lines)


def reply_tree_error(  # noqa: PLR0911
    error: Exception,
    *,
    steal: bool = False,
    recall: bool = False,
) -> str:
    if steal and isinstance(error, TreeNoCaretakerError):
        return "对方异界之树当前没有照看宠物，不能偷果。"
    if recall and isinstance(error, (pet.ActivePetExistsError, pet.PetSealFullError)):
        return "当前已有宠物出场或封印位已满。"
    if isinstance(error, IsekaiTreeError):
        return str(error)
    if isinstance(error, pet.ActivePetExistsError):
        return "当前已有宠物在出场或照看中，请先处理后再操作。"
    if isinstance(error, pet.NoActivePetError):
        return "当前没有出场宠物。"
    if isinstance(error, pet.PetDefeatedError):
        return "当前出场宠物生命值为 0，不能偷果。"
    return "异界之树操作失败，请稍后再试。"


def _load_tree_image(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as opened:
            return opened.convert("RGBA")
    except OSError:
        return None


def _fit_image(source: Image.Image, max_width: int, max_height: int) -> Image.Image:
    width, height = source.size
    if width <= 0 or height <= 0:
        return source
    scale = min(max_width / width, max_height / height)
    target_size = (
        max(1, round(width * scale)),
        max(1, round(height * scale)),
    )
    if target_size == source.size:
        return source
    return source.resize(target_size, Image.Resampling.LANCZOS)


def _paste_fit(
    canvas: Image.Image,
    image_path: Path,
    rect: tuple[int, int, int, int],
) -> bool:
    source = _load_tree_image(image_path)
    if source is None:
        return False
    x, y, width, height = rect
    fitted = _fit_image(source, width, height)
    offset_x = x + (width - fitted.width) // 2
    offset_y = y + (height - fitted.height) // 2
    canvas.alpha_composite(fitted, (offset_x, offset_y))
    return True


def _slot_label_text(slot: Slot, index: int, limit: int, view: TreeView) -> str:
    if index > limit:
        return f"{index}号：未开放"
    if slot.status == "mature":
        return f"{index}号：成熟 x{slot.fruit_count}"
    if slot.status == "growing":
        remaining = max(0, FRUIT_MATURE_DURATION_SECONDS - slot.growth_seconds)
        minutes, seconds = divmod(remaining, 60)
        paused = view.growth_stopped or view.caretaker is None
        status = "停止成长" if paused else "成长中"
        return f"{index}号：{status}\n剩余 {minutes:02d}:{seconds:02d}"
    return f"{index}号：空"


def render_tree_image(  # noqa: C901, PLR0912, PLR0915
    view: TreeView, title: str = "异界之树"
) -> bytes:
    base_path = TREE_IMAGE_DIR / TREE_BASE_IMAGE_NAME
    if not base_path.is_file():
        raise FileNotFoundError(base_path)
    width, height = TREE_IMAGE_SIZE
    canvas = Image.new("RGBA", (width, height), (*TREE_BACKGROUND, 255))
    if not _paste_fit(canvas, base_path, (160, 92, 560, 520)):
        raise FileNotFoundError(base_path)
    draw = ImageDraw.Draw(canvas)

    title_font = load_font(34)
    status_font = load_font(17)
    label_font = load_font(17)
    caretaker_title_font = load_font(22)
    caretaker_detail_font = load_font(17)
    draw.text(
        (38, 58),
        title or "异界之树",
        font=title_font,
        fill=TREE_TITLE_COLOR,
        anchor="ls",
    )
    draw.text(
        (40, 106),
        f"结果位：{view.slot_limit}/{MAX_SLOTS}",
        font=status_font,
        fill=TREE_STATUS_COLOR,
        anchor="ls",
    )

    slot_by_index = {slot_view.slot.slot_index: slot_view for slot_view in view.slots}
    for index in range(1, MAX_SLOTS + 1):
        slot_view = slot_by_index.get(
            index, _empty_slot_view(index, locked=index > view.slot_limit)
        )
        slot = slot_view.slot
        label_x, label_y = _SLOT_LABEL_POSITIONS[index]
        if index <= view.slot_limit:
            fruit_x, fruit_y = _SLOT_FRUIT_POSITIONS[index]
            if slot.status == "growing":
                _paste_fit(
                    canvas,
                    TREE_IMAGE_DIR / FRUIT_GROWING_IMAGE_NAME,
                    (fruit_x - 34, fruit_y - 42, 68, 68),
                )
            elif slot.status == "mature":
                _paste_fit(
                    canvas,
                    TREE_IMAGE_DIR / FRUIT_MATURE_IMAGE_NAME,
                    (fruit_x - 36, fruit_y - 44, 72, 72),
                )
        color = TREE_LOCKED_COLOR if slot_view.locked else TREE_LABEL_COLOR
        text = _slot_label_text(slot, index, view.slot_limit, view)
        line_height = int(label_font.size * 1.2)
        for line_index, line in enumerate(wrap_text(text, label_font, 160)):
            draw.text(
                (label_x, label_y + line_index * line_height),
                line,
                font=label_font,
                fill=color,
                anchor="la",
            )

    box_x, box_y, box_w, box_h = 40, 585, 820, 94
    draw.rounded_rectangle(
        (box_x, box_y, box_x + box_w, box_y + box_h),
        radius=8,
        fill=TREE_CARETAKER_FILL,
        outline=TREE_CARETAKER_STROKE,
        width=2,
    )
    text_x = box_x + 24
    if view.caretaker is not None and view.caretaker.stage.image.strip():
        image_path = pet.PET_IMAGE_DIR / view.caretaker.stage.image
        draw.rounded_rectangle(
            (box_x + 20, box_y + 12, box_x + 112, box_y + 82),
            radius=8,
            fill=TREE_CARETAKER_IMAGE_BG,
        )
        if _paste_fit(
            canvas,
            image_path,
            (box_x + 22, box_y + 12, 90, 70),
        ):
            text_x = box_x + 130
    if view.caretaker is not None:
        caretaker_title = f"照看宠物：{view.caretaker.stage.name}"
        caretaker_detail = "正在照看异界之树，果实会随时间成长。"
        title_y = box_y + 36
    else:
        has_growing = any(
            not slot_view.locked and slot_view.slot.status == "growing"
            for slot_view in view.slots
        )
        if view.growth_stopped or has_growing:
            caretaker_title = "当前无照看宠物，果实停止成长了"
        else:
            caretaker_title = "当前无照看宠物"
        caretaker_detail = "发送 照看异界之树 可让当前出场宠物照看。"
        title_y = box_y + 38
    draw.text(
        (text_x, title_y),
        caretaker_title,
        font=caretaker_title_font,
        fill=TREE_CARETAKER_TITLE_COLOR,
        anchor="ls",
    )
    draw.text(
        (text_x, box_y + 68),
        caretaker_detail,
        font=caretaker_detail_font,
        fill=TREE_CARETAKER_DETAIL_COLOR,
        anchor="ls",
    )
    return png_bytes(canvas.convert("RGB"))
