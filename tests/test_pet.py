import random
from dataclasses import replace
from datetime import datetime

import pytest

from isekai import pet
from isekai.economy import INT64_MAX, TZ_SHANGHAI, ShopError

_EXPECTED_PETS = {
    "riftblade_ghost": (
        "C",
        "裂刃",
        "",
        [
            ("雾影", 100, 16, "ghost1.gif"),
            ("夜行", 250, 50, "ghost2.gif"),
            ("断魂", 500, 150, "ghost3.gif"),
            ("幽冥", 850, 320, "ghost4.gif"),
        ],
    ),
    "hexspirit_sheep": (
        "C",
        "咒纹",
        "",
        [
            ("绵眠", 75, 10, "Sheep1.gif"),
            ("低语", 120, 25, "Sheep2.gif"),
            ("月蚀", 350, 70, "Sheep3.gif"),
            ("灾厄", 600, 150, "Sheep4.gif"),
        ],
    ),
    "bulwark_rockgolem": (
        "C",
        "磐守",
        "",
        [
            ("碎岩", 150, 12, "rockgolem1.gif"),
            ("厚岩", 400, 35, "rockgolem2.gif"),
            ("山脊", 800, 100, "rockgolem3.gif"),
            ("峦岳", 1200, 200, "rockgolem4.gif"),
        ],
    ),
    pet.SHIPPUDEN_SASUKE_PET_KEY: (
        "A",
        "咒纹",
        "佐助系列",
        [
            ("疾风传佐助", 80, 14, "shippuden_sasuke_stage12.gif"),
            ("疾风传佐助", 130, 28, "shippuden_sasuke_stage12.gif"),
            ("疾风传佐助", 380, 78, "shippuden_sasuke_stage34.gif"),
            ("疾风传佐助", 640, 160, "shippuden_sasuke_stage34.gif"),
        ],
    ),
    pet.SHIPPUDEN_NARUTO_PET_KEY: (
        "A",
        "磐守",
        "",
        [
            ("疾风传鸣人", 180, 13, "shippuden_naruto_stage12.gif"),
            ("疾风传鸣人", 420, 38, "shippuden_naruto_stage12.gif"),
            ("疾风传鸣人", 850, 120, "shippuden_naruto_stage34.gif"),
            ("疾风传鸣人", 1300, 230, "shippuden_naruto_stage34.gif"),
        ],
    ),
    pet.SHIPPUDEN_OBITO_PET_KEY: (
        "A",
        "裂刃",
        "",
        [
            ("疾风传带土", 110, 18, "shippuden_obito_stage12.gif"),
            ("疾风传带土", 260, 55, "shippuden_obito_stage12.gif"),
            ("疾风传带土", 520, 160, "shippuden_obito_stage34.gif"),
            ("疾风传带土", 880, 330, "shippuden_obito_stage34.gif"),
        ],
    ),
}


def _user_pet(
    key: str,
    *,
    xp: int = 0,
    current_hp: int = 100,
    rarity: str = "C",
    pet_id: int = 1,
) -> pet.UserPet:
    now = datetime(2026, 1, 1, tzinfo=TZ_SHANGHAI)
    return pet.UserPet(
        id=pet_id,
        group_id=100,
        qq_id=10,
        pet_key=key,
        rarity=rarity,
        xp=xp,
        current_hp=current_hp,
        active=True,
        caretaking=False,
        exiled=False,
        exiled_at=None,
        created_at=now,
        updated_at=now,
    )


class _FakeRng:
    def __init__(self, rolls: list[int]) -> None:
        self._rolls = iter(rolls)
        self.stops: list[int] = []
        self._random = random.Random(0)

    def randrange(self, stop: int) -> int:
        self.stops.append(stop)
        return next(self._rolls)


def test_pet_definitions_match_legacy_stats() -> None:
    definitions = pet.pet_definitions()
    assert [definition.key for definition in definitions] == list(_EXPECTED_PETS)
    for definition in definitions:
        rarity, pet_type, series, stages = _EXPECTED_PETS[definition.key]
        assert definition.rarity == rarity
        assert definition.pet_type == pet_type
        assert definition.series == series
        assert len(definition.stages) == pet.STAGE_COUNT
        assert [
            (
                stage.name,
                stage.base_hp,
                stage.base_attack,
                stage.image,
            )
            for stage in definition.stages
        ] == stages
        assert pet.definition_for_key(definition.key) == definition


def test_gm_test_pet_definition() -> None:
    assert pet.GM_TEST_PET_KEY not in [d.key for d in pet.pet_definitions()]
    assert pet.definition_for_key(pet.GM_TEST_PET_KEY) is None
    view = pet.view_from_pet(
        _user_pet(pet.GM_TEST_PET_KEY, current_hp=10000, rarity="")
    )
    assert view.definition.key == pet.GM_TEST_PET_KEY
    assert view.definition.rarity == "S"
    assert view.pet.rarity == "S"
    assert view.stage.name == "GM测试宠物"
    assert view.stage.base_hp == 10000
    assert view.stage.base_attack == 50000
    assert view.stage.image == "ghost1.gif"
    assert len(view.definition.stages) == pet.STAGE_COUNT


def test_all_pet_assets_exist() -> None:
    for definition in pet.pet_definitions():
        for stage in definition.stages:
            assert (pet.PET_IMAGE_DIR / stage.image).is_file(), stage.image
            for skill in stage.skills:
                assert (pet.PET_IMAGE_DIR / skill.image).is_file(), skill.image
    assert (pet.PET_IMAGE_DIR / pet.DEFEATED_IMAGE_NAME).is_file()


def test_xp_stage_thresholds_and_clamp() -> None:
    cases = [
        (-1, 0, 0),
        (0, 0, 0),
        (49, 49, 0),
        (50, 50, 1),
        (199, 199, 1),
        (200, 200, 2),
        (399, 399, 2),
        (400, 400, 3),
        (999, 400, 3),
    ]
    for raw, clamped, stage_index in cases:
        assert pet.clamp_xp(raw) == clamped
        assert pet.stage_index_for_xp(raw) == stage_index

    ghost = pet.definition_for_key("riftblade_ghost")
    assert ghost is not None
    for xp, name in ((0, "雾影"), (50, "夜行"), (200, "断魂"), (400, "幽冥")):
        stage, index = pet.stage_for_xp(ghost, xp)
        assert stage.name == name
        assert index == pet.stage_index_for_xp(xp)
    assert [pet.stage_xp_cap(index) for index in range(4)] == [50, 200, 400, 400]


def test_stage_for_xp_rejects_invalid_definition() -> None:
    ghost = pet.definition_for_key("riftblade_ghost")
    assert ghost is not None
    bad = replace(ghost, stages=ghost.stages[:3])
    with pytest.raises(pet.InvalidDefinitionError):
        pet.stage_for_xp(bad, 0)
    assert pet.available_skill(bad, "断魂击", 2) is None
    assert pet.has_future_skill(bad, "断魂击", 0) is False
    assert pet.available_skills(bad, 2) == []


def test_skill_commands_and_definitions() -> None:
    commands = pet.skill_commands()
    assert commands == sorted(commands)
    assert set(commands) == {
        "断魂击",
        "低语诅咒",
        "投石",
        "千鸟",
        "多重影分身",
        "螺旋丸",
        "豪火球之术",
    }
    definitions = pet.skill_definitions()
    assert [skill.command for skill in definitions] == commands
    by_command = {skill.command: skill for skill in definitions}

    assert by_command["断魂击"].fixed_damage == 250
    assert by_command["断魂击"].cooldown == 17
    assert by_command["断魂击"].image == "ghost_jn1.gif"
    assert by_command["断魂击"].description == "造成伤害"

    assert by_command["低语诅咒"].fixed_damage == 100
    assert by_command["低语诅咒"].cooldown == 7
    assert by_command["低语诅咒"].image == "Sheep_jn1.gif"
    assert by_command["低语诅咒"].description == "造成伤害"

    assert by_command["投石"].fixed_damage == 150
    assert by_command["投石"].cooldown == 12
    assert by_command["投石"].effect_key == "rockgolem_rock_throw"
    assert "眩晕3秒" in by_command["投石"].description

    assert by_command["千鸟"].fixed_damage == 120
    assert by_command["千鸟"].cooldown == 7
    assert by_command["千鸟"].image == "shippuden_sasuke_chidori_stage2.png"
    assert by_command["千鸟"].effect_key == "sasuke_chidori"
    assert by_command["千鸟"].description == "造成伤害；感电期间造成额外伤害。"

    clone = by_command["多重影分身"]
    assert clone.fixed_damage == 0
    assert clone.cooldown == 20
    assert clone.image == "shippuden_naruto_shadow_clone.png"
    assert clone.effect_key == "naruto_shadow_clone"
    assert "消耗最大生命值10%" in clone.description
    assert "最多抵挡2次" in clone.description

    rasengan = by_command["螺旋丸"]
    assert rasengan.fixed_damage == 130
    assert rasengan.cooldown == 12
    assert rasengan.max_hp_damage_percent == 5
    assert rasengan.shield_break_layers == 2
    assert rasengan.image == "shippuden_naruto_rasengan.gif"
    assert rasengan.effect_key == "naruto_rasengan"
    assert "破除2层护盾" in rasengan.description

    fireball = by_command["豪火球之术"]
    assert fireball.fixed_damage == 200
    assert fireball.cooldown == 25
    assert fireball.shield_break_layers == 2
    assert fireball.image == "shippuden_obito_fireball.gif"
    assert fireball.effect_key == "obito_fireball"
    assert "每4秒造成1次灼烧" in fireball.description


def test_available_skill_and_skills_follow_stage() -> None:
    ghost = pet.definition_for_key("riftblade_ghost")
    sheep = pet.definition_for_key("hexspirit_sheep")
    naruto = pet.definition_for_key("riftblade_ghost")
    assert ghost is not None
    assert sheep is not None
    assert naruto is not None

    assert pet.available_skill(ghost, "断魂击", 0) is None
    assert pet.has_future_skill(ghost, "断魂击", 0) is True
    assert pet.has_future_skill(ghost, "断魂击", 1) is True
    assert pet.available_skill(ghost, "断魂击", 2) is not None
    assert pet.available_skill(ghost, "断魂击", 2).fixed_damage == 250  # type: ignore[union-attr]
    assert pet.available_skill(ghost, "断魂击", 3).fixed_damage == 360  # type: ignore[union-attr]
    assert pet.has_future_skill(ghost, "断魂击", 2) is True
    assert pet.has_future_skill(ghost, "断魂击", 3) is False
    assert [s.command for s in pet.available_skills(ghost, 0)] == []
    assert [s.command for s in pet.available_skills(ghost, 2)] == ["断魂击"]

    assert pet.available_skill(sheep, "低语诅咒", 0) is None
    assert pet.has_future_skill(sheep, "低语诅咒", 0) is True
    assert pet.available_skill(sheep, "低语诅咒", 1).fixed_damage == 100  # type: ignore[union-attr]
    assert pet.available_skill(sheep, "低语诅咒", 3).fixed_damage == 600  # type: ignore[union-attr]

    naruto_def = pet.definition_for_key(pet.SHIPPUDEN_NARUTO_PET_KEY)
    assert naruto_def is not None
    assert pet.available_skills(naruto_def, 1) == [
        pet.available_skill(naruto_def, "多重影分身", 1)
    ]
    stage2_skills = pet.available_skills(naruto_def, 2)
    assert [s.command for s in stage2_skills] == ["螺旋丸", "多重影分身"]
    assert stage2_skills[0].fixed_damage == 130
    assert pet.available_skill(naruto_def, "螺旋丸", 3).fixed_damage == 280  # type: ignore[union-attr]

    assert pet.available_skill(ghost, "千鸟", 3) is None
    assert pet.has_future_skill(ghost, "千鸟", 3) is False
    assert pet.available_skills(ghost, -1) == []
    assert pet.available_skill(ghost, "断魂击", -1) is None


def test_available_skill_respects_unlock_stage() -> None:
    locked = pet.SkillDefinition(
        command="测试技能",
        description="说明",
        image="",
        fixed_damage=10,
        unlock_stage=3,
    )
    definition = pet.PetDefinition(
        key="test_unlock",
        name="测试",
        rarity="C",
        pet_type="裂刃",
        stages=(
            pet.StageDefinition("一", 10, 1, "", (locked,)),
            pet.StageDefinition("二", 10, 1, ""),
            pet.StageDefinition("三", 10, 1, ""),
            pet.StageDefinition("四", 10, 1, ""),
        ),
    )
    assert pet.available_skill(definition, "测试技能", 1) is None
    assert pet.has_future_skill(definition, "测试技能", 1) is True
    assert pet.available_skill(definition, "测试技能", 2) == locked
    assert pet.has_future_skill(definition, "测试技能", 2) is False
    assert pet.available_skills(definition, 1) == []
    assert pet.available_skills(definition, 2) == [locked]


def test_awakening_names() -> None:
    assert pet.awakening_name_for_pet("hexspirit_sheep") == "灾厄降临"
    assert pet.awakening_name_for_pet("riftblade_ghost") == "幽冥爆斩"
    assert pet.awakening_name_for_pet("bulwark_rockgolem") == "钢岩束缚"
    assert pet.awakening_name_for_pet(pet.SHIPPUDEN_SASUKE_PET_KEY) == "麒麟"
    assert pet.awakening_name_for_pet(pet.SHIPPUDEN_NARUTO_PET_KEY) == "螺旋丸手里剑"
    assert pet.awakening_name_for_pet(pet.SHIPPUDEN_OBITO_PET_KEY) == "神威"
    assert pet.awakening_name_for_pet("unknown") == ""
    assert pet.awakening_name_for_pet("  神威  ") == ""


def test_random_summon_uses_registered_c_pets() -> None:
    keys = {definition.key for definition in pet.pet_definitions()}
    for seed in range(20):
        definition = pet.random_summon_definition(random.Random(seed))
        assert definition.rarity == "C"
        assert definition.key in {
            "riftblade_ghost",
            "hexspirit_sheep",
            "bulwark_rockgolem",
        }
        assert definition.key in keys


def test_random_summon_weights_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ghost = pet.definition_for_key("riftblade_ghost")
    assert ghost is not None
    b_def = replace(ghost, key="test_b", rarity="B", name="测试B")
    monkeypatch.setattr(pet, "_PET_DEFINITIONS", (ghost, b_def))

    rng_c = _FakeRng([79, 0])
    assert pet.random_summon_definition(rng_c) == ghost  # type: ignore[arg-type]
    assert rng_c.stops == [100, 1]

    rng_b = _FakeRng([80, 0])
    assert pet.random_summon_definition(rng_b) == b_def  # type: ignore[arg-type]
    assert rng_b.stops == [100, 1]

    monkeypatch.setattr(pet, "_PET_DEFINITIONS", ())
    with pytest.raises(pet.NoSummonablePetError):
        pet.random_summon_definition(_FakeRng([]))  # type: ignore[arg-type]


def test_view_from_pet_errors_and_rarity_fallback() -> None:
    view = pet.view_from_pet(_user_pet("riftblade_ghost", rarity=""))
    assert view.pet.rarity == "C"
    assert view.stage_index == 0
    with pytest.raises(pet.DefinitionNotFoundError):
        pet.view_from_pet(_user_pet("missing-pet", rarity="C"))


def test_active_pet_image_bytes() -> None:
    ghost = pet.definition_for_key("riftblade_ghost")
    assert ghost is not None
    view = pet.view_from_pet(_user_pet("riftblade_ghost", current_hp=80))
    assert (
        pet.active_pet_image_bytes(view)
        == (pet.PET_IMAGE_DIR / "ghost1.gif").read_bytes()
    )

    defeated = pet.view_from_pet(_user_pet("riftblade_ghost", current_hp=0))
    assert (
        pet.active_pet_image_bytes(defeated)
        == (pet.PET_IMAGE_DIR / pet.DEFEATED_IMAGE_NAME).read_bytes()
    )

    missing = replace(view, stage=replace(view.stage, image="missing.gif"))
    assert pet.active_pet_image_bytes(missing) is None
    blank = replace(view, stage=replace(view.stage, image="  "))
    assert pet.active_pet_image_bytes(blank) is None


def test_format_active_pet_basic_and_defeated() -> None:
    stage1 = pet.view_from_pet(
        _user_pet("riftblade_ghost", xp=0, current_hp=80, rarity="C")
    )
    assert pet.format_active_pet(stage1) == (
        "当前出场宠物：雾影\n类型：裂刃\n稀有度：C\n经验值：0/50\n生命：80/100"
    )

    stage3 = pet.view_from_pet(
        _user_pet("riftblade_ghost", xp=250, current_hp=300, rarity="C")
    )
    assert pet.format_active_pet(stage3) == (
        "当前出场宠物：断魂\n"
        "类型：裂刃\n"
        "稀有度：C\n"
        "经验值：250/400\n"
        "生命：300/500\n"
        "\n"
        "技能：\n"
        "1. 断魂击"
    )

    defeated = pet.view_from_pet(
        _user_pet("riftblade_ghost", xp=250, current_hp=0, rarity="C")
    )
    assert pet.format_active_pet(
        defeated,
        max_hp=777,
        same_source_labels=("[武器]同源之力", "[护甲]同源之力"),
        defeated_hint=" 自定义提示 ",
    ) == (
        "当前出场宠物：断魂\n"
        "类型：裂刃\n"
        "稀有度：C\n"
        "经验值：250/400\n"
        "生命：0/777\n"
        "自定义提示\n"
        "[武器]同源之力 [护甲]同源之力\n"
        "\n"
        "技能：\n"
        "1. 断魂击"
    )
    default_hint = pet.format_active_pet(
        pet.view_from_pet(_user_pet("riftblade_ghost", current_hp=0))
    )
    assert pet.PET_DEFEATED_OUT_OF_BATTLE_HINT in default_hint
    no_hint = pet.format_active_pet(
        pet.view_from_pet(_user_pet("riftblade_ghost", current_hp=0)),
        defeated_hint="  ",
    )
    assert pet.PET_DEFEATED_OUT_OF_BATTLE_HINT not in no_hint


def test_format_my_seals_and_exile_land() -> None:
    assert pet.format_my_seals([], 3) == ("封印中没有宠物。\n当前封印位：0/3。")
    sealed = [
        pet.view_from_pet(_user_pet("riftblade_ghost", current_hp=80)),
        pet.view_from_pet(
            _user_pet("hexspirit_sheep", xp=60, current_hp=120, pet_id=2)
        ),
    ]
    assert pet.format_my_seals(sealed, 4) == (
        "我的封印：\n"
        "1. 雾影 80/100\n"
        "2. 低语 120/120\n"
        "\n"
        "当前封印位：2/4。\n"
        "发送 召唤宠物 [序号] 让封印宠物出场。"
    )

    assert pet.format_exile_land([]) == "放逐之地暂时没有宠物。"
    exiled = [
        pet.view_from_pet(_user_pet("riftblade_ghost", xp=399, current_hp=50)),
        pet.view_from_pet(
            _user_pet(
                pet.SHIPPUDEN_NARUTO_PET_KEY,
                xp=999,
                current_hp=900,
                rarity="A",
                pet_id=2,
            )
        ),
    ]
    assert pet.format_exile_land(exiled) == (
        "放逐之地：\n"
        "1. 断魂 经验399 生命50/500\n"
        "2. 疾风传鸣人 经验400 生命900/1300\n"
        "\n"
        "发送 收养宠物 [序号] 收养。"
    )


def test_parse_seal_index() -> None:
    assert pet.parse_seal_index("2") == 2
    assert pet.parse_seal_index("  +3 extra") == 3
    assert pet.parse_seal_index(str(INT64_MAX)) == INT64_MAX
    for text in (
        "",
        "   ",
        "0",
        "-1",
        "1.5",
        "abc",
        "１２",  # noqa: RUF001
        str(INT64_MAX + 1),
    ):
        assert pet.parse_seal_index(text) == 0


def test_pet_error_messages_and_inheritance() -> None:
    cases: list[tuple[pet.PetError, str]] = [
        (pet.PetUnavailableError(), "宠物系统暂不可用"),
        (pet.InvalidDefinitionError(), "宠物配置异常，请联系管理员。"),
        (pet.DefinitionNotFoundError(), "宠物配置异常，请联系管理员。"),
        (pet.NoSummonablePetError(), "当前没有可召唤宠物。"),
        (pet.ActivePetExistsError(), "当前有出场的宠物，请先封印。"),
        (pet.PetSealFullError(), "封印位已满，可以使用封印胶囊增加封印位。"),
        (pet.NoActivePetError(), "当前没有出场宠物。"),
        (pet.InvalidSealIndexError(), "没有这个封印序号。"),
        (pet.PetNotFoundError(), "没有这个封印序号。"),
        (pet.InvalidExileIndexError(), "没有这个放逐之地序号。"),
        (pet.SkillLockedError(), "你现在无法使出该技能。"),
        (pet.SkillNotFoundError(), "当前出场的宠物不会该技能。"),
        (pet.InvalidSealDeltaError(), pet.DEFAULT_ERROR_TEXT),
    ]
    for error, message in cases:
        assert isinstance(error, ShopError)
        assert str(error) == message
        assert pet.reply_pet_error(error) == message
    assert pet.reply_pet_error(RuntimeError("boom")) == pet.DEFAULT_ERROR_TEXT
    assert str(pet.PetError()) == pet.DEFAULT_ERROR_TEXT
    assert str(pet.PetError("自定义")) == "自定义"
