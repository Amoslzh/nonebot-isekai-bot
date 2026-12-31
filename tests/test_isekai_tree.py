import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import pytest
import pytest_asyncio
from PIL import Image

from isekai import (
    artifact,
    economy,
    item_effects,
    pet,
    pet_progression,
    season,
)
from isekai import isekai_tree as tree
from isekai.character import RoleStats
from isekai.economy import TZ_SHANGHAI

TEST_GROUP_ID = 987654325
TEST_QQ_OWNER = 990000501
TEST_QQ_THIEF = 990000502
TEST_QQ_B = 990000503
TEST_QQ_C = 990000504
TEST_QQ_D = 990000505

FIXED_NOW = datetime(2026, 8, 3, 12, 0, tzinfo=TZ_SHANGHAI)


def _database_url() -> str:
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("ISEKAI_DATABASE_URL="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("ISEKAI_DATABASE_URL not configured")


async def _cleanup_test_rows(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        statements = [
            "DELETE FROM isekai_tree_caretakers WHERE group_id = $1",
            "DELETE FROM isekai_tree_pet_harvest_counts WHERE group_id = $1",
            "DELETE FROM isekai_tree_slots WHERE group_id = $1",
            "DELETE FROM isekai_tree_harvest_counts WHERE group_id = $1",
            "DELETE FROM user_pet_awakening_daily_uses WHERE group_id = $1",
            "DELETE FROM user_pet_awakenings WHERE group_id = $1",
            "DELETE FROM user_pet_blessings WHERE group_id = $1",
            "DELETE FROM user_pets WHERE group_id = $1",
            "DELETE FROM season_user_daily_tasks WHERE group_id = $1",
            "DELETE FROM season_user_talents WHERE group_id = $1",
            "DELETE FROM season_user_artifacts WHERE group_id = $1",
            "DELETE FROM user_item_daily_uses WHERE group_id = $1",
            "DELETE FROM user_item_effects WHERE group_id = $1",
            "DELETE FROM user_items WHERE group_id = $1",
            "DELETE FROM item_ledger WHERE group_id = $1",
            "DELETE FROM coin_ledger WHERE group_id = $1",
            "DELETE FROM season_user_daily_xp WHERE group_id = $1",
            "DELETE FROM season_user_progress WHERE group_id = $1",
            "DELETE FROM season_xp_ledger WHERE group_id = $1",
            "DELETE FROM user_accounts WHERE group_id = $1",
            "DELETE FROM account_groups WHERE group_id = $1",
        ]
        for sql in statements:
            await conn.execute(sql, TEST_GROUP_ID)


@pytest_asyncio.fixture(loop_scope="function")
async def db_pool(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncpg.Pool]:
    pool = await asyncpg.create_pool(dsn=_database_url(), min_size=1, max_size=4)

    async def fake_pool() -> asyncpg.Pool:
        return pool

    monkeypatch.setattr(pet, "get_pool", fake_pool)
    monkeypatch.setattr(item_effects, "get_pool", fake_pool)
    monkeypatch.setattr(pet_progression, "get_pool", fake_pool)
    monkeypatch.setattr(tree, "get_pool", fake_pool)
    monkeypatch.setattr(season, "get_pool", fake_pool)
    monkeypatch.setattr(economy, "get_pool", fake_pool)
    monkeypatch.setattr(artifact, "get_pool", fake_pool)
    monkeypatch.setattr(tree, "_now", lambda: FIXED_NOW)
    await _cleanup_test_rows(pool)
    try:
        yield pool
    finally:
        await _cleanup_test_rows(pool)
        await pool.close()


def _user_pet_view(
    pet_key: str,
    *,
    xp: int = 0,
    current_hp: int = 100,
    pet_id: int = 1,
    active: bool = True,
    caretaking: bool = False,
) -> pet.PetView:
    moment = FIXED_NOW
    return pet.view_from_pet(
        pet.UserPet(
            id=pet_id,
            group_id=TEST_GROUP_ID,
            qq_id=TEST_QQ_OWNER,
            pet_key=pet_key,
            rarity="C",
            xp=xp,
            current_hp=current_hp,
            active=active,
            caretaking=caretaking,
            exiled=False,
            exiled_at=None,
            created_at=moment,
            updated_at=moment,
        )
    )


async def _insert_pet(
    pool: asyncpg.Pool,
    qq_id: int,
    pet_key: str,
    *,
    xp: int = 0,
    current_hp: int = 100,
    rarity: str = "C",
    active: bool = False,
    exiled: bool = False,
    caretaking: bool = False,
) -> int:
    async with pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, qq_id, TEST_GROUP_ID)
        pet_id = await conn.fetchval(
            "INSERT INTO user_pets "
            "(group_id, qq_id, pet_key, rarity, xp, current_hp, active, "
            "exiled, caretaking) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id",
            TEST_GROUP_ID,
            qq_id,
            pet_key,
            rarity,
            xp,
            current_hp,
            active,
            exiled,
            caretaking,
        )
    assert pet_id is not None
    return int(pet_id)


async def _grant_item(
    pool: asyncpg.Pool, qq_id: int, goods_uuid: str, quantity: int
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, qq_id, TEST_GROUP_ID)
        goods = await economy.find_goods_by_name_tx(conn, goods_uuid)
        assert goods is not None
        await economy.add_item_tx(
            conn=conn,
            group_id=TEST_GROUP_ID,
            qq_id=qq_id,
            goods_id=goods.id,
            quantity=quantity,
            kind="TEST_GRANT",
        )


async def _bag_quantity(pool: asyncpg.Pool, qq_id: int, goods_uuid: str) -> int | None:
    async with pool.acquire() as conn:
        value = await conn.fetchval(
            "SELECT ui.quantity FROM user_items ui "
            "JOIN goods g ON g.id = ui.goods_id "
            "WHERE ui.group_id = $1 AND ui.qq_id = $2 AND g.uuid = $3",
            TEST_GROUP_ID,
            qq_id,
            goods_uuid,
        )
    return int(value) if value is not None else None


async def _item_ledger(
    pool: asyncpg.Pool, qq_id: int, goods_uuid: str, kind: str | None = None
) -> list[tuple[int, str]]:
    async with pool.acquire() as conn:
        if kind is None:
            rows = await conn.fetch(
                "SELECT il.quantity, il.kind FROM item_ledger il "
                "JOIN goods g ON g.id = il.goods_id "
                "WHERE il.group_id = $1 AND il.qq_id = $2 AND g.uuid = $3 "
                "ORDER BY il.id",
                TEST_GROUP_ID,
                qq_id,
                goods_uuid,
            )
        else:
            rows = await conn.fetch(
                "SELECT il.quantity, il.kind FROM item_ledger il "
                "JOIN goods g ON g.id = il.goods_id "
                "WHERE il.group_id = $1 AND il.qq_id = $2 AND g.uuid = $3 "
                "AND il.kind = $4 ORDER BY il.id",
                TEST_GROUP_ID,
                qq_id,
                goods_uuid,
                kind,
            )
    return [(int(row["quantity"]), str(row["kind"])) for row in rows]


def _xp_for_level(level: int) -> int:
    return sum(season.xp_required_for_next_level(i) for i in range(1, level))


async def _set_progress(pool: asyncpg.Pool, qq_id: int, total_xp: int) -> str:
    active = await season.get_active_season()
    assert active is not None
    async with pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, qq_id, TEST_GROUP_ID)
        await conn.execute(
            "DELETE FROM season_user_progress "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
            active.id,
            TEST_GROUP_ID,
            qq_id,
        )
        await conn.execute(
            "INSERT INTO season_user_progress "
            "(season_id, group_id, qq_id, total_xp) VALUES ($1, $2, $3, $4)",
            active.id,
            TEST_GROUP_ID,
            qq_id,
            total_xp,
        )
    return active.id


async def _upsert_slot(
    pool: asyncpg.Pool,
    qq_id: int,
    slot_index: int,
    *,
    status: str = "empty",
    growth_seconds: int = 0,
    planted_at: datetime | None = None,
    matured_at: datetime | None = None,
    fruit_count: int = 0,
    stolen_qq_ids: tuple[int, ...] = (),
) -> None:
    async with pool.acquire() as conn:
        await economy.ensure_account_tx(conn, qq_id, TEST_GROUP_ID)
        await conn.execute(
            "INSERT INTO isekai_tree_slots "
            "(season_id, group_id, qq_id, slot_index, status, growth_seconds, "
            "planted_at, matured_at, fruit_count, stolen_qq_ids, updated_at) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::bigint[], now()) "
            "ON CONFLICT (season_id, group_id, qq_id, slot_index) DO UPDATE SET "
            "status = EXCLUDED.status, "
            "growth_seconds = EXCLUDED.growth_seconds, "
            "planted_at = EXCLUDED.planted_at, "
            "matured_at = EXCLUDED.matured_at, "
            "fruit_count = EXCLUDED.fruit_count, "
            "stolen_qq_ids = EXCLUDED.stolen_qq_ids, updated_at = now()",
            tree.DEFAULT_SEASON_ID,
            TEST_GROUP_ID,
            qq_id,
            slot_index,
            status,
            growth_seconds,
            planted_at,
            matured_at,
            fruit_count,
            list(stolen_qq_ids),
        )


async def _slot_row(
    pool: asyncpg.Pool, qq_id: int, slot_index: int
) -> asyncpg.Record | None:
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT * FROM isekai_tree_slots WHERE season_id = $1 "
            "AND group_id = $2 AND qq_id = $3 AND slot_index = $4",
            tree.DEFAULT_SEASON_ID,
            TEST_GROUP_ID,
            qq_id,
            slot_index,
        )


async def _insert_talent(
    pool: asyncpg.Pool, season_id: str, qq_id: int, key: str, points: int
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO season_user_talents "
            "(season_id, group_id, qq_id, talent_key, points) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (season_id, group_id, qq_id, talent_key) "
            "DO UPDATE SET points = EXCLUDED.points",
            season_id,
            TEST_GROUP_ID,
            qq_id,
            key,
            points,
        )


async def _upsert_artifact(
    pool: asyncpg.Pool,
    season_id: str,
    qq_id: int,
    artifact_type: str,
    *,
    level: int = 1,
    breakthrough_level: int = 0,
    affixes: list[dict[str, object]] | None = None,
    active: bool = True,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO season_user_artifacts "
            "(season_id, group_id, qq_id, artifact_type, level, "
            "fail_bonus_percent, affixes, active, breakthrough_level, "
            "breakthrough_fail_bonus_percent) "
            "VALUES ($1, $2, $3, $4, $5, 0, $6::jsonb, $7, $8, 0) "
            "ON CONFLICT (season_id, group_id, qq_id, artifact_type) "
            "DO UPDATE SET level = EXCLUDED.level, affixes = EXCLUDED.affixes, "
            "active = EXCLUDED.active, "
            "breakthrough_level = EXCLUDED.breakthrough_level",
            season_id,
            TEST_GROUP_ID,
            qq_id,
            artifact_type,
            level,
            json.dumps(affixes or []),
            active,
            breakthrough_level,
        )


async def _harvest_count(
    pool: asyncpg.Pool, qq_id: int, *, pet_id: int | None = None
) -> int:
    async with pool.acquire() as conn:
        if pet_id is None:
            value = await conn.fetchval(
                "SELECT COALESCE(sum(used_count), 0) FROM isekai_tree_harvest_counts "
                "WHERE group_id = $1 AND qq_id = $2",
                TEST_GROUP_ID,
                qq_id,
            )
        else:
            value = await conn.fetchval(
                "SELECT COALESCE(sum(used_count), 0) "
                "FROM isekai_tree_pet_harvest_counts "
                "WHERE group_id = $1 AND qq_id = $2 AND pet_id = $3",
                TEST_GROUP_ID,
                qq_id,
                pet_id,
            )
    return int(value)


def test_slot_limit_and_total_harvest_limit() -> None:
    assert tree.slot_limit_for_level(-1) == 1
    assert tree.slot_limit_for_level(10) == 1
    assert tree.slot_limit_for_level(11) == 2
    assert tree.slot_limit_for_level(19) == 2
    assert tree.slot_limit_for_level(20) == 3
    assert tree.slot_limit_for_level(29) == 3
    assert tree.slot_limit_for_level(30) == 4
    assert tree.slot_limit_for_level(100) == 4

    assert tree.total_harvest_limit_for_level(0) == 5
    assert tree.total_harvest_limit_for_level(25) == 5
    assert tree.total_harvest_limit_for_level(26) == 6
    assert tree.total_harvest_limit_for_level(56) == 6
    assert tree.total_harvest_limit_for_level(57) == 7
    assert tree.total_harvest_limit_for_level(100) == 7
    assert season.isekai_tree_harvest_total_bonus_for_level(26) == 1
    assert season.isekai_tree_harvest_total_bonus_for_level(57) == 2


def test_roll_fruit_count_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = {0: 1, 29: 1, 30: 2, 69: 2, 70: 3, 99: 3}
    for value, result in expected.items():
        monkeypatch.setattr(tree, "_rand_intn", lambda _value, v=value: v)
        assert tree.roll_fruit_count() == result


def test_normalize_now() -> None:
    assert tree._normalize_now(datetime(2026, 1, 1, 0, 0)).tzinfo == TZ_SHANGHAI  # noqa: DTZ001
    assert tree._normalize_now(datetime(2026, 1, 1, 0, 0, tzinfo=UTC)) == datetime(
        2026, 1, 1, 8, 0, tzinfo=TZ_SHANGHAI
    )
    assert tree._normalize_now(FIXED_NOW) == FIXED_NOW


def test_advance_growing_slots_between(monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=TZ_SHANGHAI)
    empty = tree._empty_slot(TEST_GROUP_ID, TEST_QQ_OWNER, 2)
    growing = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
        growth_seconds=100,
        planted_at=t0,
        stolen_qq_ids=(123,),
    )

    assert tree._advance_growing_slots_between([growing], t0, t0) == [growing]
    assert tree._advance_growing_slots_between(
        [empty], t0, t0 + timedelta(seconds=10)
    ) == [empty]
    partial = tree._advance_growing_slots_between(
        [growing], t0, t0 + timedelta(seconds=50)
    )
    assert partial[0].status == "growing"
    assert partial[0].growth_seconds == 150
    assert partial[0].stolen_qq_ids == (123,)

    late_planted = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
        growth_seconds=0,
        planted_at=t0 + timedelta(seconds=50),
    )
    assert (
        tree._advance_growing_slots_between(
            [late_planted], t0, t0 + timedelta(seconds=20)
        )[0]
        == late_planted
    )
    assert (
        tree._advance_growing_slots_between(
            [late_planted], t0, t0 + timedelta(seconds=80)
        )[0].growth_seconds
        == 30
    )
    assert (
        tree._advance_growing_slots_between(
            [late_planted], t0, t0 + timedelta(milliseconds=500)
        )[0]
        == late_planted
    )

    monkeypatch.setattr(tree, "roll_fruit_count", lambda: 2)
    crossing = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
        growth_seconds=3550,
        planted_at=t0 - timedelta(seconds=100),
        stolen_qq_ids=(456,),
    )
    crossed = tree._advance_growing_slots_between(
        [crossing], t0, t0 + timedelta(seconds=100)
    )[0]
    assert crossed.status == "mature"
    assert crossed.growth_seconds == 3600
    assert crossed.matured_at == t0 + timedelta(seconds=50)
    assert crossed.fruit_count == 2
    assert crossed.stolen_qq_ids == ()

    already_full = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
        growth_seconds=3600,
        planted_at=t0 - timedelta(seconds=10),
        stolen_qq_ids=(789,),
    )
    full_result = tree._advance_growing_slots_between(
        [already_full], t0, t0 + timedelta(seconds=10)
    )[0]
    assert full_result.status == "mature"
    assert full_result.matured_at == t0
    assert full_result.fruit_count == 2
    assert full_result.stolen_qq_ids == ()


def test_select_plant_slot_and_planted_slot() -> None:
    slots = [
        tree._empty_slot(TEST_GROUP_ID, TEST_QQ_OWNER, 1),
        tree._empty_slot(TEST_GROUP_ID, TEST_QQ_OWNER, 2),
    ]
    assert tree._select_plant_slot(slots, 0).slot_index == 1
    assert tree._select_plant_slot(slots, 2).slot_index == 2
    occupied = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
    )
    occupied_list = [occupied, tree._empty_slot(TEST_GROUP_ID, TEST_QQ_OWNER, 2)]
    assert tree._select_plant_slot(occupied_list, 0).slot_index == 2
    with pytest.raises(tree.TreeSlotNotEmptyError):
        tree._select_plant_slot(occupied_list, 1)
    with pytest.raises(tree.TreeInvalidSlotIndexError):
        tree._select_plant_slot(slots, 3)
    with pytest.raises(tree.TreeSlotNotEmptyError):
        tree._select_plant_slot([occupied], 0)

    planted = tree._planted_slot(occupied, FIXED_NOW)
    assert planted.status == "growing"
    assert planted.growth_seconds == 0
    assert planted.planted_at == FIXED_NOW
    assert planted.matured_at is None
    assert planted.fruit_count == 0
    assert planted.stolen_qq_ids == ()
    assert planted.updated_at == FIXED_NOW


def test_damage_calculations() -> None:
    stage = SimpleNamespace(base_attack=100)
    stats = RoleStats(
        attack_power=20,
        basic_attack_damage_bonus=500,
        crit_rate=1000,
        crit_damage=15000,
        total_damage_bonus=1000,
    )
    assert tree.calculate_basic_attack_damage(stage, stats) == 138
    assert tree.calculate_basic_attack_damage(stage, stats, critical=True) == 207
    assert (
        tree.calculate_basic_attack_damage(
            stage, stats, critical=True, ignore_total_bonus=True
        )
        == 189
    )
    assert (
        tree.calculate_basic_attack_damage(
            stage, RoleStats(attack_power=20, crit_rate=0), critical=True
        )
        == 120
    )

    skill = pet.SkillDefinition(
        command="测试",
        description="描述",
        image="x.gif",
        fixed_damage=250,
    )
    skill_stats = RoleStats(
        skill_attack_power=50,
        skill_damage_bonus=1500,
        total_damage_bonus=1000,
    )
    assert tree.calculate_skill_damage(skill, skill_stats) == 379
    assert (
        tree.calculate_skill_damage(skill, skill_stats, ignore_total_bonus=True) == 345
    )

    assert tree.calculate_taken_damage(0, RoleStats()) == 0
    assert tree.calculate_taken_damage(-5, RoleStats()) == 0
    assert tree.calculate_taken_damage(1000, RoleStats(damage_reduction=1000)) == 900
    assert tree.calculate_taken_damage(1000, RoleStats(damage_reduction=9000)) == 500
    assert tree.calculate_taken_damage(1000, RoleStats(damage_reduction=-500)) == 1000


def test_format_tree_text() -> None:
    caretaker_view = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=1,
        slots=(
            tree.SlotView(
                slot=tree._empty_slot(TEST_GROUP_ID, TEST_QQ_OWNER, 1), locked=False
            ),
            tree.SlotView(
                slot=tree._empty_slot(TEST_GROUP_ID, TEST_QQ_OWNER, 2), locked=True
            ),
        ),
        caretaker_state=tree.CaretakerState(
            group_id=TEST_GROUP_ID,
            qq_id=TEST_QQ_OWNER,
            caretaker_pet_id=1,
            started_at=FIXED_NOW,
            last_settled_at=FIXED_NOW,
        ),
        caretaker=_user_pet_view("riftblade_ghost", xp=400),
        growth_stopped=False,
    )
    assert tree.format_tree_text("", caretaker_view) == (
        "异界之树\n"
        "结果位：1/4\n"
        "照看宠物：幽冥\n"
        "发送：撒下精华 [结果位序号] / 一键撒下精华 / 收获果实 [结果位序号]\n"
        "发送：偷果 @成员 [结果位序号]"
    )

    growing = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=1,
        slots=(
            tree.SlotView(
                slot=tree.Slot(
                    season_id=tree.DEFAULT_SEASON_ID,
                    group_id=TEST_GROUP_ID,
                    qq_id=TEST_QQ_OWNER,
                    slot_index=1,
                    status="growing",
                    growth_seconds=100,
                ),
                locked=False,
            ),
        ),
        caretaker_state=None,
        caretaker=None,
        growth_stopped=True,
    )
    assert "当前无照看宠物，果实停止成长了" in tree.format_tree_text("标题", growing)

    idle = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=1,
        slots=(),
        caretaker_state=None,
        caretaker=None,
        growth_stopped=False,
    )
    assert "当前无照看宠物\n" in tree.format_tree_text("标题", idle)
    locked_growing = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=1,
        slots=(
            tree.SlotView(
                slot=tree.Slot(
                    season_id=tree.DEFAULT_SEASON_ID,
                    group_id=TEST_GROUP_ID,
                    qq_id=TEST_QQ_OWNER,
                    slot_index=2,
                    status="growing",
                ),
                locked=True,
            ),
        ),
        caretaker_state=None,
        caretaker=None,
        growth_stopped=False,
    )
    assert "当前无照看宠物\n" in tree.format_tree_text("标题", locked_growing)
    stopped_flag = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=1,
        slots=(),
        caretaker_state=None,
        caretaker=None,
        growth_stopped=True,
    )
    assert "当前无照看宠物，果实停止成长了" in tree.format_tree_text(
        "标题", stopped_flag
    )


def test_reply_tree_error() -> None:
    assert tree.reply_tree_error(tree.TreeNoCaretakerError()) == (
        "异界之树需要宠物照看才能操作，请先发送：照看异界之树"
    )
    assert (
        tree.reply_tree_error(tree.TreeNoCaretakerError(), steal=True)
        == "对方异界之树当前没有照看宠物，不能偷果。"
    )
    assert (
        tree.reply_tree_error(tree.TreeSlotEmptyError(), steal=True) == "结果位是空的。"
    )
    for error in (pet.ActivePetExistsError(), pet.PetSealFullError()):
        assert tree.reply_tree_error(error, recall=True) == (
            "当前已有宠物出场或封印位已满。"
        )
    assert tree.reply_tree_error(pet.ActivePetExistsError()) == (
        "当前已有宠物在出场或照看中，请先处理后再操作。"
    )
    assert tree.reply_tree_error(pet.NoActivePetError()) == "当前没有出场宠物。"
    assert tree.reply_tree_error(pet.PetDefeatedError()) == (
        "当前出场宠物生命值为 0，不能偷果。"
    )
    assert tree.reply_tree_error(pet.PetNotFoundError()) == (
        "异界之树操作失败，请稍后再试。"
    )
    assert tree.reply_tree_error(RuntimeError("boom")) == (
        "异界之树操作失败，请稍后再试。"
    )
    assert tree.reply_tree_error(tree.TreeSlotNotMatureError()) == "果实还没有成熟。"


def test_slot_label_text() -> None:
    caretaker = _user_pet_view("riftblade_ghost", xp=400)
    active_view = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=2,
        slots=(),
        caretaker_state=None,
        caretaker=caretaker,
        growth_stopped=False,
    )
    locked_view = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=2,
        slots=(),
        caretaker_state=None,
        caretaker=caretaker,
        growth_stopped=False,
    )
    slot = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="empty",
    )
    assert tree._slot_label_text(slot, 3, 2, active_view) == "3号：未开放"
    assert tree._slot_label_text(slot, 1, 2, active_view) == "1号：空"
    mature = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="mature",
        fruit_count=3,
    )
    assert tree._slot_label_text(mature, 1, 2, active_view) == "1号：成熟 x3"
    growing = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
        growth_seconds=3590,
    )
    assert tree._slot_label_text(growing, 1, 2, active_view) == (
        "1号：成长中\n剩余 00:10"
    )
    growing_long = tree.Slot(
        season_id=tree.DEFAULT_SEASON_ID,
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_index=1,
        status="growing",
        growth_seconds=100,
    )
    assert tree._slot_label_text(growing_long, 1, 2, active_view) == (
        "1号：成长中\n剩余 58:20"
    )
    stopped_view = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=2,
        slots=(),
        caretaker_state=None,
        caretaker=caretaker,
        growth_stopped=True,
    )
    assert tree._slot_label_text(growing, 1, 2, stopped_view) == (
        "1号：停止成长\n剩余 00:10"
    )
    no_caretaker_view = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=2,
        slots=(),
        caretaker_state=None,
        caretaker=None,
        growth_stopped=False,
    )
    assert tree._slot_label_text(growing, 1, 2, no_caretaker_view) == (
        "1号：停止成长\n剩余 00:10"
    )
    assert locked_view.slot_limit == 2


def test_render_tree_image_and_missing_assets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = tree.TreeView(
        group_id=TEST_GROUP_ID,
        qq_id=TEST_QQ_OWNER,
        slot_limit=2,
        slots=(
            tree.SlotView(
                slot=tree.Slot(
                    season_id=tree.DEFAULT_SEASON_ID,
                    group_id=TEST_GROUP_ID,
                    qq_id=TEST_QQ_OWNER,
                    slot_index=1,
                    status="growing",
                    growth_seconds=120,
                ),
                locked=False,
            ),
            tree.SlotView(
                slot=tree.Slot(
                    season_id=tree.DEFAULT_SEASON_ID,
                    group_id=TEST_GROUP_ID,
                    qq_id=TEST_QQ_OWNER,
                    slot_index=2,
                    status="mature",
                    growth_seconds=3600,
                    fruit_count=2,
                ),
                locked=False,
            ),
        ),
        caretaker_state=None,
        caretaker=_user_pet_view("riftblade_ghost", xp=400),
        growth_stopped=False,
    )
    data = tree.render_tree_image(view, "测试异界之树")
    image = Image.open(BytesIO(data))
    assert image.format == "PNG"
    assert image.mode == "RGB"
    assert image.size == (900, 720)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"

    monkeypatch.setattr(tree, "TREE_IMAGE_DIR", Path("missing-assets-dir"))
    with pytest.raises(FileNotFoundError):
        tree.render_tree_image(view)


async def test_view_tree_limits_and_identity(db_pool: asyncpg.Pool) -> None:
    with pytest.raises(tree.TreeInvalidIdentityError):
        await tree.view_tree(0, TEST_QQ_OWNER)
    with pytest.raises(tree.TreeInvalidIdentityError):
        await tree.view_tree(TEST_GROUP_ID, 0)

    view = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert view.slot_limit == 1
    assert len(view.slots) == 4
    assert [slot_view.locked for slot_view in view.slots] == [
        False,
        True,
        True,
        True,
    ]
    assert [slot_view.slot.status for slot_view in view.slots] == [
        "empty",
        "empty",
        "empty",
        "empty",
    ]
    assert view.slots[1].slot.group_id == 0
    assert view.slots[1].slot.qq_id == 0
    assert view.caretaker_state is None
    assert view.caretaker is None
    assert view.growth_stopped is False

    for level, expected_limit in ((10, 1), (11, 2), (20, 3), (30, 4), (60, 4)):
        await _set_progress(db_pool, TEST_QQ_OWNER, _xp_for_level(level))
        view = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_OWNER)
        assert view.slot_limit == expected_limit
        assert [slot_view.locked for slot_view in view.slots] == [
            index > expected_limit for index in range(1, 5)
        ]


async def test_start_swap_and_recall_caretaking(  # noqa: PLR0915
    db_pool: asyncpg.Pool,
) -> None:
    with pytest.raises(pet.NoActivePetError):
        await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    with pytest.raises(tree.TreeNoCaretakerError):
        await tree.recall_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)

    ghost_id = await _insert_pet(
        db_pool, TEST_QQ_OWNER, "riftblade_ghost", xp=400, active=True
    )
    started = await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert started.pet.id == ghost_id
    assert started.pet.active is False
    assert started.pet.caretaking is True
    view = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert view.caretaker is not None
    assert view.caretaker.pet.id == ghost_id
    assert view.caretaker_state is not None
    assert view.caretaker_state.caretaker_pet_id == ghost_id
    assert view.caretaker_state.started_at == FIXED_NOW
    assert view.caretaker_state.last_settled_at == FIXED_NOW

    with pytest.raises(pet.NoActivePetError):
        await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)

    sheep_id = await _insert_pet(
        db_pool, TEST_QQ_OWNER, "hexspirit_sheep", xp=0, active=True
    )
    swapped = await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert swapped.pet.id == sheep_id
    assert swapped.pet.caretaking is True
    assert swapped.pet.active is False
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert active is not None
    assert active.pet.id == ghost_id

    recalled = await tree.recall_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert recalled.pet.id == sheep_id
    assert recalled.pet.active is False
    assert recalled.pet.caretaking is False
    view = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert view.caretaker is None
    assert view.caretaker_state is None
    with pytest.raises(tree.TreeNoCaretakerError):
        await tree.recall_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)

    await _insert_pet(db_pool, TEST_QQ_B, "bulwark_rockgolem", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_B)
    recalled_b = await tree.recall_caretaking(TEST_GROUP_ID, TEST_QQ_B)
    assert recalled_b.pet.active is True
    assert recalled_b.pet.caretaking is False
    view_b = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_B)
    assert view_b.caretaker is None
    assert view_b.caretaker_state is None

    caretaker_id = await _insert_pet(
        db_pool, TEST_QQ_C, "riftblade_ghost", xp=0, active=True
    )
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_C)
    await _insert_pet(db_pool, TEST_QQ_C, "hexspirit_sheep", xp=0, active=True)
    capacity = await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ_C)
    assert capacity == 3
    for _ in range(capacity):
        await _insert_pet(db_pool, TEST_QQ_C, "hexspirit_sheep", xp=0, active=False)
    with pytest.raises(pet.PetSealFullError):
        await tree.recall_caretaking(TEST_GROUP_ID, TEST_QQ_C)
    view_c = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_C)
    assert view_c.caretaker is not None
    assert view_c.caretaker.pet.id == caretaker_id
    async with db_pool.acquire() as conn:
        caretaker_row = await conn.fetchrow(
            "SELECT caretaker_pet_id FROM isekai_tree_caretakers "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ_C,
        )
    assert caretaker_row is not None
    assert int(caretaker_row["caretaker_pet_id"]) == caretaker_id


async def test_plant_essence_and_plant_all(db_pool: asyncpg.Pool) -> None:  # noqa: PLR0915
    await _grant_item(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID, 3)
    with pytest.raises(tree.TreeNoCaretakerError):
        await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID) == 3

    await _insert_pet(db_pool, TEST_QQ_OWNER, "riftblade_ghost", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    with pytest.raises(tree.TreeInvalidSlotIndexError):
        await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 2)
    assert await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID) == 3

    planted = await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 0)
    assert planted.slot_index == 1
    assert planted.status == "growing"
    assert planted.growth_seconds == 0
    assert planted.planted_at == FIXED_NOW
    assert planted.matured_at is None
    assert planted.fruit_count == 0
    assert planted.stolen_qq_ids == ()
    assert await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID) == 2
    assert await _item_ledger(
        db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID, tree.PLANT_SOURCE
    ) == [(-1, tree.PLANT_SOURCE)]
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert row["status"] == "growing"
    assert row["planted_at"] == FIXED_NOW
    with pytest.raises(tree.TreeSlotNotEmptyError):
        await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 0)
    with pytest.raises(tree.TreeSlotNotEmptyError):
        await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID) == 2

    await _set_progress(db_pool, TEST_QQ_OWNER, _xp_for_level(11))
    second = await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 2)
    assert second.slot_index == 2
    assert await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID) == 1
    with pytest.raises(tree.TreeInvalidSlotIndexError):
        await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 3)
    with pytest.raises(tree.TreeNoEmptySlotError):
        await tree.plant_all(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID) == 1

    await _insert_pet(db_pool, TEST_QQ_B, "riftblade_ghost", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_B)
    with pytest.raises(tree.TreeItemNotEnoughError):
        await tree.plant(TEST_GROUP_ID, TEST_QQ_B, 1)
    assert await _slot_row(db_pool, TEST_QQ_B, 1) is None

    await _set_progress(db_pool, TEST_QQ_B, _xp_for_level(11))
    await _grant_item(db_pool, TEST_QQ_B, tree.ESSENCE_GOODS_UUID, 3)
    all_result = await tree.plant_all(TEST_GROUP_ID, TEST_QQ_B)
    assert all_result.slots == (1, 2)
    assert all_result.amount == 2
    assert await _bag_quantity(db_pool, TEST_QQ_B, tree.ESSENCE_GOODS_UUID) == 1
    assert await _item_ledger(
        db_pool, TEST_QQ_B, tree.ESSENCE_GOODS_UUID, tree.PLANT_SOURCE
    ) == [(-2, tree.PLANT_SOURCE)]
    for index in (1, 2):
        row = await _slot_row(db_pool, TEST_QQ_B, index)
        assert row is not None
        assert row["status"] == "growing"
        assert row["planted_at"] == FIXED_NOW
    with pytest.raises(tree.TreeNoEmptySlotError):
        await tree.plant_all(TEST_GROUP_ID, TEST_QQ_B)
    assert await _bag_quantity(db_pool, TEST_QQ_B, tree.ESSENCE_GOODS_UUID) == 1


async def test_settlement_growth_and_stopped_growth(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = [FIXED_NOW]
    monkeypatch.setattr(tree, "_now", lambda: current[0])

    await _insert_pet(db_pool, TEST_QQ_OWNER, "riftblade_ghost", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    await _grant_item(db_pool, TEST_QQ_OWNER, tree.ESSENCE_GOODS_UUID, 1)
    await tree.plant(TEST_GROUP_ID, TEST_QQ_OWNER, 1)

    current[0] = FIXED_NOW + timedelta(seconds=100)
    view = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert view.slots[0].slot.status == "growing"
    assert view.slots[0].slot.growth_seconds == 100
    assert view.growth_stopped is False
    assert view.caretaker_state is not None
    assert view.caretaker_state.last_settled_at == current[0]

    monkeypatch.setattr(tree, "roll_fruit_count", lambda: 2)
    current[0] = FIXED_NOW + timedelta(seconds=3600)
    view = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_OWNER)
    assert view.slots[0].slot.status == "mature"
    assert view.slots[0].slot.growth_seconds == 3600
    assert view.slots[0].slot.matured_at == current[0]
    assert view.slots[0].slot.fruit_count == 2
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert row["status"] == "mature"
    assert int(row["fruit_count"]) == 2

    await _upsert_slot(
        db_pool,
        TEST_QQ_B,
        1,
        status="growing",
        growth_seconds=50,
        planted_at=FIXED_NOW,
    )
    current[0] = FIXED_NOW + timedelta(seconds=500)
    view_b = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_B)
    assert view_b.growth_stopped is True
    assert view_b.slots[0].slot.growth_seconds == 50
    assert "当前无照看宠物，果实停止成长了" in tree.format_tree_text("标题", view_b)

    await _insert_pet(db_pool, TEST_QQ_C, "hexspirit_sheep", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_C)
    await _grant_item(db_pool, TEST_QQ_C, tree.ESSENCE_GOODS_UUID, 1)
    await tree.plant(TEST_GROUP_ID, TEST_QQ_C, 1)
    await tree.recall_caretaking(TEST_GROUP_ID, TEST_QQ_C)
    view_c = await tree.view_tree(TEST_GROUP_ID, TEST_QQ_C)
    assert view_c.caretaker is None
    assert view_c.growth_stopped is True
    assert view_c.slots[0].slot.status == "growing"


async def test_harvest_all_explicit_and_limits(db_pool: asyncpg.Pool) -> None:  # noqa: PLR0915
    with pytest.raises(tree.TreeNoCaretakerError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 1)

    ghost_id = await _insert_pet(
        db_pool, TEST_QQ_OWNER, "riftblade_ghost", xp=0, active=True
    )
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    with pytest.raises(tree.TreeSlotEmptyError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 0)
    with pytest.raises(tree.TreeSlotEmptyError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 1)
    with pytest.raises(tree.TreeInvalidSlotIndexError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 2)

    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="growing",
        growth_seconds=100,
        planted_at=FIXED_NOW,
    )
    with pytest.raises(tree.TreeSlotNotMatureError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 0)
    with pytest.raises(tree.TreeSlotNotMatureError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 1)

    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=2,
    )
    result = await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 0)
    assert result.amount == 2
    assert result.pet_harvests_used == 1
    assert result.pet_harvests_remaining == 0
    assert result.pet_harvest_limit == 1
    assert result.total_harvests_used == 1
    assert result.total_harvests_remaining == 4
    assert result.total_harvest_limit == 5
    assert result.slots == (1,)
    assert (
        await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.EXPERIENCE_FRUIT_GOODS_UUID)
        == 2
    )
    assert await _item_ledger(
        db_pool, TEST_QQ_OWNER, tree.EXPERIENCE_FRUIT_GOODS_UUID, tree.HARVEST_SOURCE
    ) == [(2, tree.HARVEST_SOURCE)]
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert row["status"] == "empty"
    assert int(row["fruit_count"]) == 0
    assert await _harvest_count(db_pool, TEST_QQ_OWNER, pet_id=ghost_id) == 1
    assert await _harvest_count(db_pool, TEST_QQ_OWNER) == 1

    await _set_progress(db_pool, TEST_QQ_B, _xp_for_level(11))
    await _insert_pet(db_pool, TEST_QQ_B, "hexspirit_sheep", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_B)
    async with db_pool.acquire() as conn:
        caretaker = await pet.caretaking_pet_tx(conn, TEST_GROUP_ID, TEST_QQ_B)
    assert caretaker is not None
    sheep_id = caretaker.pet.id
    await _upsert_slot(
        db_pool,
        TEST_QQ_B,
        1,
        status="growing",
        growth_seconds=10,
        planted_at=FIXED_NOW,
    )
    await _upsert_slot(
        db_pool,
        TEST_QQ_B,
        2,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=1,
    )
    explicit = await tree.harvest(TEST_GROUP_ID, TEST_QQ_B, 2)
    assert explicit.amount == 1
    assert explicit.slots == (2,)
    assert explicit.total_harvests_remaining == 4
    assert (
        await _bag_quantity(db_pool, TEST_QQ_B, tree.EXPERIENCE_FRUIT_GOODS_UUID) == 1
    )
    row2 = await _slot_row(db_pool, TEST_QQ_B, 2)
    assert row2 is not None
    assert row2["status"] == "empty"
    row1 = await _slot_row(db_pool, TEST_QQ_B, 1)
    assert row1 is not None
    assert row1["status"] == "growing"

    await _upsert_slot(
        db_pool,
        TEST_QQ_B,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    with pytest.raises(tree.TreePetHarvestLimitReachedError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_B, 1)
    row1 = await _slot_row(db_pool, TEST_QQ_B, 1)
    assert row1 is not None
    assert row1["status"] == "mature"
    assert int(row1["fruit_count"]) == 3
    assert (
        await _bag_quantity(db_pool, TEST_QQ_B, tree.EXPERIENCE_FRUIT_GOODS_UUID) == 1
    )
    assert await _harvest_count(db_pool, TEST_QQ_B, pet_id=sheep_id) == 1
    assert await _harvest_count(db_pool, TEST_QQ_B) == 1

    await _set_progress(db_pool, TEST_QQ_C, _xp_for_level(26))
    rock_id = await _insert_pet(
        db_pool, TEST_QQ_C, "bulwark_rockgolem", xp=0, active=True
    )
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_C)
    await _upsert_slot(
        db_pool,
        TEST_QQ_C,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO isekai_tree_harvest_counts "
            "(group_id, qq_id, harvest_date, used_count) "
            "VALUES ($1, $2, $3, 6) "
            "ON CONFLICT (group_id, qq_id, harvest_date) "
            "DO UPDATE SET used_count = 6",
            TEST_GROUP_ID,
            TEST_QQ_C,
            FIXED_NOW.date(),
        )
    with pytest.raises(tree.TreeTotalHarvestLimitReachedError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_C, 1)
    assert await _harvest_count(db_pool, TEST_QQ_C) == 6
    assert await _harvest_count(db_pool, TEST_QQ_C, pet_id=rock_id) == 0
    row_c = await _slot_row(db_pool, TEST_QQ_C, 1)
    assert row_c is not None
    assert row_c["status"] == "mature"
    assert int(row_c["fruit_count"]) == 3
    assert (
        await _bag_quantity(db_pool, TEST_QQ_C, tree.EXPERIENCE_FRUIT_GOODS_UUID)
        is None
    )

    await _set_progress(db_pool, TEST_QQ_D, _xp_for_level(26))
    await _insert_pet(db_pool, TEST_QQ_D, "bulwark_rockgolem", xp=0, active=True)
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_D)
    await _upsert_slot(
        db_pool,
        TEST_QQ_D,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=1,
    )
    await _upsert_slot(
        db_pool,
        TEST_QQ_D,
        2,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    all_result = await tree.harvest(TEST_GROUP_ID, TEST_QQ_D, 0)
    assert all_result.amount == 4
    assert all_result.slots == (1, 2)
    assert all_result.total_harvest_limit == 6
    assert all_result.total_harvests_remaining == 5
    assert (
        await _bag_quantity(db_pool, TEST_QQ_D, tree.EXPERIENCE_FRUIT_GOODS_UUID) == 4
    )
    for index in (1, 2):
        row = await _slot_row(db_pool, TEST_QQ_D, index)
        assert row is not None
        assert row["status"] == "empty"

    await _upsert_slot(
        db_pool,
        TEST_QQ_D,
        1,
        status="mature",
        growth_seconds=3600,
        fruit_count=0,
    )
    with pytest.raises(tree.TreeSlotEmptyError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_D, 1)


async def test_total_harvest_limit_rolls_back_pet_count(
    db_pool: asyncpg.Pool,
) -> None:
    await _set_progress(db_pool, TEST_QQ_OWNER, _xp_for_level(26))
    ghost_id = await _insert_pet(
        db_pool, TEST_QQ_OWNER, "riftblade_ghost", xp=0, active=True
    )
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        fruit_count=2,
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO isekai_tree_harvest_counts "
            "(group_id, qq_id, harvest_date, used_count) "
            "VALUES ($1, $2, $3, 6)",
            TEST_GROUP_ID,
            TEST_QQ_OWNER,
            FIXED_NOW.date(),
        )
    with pytest.raises(tree.TreeTotalHarvestLimitReachedError):
        await tree.harvest(TEST_GROUP_ID, TEST_QQ_OWNER, 1)
    assert await _harvest_count(db_pool, TEST_QQ_OWNER, pet_id=ghost_id) == 0
    assert await _harvest_count(db_pool, TEST_QQ_OWNER) == 6
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert row["status"] == "mature"
    assert int(row["fruit_count"]) == 2
    assert (
        await _bag_quantity(db_pool, TEST_QQ_OWNER, tree.EXPERIENCE_FRUIT_GOODS_UUID)
        is None
    )


async def test_role_stats_and_caretaker_attack_damage(
    db_pool: asyncpg.Pool,
) -> None:
    season_id = await _set_progress(db_pool, TEST_QQ_OWNER, _xp_for_level(60))
    await _insert_talent(db_pool, season_id, TEST_QQ_OWNER, "1-1", 3)
    await _insert_talent(db_pool, season_id, TEST_QQ_OWNER, "1-2", 2)
    await _insert_talent(db_pool, season_id, TEST_QQ_OWNER, "3-2", 1)
    await _insert_talent(db_pool, season_id, TEST_QQ_OWNER, "unknown", 9)
    await _insert_talent(db_pool, season_id, TEST_QQ_OWNER, "2-1", 0)
    await _upsert_artifact(
        db_pool,
        season_id,
        TEST_QQ_OWNER,
        "裂刃",
        level=1,
        breakthrough_level=2,
        affixes=[{"key": "attack_power", "quality": "C", "value": 7}],
    )

    async with db_pool.acquire() as conn:
        stats = await tree._role_stats_for_pet_tx(
            conn, TEST_GROUP_ID, TEST_QQ_OWNER, "裂刃", FIXED_NOW
        )
        other_stats = await tree._role_stats_for_pet_tx(
            conn, TEST_GROUP_ID, TEST_QQ_OWNER, "咒纹", FIXED_NOW
        )
    assert stats == RoleStats(
        max_hp_bonus=2000,
        attack_power=64,
        crit_rate=4200,
        crit_damage=17600,
        damage_reduction=100,
        skill_damage_bonus=1500,
        total_damage_bonus=2100,
    )
    assert other_stats == RoleStats(
        max_hp_bonus=2000,
        attack_power=3,
        crit_rate=2700,
        crit_damage=15000,
        damage_reduction=100,
        skill_damage_bonus=1500,
    )

    await _upsert_artifact(
        db_pool,
        season_id,
        TEST_QQ_OWNER,
        "裂刃",
        level=1,
        breakthrough_level=2,
        affixes=[{"key": "attack_power", "quality": "C", "value": 7}],
        active=False,
    )
    async with db_pool.acquire() as conn:
        no_artifact = await tree._role_stats_for_pet_tx(
            conn, TEST_GROUP_ID, TEST_QQ_OWNER, "裂刃", FIXED_NOW
        )
    assert no_artifact == RoleStats(
        max_hp_bonus=2000,
        attack_power=3,
        crit_rate=4200,
        crit_damage=15000,
        damage_reduction=100,
        skill_damage_bonus=1500,
    )

    attacker = _user_pet_view(
        "riftblade_ghost", xp=400, pet_id=1, active=False, caretaking=True
    )
    victim = _user_pet_view("hexspirit_sheep", xp=0, pet_id=2, active=True)
    with pytest.raises(tree.TreeInvalidIdentityError):
        await tree.steal(TEST_GROUP_ID, 0, TEST_QQ_OWNER, 1)
    with pytest.raises(tree.TreeCannotStealSelfError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_OWNER, TEST_QQ_OWNER, 1)
    async with db_pool.acquire() as conn:
        damage = await tree.caretaker_attack_damage_tx(
            conn,
            TEST_GROUP_ID,
            TEST_QQ_THIEF,
            TEST_QQ_B,
            attacker,
            victim,
            FIXED_NOW,
        )
    assert damage == 336
    victim_talents_season = await _set_progress(db_pool, TEST_QQ_B, _xp_for_level(1))
    await _insert_talent(db_pool, victim_talents_season, TEST_QQ_B, "3-2", 10)
    async with db_pool.acquire() as conn:
        reduced = await tree.caretaker_attack_damage_tx(
            conn,
            TEST_GROUP_ID,
            TEST_QQ_THIEF,
            TEST_QQ_B,
            attacker,
            victim,
            FIXED_NOW,
        )
    assert reduced == 302


async def test_steal_validation_plain_attack_and_lethal(  # noqa: PLR0915
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_ghost_id = await _insert_pet(
        db_pool, TEST_QQ_OWNER, "riftblade_ghost", xp=400, active=True
    )
    await tree.start_caretaking(TEST_GROUP_ID, TEST_QQ_OWNER)
    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        2,
        status="growing",
        growth_seconds=100,
    )
    thief_pet_id = await _insert_pet(
        db_pool, TEST_QQ_THIEF, "hexspirit_sheep", xp=0, current_hp=1000, active=True
    )

    with pytest.raises(tree.TreeInvalidIdentityError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, 0, 1)
    with pytest.raises(tree.TreeCannotStealSelfError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_THIEF, 1)
    with pytest.raises(tree.TreeInvalidSlotIndexError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 0)
    with pytest.raises(tree.TreeInvalidSlotIndexError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 2)

    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="growing",
        growth_seconds=100,
    )
    with pytest.raises(tree.TreeSlotNotMatureError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    await _upsert_slot(db_pool, TEST_QQ_OWNER, 1, status="empty")
    with pytest.raises(tree.TreeSlotEmptyError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)

    await _upsert_slot(
        db_pool,
        TEST_QQ_B,
        1,
        status="mature",
        growth_seconds=3600,
        fruit_count=3,
    )
    with pytest.raises(tree.TreeNoCaretakerError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_B, 1)

    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
        stolen_qq_ids=(TEST_QQ_THIEF,),
    )
    with pytest.raises(tree.TreeAlreadyStolenError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=1,
    )
    with pytest.raises(tree.TreeNothingToStealError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    with pytest.raises(pet.NoActivePetError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_B, TEST_QQ_OWNER, 1)

    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET current_hp = 0 WHERE id = $1", thief_pet_id
        )
    with pytest.raises(pet.PetDefeatedError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET current_hp = 1000 WHERE id = $1", thief_pet_id
        )

    monkeypatch.setattr(tree, "_rand_intn", lambda _percent: 50)
    plain = await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    assert plain.stolen is True
    assert plain.amount == 1
    assert plain.remaining == 2
    assert plain.attack_triggered is False
    assert plain.attack_damage == 0
    assert plain.thief_hp_after == 1000
    assert plain.caretaker_pet_name == "幽冥"
    assert plain.thief_pet_name == "绵眠"
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert int(row["fruit_count"]) == 2
    assert list(row["stolen_qq_ids"]) == [TEST_QQ_THIEF]
    assert (
        await _bag_quantity(db_pool, TEST_QQ_THIEF, tree.EXPERIENCE_FRUIT_GOODS_UUID)
        == 1
    )
    assert await _item_ledger(
        db_pool, TEST_QQ_THIEF, tree.EXPERIENCE_FRUIT_GOODS_UUID, tree.STEAL_SOURCE
    ) == [(1, tree.STEAL_SOURCE)]
    with pytest.raises(tree.TreeAlreadyStolenError):
        await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)

    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    monkeypatch.setattr(tree, "_rand_intn", lambda _percent: 0)
    attack = await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    assert attack.stolen is True
    assert attack.amount == 1
    assert attack.remaining == 2
    assert attack.attack_triggered is True
    assert attack.attack_damage == 336
    assert attack.thief_hp_after == 664
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ_THIEF)
    assert active is not None
    assert active.pet.current_hp == 664
    assert (
        await _bag_quantity(db_pool, TEST_QQ_THIEF, tree.EXPERIENCE_FRUIT_GOODS_UUID)
        == 2
    )
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert int(row["fruit_count"]) == 2
    assert list(row["stolen_qq_ids"]) == [TEST_QQ_THIEF]

    await _upsert_slot(
        db_pool,
        TEST_QQ_OWNER,
        1,
        status="mature",
        growth_seconds=3600,
        planted_at=FIXED_NOW - timedelta(hours=1),
        matured_at=FIXED_NOW,
        fruit_count=3,
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET current_hp = 100 WHERE id = $1", thief_pet_id
        )
    lethal = await tree.steal(TEST_GROUP_ID, TEST_QQ_THIEF, TEST_QQ_OWNER, 1)
    assert lethal.stolen is False
    assert lethal.amount == 0
    assert lethal.remaining == 3
    assert lethal.attack_triggered is True
    assert lethal.attack_damage == 100
    assert lethal.thief_hp_after == 0
    row = await _slot_row(db_pool, TEST_QQ_OWNER, 1)
    assert row is not None
    assert row["status"] == "mature"
    assert int(row["fruit_count"]) == 3
    assert list(row["stolen_qq_ids"]) == []
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ_THIEF)
    assert active is not None
    assert active.pet.current_hp == 0
    assert (
        await _bag_quantity(db_pool, TEST_QQ_THIEF, tree.EXPERIENCE_FRUIT_GOODS_UUID)
        == 2
    )
    assert await _item_ledger(
        db_pool, TEST_QQ_THIEF, tree.EXPERIENCE_FRUIT_GOODS_UUID, tree.STEAL_SOURCE
    ) == [(1, tree.STEAL_SOURCE), (1, tree.STEAL_SOURCE)]
    async with db_pool.acquire() as conn:
        owner_state = await conn.fetchrow(
            "SELECT caretaker_pet_id FROM isekai_tree_caretakers "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ_OWNER,
        )
        caretaker_active = await conn.fetchval(
            "SELECT active FROM user_pets WHERE id = $1", owner_ghost_id
        )
    assert owner_state is not None
    assert int(owner_state["caretaker_pet_id"]) == owner_ghost_id
    assert caretaker_active is False
