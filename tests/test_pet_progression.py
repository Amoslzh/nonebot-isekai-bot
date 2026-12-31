from collections.abc import AsyncIterator
from datetime import datetime, timedelta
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
    season,
)
from isekai import pet_progression as prog
from isekai.economy import TZ_SHANGHAI, ItemNotFoundError, ShopError

TEST_GROUP_ID = 987654324
TEST_QQ = 990000401
TEST_QQ_B = 990000402
TEST_QQ_C = 990000403
TEST_QQ_D = 990000404
TEST_QQ_E = 990000405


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
    monkeypatch.setattr(prog, "get_pool", fake_pool)
    monkeypatch.setattr(isekai_tree, "get_pool", fake_pool)
    monkeypatch.setattr(season, "get_pool", fake_pool)
    monkeypatch.setattr(economy, "get_pool", fake_pool)
    await _cleanup_test_rows(pool)
    try:
        yield pool
    finally:
        await _cleanup_test_rows(pool)
        await pool.close()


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
) -> economy.Goods:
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


async def _set_daily_base_xp(
    pool: asyncpg.Pool, season_id: str, qq_id: int, base_xp: int
) -> None:
    today = economy.today_start_shanghai().date()
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO season_user_daily_xp "
            "(season_id, xp_date, group_id, qq_id, base_xp) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (season_id, xp_date, group_id, qq_id) "
            "DO UPDATE SET base_xp = EXCLUDED.base_xp",
            season_id,
            today,
            TEST_GROUP_ID,
            qq_id,
            base_xp,
        )


@pytest.fixture(autouse=True)
def _register_items() -> None:
    pet_items.register_pet_item_effects()


def test_awakening_definitions_and_lookups() -> None:
    definitions = prog.awakening_definitions()
    assert [entry.command for entry in definitions] == [
        "灾厄降临",
        "幽冥爆斩",
        "钢岩束缚",
        "麒麟",
        "螺旋丸手里剑",
        "神威",
    ]
    assert [entry.pet_key for entry in definitions] == [
        "hexspirit_sheep",
        "riftblade_ghost",
        "bulwark_rockgolem",
        pet.SHIPPUDEN_SASUKE_PET_KEY,
        pet.SHIPPUDEN_NARUTO_PET_KEY,
        pet.SHIPPUDEN_OBITO_PET_KEY,
    ]
    assert prog.awakening_skill_commands() == sorted(
        entry.command for entry in definitions
    )
    assert all(entry.description.strip() for entry in definitions)
    assert all((pet.PET_IMAGE_DIR / entry.image).is_file() for entry in definitions)
    assert {
        entry.command: (entry.fixed_damage, entry.max_hp_damage_percent)
        for entry in definitions
        if entry.fixed_damage
    } == {"钢岩束缚": (1000, 45000), "螺旋丸手里剑": (1000, 30000)}
    assert all(entry.effect_key.startswith("BattleEffect") for entry in definitions)

    for entry in definitions:
        assert prog.awakening_definition_for_command(f" {entry.command} ") == entry
        assert prog.awakening_definition_for_pet(f" {entry.pet_key} ") == entry
    assert prog.awakening_definition_for_command("不存在") is None
    assert prog.awakening_definition_for_pet("不存在") is None
    assert prog.awakening_definition_for_pet(" gm-test-pet ") is None
    assert prog.awakening_definition_for_pet(pet.GM_TEST_PET_KEY) is None


def test_blessing_helpers_and_formatting() -> None:
    assert prog.blessing_display_name("裂刃") == "裂刃祝福"
    assert prog.blessing_display_name("咒纹") == "咒纹祝福"
    assert prog.blessing_display_name("磐守") == "磐守祝福"
    assert prog.blessing_display_name("未知") == "未知祝福"
    assert prog.blessing_effect_name("裂刃") == "普通攻击基础伤害"
    assert prog.blessing_effect_name("咒纹") == "技能基础伤害"
    assert prog.blessing_effect_name("磐守") == "宠物基础生命"
    assert prog.blessing_effect_name("未知") == "未知加成"

    assert prog.normalize_blessing_units(-5) == 0
    assert prog.blessing_total_percent("裂刃", 10) == 500
    assert prog.blessing_total_percent("咒纹", 5) == 250
    assert prog.blessing_total_percent("磐守", 12) == 840
    assert prog.blessing_total_percent("裂刃", 0) == 0
    assert prog.blessing_total_percent("未知", 10) == 0
    assert prog.blessing_layer_text(0) == "0层"
    assert prog.blessing_layer_text(1) == "0.1层"
    assert prog.blessing_layer_text(10) == "1.0层"
    assert prog.blessing_layer_text(12) == "1.2层"
    assert prog.format_blessing_percent(0) == "0%"
    assert prog.format_blessing_percent(500) == "5%"
    assert prog.format_blessing_percent(250) == "2.5%"
    assert prog.format_blessing_percent(70) == "0.7%"
    assert prog.format_blessing_percent(705) == "7.05%"
    assert prog.format_blessing_percent(5) == "0.05%"
    assert prog.apply_blessing_percent(100, 500) == 105
    assert prog.apply_blessing_percent(100, 0) == 100
    assert prog.apply_blessing_percent(0, 500) == 0

    assert prog.rebirth_blessing_units_for_xp(199) == (0, False)
    assert prog.rebirth_blessing_units_for_xp(200) == (5, True)
    assert prog.rebirth_blessing_units_for_xp(399) == (5, True)
    assert prog.rebirth_blessing_units_for_xp(400) == (10, True)
    assert prog.rebirth_blessing_units_for_xp(999) == (10, True)

    assert prog.blessing_counts_from_values({"裂刃": 10, "咒纹": -3}) == {
        "裂刃": 10,
        "咒纹": 0,
        "磐守": 0,
    }
    text = prog.format_my_blessings({"裂刃": 10, "咒纹": 5, "磐守": 12})
    assert text == (
        "我的祝福：\n"
        "仅在异界裂痕中生效\n"
        "裂刃祝福：1.0层，普通攻击基础伤害 +5%\n"
        "咒纹祝福：0.5层，技能基础伤害 +2.5%\n"
        "磐守祝福：1.2层，宠物基础生命 +8.4%"
    )
    assert prog.format_my_blessings({}) == (
        "我的祝福：\n"
        "仅在异界裂痕中生效\n"
        "裂刃祝福：0层，普通攻击基础伤害 +0%\n"
        "咒纹祝福：0层，技能基础伤害 +0%\n"
        "磐守祝福：0层，宠物基础生命 +0%"
    )

    assert prog.format_my_awakenings([]) == (
        "当前没有已觉醒宠物技能。\n满级宠物使用觉醒之石后，可以获得觉醒技每日使用次数。"
    )
    definition = prog.awakening_definition_for_command("幽冥爆斩")
    assert definition is not None
    views = [
        prog.AwakeningView(definition=definition, count=3, used=1),
        prog.AwakeningView(definition=definition, count=2, used=5),
    ]
    assert [view.remaining_uses for view in views] == [2, 0]
    assert prog.format_my_awakenings(views) == (
        "我的觉醒：\n幽冥爆斩: 2/3\n幽冥爆斩: 0/2"
    )


def test_parse_shadow_shift_text() -> None:
    parsed = prog.parse_shadow_shift_text(" 3 ")
    assert parsed == prog.ShadowShiftCommand(3, 0, "3")
    parsed = prog.parse_shadow_shift_text(" 03 +2 ")
    assert parsed == prog.ShadowShiftCommand(3, 2, "3 2")
    parsed = prog.parse_shadow_shift_text("+1")
    assert parsed == prog.ShadowShiftCommand(1, 0, "1")
    parsed = prog.parse_shadow_shift_text(f"{economy.INT64_MAX}")
    assert parsed is not None
    assert parsed.seal_index == economy.INT64_MAX
    for text in (
        "",
        "   ",
        "1 2 3",
        "0",
        "-1",
        "abc",
        "1 abc",
        "1 0",
        "0 1",
        str(economy.INT64_MAX + 1),
        f"1 {economy.INT64_MAX + 1}",
    ):
        assert prog.parse_shadow_shift_text(text) is None


def test_awakening_codex_entries_and_render() -> None:
    from isekai import pet_codex

    entries = pet_codex.build_awakening_codex_entries()
    assert [entry.command for entry in entries] == [
        entry.command for entry in prog.awakening_definitions()
    ]
    assert [entry.description for entry in entries] == [
        entry.description for entry in prog.awakening_definitions()
    ]
    data = pet_codex.render_awakening_codex()
    from io import BytesIO

    from PIL import Image

    image = Image.open(BytesIO(data))
    assert image.format == "PNG"
    assert image.mode == "RGB"
    assert image.width == pet_codex.CODEX_WIDTH
    assert image.height >= pet_codex.MIN_HEIGHT


async def test_rebirth_stone_stages_and_item_rollback(db_pool: asyncpg.Pool) -> None:
    goods = await _grant_item(db_pool, TEST_QQ, pet_items.REBIRTH_STONE_GOODS_UUID, 3)
    with pytest.raises(pet.NoActivePetError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 3

    await _insert_pet(db_pool, TEST_QQ, "riftblade_ghost", xp=199, active=True)
    with pytest.raises(pet.RebirthStageLockedError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 3
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is not None

    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET xp = 200 WHERE group_id = $1 AND qq_id = $2 "
            "AND active = true",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == (
        "断魂完成转生，获得裂刃祝福：普通攻击基础伤害 +2.5%。\n"
        "当前裂刃祝福：+2.5%。\n"
        "当前出场宠物已消失，可以使用召唤阵重新召唤。"
    )
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is None
    assert await prog.get_blessing_counts(TEST_GROUP_ID, TEST_QQ) == {
        "裂刃": 5,
        "咒纹": 0,
        "磐守": 0,
    }
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 2

    await _insert_pet(db_pool, TEST_QQ, "hexspirit_sheep", xp=400, active=True)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == (
        "灾厄完成转生，获得咒纹祝福：技能基础伤害 +5%。\n"
        "当前咒纹祝福：+5%。\n"
        "当前出场宠物已消失，可以使用召唤阵重新召唤。"
    )
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 1

    await _insert_pet(db_pool, TEST_QQ, "bulwark_rockgolem", xp=399, active=True)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == (
        "山脊完成转生，获得磐守祝福：宠物基础生命 +3.5%。\n"
        "当前磐守祝福：+3.5%。\n"
        "当前出场宠物已消失，可以使用召唤阵重新召唤。"
    )
    assert await prog.get_blessing_counts(TEST_GROUP_ID, TEST_QQ) == {
        "裂刃": 5,
        "咒纹": 10,
        "磐守": 5,
    }
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) is None
    assert await _item_ledger(db_pool, TEST_QQ, goods.uuid) == [
        (3, "TEST_GRANT", 0),
        (1, "USE", 0),
        (1, "USE", 0),
        (1, "USE", 0),
    ]


async def test_awakening_stone_flow_messages_and_limit(
    db_pool: asyncpg.Pool,
) -> None:
    goods = await _grant_item(db_pool, TEST_QQ, pet_items.AWAKENING_STONE_GOODS_UUID, 3)
    ghost_definition = prog.awakening_definition_for_pet("riftblade_ghost")
    assert ghost_definition is not None
    description = ghost_definition.description

    await _insert_pet(db_pool, TEST_QQ, "riftblade_ghost", xp=399, active=True)
    with pytest.raises(pet.PetXPNotFullError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 3

    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET xp = 400 WHERE group_id = $1 AND qq_id = $2 "
            "AND active = true",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == (
        "幽冥完成觉醒，获得觉醒技：幽冥爆斩。\n"
        "今日可用次数：1/1。\n"
        f"{description}\n"
        "首次觉醒不会消失。后续再次觉醒同种宠物会消失，并提升觉醒技每日使用次数。"
    )
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is not None
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 2

    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == (
        "幽冥完成觉醒，获得觉醒技：幽冥爆斩。\n"
        "今日可用次数：2/2。\n"
        f"{description}\n"
        "额外获得裂刃祝福：普通攻击基础伤害 +2.5%。\n"
        "当前裂刃祝福：+2.5%。\n"
        "本次觉醒后，当前出场宠物已消失。若想再次觉醒，需要重新获得并培养该宠物。"
    )
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is None
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 1

    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pet_awakenings SET awakening_count = 5 "
            "WHERE group_id = $1 AND qq_id = $2 AND pet_key = 'riftblade_ghost'",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    await _insert_pet(db_pool, TEST_QQ, "riftblade_ghost", xp=400, active=True)
    with pytest.raises(pet.AwakeningLimitReachedError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 1
    assert await pet.active_pet(TEST_GROUP_ID, TEST_QQ) is not None

    async with db_pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM user_pets WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    await _insert_pet(db_pool, TEST_QQ, pet.GM_TEST_PET_KEY, xp=400, active=True)
    with pytest.raises(pet.AwakeningSkillNotFoundError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ, goods.uuid) == 1
    assert await _item_ledger(db_pool, TEST_QQ, goods.uuid) == [
        (3, "TEST_GRANT", 0),
        (1, "USE", 0),
        (1, "USE", 0),
    ]


async def test_get_awakenings_order_unknown_filter_and_daily_use(
    db_pool: asyncpg.Pool,
) -> None:
    await _grant_item(db_pool, TEST_QQ, pet_items.AWAKENING_STONE_GOODS_UUID, 2)
    await _insert_pet(db_pool, TEST_QQ, "hexspirit_sheep", xp=400, active=True)
    await item_effects.use_item(
        TEST_QQ, TEST_GROUP_ID, pet_items.AWAKENING_STONE_GOODS_UUID, 1
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM user_pets WHERE group_id = $1 AND qq_id = $2 "
            "AND pet_key = 'hexspirit_sheep'",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    await _insert_pet(db_pool, TEST_QQ, "riftblade_ghost", xp=400, active=True)
    result = await item_effects.use_item(
        TEST_QQ, TEST_GROUP_ID, pet_items.AWAKENING_STONE_GOODS_UUID, 1
    )
    assert "今日可用次数：1/1" in result.message

    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO user_pet_awakenings (group_id, qq_id, pet_key, "
            "awakening_count, created_at, updated_at) VALUES "
            "($1, $2, 'unknown_pet', 1, '2020-01-01T00:00:00+08:00', "
            "'2020-01-01T00:00:00+08:00')",
            TEST_GROUP_ID,
            TEST_QQ,
        )
        await conn.execute(
            "INSERT INTO user_pet_awakening_daily_uses (group_id, qq_id, pet_key, "
            "use_date, used_count) VALUES ($1, $2, 'hexspirit_sheep', $3, 1) "
            "ON CONFLICT (group_id, qq_id, pet_key, use_date) "
            "DO UPDATE SET used_count = 1",
            TEST_GROUP_ID,
            TEST_QQ,
            economy.today_start_shanghai().date(),
        )
    views = await prog.get_awakenings(TEST_GROUP_ID, TEST_QQ)
    assert [view.definition.command for view in views] == [
        "灾厄降临",
        "幽冥爆斩",
    ]
    assert [(view.remaining_uses, view.total_uses) for view in views] == [
        (0, 1),
        (1, 1),
    ]
    assert prog.format_my_awakenings(views) == (
        "我的觉醒：\n灾厄降临: 0/1\n幽冥爆斩: 1/1"
    )
    assert await prog.get_awakenings(TEST_GROUP_ID, TEST_QQ_E) == []


async def test_awakening_use_consume_restore_and_errors(  # noqa: PLR0915
    db_pool: asyncpg.Pool,
) -> None:
    with pytest.raises(pet.AwakeningSkillNotFoundError):
        await prog.consume_awakening_use(TEST_GROUP_ID, TEST_QQ, "不存在")
    with pytest.raises(pet.AwakeningNotFoundError):
        await prog.consume_awakening_use(TEST_GROUP_ID, TEST_QQ, "幽冥爆斩")

    async with db_pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, TEST_QQ, TEST_GROUP_ID)
        await conn.execute(
            "INSERT INTO user_pet_awakenings "
            "(group_id, qq_id, pet_key, awakening_count) "
            "VALUES ($1, $2, 'riftblade_ghost', 0)",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    with pytest.raises(pet.AwakeningNotFoundError):
        await prog.consume_awakening_use(TEST_GROUP_ID, TEST_QQ, "幽冥爆斩")
    async with db_pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM user_pet_awakenings WHERE group_id = $1 AND qq_id = $2",
            TEST_GROUP_ID,
            TEST_QQ,
        )

    await _grant_item(db_pool, TEST_QQ, pet_items.AWAKENING_STONE_GOODS_UUID, 1)
    await _insert_pet(db_pool, TEST_QQ, "riftblade_ghost", xp=400, active=True)
    await item_effects.use_item(
        TEST_QQ, TEST_GROUP_ID, pet_items.AWAKENING_STONE_GOODS_UUID, 1
    )
    consumed = await prog.consume_awakening_use(TEST_GROUP_ID, TEST_QQ, " 幽冥爆斩 ")
    assert consumed.count == 1
    assert consumed.used == 1
    assert consumed.definition.command == "幽冥爆斩"
    with pytest.raises(pet.AwakeningUseExhaustedError):
        await prog.consume_awakening_use(TEST_GROUP_ID, TEST_QQ, "幽冥爆斩")
    views = await prog.get_awakenings(TEST_GROUP_ID, TEST_QQ)
    assert [(view.remaining_uses, view.total_uses) for view in views] == [(0, 1)]

    power = await _grant_item(db_pool, TEST_QQ, pet_items.AWAKENING_POWER_GOODS_UUID, 2)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, power.uuid, 1)
    assert result.message == (
        "觉醒之力生效，幽冥的觉醒技使用次数恢复1次，今日剩余 1/1。"
    )
    views = await prog.get_awakenings(TEST_GROUP_ID, TEST_QQ)
    assert [(view.remaining_uses, view.total_uses) for view in views] == [(1, 1)]
    assert await _bag_quantity(db_pool, TEST_QQ, power.uuid) == 1
    with pytest.raises(economy.DailyLimitError):
        await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, power.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ, power.uuid) == 1

    await _grant_item(db_pool, TEST_QQ_C, pet_items.AWAKENING_STONE_GOODS_UUID, 1)
    await _insert_pet(db_pool, TEST_QQ_C, "riftblade_ghost", xp=400, active=True)
    await item_effects.use_item(
        TEST_QQ_C, TEST_GROUP_ID, pet_items.AWAKENING_STONE_GOODS_UUID, 1
    )
    power_c = await _grant_item(
        db_pool, TEST_QQ_C, pet_items.AWAKENING_POWER_GOODS_UUID, 1
    )
    with pytest.raises(pet.AwakeningUseNotConsumedError):
        await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, power_c.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_C, power_c.uuid) == 1

    power_d = await _grant_item(
        db_pool, TEST_QQ_D, pet_items.AWAKENING_POWER_GOODS_UUID, 1
    )
    with pytest.raises(pet.NoActivePetError):
        await item_effects.use_item(TEST_QQ_D, TEST_GROUP_ID, power_d.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_D, power_d.uuid) == 1

    async with db_pool.acquire() as conn, conn.transaction():
        with pytest.raises(pet.NoActivePetError):
            await prog.restore_active_pet_awakening_use_tx(
                conn, TEST_GROUP_ID, TEST_QQ_E
            )
    await _insert_pet(db_pool, TEST_QQ_E, "riftblade_ghost", xp=0, active=True)
    async with db_pool.acquire() as conn, conn.transaction():
        with pytest.raises(pet.AwakeningNotFoundError):
            await prog.restore_active_pet_awakening_use_tx(
                conn, TEST_GROUP_ID, TEST_QQ_E
            )
    await _insert_pet(db_pool, TEST_QQ_D, pet.GM_TEST_PET_KEY, xp=400, active=True)
    async with db_pool.acquire() as conn, conn.transaction():
        with pytest.raises(pet.AwakeningSkillNotFoundError):
            await prog.restore_active_pet_awakening_use_tx(
                conn, TEST_GROUP_ID, TEST_QQ_D
            )


async def test_active_pet_xp_hp_effect_and_season_talent_reset(  # noqa: PLR0915
    db_pool: asyncpg.Pool,
) -> None:
    await _insert_pet(
        db_pool, TEST_QQ, "riftblade_ghost", xp=390, current_hp=50, active=True
    )
    async with db_pool.acquire() as conn, conn.transaction():
        result = await prog.add_active_pet_xp_tx(conn, TEST_GROUP_ID, TEST_QQ, 20)
    assert (result.before, result.after, result.added) == (390, 400, 10)
    assert result.requested == 20
    assert result.capped is True
    async with db_pool.acquire() as conn, conn.transaction():
        result = await prog.add_active_pet_xp_tx(conn, TEST_GROUP_ID, TEST_QQ, 20)
    assert (result.before, result.after, result.added) == (400, 400, 0)
    assert result.capped is True
    for delta in (0, -1):
        async with db_pool.acquire() as conn, conn.transaction():
            with pytest.raises(pet.InvalidXPDeltaError):
                await prog.add_active_pet_xp_tx(conn, TEST_GROUP_ID, TEST_QQ, delta)
    async with db_pool.acquire() as conn, conn.transaction():
        with pytest.raises(pet.NoActivePetError):
            await prog.add_active_pet_xp_tx(conn, TEST_GROUP_ID, TEST_QQ_B, 1)

    async with db_pool.acquire() as conn, conn.transaction():
        damage = await prog.damage_active_pet_hp_tx(conn, TEST_GROUP_ID, TEST_QQ, 80)
    assert (damage.before, damage.after, damage.damaged) == (50, 0, 50)
    assert damage.requested == 80
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ)
    assert active is not None
    assert active.pet.current_hp == 0
    async with db_pool.acquire() as conn, conn.transaction():
        damage = await prog.damage_active_pet_hp_tx(conn, TEST_GROUP_ID, TEST_QQ, 5)
    assert (damage.before, damage.after, damage.damaged) == (0, 0, 0)
    for amount in (0, -1):
        async with db_pool.acquire() as conn, conn.transaction():
            with pytest.raises(pet.InvalidHPDamageError):
                await prog.damage_active_pet_hp_tx(conn, TEST_GROUP_ID, TEST_QQ, amount)
    async with db_pool.acquire() as conn, conn.transaction():
        with pytest.raises(pet.NoActivePetError):
            await prog.damage_active_pet_hp_tx(conn, TEST_GROUP_ID, TEST_QQ_B, 1)

    async with db_pool.acquire() as conn, conn.transaction():
        await economy.ensure_account_tx(conn, TEST_QQ_B, TEST_GROUP_ID)
        for key in ("", "   "):
            with pytest.raises(ShopError, match="道具效果配置异常"):
                await prog.item_effect_remaining_tx(conn, TEST_GROUP_ID, TEST_QQ_B, key)
        assert (
            await prog.item_effect_remaining_tx(
                conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect"
            )
            == 0
        )
        for key in ("", " "):
            with pytest.raises(ShopError, match="道具效果配置异常"):
                await prog.add_item_effect_tx(conn, TEST_GROUP_ID, TEST_QQ_B, key, 1)
        for delta in (0, -3):
            with pytest.raises(pet.InvalidEffectDeltaError):
                await prog.add_item_effect_tx(
                    conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", delta
                )
        change = await prog.add_item_effect_tx(
            conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 3
        )
        assert (change.before, change.after, change.delta) == (0, 3, 3)
        change = await prog.add_item_effect_tx(
            conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 2
        )
        assert (change.before, change.after, change.delta) == (3, 5, 2)
        change = await prog.set_item_effect_tx(
            conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 4
        )
        assert (change.before, change.after, change.delta) == (5, 4, -1)
        with pytest.raises(pet.UseConditionNotMetError):
            await prog.set_item_effect_tx(
                conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", -1
            )
        with pytest.raises(pet.InvalidEffectDeltaError):
            await prog.consume_item_effect_tx(
                conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 0
            )
        consumed = await prog.consume_item_effect_tx(
            conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 2
        )
        assert (consumed.before, consumed.after, consumed.consumed) == (4, 2, True)
        consumed = await prog.consume_item_effect_tx(
            conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 5
        )
        assert (consumed.before, consumed.after, consumed.consumed) == (2, 2, False)

    async with db_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE user_item_effects SET expires_at = now() - interval '1 minute' "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = 'test.effect'",
            TEST_GROUP_ID,
            TEST_QQ_B,
        )
        assert (
            await prog.item_effect_remaining_tx(
                conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect"
            )
            == 0
        )
        change = await prog.add_item_effect_tx(
            conn, TEST_GROUP_ID, TEST_QQ_B, "test.effect", 1
        )
        assert (change.before, change.after, change.delta) == (0, 1, 1)
        row = await conn.fetchrow(
            "SELECT remaining, expires_at FROM user_item_effects "
            "WHERE group_id = $1 AND qq_id = $2 AND effect_key = 'test.effect'",
            TEST_GROUP_ID,
            TEST_QQ_B,
        )
        assert row is not None
        assert int(row["remaining"]) == 1
        assert row["expires_at"] is None

    season_id = await _set_progress(db_pool, TEST_QQ, _xp_for_level(12))
    async with db_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO season_user_talents "
            "(season_id, group_id, qq_id, talent_key, points) "
            "VALUES ($1, $2, $3, '1-1', 5), ($1, $2, $3, '2-1', 3)",
            season_id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
        reset = await prog.reset_season_talents_tx(conn, TEST_GROUP_ID, TEST_QQ)
    assert (
        reset.level,
        reset.total_points,
        reset.used_points,
        reset.available_points,
    ) == (
        12,
        12,
        0,
        12,
    )
    async with db_pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT count(*) FROM season_user_talents "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
            season_id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
        total_xp = await conn.fetchval(
            "SELECT total_xp FROM season_user_progress "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
            season_id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert count == 0
    assert int(total_xp) == _xp_for_level(12)
    async with db_pool.acquire() as conn, conn.transaction():
        reset = await prog.reset_season_talents_tx(conn, TEST_GROUP_ID, TEST_QQ_C)
    assert (
        reset.level,
        reset.total_points,
        reset.used_points,
        reset.available_points,
    ) == (
        1,
        1,
        0,
        1,
    )


async def test_shift_active_pet_and_shadow_shift_item(  # noqa: PLR0915
    db_pool: asyncpg.Pool,
) -> None:
    base_time = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    active_id = await _insert_pet(
        db_pool, TEST_QQ, "riftblade_ghost", xp=0, active=True
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET updated_at = $1 WHERE id = $2",
            base_time + timedelta(minutes=2),
            active_id,
        )
    sheep_id = await _insert_pet(db_pool, TEST_QQ, "hexspirit_sheep", xp=0)
    rock_id = await _insert_pet(db_pool, TEST_QQ, "bulwark_rockgolem", xp=0)
    caretaking_id = await _insert_pet(
        db_pool, TEST_QQ, "hexspirit_sheep", xp=0, caretaking=True
    )
    exiled_id = await _insert_pet(
        db_pool, TEST_QQ, "hexspirit_sheep", xp=0, exiled=True
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET updated_at = $1 WHERE id = $2",
            base_time,
            sheep_id,
        )
        await conn.execute(
            "UPDATE user_pets SET updated_at = $1 WHERE id = $2",
            base_time + timedelta(minutes=1),
            rock_id,
        )
        await conn.execute(
            "UPDATE user_pets SET updated_at = $1 WHERE id = $2",
            base_time - timedelta(minutes=1),
            caretaking_id,
        )
        await conn.execute(
            "UPDATE user_pets SET updated_at = $1 WHERE id = $2",
            base_time - timedelta(minutes=2),
            exiled_id,
        )

    async with db_pool.acquire() as conn, conn.transaction():
        for index in (0, -1):
            with pytest.raises(pet.InvalidSealIndexError):
                await prog.shift_active_pet_with_seal_index_tx(
                    conn, TEST_GROUP_ID, TEST_QQ, index
                )
        with pytest.raises(pet.InvalidSealIndexError):
            await prog.shift_active_pet_with_seal_index_tx(
                conn, TEST_GROUP_ID, TEST_QQ, 3
            )
        with pytest.raises(pet.NoActivePetError):
            await prog.shift_active_pet_with_seal_index_tx(
                conn, TEST_GROUP_ID, TEST_QQ_B, 1
            )
        shifted = await prog.shift_active_pet_with_seal_index_tx(
            conn, TEST_GROUP_ID, TEST_QQ, 2
        )
    assert shifted.pet.id == rock_id
    assert shifted.pet.active is True
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, active, caretaking, exiled FROM user_pets "
            "WHERE group_id = $1 AND qq_id = $2 ORDER BY id",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    state = {
        int(row["id"]): (
            bool(row["active"]),
            bool(row["caretaking"]),
            bool(row["exiled"]),
        )
        for row in rows
    }
    assert state[active_id] == (False, False, False)
    assert state[sheep_id] == (False, False, False)
    assert state[rock_id] == (True, False, False)
    assert state[caretaking_id] == (False, True, False)
    assert state[exiled_id] == (False, False, True)

    async with db_pool.acquire() as conn, conn.transaction():
        shifted = await prog.shift_active_pet_with_seal_index_tx(
            conn, TEST_GROUP_ID, TEST_QQ, 1
        )
    assert shifted.pet.id == sheep_id

    goods = await _grant_item(db_pool, TEST_QQ_C, pet_items.SHADOW_SHIFT_GOODS_UUID, 2)
    active_c = await _insert_pet(
        db_pool, TEST_QQ_C, "riftblade_ghost", xp=0, active=True
    )
    sealed_c = await _insert_pet(db_pool, TEST_QQ_C, "hexspirit_sheep", xp=0)
    hint = await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, goods.uuid, 1, "")
    assert hint.message == prog.SHADOW_SHIFT_USE_HINT
    assert await _bag_quantity(db_pool, TEST_QQ_C, goods.uuid) == 2
    for text, error in (
        ("abc", pet.InvalidSealIndexError),
        ("0", pet.InvalidSealIndexError),
        ("99", pet.InvalidSealIndexError),
        ("1 abc", pet.InvalidPresetNameError),
        ("1 2 3", pet.InvalidPresetNameError),
        ("1 0", pet.InvalidPresetNameError),
    ):
        with pytest.raises(error):
            await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, goods.uuid, 1, text)
        assert await _bag_quantity(db_pool, TEST_QQ_C, goods.uuid) == 2

    with pytest.raises(pet.EquipmentUnavailableError):
        await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, goods.uuid, 1, "1 2")
    assert await _bag_quantity(db_pool, TEST_QQ_C, goods.uuid) == 2
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ_C)
    assert active is not None
    assert active.pet.id == active_c
    sealed = await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_C)
    assert [view.pet.id for view in sealed] == [sealed_c]

    result = await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, goods.uuid, 1, "1")
    assert result.message == (
        "移形换影发动，已封印当前出场宠物，并召唤封印序号 1 的宠物出场。"
    )
    assert await _bag_quantity(db_pool, TEST_QQ_C, goods.uuid) == 1
    active = await pet.active_pet(TEST_GROUP_ID, TEST_QQ_C)
    assert active is not None
    assert active.pet.id == sealed_c
    sealed = await pet.sealed_pets(TEST_GROUP_ID, TEST_QQ_C)
    assert [view.pet.id for view in sealed] == [active_c]
    assert await _item_ledger(db_pool, TEST_QQ_C, goods.uuid) == [
        (2, "TEST_GRANT", 0),
        (1, "USE", 0),
    ]

    with pytest.raises(ItemNotFoundError):
        await item_effects.use_item(TEST_QQ_D, TEST_GROUP_ID, goods.uuid, 1, "1")


async def test_forgetting_potion_double_xp_and_capsule_items(  # noqa: PLR0915
    db_pool: asyncpg.Pool,
) -> None:
    active = await season.get_active_season()
    if active is None:
        pytest.skip("没有进行中的赛季")
    await _set_progress(db_pool, TEST_QQ, _xp_for_level(8))
    async with db_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO season_user_talents "
            "(season_id, group_id, qq_id, talent_key, points) "
            "VALUES ($1, $2, $3, '1-1', 2)",
            active.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
    potion = await _grant_item(
        db_pool, TEST_QQ, pet_items.FORGETTING_POTION_GOODS_UUID, 1
    )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, potion.uuid, 1)
    assert result.message == "赛季天赋点已重置。\n当前可分配：8 点。"
    assert await _bag_quantity(db_pool, TEST_QQ, potion.uuid) is None
    async with db_pool.acquire() as conn:
        talents = await conn.fetchval(
            "SELECT count(*) FROM season_user_talents "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
            active.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert talents == 0

    card2 = await _grant_item(
        db_pool, TEST_QQ_B, pet_items.DOUBLE_XP_CARD_2_GOODS_UUID, 2
    )
    card4 = await _grant_item(
        db_pool, TEST_QQ_B, pet_items.DOUBLE_XP_CARD_4_GOODS_UUID, 1
    )
    with pytest.raises(ShopError, match="单次使用数量超过限制"):
        await item_effects.use_item(TEST_QQ_B, TEST_GROUP_ID, card2.uuid, 2)
    assert await _bag_quantity(db_pool, TEST_QQ_B, card2.uuid) == 2
    result = await item_effects.use_item(TEST_QQ_B, TEST_GROUP_ID, card2.uuid, 1)
    assert result.message == (
        f"已使用{card2.name}，深渊副本和异界裂痕战斗宠物经验双倍剩余 2 次。"
    )
    result = await item_effects.use_item(TEST_QQ_B, TEST_GROUP_ID, card2.uuid, 1)
    assert result.message == (
        f"已使用{card2.name}，深渊副本和异界裂痕战斗宠物经验双倍剩余 4 次。"
    )
    result = await item_effects.use_item(TEST_QQ_B, TEST_GROUP_ID, card4.uuid, 1)
    assert result.message == (
        f"已使用{card4.name}，深渊副本和异界裂痕战斗宠物经验双倍剩余 8 次。"
    )
    async with db_pool.acquire() as conn:
        remaining = await prog.item_effect_remaining_tx(
            conn,
            TEST_GROUP_ID,
            TEST_QQ_B,
            prog.DOUBLE_MONSTER_PET_XP_EFFECT_KEY,
        )
    assert remaining == 8
    assert await _bag_quantity(db_pool, TEST_QQ_B, card2.uuid) is None
    assert await _bag_quantity(db_pool, TEST_QQ_B, card4.uuid) is None

    empty_capsule = await _grant_item(
        db_pool, TEST_QQ_C, pet_items.EXPERIENCE_EMPTY_CAPSULE_GOODS_UUID, 2
    )
    result = await item_effects.use_item(
        TEST_QQ_C, TEST_GROUP_ID, empty_capsule.uuid, 1
    )
    assert result.message == ("经验空胶囊已启用，当前可填充胶囊：1。经验胶囊：0/20。")
    with pytest.raises(economy.DailyLimitError):
        await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, empty_capsule.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_C, empty_capsule.uuid) == 1
    async with db_pool.acquire() as conn, conn.transaction():
        change = await prog.add_item_effect_tx(
            conn,
            TEST_GROUP_ID,
            TEST_QQ_C,
            prog.EXPERIENCE_CAPSULE_ACTIVE_EFFECT_KEY,
            1,
        )
    assert change.after == 2

    capsule = await _grant_item(
        db_pool, TEST_QQ_D, pet_items.EXPERIENCE_CAPSULE_GOODS_UUID, 4
    )
    await _insert_pet(db_pool, TEST_QQ_D, "riftblade_ghost", xp=0, active=True)
    result = await item_effects.use_item(TEST_QQ_D, TEST_GROUP_ID, capsule.uuid, 1)
    assert result.message == "经验胶囊生效，当前出场宠物经验 +20。"
    assert (await pet.active_pet(TEST_GROUP_ID, TEST_QQ_D)).pet.xp == 20
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET xp = 390 WHERE group_id = $1 AND qq_id = $2 "
            "AND active = true",
            TEST_GROUP_ID,
            TEST_QQ_D,
        )
    result = await item_effects.use_item(TEST_QQ_D, TEST_GROUP_ID, capsule.uuid, 1)
    assert result.message == ("经验胶囊生效，当前出场宠物经验 +10，经验已达上限。")
    assert (await pet.active_pet(TEST_GROUP_ID, TEST_QQ_D)).pet.xp == 400
    result = await item_effects.use_item(TEST_QQ_D, TEST_GROUP_ID, capsule.uuid, 1)
    assert result.message == "经验胶囊已使用，当前出场宠物经验已达上限。"
    assert await _bag_quantity(db_pool, TEST_QQ_D, capsule.uuid) == 1

    capsule_e = await _grant_item(
        db_pool, TEST_QQ_E, pet_items.EXPERIENCE_CAPSULE_GOODS_UUID, 1
    )
    with pytest.raises(pet.NoActivePetError):
        await item_effects.use_item(TEST_QQ_E, TEST_GROUP_ID, capsule_e.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_E, capsule_e.uuid) == 1


async def test_season_xp_card_messages_and_rollback(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = await season.get_active_season()
    if active is None:
        pytest.skip("没有进行中的赛季")
    goods = await _grant_item(
        db_pool, TEST_QQ, pet_items.SEASON_XP_CARD_10_GOODS_UUID, 4
    )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == "赛季经验卡生效，赛季经验 +10。"

    await _set_daily_base_xp(db_pool, active.id, TEST_QQ, 85)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == ("赛季经验卡生效，赛季经验 +5，已达今日或等级上限。")
    await _set_daily_base_xp(db_pool, active.id, TEST_QQ, 90)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, goods.uuid, 1)
    assert result.message == ("赛季经验卡已使用，当前赛季经验已达今日或等级上限。")
    async with db_pool.acquire() as conn:
        total_xp = await conn.fetchval(
            "SELECT total_xp FROM season_user_progress "
            "WHERE season_id = $1 AND group_id = $2 AND qq_id = $3",
            active.id,
            TEST_GROUP_ID,
            TEST_QQ,
        )
    assert int(total_xp) == 15

    season_id = await _set_progress(db_pool, TEST_QQ_B, _xp_for_level(50) - 5)
    await _set_daily_base_xp(db_pool, season_id, TEST_QQ_B, 0)
    goods_b = await _grant_item(
        db_pool, TEST_QQ_B, pet_items.SEASON_XP_CARD_10_GOODS_UUID, 2
    )
    result = await item_effects.use_item(TEST_QQ_B, TEST_GROUP_ID, goods_b.uuid, 1)
    assert result.message == (
        "赛季经验卡生效，赛季经验 +10。\n" + season.SEASON_ARTIFACT_UNLOCK_NOTICE
    )

    await _set_progress(db_pool, TEST_QQ_C, season.MAX_TOTAL_XP - 3)
    await _set_daily_base_xp(db_pool, season_id, TEST_QQ_C, 0)
    goods_c = await _grant_item(
        db_pool, TEST_QQ_C, pet_items.SEASON_XP_CARD_10_GOODS_UUID, 1
    )
    result = await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, goods_c.uuid, 1)
    assert result.message == ("赛季经验卡生效，赛季经验 +3，已达今日或等级上限。")

    goods_d = await _grant_item(
        db_pool, TEST_QQ_D, pet_items.SEASON_XP_CARD_10_GOODS_UUID, 1
    )

    async def broken_grant(*_args: object, **_kwargs: object) -> None:
        raise season.InvalidXPError

    monkeypatch.setattr(season, "grant_season_xp_tx", broken_grant)
    with pytest.raises(ShopError, match="赛季经验配置异常，请联系管理员。"):
        await item_effects.use_item(TEST_QQ_D, TEST_GROUP_ID, goods_d.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_D, goods_d.uuid) == 1
    assert await _item_ledger(db_pool, TEST_QQ_D, goods_d.uuid) == [
        (1, "TEST_GRANT", 0)
    ]


async def test_experience_fruit_and_blessing_items(
    db_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    fruit = await _grant_item(
        db_pool, TEST_QQ, pet_items.TREE_EXPERIENCE_FRUIT_GOODS_UUID, 15
    )
    await _insert_pet(db_pool, TEST_QQ, "riftblade_ghost", xp=0, active=True)
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, fruit.uuid, 1)
    assert result.message == (f"使用{fruit.name} x1，当前出场宠物经验 +1（1/400）。")
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, fruit.uuid, 5)
    assert result.message == (
        f"批量使用{fruit.name} x5，当前出场宠物一共增加 5 点经验（6/400）。"
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE user_pets SET xp = 398 WHERE group_id = $1 AND qq_id = $2 "
            "AND active = true",
            TEST_GROUP_ID,
            TEST_QQ,
        )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, fruit.uuid, 5)
    assert result.message == (
        f"批量使用{fruit.name} x5，当前出场宠物一共增加 2 点经验，经验已达上限。"
    )
    result = await item_effects.use_item(TEST_QQ, TEST_GROUP_ID, fruit.uuid, 1)
    assert result.message == (
        f"使用{fruit.name} x1，当前出场宠物经验 +0，经验已达上限。"
    )
    fruit_e = await _grant_item(
        db_pool, TEST_QQ_E, pet_items.TREE_EXPERIENCE_FRUIT_GOODS_UUID, 100
    )
    with pytest.raises(ShopError, match="单次使用数量超过限制"):
        await item_effects.use_item(TEST_QQ_E, TEST_GROUP_ID, fruit_e.uuid, 100)
    with pytest.raises(economy.QuantityTooLargeError):
        await item_effects.use_item(TEST_QQ_E, TEST_GROUP_ID, fruit_e.uuid, 1000)
    assert await _bag_quantity(db_pool, TEST_QQ_E, fruit_e.uuid) == 100
    assert await _bag_quantity(db_pool, TEST_QQ, fruit.uuid) == 3
    fruit_b = await _grant_item(
        db_pool, TEST_QQ_B, pet_items.TREE_EXPERIENCE_FRUIT_GOODS_UUID, 1
    )
    with pytest.raises(pet.NoActivePetError):
        await item_effects.use_item(TEST_QQ_B, TEST_GROUP_ID, fruit_b.uuid, 1)
    assert await _bag_quantity(db_pool, TEST_QQ_B, fruit_b.uuid) == 1

    fire = await _grant_item(db_pool, TEST_QQ_C, season.BLESSING_FIRE_GOODS_UUID, 1)
    dust = await _grant_item(db_pool, TEST_QQ_C, season.DUST_BLESSING_GOODS_UUID, 2)
    monkeypatch.setattr(
        pet_items,
        "choose_blessing_pet_type",
        lambda: prog.BLESSING_RIFTBLLADE,
    )
    result = await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, fire.uuid, 1)
    assert result.message == (
        f"{fire.name}生效，获得裂刃祝福：普通攻击基础伤害 +5%。\n当前裂刃祝福：+5%。"
    )
    monkeypatch.setattr(
        pet_items,
        "choose_blessing_pet_type",
        lambda: prog.BLESSING_BULWARK,
    )
    result = await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, dust.uuid, 1)
    assert result.message == (
        f"{dust.name}生效，获得磐守祝福：宠物基础生命 +0.7%。\n当前磐守祝福：+0.7%。"
    )
    result = await item_effects.use_item(TEST_QQ_C, TEST_GROUP_ID, dust.uuid, 1)
    assert result.message == (
        f"{dust.name}生效，获得磐守祝福：宠物基础生命 +0.7%。\n当前磐守祝福：+1.4%。"
    )
    assert await prog.get_blessing_counts(TEST_GROUP_ID, TEST_QQ_C) == {
        "裂刃": 10,
        "咒纹": 0,
        "磐守": 2,
    }
    assert await _bag_quantity(db_pool, TEST_QQ_C, fire.uuid) is None
    assert await _bag_quantity(db_pool, TEST_QQ_C, dust.uuid) is None


def test_new_item_effects_registered() -> None:
    pet_items.register_pet_item_effects()
    expected = {
        pet_items.REBIRTH_STONE_GOODS_UUID: pet_items.use_rebirth_stone,
        pet_items.AWAKENING_STONE_GOODS_UUID: pet_items.use_awakening_stone,
        pet_items.AWAKENING_POWER_GOODS_UUID: pet_items.use_awakening_power,
        pet_items.FORGETTING_POTION_GOODS_UUID: pet_items.use_forgetting_potion,
        pet_items.DOUBLE_XP_CARD_2_GOODS_UUID: pet_items.use_double_xp_card_2,
        pet_items.DOUBLE_XP_CARD_4_GOODS_UUID: pet_items.use_double_xp_card_4,
        pet_items.SEASON_XP_CARD_10_GOODS_UUID: pet_items.use_season_xp_card_10,
        pet_items.SHADOW_SHIFT_GOODS_UUID: pet_items.use_shadow_shift,
        pet_items.EXPERIENCE_EMPTY_CAPSULE_GOODS_UUID: (
            pet_items.use_experience_empty_capsule
        ),
        pet_items.EXPERIENCE_CAPSULE_GOODS_UUID: pet_items.use_experience_capsule,
        season.BLESSING_FIRE_GOODS_UUID: pet_items.use_blessing_fire,
        season.DUST_BLESSING_GOODS_UUID: pet_items.use_dust_blessing,
        pet_items.TREE_EXPERIENCE_FRUIT_GOODS_UUID: pet_items.use_experience_fruit,
    }
    for goods_uuid, handler in expected.items():
        spec = item_effects.find_item_effect(goods_uuid)
        assert spec is not None
        assert spec.handler is handler
        if goods_uuid == pet_items.SHADOW_SHIFT_GOODS_UUID:
            assert spec.use_hint == prog.SHADOW_SHIFT_USE_HINT
            assert spec.max_quantity == 1
            assert spec.supports_batch is False
        elif goods_uuid == pet_items.TREE_EXPERIENCE_FRUIT_GOODS_UUID:
            assert spec.use_hint == ""
            assert spec.max_quantity == pet_items.EXPERIENCE_FRUIT_MAX_QUANTITY == 99
            assert spec.supports_batch is True
        else:
            assert spec.use_hint == ""
            assert spec.max_quantity == 1
            assert spec.supports_batch is False
