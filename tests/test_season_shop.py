from types import SimpleNamespace

from isekai import artifact, season, season_shop


def test_season_exchange_catalog_values() -> None:
    catalog = season_shop.season_exchange_catalog()
    assert len(catalog) == 13
    assert [entry.key for entry in catalog] == [
        "season_xp_card_10",
        "rift_dust",
        "experience_empty_capsule",
        "double_xp_card_2",
        "double_xp_card_4",
        "star_pumpkin",
        "isekai_tree_essence",
        "equipment_chest_c",
        "equipment_chest_b",
        "equipment_chest_a",
        "forgetting_potion",
        "seal_capsule",
        "blessing_fire",
    ]
    assert [(entry.cost_marks, entry.limit) for entry in catalog] == [
        (4, 10),
        (5, 10),
        (10, 3),
        (4, 3),
        (8, 2),
        (3, 5),
        (3, 5),
        (8, 3),
        (16, 2),
        (30, 1),
        (24, 1),
        (30, 1),
        (70, 2),
    ]
    assert catalog[1].reward_quantity == 20
    assert catalog[5].reward_quantity == 3
    assert catalog[12].reward_uuid == season.BLESSING_FIRE_GOODS_UUID


def test_parse_season_exchange_args() -> None:
    assert season_shop.parse_season_exchange_args("") == ("", 1)
    assert season_shop.parse_season_exchange_args("   ") == ("", 1)
    assert season_shop.parse_season_exchange_args("1") == ("1", 1)
    assert season_shop.parse_season_exchange_args("1 5") == ("1", 5)
    assert season_shop.parse_season_exchange_args("祝福火种 3") == ("祝福火种", 3)
    assert season_shop.parse_season_exchange_args("祝福火种 -2") == (
        "祝福火种",
        -2,
    )
    assert season_shop.parse_season_exchange_args("双倍经验卡(2次)") == (
        "双倍经验卡(2次)",
        1,
    )
    assert season_shop.parse_season_exchange_args("祝福火种 abc") == (
        "祝福火种 abc",
        1,
    )
    assert season_shop.parse_season_exchange_args("1 999999999999999999999") == (
        "1 999999999999999999999",
        1,
    )


def test_season_exchange_entry_lookup() -> None:
    catalog = season_shop.season_exchange_catalog()
    assert season_shop.season_exchange_entry_by_target("1") == catalog[0]
    assert season_shop.season_exchange_entry_by_target(" 13 ") == catalog[12]
    assert season_shop.season_exchange_entry_by_target("0") is None
    assert season_shop.season_exchange_entry_by_target("14") is None
    assert season_shop.season_exchange_entry_by_target("-1") is None
    assert season_shop.season_exchange_entry_by_target("") is None
    assert season_shop.season_exchange_entry_by_target("RIFT_DUST") == catalog[1]
    assert season_shop.season_exchange_entry_by_target("断界辉尘") == catalog[1]
    assert season_shop.season_exchange_entry_by_target("断界辉尘 x20") == catalog[1]
    assert (
        season_shop.season_exchange_entry_by_target("season-rift-dust") == (catalog[1])
    )
    assert season_shop.season_exchange_entry_by_target("不存在") is None

    assert season_shop.parse_artifact_affix_slot(" 3 ") == 3
    assert season_shop.parse_artifact_affix_slot("0") is None
    assert season_shop.parse_artifact_affix_slot("-1") is None
    assert season_shop.parse_artifact_affix_slot("abc") is None
    assert season_shop.parse_artifact_affix_slot("") is None


def test_expedition_mark_balance() -> None:
    items = [
        SimpleNamespace(uuid="other", name="别的", quantity=99),
        SimpleNamespace(
            uuid=season.EXPEDITION_MARK_GOODS_UUID,
            name=season.EXPEDITION_MARK_GOODS_NAME,
            quantity=42,
        ),
    ]
    assert season_shop.expedition_mark_balance(items) == 42
    by_name = [SimpleNamespace(uuid="", name="远征印记", quantity=7)]
    assert season_shop.expedition_mark_balance(by_name) == 7
    assert season_shop.expedition_mark_balance([]) == 0


def test_format_season_shop_text() -> None:
    catalog = season_shop.season_exchange_catalog()
    text = season.format_season_shop_text(12, catalog)
    assert "赛季商店" in text
    assert "持有远征印记：12" in text
    assert "1. 赛季经验卡(+10) - 远征印记 x4（赛季限购 10）" in text
    assert "13. 祝福火种 - 远征印记 x70（赛季限购 2）" in text
    assert "发送：赛季兑换 [序号/道具名] ?[数量]" in text


def test_format_season_shop_error_variants() -> None:
    entry = season_shop.season_exchange_catalog()[1]
    assert (
        season_shop.format_season_shop_error(
            season.SeasonUnavailableError(), entry, 1, 5
        )
        == "赛季系统暂不可用"
    )
    assert (
        season_shop.format_season_shop_error(
            season_shop.SeasonLimitError(), entry, 1, 5
        )
        == f"{entry.name} 本赛季已达兑换上限。"
    )
    assert (
        season_shop.format_season_shop_error(season_shop.SeasonLimitError(), None, 1, 0)
        == "该兑换项本赛季已达兑换上限。"
    )


def test_format_season_shop_error_item_shortage() -> None:
    from isekai.economy import GoodsNotFoundError, ItemNotFoundError

    entry = season_shop.season_exchange_catalog()[1]
    assert season_shop.format_season_shop_error(ItemNotFoundError(), entry, 2, 0) == (
        "远征印记不足，兑换 断界辉尘 x20 x2 需要 远征印记 x10。"
    )
    assert (
        season_shop.format_season_shop_error(ItemNotFoundError(), None, 1, 0)
        == "远征印记不足。"
    )
    assert (
        season_shop.format_season_shop_error(GoodsNotFoundError(), entry, 1, 5)
        == "赛季商店配置异常，请联系管理员。"
    )
    assert (
        season_shop.format_season_shop_error(RuntimeError(), entry, 1, 5)
        == "赛季商店暂时无法回应，请稍后再试。"
    )


def test_format_season_exchange_success_and_artifact_errors() -> None:
    entry = season_shop.season_exchange_catalog()[1]
    fallback = season_shop.format_season_exchange_success(entry, 2, None)
    assert "兑换成功：断界辉尘 x40" in fallback
    assert "消耗：远征印记 x10" in fallback
    assert "剩余远征印记：0" in fallback
    assert "本赛季限购：2/10，剩余 8 次" in fallback
    assert "使用道具" not in fallback

    result = season_shop.SeasonExchangeResult(
        cost_goods_name="远征印记",
        cost_quantity=4,
        cost_quantity_after=17,
        reward_goods_name="断界辉尘",
        reward_quantity=20,
        reward_quantity_after=20,
        season_id="season_0",
        entry_key=entry.key,
        limit=10,
        used=1,
        remaining=9,
    )
    text = season_shop.format_season_exchange_success(entry, 1, result)
    assert "兑换成功：断界辉尘 x20" in text
    assert "剩余远征印记：17" in text
    assert "本赛季限购：1/10，剩余 9 次" in text

    blessing_entry = season_shop.season_exchange_catalog()[12]
    blessing_text = season_shop.format_season_exchange_success(blessing_entry, 1, None)
    assert "使用：使用道具 祝福火种" in blessing_text

    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactAlreadySelectedError(), "select"
        )
        == "当前赛季已选择神器。需要更换请发送：切换神器。"
    )
    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactAlreadySelectedError(), "switch"
        )
        == "当前已在使用该神器，无需切换。"
    )
    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactInvalidTypeError(), "select"
        )
        == artifact.format_artifact_selection_prompt()
    )
    assert (
        season_shop.format_season_artifact_error(artifact.ItemNotFoundError(), "switch")
        == "断界辉尘不足，首次解锁该神器需要断界辉尘 x200。"
    )
    assert (
        season_shop.format_season_artifact_error(
            artifact.ItemNotFoundError(), "enhance"
        )
        == "断界辉尘不足，无法强化赛季神器。"
    )
    assert (
        season_shop.format_season_artifact_error(
            artifact.InsufficientGoldError(), "switch"
        )
        == "星尘不足，首次解锁该神器需要10000星尘。"
    )
    assert (
        season_shop.format_season_artifact_error(
            artifact.InsufficientGoldError(), "enhance"
        )
        == "星尘不足，强化神器需要1000星尘。"
    )
    assert (
        season_shop.format_season_artifact_error(
            artifact.InsufficientGoldError(), "breakthrough"
        )
        == "星尘不足，突破神器需要5000星尘。"
    )
    assert (
        season_shop.format_season_artifact_error(season.ArtifactLockedError(), "status")
        == "赛季神器将在赛季等级 Lv50 开放。"
    )
    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactNotSelectedError(), "enhance"
        )
        == "请先发送 赛季神器 选择神器类型。"
    )
    assert (
        season_shop.format_season_artifact_error(season.ArtifactMaxedError(), "enhance")
        == "赛季神器已满级。可发送：突破神器。"
    )
    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactBreakthroughRequiresMaxLevelError(), "breakthrough"
        )
        == "神器达到 Lv30 后才可突破。"
    )
    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactStateChangedError(), "enhance"
        )
        == "神器状态已变化，请重新发送 赛季神器 查看后再试。"
    )
    assert (
        season_shop.format_season_artifact_error(
            season.ArtifactInvalidAffixSlotError(), "reroll"
        )
        == "神器词条序号不存在，请发送 赛季神器 查看。"
    )
    assert (
        season_shop.format_season_artifact_error(RuntimeError(), "unknown")
        == "赛季神器暂时无法回应，请稍后再试。"
    )
