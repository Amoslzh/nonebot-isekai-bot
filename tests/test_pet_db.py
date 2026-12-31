from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from isekai import (
    economy,
    isekai_tree,
    item_effects,
    pet,
    pet_items,
    pet_progression,
    season,
)
from isekai.economy import TZ_SHANGHAI, ShopError

TEST_GROUP_ID = 987654323
TEST_QQ = 990000201
TEST_QQ_B = 990000202
TEST_QQ_C = 990000203
TEST_QQ_D = 990000204
TEST_QQ_E = 990000205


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
    monkeypatch.setattr(isekai_tree, "get_pool", fake_pool)
    monkeypatch.setattr(season, "get_pool", fake_pool)
    await _cleanup_test_rows(pool)
    try:
        yield pool
    finally:
        await _cleanup_test_rows(pool)
        await pool.close()


async def _add_active(
    pool: asyncpg.Pool,
    qq_id: int,
    pet_key: str = "riftblade_ghost",
    *,
    rarity: str = "C",
    current_hp: int = 100,
) -> pet.PetView:
    async with pool.acquire() as conn, conn.transaction():
        return await pet.add_active_pet_tx(
            conn,
            TEST_GROUP_ID,
            qq_id,
            pet_key,
            rarity,
            current_hp,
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
    exiled_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> int:
    async with pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, qq_id, TEST_GROUP_ID)
        pet_id = await conn.fetchval(
            "INSERT INTO user_pets "
            "(group_id, qq_id, pet_key, rarity, xp, current_hp, active, "
            "exiled, exiled_at, caretaking, updated_at) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) "
            "RETURNING id",
            TEST_GROUP_ID,
            qq_id,
            pet_key,
            rarity,
            xp,
            current_hp,
            active,
            exiled,
            exiled_at,
            caretaking,
            updated_at or datetime.now(TZ_SHANGHAI),
        )
    assert pet_id is not None
    return int(pet_id)


async def _grant_item(
    pool: asyncpg.Pool, qq_id: int, goods_uuid: str, quantity: int
) -> economy.Goods:
    async with pool.acquire() as conn, conn.transaction():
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
    return goods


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
    pool: asyncpg.Pool, qq_id: int, goods_uuid: str
) -> list[tuple[int, str, int]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT il.quantity, il.kind, il.gold FROM item_ledger il "
            "JOIN goods g ON g.id = il.goods_id "
            "WHERE il.group_id = $1 AND il.qq_id = $2 AND g.uuid = $3 "
            "ORDER BY il.id",
            TEST_GROUP_ID,
            qq_id,
            goods_uuid,
        )
    return [(int(row["quantity"]), str(row["kind"]), int(row["gold"])) for row in rows]


async def test_active_seal_activate_and_exile_lifecycle(
    db_pool: asyncpg.Pool,
) -> None:
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is None
    assert await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ) == []
    assert await pet.exiled_pets(TEST_GROUP_ID) == []

    created = await _add_active(db_pool, TEST_QQ)
    assert created.stage.name == "雾影"
    assert created.pet.active is True
    assert created.pet.exiled is False
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ)
    assert active is not None
    assert active.pet.pet_key == "riftblade_ghost"
    assert active.stage.name == "雾影"

    with pytest.raises(pet.ActivePetExistsError):
        await _add_active(db_pool, TEST_QQ)

    sealed_view = await pet.seal_active_pet(TEST_GROUP_ID, TEST_QQ)
    assert sealed_view.stage.name == "雾影"
    assert sealed_view.pet.active is False
    assert sealed_view.pet.exiled is False
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is None
    sealed = await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ)
    assert [view.stage.name for view in sealed] == ["雾影"]

    activated = await pet.activate_sealed_pet(TEST_GROUP_ID, TEST_QQ, 1)
    assert activated.stage.name == "雾影"
    assert activated.pet.active is True
    assert await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ) == []
    with pytest.raises(pet.ActivePetExistsError):
        await pet.activate_sealed_pet(TEST_GROUP_ID, TEST_QQ, 1)

    await pet.seal_active_pet(TEST_GROUP_ID, TEST_QQ)
    for index in (0, -1, 2):
        with pytest.raises(pet.InvalidSealIndexError):
            await pet.activate_sealed_pet(TEST_GROUP_ID, TEST_QQ, index)

    with pytest.raises(pet.NoActivePetError):
        await pet.exile_active_pet(TEST_GROUP_ID, TEST_QQ)

    await pet.activate_sealed_pet(TEST_GROUP_ID, TEST_QQ, 1)
    exiled_view = await pet.exile_active_pet(TEST_GROUP_ID, TEST_QQ)
    assert exiled_view.pet.exiled is True
    assert exiled_view.pet.active is False
    assert exiled_view.pet.exiled_at is not None
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is None
    assert await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ) == []
    exiled = await pet.exiled_pets(TEST_GROUP_ID)
    assert [view.stage.name for view in exiled] == ["雾影"]


async def test_sealed_ordering_and_excluded_states(
    db_pool: asyncpg.Pool,
) -> None:
    early = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    late = datetime(2026, 1, 2, tzinfo=TZ_SHANGHAI)
    await _insert_pet(
        db_pool,
        TEST_QQ_B,
        "hexspirit_sheep",
        xp=50,
        current_hp=120,
        updated_at=early,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ_B,
        pet.SHIPPUDEN_NARUTO_PET_KEY,
        rarity="A",
        xp=200,
        current_hp=850,
        updated_at=early,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ_B,
        "riftblade_ghost",
        xp=0,
        current_hp=100,
        updated_at=late,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ_C,
        "riftblade_ghost",
        active=True,
        current_hp=80,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ_C,
        "hexspirit_sheep",
        caretaking=True,
        current_hp=75,
    )

    sealed = await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_B)
    assert [view.stage.name for view in sealed] == [
        "低语",
        "疾风传鸣人",
        "雾影",
    ]
    assert await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_C) == []

    activated = await pet.activate_sealed_pet(TEST_GROUP_ID, TEST_QQ_B, 1)
    assert activated.stage.name == "低语"
    remaining = await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_B)
    assert [view.stage.name for view in remaining] == ["疾风传鸣人", "雾影"]


async def test_exiled_ordering_and_adoption(db_pool: asyncpg.Pool) -> None:
    early = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    late = datetime(2026, 1, 2, tzinfo=TZ_SHANGHAI)
    await _insert_pet(
        db_pool,
        TEST_QQ,
        "riftblade_ghost",
        xp=399,
        current_hp=50,
        exiled=True,
        exiled_at=early,
        updated_at=early,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ,
        "hexspirit_sheep",
        xp=50,
        current_hp=120,
        exiled=True,
        exiled_at=early,
        updated_at=early,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ,
        pet.SHIPPUDEN_NARUTO_PET_KEY,
        rarity="A",
        xp=400,
        current_hp=1300,
        exiled=True,
        exiled_at=late,
        updated_at=late,
    )
    await _insert_pet(
        db_pool,
        TEST_QQ_C,
        "riftblade_ghost",
        active=True,
        current_hp=80,
    )

    exiled = await pet.exiled_pets(TEST_GROUP_ID)
    assert [view.stage.name for view in exiled] == [
        "断魂",
        "低语",
        "疾风传鸣人",
    ]
    assert await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_B) == []

    for index in (0, -1, 4):
        with pytest.raises(pet.InvalidExileIndexError):
            await pet.adopt_exiled_pet(TEST_GROUP_ID, TEST_QQ_B, index)

    with pytest.raises(pet.ActivePetExistsError):
        await pet.adopt_exiled_pet(TEST_GROUP_ID, TEST_QQ_C, 1)
    assert len(await pet.exiled_pets(TEST_GROUP_ID)) == 3
    first = await pet.adopt_exiled_pet(TEST_GROUP_ID, TEST_QQ_B, 1)
    assert first.pet.qq_id == TEST_QQ_B
    assert first.pet.active is True
    assert first.pet.exiled is False
    assert first.pet.exiled_at is None
    assert first.pet.xp == 239
    assert first.stage.name == "断魂"
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ_B)
    assert active is not None
    assert active.pet.xp == 239
    assert active.pet.qq_id == TEST_QQ_B

    second = await pet.adopt_exiled_pet(TEST_GROUP_ID, TEST_QQ_D, 1)
    assert second.pet.qq_id == TEST_QQ_D
    assert second.pet.xp == 30
    assert second.stage.name == "绵眠"

    third = await pet.adopt_exiled_pet(TEST_GROUP_ID, TEST_QQ, 1)
    assert third.pet.qq_id == TEST_QQ
    assert third.pet.xp == 240
    assert third.stage.name == "疾风传鸣人"
    assert await pet.exiled_pets(TEST_GROUP_ID) == []
    with pytest.raises(pet.InvalidExileIndexError):
        await pet.adopt_exiled_pet(TEST_GROUP_ID, TEST_QQ_E, 1)


async def test_seal_capacity_full_guard_and_capsule_increase(
    db_pool: asyncpg.Pool,
) -> None:
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 3
    async with db_pool.acquire() as conn:
        for delta in (0, -1):
            with pytest.raises(pet.InvalidSealDeltaError):
                await pet.increase_seal_capacity_tx(conn, TEST_GROUP_ID, TEST_QQ, delta)

    await _add_active(db_pool, TEST_QQ)
    updated = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    for _ in range(3):
        await _insert_pet(
            db_pool,
            TEST_QQ,
            "hexspirit_sheep",
            xp=50,
            current_hp=120,
            updated_at=updated,
        )
    with pytest.raises(pet.PetSealFullError):
        await pet.seal_active_pet(TEST_GROUP_ID, TEST_QQ)
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ)
    assert active is not None
    assert active.stage.name == "雾影"
    assert len(await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ)) == 3

    async with db_pool.acquire() as conn, conn.transaction():
        capacity = await pet.increase_seal_capacity_tx(conn, TEST_GROUP_ID, TEST_QQ, 1)
    assert capacity == 4
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 4

    sealed = await pet.seal_active_pet(TEST_GROUP_ID, TEST_QQ)
    assert sealed.stage.name == "雾影"
    assert len(await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ)) == 4
    assert sealed.pet.active is False


async def test_seal_capacity_season_level18_bonus_and_error_fallback(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with db_pool.acquire() as conn:
        season_id = await conn.fetchval(
            "SELECT id FROM seasons WHERE status = 'active' "
            "ORDER BY starts_at DESC, id DESC LIMIT 1"
        )
    if season_id is None:
        pytest.skip("没有进行中的赛季")

    threshold = sum(season.xp_required_for_next_level(level) for level in range(1, 18))
    assert season.progress_from_total_xp(threshold).level == 18
    assert season.progress_from_total_xp(threshold - 1).level == 17

    async def set_progress(qq_id: int, total_xp: int) -> None:
        async with db_pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM season_user_progress "
                "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
                season_id,
                TEST_GROUP_ID,
                qq_id,
            )
            await conn.execute(
                "INSERT INTO season_user_progress "
                "(season_id, group_id, qq_id, total_xp) VALUES ($1, $2, $3, $4)",
                season_id,
                TEST_GROUP_ID,
                qq_id,
                total_xp,
            )

    await set_progress(TEST_QQ, threshold)
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 4
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ_B) == 3
    async with db_pool.acquire() as conn:
        base_capacity = await conn.fetchval(
            "SELECT pet_seal_capacity FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert base_capacity == 3

    await set_progress(TEST_QQ, threshold - 1)
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 3

    await set_progress(TEST_QQ, threshold)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_accounts SET pet_seal_capacity = 5 "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 6

    await set_progress(TEST_QQ_B, threshold)
    await _add_active(db_pool, TEST_QQ_B)
    updated = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    for _ in range(3):
        await _insert_pet(
            db_pool,
            TEST_QQ_B,
            "hexspirit_sheep",
            xp=50,
            current_hp=120,
            updated_at=updated,
        )
    sealed = await pet.seal_active_pet(TEST_GROUP_ID, TEST_QQ_B)
    assert sealed.stage.name == "雾影"
    assert len(await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_B)) == 4

    def broken_progress(_total_xp: int) -> object:
        raise RuntimeError("season progress failed")

    monkeypatch.setattr(pet, "progress_from_total_xp", broken_progress)
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ_B) == 3


async def test_clear_exiled_pets_only_inside_rollback_transaction(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    exiled_id = await _insert_pet(
        db_pool,
        TEST_QQ,
        "riftblade_ghost",
        xp=0,
        current_hp=50,
        exiled=True,
        exiled_at=datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI),
    )

    class SingleConnContext:
        def __init__(self, conn: asyncpg.Connection) -> None:
            self._conn = conn

        async def __aenter__(self) -> asyncpg.Connection:
            return self._conn

        async def __aexit__(self, *_args: object) -> bool:
            return False

    class SingleConnPool:
        def __init__(self, conn: asyncpg.Connection) -> None:
            self._conn = conn

        def acquire(self) -> SingleConnContext:
            return SingleConnContext(self._conn)

    async with db_pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        try:
            expected = int(
                await conn.fetchval(
                    "SELECT count(*) FROM user_pets WHERE exiled = true"
                )
            )
            assert expected >= 1

            async def fake_pool() -> SingleConnPool:
                return SingleConnPool(conn)

            monkeypatch.setattr(pet, "get_pool", fake_pool)
            cleared = await pet.clear_exiled_pets()
            assert cleared == expected
            remaining = await conn.fetchval(
                "SELECT count(*) FROM user_pets WHERE id = $1", exiled_id
            )
            assert remaining == 0
        finally:
            await tx.rollback()
        row_exists = await conn.fetchval(
            "SELECT count(*) FROM user_pets WHERE id = $1", exiled_id
        )
        assert row_exists == 1


def test_pet_item_effects_registered() -> None:
    pet_items.register_pet_item_effects()
    expected = {
        pet_items.SUMMON_CIRCLE_GOODS_UUID: pet_items.use_summon_circle,
        pet_items.SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID: (
            pet_items.use_sasuke_summon_circle
        ),
        pet_items.SHIPPUDEN_NARUTO_SUMMON_CIRCLE_GOODS_UUID: (
            pet_items.use_naruto_summon_circle
        ),
        pet_items.SHIPPUDEN_OBITO_SUMMON_CIRCLE_GOODS_UUID: (
            pet_items.use_obito_summon_circle
        ),
        pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID: (
            pet_items.use_hokage_random_summon_circle
        ),
        pet_items.SEAL_CAPSULE_GOODS_UUID: pet_items.use_seal_capsule,
    }
    for goods_uuid, handler in expected.items():
        spec = item_effects.find_item_effect(goods_uuid)
        assert spec is not None
        assert spec.handler is handler
        assert spec.max_quantity == 1
        assert spec.supports_batch is False


async def test_summon_circle_item_success_conflict_rollback_and_batch(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    goods = await _grant_item(db_pool, TEST_QQ, pet_items.SUMMON_CIRCLE_GOODS_UUID, 2)
    assert goods.name == "召唤阵"

    with pytest.raises(ShopError, match="单次使用数量超过限制"):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "召唤阵", quantity=2)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 2
    assert await _item_ledger(db_pool, TEST_QQ, goods.uuid) == [(2, "TEST_GRANT", 0)]

    ghost = pet.definition_for_key("riftblade_ghost")
    assert ghost is not None
    monkeypatch.setattr(pet, "random_summon_definition", lambda _rng=None: ghost)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "召唤阵", 1)
    assert result.goods_name == "召唤阵"
    assert result.quantity == 1
    assert result.message == "召唤阵亮起，C级宠物 雾影 已出场！"
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ)
    assert active is not None
    assert active.pet.pet_key == "riftblade_ghost"
    assert active.stage.name == "雾影"
    assert active.pet.current_hp == 100
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 1
    assert await _item_ledger(db_pool, TEST_QQ, goods.uuid) == [
        (2, "TEST_GRANT", 0),
        (1, "USE", 0),
    ]

    with pytest.raises(pet.ActivePetExistsError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "召唤阵", 1)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 1
    assert await _item_ledger(db_pool, TEST_QQ, goods.uuid) == [
        (2, "TEST_GRANT", 0),
        (1, "USE", 0),
    ]
    async with db_pool.acquire() as conn:
        active_count = await conn.fetchval(
            "SELECT count(*) FROM user_pets "
            "WHERE group_id = $1 AND qq_id = $2 AND active = true",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert active_count == 1


async def test_specific_summon_circle_items(db_pool: asyncpg.Pool) -> None:
    cases = [
        (
            pet_items.SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID,
            "疾风传佐助召唤阵",
            pet.SHIPPUDEN_SASUKE_PET_KEY,
            "疾风传佐助",
            80,
            TEST_QQ,
        ),
        (
            pet_items.SHIPPUDEN_NARUTO_SUMMON_CIRCLE_GOODS_UUID,
            "疾风传鸣人召唤阵",
            pet.SHIPPUDEN_NARUTO_PET_KEY,
            "疾风传鸣人",
            180,
            TEST_QQ_B,
        ),
        (
            pet_items.SHIPPUDEN_OBITO_SUMMON_CIRCLE_GOODS_UUID,
            "疾风传带土召唤阵",
            pet.SHIPPUDEN_OBITO_PET_KEY,
            "疾风传带土",
            110,
            TEST_QQ_C,
        ),
    ]
    for goods_uuid, name, pet_key, stage_name, max_hp, qq_id in cases:
        goods = await _grant_item(db_pool, qq_id, goods_uuid, 1)
        assert goods.name == name
        result = await item_effects.use_item(qq_id, TEST_GROUP_ID, name, 1)
        assert result.message == f"{name}亮起，A级宠物 {stage_name} 已出场！"
        active = await pet.active_pet(TEST_GROUP_ID, qq_id)
        assert active is not None
        assert active.pet.pet_key == pet_key
        assert active.pet.rarity == "A"
        assert active.pet.xp == 0
        assert active.stage.name == stage_name
        assert active.pet.current_hp == max_hp
        assert await _bag_quantity(db_pool, qq_id, goods_uuid) is None
        assert await _item_ledger(db_pool, qq_id, goods_uuid) == [
            (1, "TEST_GRANT", 0),
            (1, "USE", 0),
        ]


async def test_hokage_random_summon_circle_item(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    hokage = await _grant_item(
        db_pool,
        TEST_QQ,
        pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID,
        1,
    )
    assert hokage.name == "火影随机召唤阵"
    monkeypatch.setattr(
        pet_items,
        "HOKAGE_RANDOM_SUMMON_CIRCLE_CHOICES",
        (
            (
                pet_items.SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID,
                "疾风传佐助召唤阵",
            ),
        ),
    )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "火影随机召唤阵", 1)
    assert result.message == ("火影随机召唤阵亮起，获得道具：疾风传佐助召唤阵 ×1。")
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is None
    assert (
        await _bag_quantity(
            db_pool, TEST_QQ, pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID
        )
        is None
    )
    assert (
        await _bag_quantity(
            db_pool,
            TEST_QQ,
            pet_items.SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID,
        )
        == 1
    )
    assert await _item_ledger(
        db_pool, TEST_QQ, pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID
    ) == [(1, "TEST_GRANT", 0), (1, "USE", 0)]
    assert await _item_ledger(
        db_pool,
        TEST_QQ,
        pet_items.SHIPPUDEN_SASUKE_SUMMON_CIRCLE_GOODS_UUID,
    ) == [(1, pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_SOURCE, 0)]

    await _grant_item(
        db_pool,
        TEST_QQ,
        pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID,
        1,
    )
    monkeypatch.setattr(pet_items, "HOKAGE_RANDOM_SUMMON_CIRCLE_CHOICES", ())
    with pytest.raises(pet.DefinitionNotFoundError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "火影随机召唤阵", 1)
    assert (
        await _bag_quantity(
            db_pool, TEST_QQ, pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID
        )
        == 1
    )
    assert await _item_ledger(
        db_pool, TEST_QQ, pet_items.HOKAGE_RANDOM_SUMMON_CIRCLE_GOODS_UUID
    ) == [
        (1, "TEST_GRANT", 0),
        (1, "USE", 0),
        (1, "TEST_GRANT", 0),
    ]


async def test_seal_capsule_item_increases_capacity(db_pool: asyncpg.Pool) -> None:
    goods = await _grant_item(db_pool, TEST_QQ, pet_items.SEAL_CAPSULE_GOODS_UUID, 1)
    assert goods.name == "封印胶囊"
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 3
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, "封印胶囊", 1)
    assert result.message == "封印胶囊生效，当前封印位上限：4。"
    assert await pet.seal_capacity(TEST_GROUP_ID, TEST_QQ) == 4
    async with db_pool.acquire() as conn:
        base_capacity = await conn.fetchval(
            "SELECT pet_seal_capacity FROM user_accounts "
            "WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert base_capacity == 4
    assert (
        await _bag_quantity(db_pool, TEST_QQ, pet_items.SEAL_CAPSULE_GOODS_UUID) is None
    )
    assert await _item_ledger(db_pool, TEST_QQ, pet_items.SEAL_CAPSULE_GOODS_UUID) == [
        (1, "TEST_GRANT", 0),
        (1, "USE", 0),
    ]
