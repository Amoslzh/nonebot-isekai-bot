import io

from PIL import Image

from isekai import pet, pet_codex


def test_pet_catalog_entries_and_formatting() -> None:
    entries = pet_codex.build_pet_catalog_entries()
    assert [
        (
            entry.key,
            entry.name,
            entry.pet_type,
            entry.rarity,
            entry.skill_names,
            entry.awakening_name,
        )
        for entry in entries
    ] == [
        (
            "riftblade_ghost",
            "雾影",
            "裂刃",
            "C",
            ("断魂击",),
            "幽冥爆斩",
        ),
        (
            "hexspirit_sheep",
            "绵眠",
            "咒纹",
            "C",
            ("低语诅咒",),
            "灾厄降临",
        ),
        (
            "bulwark_rockgolem",
            "碎岩",
            "磐守",
            "C",
            ("投石",),
            "钢岩束缚",
        ),
        (
            pet.SHIPPUDEN_SASUKE_PET_KEY,
            "疾风传佐助",
            "咒纹",
            "A",
            ("千鸟",),
            "麒麟",
        ),
        (
            pet.SHIPPUDEN_NARUTO_PET_KEY,
            "疾风传鸣人",
            "磐守",
            "A",
            ("多重影分身", "螺旋丸"),
            "螺旋丸手里剑",
        ),
        (
            pet.SHIPPUDEN_OBITO_PET_KEY,
            "疾风传带土",
            "裂刃",
            "A",
            ("豪火球之术",),
            "神威",
        ),
    ]
    assert pet_codex.format_pet_codex_skills(()) == "无"
    assert pet_codex.format_pet_codex_skills(("千鸟", "豪火球之术")) == (
        "千鸟、豪火球之术"
    )
    assert pet_codex.format_pet_codex_awakening("  麒麟  ") == "麒麟"
    assert pet_codex.format_pet_codex_awakening("   ") == "无"


def test_paginate_pet_catalog_entries() -> None:
    entries = pet_codex.build_pet_catalog_entries()
    page_entries, page, total_pages = pet_codex.paginate_pet_catalog_entries(entries, 1)
    assert page == 1
    assert total_pages == 2
    assert [entry.key for entry in page_entries] == [
        "riftblade_ghost",
        "hexspirit_sheep",
        "bulwark_rockgolem",
        pet.SHIPPUDEN_SASUKE_PET_KEY,
    ]

    page_entries, page, total_pages = pet_codex.paginate_pet_catalog_entries(entries, 2)
    assert page == 2
    assert total_pages == 2
    assert [entry.key for entry in page_entries] == [
        pet.SHIPPUDEN_NARUTO_PET_KEY,
        pet.SHIPPUDEN_OBITO_PET_KEY,
    ]

    for requested, expected_page in ((-5, 1), (0, 1), (99, 2)):
        _, page, total_pages = pet_codex.paginate_pet_catalog_entries(
            entries, requested
        )
        assert page == expected_page
        assert total_pages == 2

    empty_entries, page, total_pages = pet_codex.paginate_pet_catalog_entries([], 99)
    assert empty_entries == []
    assert page == 1
    assert total_pages == 1
    nine = entries + entries[:3]
    nine_entries, page, total_pages = pet_codex.paginate_pet_catalog_entries(nine, 3)
    assert len(nine_entries) == 1
    assert page == 3
    assert total_pages == 3


def test_pet_codex_page_hint() -> None:
    assert pet_codex.pet_codex_page_hint(1, 1) == ""
    assert pet_codex.pet_codex_page_hint(1, 2) == "发送：宠物图鉴2 查看下一页"
    assert pet_codex.pet_codex_page_hint(2, 2) == "发送：宠物图鉴1 查看上一页"
    assert pet_codex.pet_codex_page_hint(2, 3) == (
        "发送：宠物图鉴1 查看上一页    宠物图鉴3 查看下一页"
    )


def _png_size(data: bytes) -> tuple[int, int]:
    image = Image.open(io.BytesIO(data))
    assert image.format == "PNG"
    assert image.mode == "RGB"
    assert image.getpixel((0, 0)) == pet_codex.BACKGROUND
    return image.size


def test_render_pet_codex_pages() -> None:
    page1 = pet_codex.render_pet_codex_page()
    page1_explicit = pet_codex.render_pet_codex_page(1)
    assert _png_size(page1) == (980, 850)
    assert _png_size(page1_explicit) == (980, 850)

    page2 = pet_codex.render_pet_codex_page(2)
    assert _png_size(page2) == (980, 534)
    assert _png_size(pet_codex.render_pet_codex_page(99)) == (980, 534)
    assert _png_size(pet_codex.render_pet_codex_page(0)) == (980, 850)
    assert page1 != page2


def test_skill_codex_entries_and_render() -> None:
    entries = pet_codex.build_skill_codex_entries()
    assert [entry.command for entry in entries] == [
        "低语诅咒",
        "千鸟",
        "多重影分身",
        "投石",
        "断魂击",
        "螺旋丸",
        "豪火球之术",
    ]
    assert all(entry.description for entry in entries)
    data = pet_codex.render_skill_codex()
    width, height = _png_size(data)
    assert width == pet_codex.CODEX_WIDTH
    assert height >= pet_codex.MIN_HEIGHT
