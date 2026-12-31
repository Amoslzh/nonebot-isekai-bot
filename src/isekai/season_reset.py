from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from isekai.db import get_pool
from isekai.economy import TZ_SHANGHAI
from isekai.season import (
    ACTIVE_SEASON_STATUS,
    ARTIFACT_BREAKTHROUGH_CAPSULE_GOODS_UUID,
    ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD,
    ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD,
    BLESSING_FIRE_GOODS_UUID,
    ENDED_SEASON_STATUS,
    EXPEDITION_MARK_GOODS_UUID,
    MAX_INT64,
    RIFT_DUST_GOODS_UUID,
    SEASON_RESET_REWARD_SOURCE,
    ActiveSeason,
    ArtifactBreakthroughOverflowError,
    InvalidSeasonError,
    ResetSeasonRequest,
    ResetSeasonResult,
    SeasonAlreadyActiveError,
    SeasonAlreadyExistsError,
    SeasonGoodsNotFoundError,
    SeasonUnavailableError,
    add_artifact_breakthrough_levels,
    artifact_breakthrough_reward_quantity_checked,
    default_season_end_at,
    default_season_name_for_id,
    expedition_marks_for_level,
    next_season_id,
    next_season_name,
    progress_from_total_xp,
    reset_blessing_fire_reward,
)

if TYPE_CHECKING:
    import asyncpg

RESET_UNSEAL_STONE_GOODS_UUID = "isekai-unseal-stone"
RESET_UNSEAL_STONE_CLEAR_SOURCE = "SEASON_RESET_UNSEAL_STONE_CLEAR"
RESET_RIFT_DUST_CLEAR_SOURCE = "SEASON_RESET_RIFT_DUST_CLEAR"
RESET_ABYSS_FRAGMENT_GOODS_UUID = "isekai-abyss-fragment"
RESET_ABYSS_FRAGMENT_CLEAR_SOURCE = "SEASON_RESET_ABYSS_FRAGMENT_CLEAR"
RESET_EQUIPMENT_CHEST_CLEAR_SOURCE = "SEASON_RESET_EQUIPMENT_CHEST_CLEAR"
RESET_EQUIPMENT_CHEST_GOODS_UUIDS = (
    "isekai-abyss-equipment-chest-c",
    "isekai-abyss-equipment-chest-b",
    "isekai-abyss-equipment-chest-a",
    "isekai-abyss-equipment-chest-s",
)
RESET_SEAL_DURATION = timedelta(days=30)
_ENCHANT_SLOTS = {"S": 8, "A": 6, "B": 4}
_UNSEAL_REQUIRED = {"S": 300, "A": 100, "B": 50}
_DEFAULT_ENCHANT_SLOTS = 2
_DEFAULT_UNSEAL_REQUIRED = 20


@dataclass(slots=True)
class _RewardPlayer:
    group_id: int
    qq_id: int
    season_level: int = 0
    artifact_level: int = 0
    breakthrough_level: int = 0


@dataclass(slots=True)
class _RewardSummary:
    rewarded_player_count: int = 0
    season_reward_mail_count: int = 0
    expedition_mark_count: int = 0
    blessing_fire_count: int = 0
    breakthrough_rift_dust_count: int = 0
    breakthrough_experience_capsule_count: int = 0
    notification_group_ids: tuple[int, ...] = ()


def _as_shanghai(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(TZ_SHANGHAI)
    if value.tzinfo is None:
        return value.replace(tzinfo=TZ_SHANGHAI)
    return value.astimezone(TZ_SHANGHAI)


def normalize_reset_request(
    request: ResetSeasonRequest, *, now: datetime | None = None
) -> ResetSeasonRequest:
    season_id = request.new_season_id.strip()
    if not season_id:
        raise InvalidSeasonError
    season_name = request.new_season_name.strip() or default_season_name_for_id(
        season_id
    )
    starts_at = _as_shanghai(request.starts_at or now)
    ends_at = (
        _as_shanghai(request.ends_at)
        if request.ends_at is not None
        else default_season_end_at(starts_at)
    )
    if ends_at is None:
        ends_at = starts_at
    return ResetSeasonRequest(
        new_season_id=season_id,
        new_season_name=season_name,
        starts_at=starts_at,
        ends_at=ends_at,
    )


async def get_notification_group_ids(season_id: str) -> tuple[int, ...]:
    cleaned = season_id.strip()
    if not cleaned:
        raise InvalidSeasonError
    pool = await get_pool()
    rows = await pool.fetch(
        "SELECT DISTINCT group_id FROM ("
        "SELECT group_id FROM season_user_progress WHERE season_id = $1 "
        "UNION "
        "SELECT group_id FROM season_user_artifacts WHERE season_id = $1"
        ") season_groups WHERE group_id > 0 ORDER BY group_id",
        cleaned,
    )
    return tuple(int(row["group_id"]) for row in rows)


async def get_active_notification_group_ids() -> tuple[int, ...]:
    pool = await get_pool()
    rows = await pool.fetch(
        "SELECT DISTINCT group_id FROM ("
        "SELECT group_id FROM season_user_progress WHERE season_id IN ("
        "SELECT id FROM seasons WHERE status = $1) "
        "UNION "
        "SELECT group_id FROM season_user_artifacts WHERE season_id IN ("
        "SELECT id FROM seasons WHERE status = $1)"
        ") season_groups WHERE group_id > 0 ORDER BY group_id",
        ACTIVE_SEASON_STATUS,
    )
    return tuple(int(row["group_id"]) for row in rows)


async def reset_to_next_season(
    now: datetime | None = None,
) -> ResetSeasonResult:
    current = await _get_active_season()
    local_now = _as_shanghai(now)
    starts_at = local_now
    if current.ends_at is not None and local_now >= current.ends_at:
        starts_at = _as_shanghai(current.ends_at)
    return await reset_season(
        ResetSeasonRequest(
            new_season_id=next_season_id(current.id),
            new_season_name=next_season_name(current.name, current.id),
            starts_at=starts_at,
            ends_at=default_season_end_at(starts_at),
        ),
        now=now,
    )


async def _get_active_season() -> ActiveSeason:
    pool = await get_pool()
    row = await pool.fetchrow(
        "SELECT id, name, starts_at, ends_at FROM seasons WHERE status = $1 "
        "ORDER BY starts_at DESC, id DESC LIMIT 1",
        ACTIVE_SEASON_STATUS,
    )
    if row is None:
        raise SeasonUnavailableError
    return ActiveSeason(
        id=str(row["id"]),
        name=str(row["name"]),
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
    )


async def _current_season_for_update_tx(conn: asyncpg.Connection) -> ActiveSeason:
    row = await conn.fetchrow(
        "SELECT id, name, starts_at, ends_at FROM seasons WHERE status = $1 "
        "ORDER BY starts_at DESC, id DESC LIMIT 1 FOR UPDATE",
        ACTIVE_SEASON_STATUS,
    )
    if row is None:
        raise SeasonUnavailableError
    return ActiveSeason(
        id=str(row["id"]),
        name=str(row["name"]),
        starts_at=row["starts_at"],
        ends_at=row["ends_at"],
    )


async def _season_exists_for_update_tx(
    conn: asyncpg.Connection, season_id: str
) -> bool:
    existing = await conn.fetchval(
        "SELECT id FROM seasons WHERE id = $1 FOR UPDATE", season_id
    )
    return existing is not None


async def _find_active_goods_tx(conn: asyncpg.Connection, target: str) -> int:
    goods_id = await conn.fetchval(
        "SELECT id FROM goods WHERE active = true AND (uuid = $1 OR name = $1) "
        "ORDER BY id LIMIT 1",
        target,
    )
    if goods_id is None:
        raise SeasonGoodsNotFoundError
    return int(goods_id)


async def _collect_reset_reward_players_tx(
    conn: asyncpg.Connection, season_id: str
) -> list[_RewardPlayer]:
    players: dict[tuple[int, int], _RewardPlayer] = {}
    progress_rows = await conn.fetch(
        "SELECT group_id, qq_id, total_xp FROM season_user_progress "
        "WHERE season_id = $1 ORDER BY group_id, qq_id FOR UPDATE",
        season_id,
    )
    for row in progress_rows:
        group_id = int(row["group_id"])
        qq_id = int(row["qq_id"])
        level = progress_from_total_xp(int(row["total_xp"])).level
        players[(group_id, qq_id)] = _RewardPlayer(
            group_id=group_id, qq_id=qq_id, season_level=level
        )
    artifact_rows = await conn.fetch(
        "SELECT group_id, qq_id, level, breakthrough_level "
        "FROM season_user_artifacts WHERE season_id = $1 "
        "ORDER BY group_id, qq_id FOR UPDATE",
        season_id,
    )
    for row in artifact_rows:
        group_id = int(row["group_id"])
        qq_id = int(row["qq_id"])
        player = players.setdefault(
            (group_id, qq_id), _RewardPlayer(group_id=group_id, qq_id=qq_id)
        )
        level = int(row["level"] or 0)
        player.artifact_level = max(player.artifact_level, level)
        breakthrough = int(row["breakthrough_level"] or 0)
        if breakthrough > 0:
            total, ok = add_artifact_breakthrough_levels(
                player.breakthrough_level, breakthrough
            )
            if not ok:
                raise ArtifactBreakthroughOverflowError
            player.breakthrough_level = total
    return [players[key] for key in sorted(players)]


def _player_rewards(player: _RewardPlayer) -> tuple[int, int, int, int]:
    marks = expedition_marks_for_level(player.season_level)
    blessing = reset_blessing_fire_reward(player.season_level, player.artifact_level)
    dust, ok = artifact_breakthrough_reward_quantity_checked(
        player.breakthrough_level, ARTIFACT_BREAKTHROUGH_RIFT_DUST_REWARD
    )
    if not ok:
        raise ArtifactBreakthroughOverflowError
    capsules, ok = artifact_breakthrough_reward_quantity_checked(
        player.breakthrough_level, ARTIFACT_BREAKTHROUGH_CAPSULE_REWARD
    )
    if not ok:
        raise ArtifactBreakthroughOverflowError
    return marks, blessing, dust, capsules


def _add_checked_summary(total: int, value: int) -> int:
    if total > MAX_INT64 - value:
        raise ArtifactBreakthroughOverflowError
    return total + value


async def _create_reset_reward_mails_tx(
    conn: asyncpg.Connection, previous: ActiveSeason
) -> _RewardSummary:
    players = await _collect_reset_reward_players_tx(conn, previous.id)
    if not players:
        return _RewardSummary()
    has_breakthrough = any(player.breakthrough_level > 0 for player in players)
    mark_goods_id = await _find_active_goods_tx(conn, EXPEDITION_MARK_GOODS_UUID)
    blessing_goods_id = await _find_active_goods_tx(conn, BLESSING_FIRE_GOODS_UUID)
    dust_goods_id = await _find_active_goods_tx(conn, RIFT_DUST_GOODS_UUID)
    capsule_goods_id = 0
    if has_breakthrough:
        capsule_goods_id = await _find_active_goods_tx(
            conn, ARTIFACT_BREAKTHROUGH_CAPSULE_GOODS_UUID
        )
    title = "赛季结算奖励：" + (previous.name.strip() or previous.id.strip())
    body = "当前赛季已结束，结算奖励如下。发送 领取邮件[序号] 领取附件。"
    summary = _RewardSummary()
    group_ids: set[int] = set()
    for player in players:
        marks, blessing, dust, capsules = _player_rewards(player)
        if marks <= 0 and blessing <= 0 and dust <= 0 and capsules <= 0:
            continue
        mail_id = int(
            await conn.fetchval(
                "INSERT INTO system_mails (group_id, qq_id, title, body, source) "
                "VALUES ($1, $2, $3, $4, $5) RETURNING id",
                player.group_id,
                player.qq_id,
                title,
                body,
                SEASON_RESET_REWARD_SOURCE,
            )
        )
        await _insert_mail_items_tx(
            conn,
            mail_id,
            mark_goods_id,
            marks,
            blessing_goods_id,
            blessing,
            dust_goods_id,
            dust,
            capsule_goods_id,
            capsules,
        )
        summary.expedition_mark_count += marks
        summary.blessing_fire_count += blessing
        summary.breakthrough_rift_dust_count = _add_checked_summary(
            summary.breakthrough_rift_dust_count, dust
        )
        summary.breakthrough_experience_capsule_count = _add_checked_summary(
            summary.breakthrough_experience_capsule_count, capsules
        )
        summary.rewarded_player_count += 1
        summary.season_reward_mail_count += 1
        if player.group_id > 0:
            group_ids.add(player.group_id)
    summary.notification_group_ids = tuple(sorted(group_ids))
    return summary


async def _insert_mail_items_tx(  # noqa: PLR0913, PLR0917
    conn: asyncpg.Connection,
    mail_id: int,
    mark_goods_id: int,
    marks: int,
    blessing_goods_id: int,
    blessing: int,
    dust_goods_id: int,
    dust: int,
    capsule_goods_id: int,
    capsules: int,
) -> None:
    if marks > 0:
        await conn.execute(
            "INSERT INTO system_mail_items (mail_id, goods_id, quantity) "
            "VALUES ($1, $2, $3)",
            mail_id,
            mark_goods_id,
            marks,
        )
    if blessing > 0:
        await conn.execute(
            "INSERT INTO system_mail_items (mail_id, goods_id, quantity) "
            "VALUES ($1, $2, $3)",
            mail_id,
            blessing_goods_id,
            blessing,
        )
    if dust > 0:
        await conn.execute(
            "INSERT INTO system_mail_items (mail_id, goods_id, quantity) "
            "VALUES ($1, $2, $3)",
            mail_id,
            dust_goods_id,
            dust,
        )
    if capsules > 0:
        if capsule_goods_id <= 0:
            raise SeasonGoodsNotFoundError
        await conn.execute(
            "INSERT INTO system_mail_items (mail_id, goods_id, quantity) "
            "VALUES ($1, $2, $3)",
            mail_id,
            capsule_goods_id,
            capsules,
        )


def _empty_enchant_affixes_json(quality: str) -> str:
    count = _ENCHANT_SLOTS.get(quality.upper(), _DEFAULT_ENCHANT_SLOTS)
    return "[" + ",".join("{}" for _ in range(count)) + "]"


def _unseal_required(quality: str) -> int:
    return _UNSEAL_REQUIRED.get(quality.upper(), _DEFAULT_UNSEAL_REQUIRED)


def _affected_rows(status: str) -> int:
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return 0


async def _reset_equipment_for_season_tx(
    conn: asyncpg.Connection, sealed_until: datetime
) -> int:
    status = await conn.execute(
        "UPDATE user_equipment_instances "
        "SET enchant_affixes = CASE upper(quality) "
        "WHEN 'S' THEN $1::jsonb WHEN 'A' THEN $2::jsonb "
        "WHEN 'B' THEN $3::jsonb ELSE $4::jsonb END, "
        "equipped_slot = '', sealed_until = $5, unseal_progress = 0, "
        "unseal_required = CASE upper(quality) "
        "WHEN 'S' THEN $6 WHEN 'A' THEN $7 WHEN 'B' THEN $8 ELSE $9 END, "
        "updated_at = now()",
        _empty_enchant_affixes_json("S"),
        _empty_enchant_affixes_json("A"),
        _empty_enchant_affixes_json("B"),
        _empty_enchant_affixes_json("C"),
        sealed_until,
        _unseal_required("S"),
        _unseal_required("A"),
        _unseal_required("B"),
        _unseal_required("C"),
    )
    return _affected_rows(status)


async def _clear_inventory_goods_tx(
    conn: asyncpg.Connection, goods_uuid: str, kind: str
) -> int:
    goods_id = await conn.fetchval(
        "SELECT id FROM goods WHERE active = true AND (uuid = $1 OR name = $1) "
        "ORDER BY id LIMIT 1",
        goods_uuid,
    )
    if goods_id is None:
        return 0
    await conn.execute(
        "INSERT INTO item_ledger (group_id, qq_id, goods_id, quantity, gold, kind) "
        "SELECT group_id, qq_id, goods_id, -quantity, 0, $2 FROM user_items "
        "WHERE goods_id = $1 AND quantity > 0",
        goods_id,
        kind,
    )
    status = await conn.execute("DELETE FROM user_items WHERE goods_id = $1", goods_id)
    return _affected_rows(status)


async def _clear_season_materials_tx(conn: asyncpg.Connection) -> None:
    await _clear_inventory_goods_tx(
        conn, RESET_UNSEAL_STONE_GOODS_UUID, RESET_UNSEAL_STONE_CLEAR_SOURCE
    )
    await _clear_inventory_goods_tx(
        conn, RIFT_DUST_GOODS_UUID, RESET_RIFT_DUST_CLEAR_SOURCE
    )
    for goods_uuid in RESET_EQUIPMENT_CHEST_GOODS_UUIDS:
        await _clear_inventory_goods_tx(
            conn, goods_uuid, RESET_EQUIPMENT_CHEST_CLEAR_SOURCE
        )
    await _clear_inventory_goods_tx(
        conn, RESET_ABYSS_FRAGMENT_GOODS_UUID, RESET_ABYSS_FRAGMENT_CLEAR_SOURCE
    )


async def reset_season(
    request: ResetSeasonRequest, *, now: datetime | None = None
) -> ResetSeasonResult:
    normalized = normalize_reset_request(request, now=now)
    if (
        normalized.starts_at is None
        or normalized.ends_at is None
        or not normalized.new_season_name
    ):
        raise InvalidSeasonError
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        previous = await _current_season_for_update_tx(conn)
        if previous.id == normalized.new_season_id:
            raise SeasonAlreadyActiveError
        if await _season_exists_for_update_tx(conn, normalized.new_season_id):
            raise SeasonAlreadyExistsError
        summary = await _create_reset_reward_mails_tx(conn, previous)
        await conn.execute(
            "UPDATE seasons SET status = $2, ends_at = $3, updated_at = now() "
            "WHERE status = $1",
            ACTIVE_SEASON_STATUS,
            ENDED_SEASON_STATUS,
            normalized.starts_at,
        )
        row = await conn.fetchrow(
            "INSERT INTO seasons (id, name, status, starts_at, ends_at) "
            "VALUES ($1, $2, $3, $4, $5) "
            "RETURNING id, name, starts_at, ends_at",
            normalized.new_season_id,
            normalized.new_season_name,
            ACTIVE_SEASON_STATUS,
            normalized.starts_at,
            normalized.ends_at,
        )
        current = ActiveSeason(
            id=str(row["id"]),
            name=str(row["name"]),
            starts_at=row["starts_at"],
            ends_at=row["ends_at"],
        )
        reset_count = await _reset_equipment_for_season_tx(
            conn, normalized.starts_at + RESET_SEAL_DURATION
        )
        await _clear_season_materials_tx(conn)
    return ResetSeasonResult(
        previous_season=previous,
        current_season=current,
        reset_equipment_count=reset_count,
        rewarded_player_count=summary.rewarded_player_count,
        season_reward_mail_count=summary.season_reward_mail_count,
        expedition_mark_count=summary.expedition_mark_count,
        blessing_fire_count=summary.blessing_fire_count,
        breakthrough_rift_dust_count=summary.breakthrough_rift_dust_count,
        breakthrough_experience_capsule_count=(
            summary.breakthrough_experience_capsule_count
        ),
        notification_group_ids=summary.notification_group_ids,
    )
