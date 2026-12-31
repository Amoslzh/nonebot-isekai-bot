from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from isekai import pet
from isekai.render import load_font, png_bytes, wrap_text

if TYPE_CHECKING:
    from PIL import ImageFont

CODEX_WIDTH = 980
TEXT_X = 54
TEXT_MAX_WIDTH = CODEX_WIDTH - TEXT_X * 2
PET_CODEX_PAGE_SIZE = 4
PET_CODEX_BODY_LINE_HEIGHT = 28
AWAKENING_CODEX_BODY_LINE_HEIGHT = 26
MIN_HEIGHT = 360

BACKGROUND = (18, 24, 38)
TITLE_COLOR = (248, 250, 252)
NAME_COLOR = (147, 197, 253)
BODY_COLOR = (226, 232, 240)
MUTED_COLOR = (148, 163, 184)
DIVIDER_COLOR = (51, 65, 85)


@dataclass(frozen=True, slots=True)
class PetCatalogEntry:
    key: str
    name: str
    pet_type: str
    rarity: str
    skill_names: tuple[str, ...]
    awakening_name: str


@dataclass(frozen=True, slots=True)
class CodexEntry:
    command: str
    description: str


def build_pet_catalog_entries() -> list[PetCatalogEntry]:
    entries: list[PetCatalogEntry] = []
    for definition in pet.pet_definitions():
        name = definition.name.strip()
        if definition.stages and definition.stages[0].name.strip():
            name = definition.stages[0].name.strip()
        seen: set[str] = set()
        skill_names: list[str] = []
        for stage in definition.stages:
            for skill in stage.skills:
                command = skill.command.strip()
                if not command or command in seen:
                    continue
                seen.add(command)
                skill_names.append(command)
        entries.append(
            PetCatalogEntry(
                key=definition.key,
                name=name,
                pet_type=definition.pet_type,
                rarity=definition.rarity,
                skill_names=tuple(skill_names),
                awakening_name=pet.awakening_name_for_pet(definition.key).strip(),
            )
        )
    return entries


def paginate_pet_catalog_entries(
    entries: list[PetCatalogEntry], requested_page: int
) -> tuple[list[PetCatalogEntry], int, int]:
    total_pages = max(
        1, (len(entries) + PET_CODEX_PAGE_SIZE - 1) // PET_CODEX_PAGE_SIZE
    )
    page = min(max(1, requested_page), total_pages)
    start = (page - 1) * PET_CODEX_PAGE_SIZE
    return entries[start : start + PET_CODEX_PAGE_SIZE], page, total_pages


def format_pet_codex_skills(skill_names: tuple[str, ...]) -> str:
    if not skill_names:
        return "无"
    return "、".join(skill_names)


def format_pet_codex_awakening(name: str) -> str:
    cleaned = name.strip()
    return cleaned or "无"


def pet_codex_page_hint(page: int, total_pages: int) -> str:
    hints: list[str] = []
    if page > 1:
        hints.append(f"宠物图鉴{page - 1} 查看上一页")
    if page < total_pages:
        hints.append(f"宠物图鉴{page + 1} 查看下一页")
    if not hints:
        return ""
    return "发送：" + "    ".join(hints)


def _wrap_codex_text(
    text: str, font: ImageFont.FreeTypeFont, max_width: int
) -> list[str]:
    stripped = text.strip()
    if not stripped:
        return [""]
    lines: list[str] = []
    for raw_paragraph in stripped.split("\n"):
        paragraph = raw_paragraph.strip()
        if not paragraph:
            lines.append("")
            continue
        lines.extend(wrap_text(paragraph, font, max_width))
    return lines or [""]


def render_pet_codex_page(requested_page: int = 1) -> bytes:
    entries = build_pet_catalog_entries()
    page_entries, page, total_pages = paginate_pet_catalog_entries(
        entries, requested_page
    )
    title_font = load_font(30)
    section_font = load_font(21)
    body_font = load_font(18)

    skill_lines: list[list[str]] = []
    height_y = 142.0
    for entry in page_entries:
        lines = _wrap_codex_text(
            "普通技能：" + format_pet_codex_skills(entry.skill_names),
            body_font,
            TEXT_MAX_WIDTH,
        )
        skill_lines.append(lines)
        height_y += (
            34
            + 32
            + len(lines) * PET_CODEX_BODY_LINE_HEIGHT
            + PET_CODEX_BODY_LINE_HEIGHT
            + 36
        )
    height = max(MIN_HEIGHT, int(height_y + 76))

    image = Image.new("RGB", (CODEX_WIDTH, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((TEXT_X, 58), "宠物图鉴", font=title_font, fill=TITLE_COLOR, anchor="ls")
    draw.text(
        (TEXT_X, 92),
        f"全部已注册宠物 | 第 {page}/{total_pages} 页 | 共 {len(entries)} 只",
        font=body_font,
        fill=MUTED_COLOR,
        anchor="ls",
    )

    y = 142.0
    start_index = (page - 1) * PET_CODEX_PAGE_SIZE
    for index, entry in enumerate(page_entries):
        draw.text(
            (TEXT_X, y),
            f"{start_index + index + 1}. {entry.name}",
            font=section_font,
            fill=NAME_COLOR,
            anchor="ls",
        )
        y += 34
        draw.text(
            (TEXT_X, y),
            f"类型：{entry.pet_type}    稀有度：{entry.rarity}",
            font=body_font,
            fill=MUTED_COLOR,
            anchor="ls",
        )
        y += 32
        for line in skill_lines[index]:
            draw.text((TEXT_X, y), line, font=body_font, fill=BODY_COLOR, anchor="ls")
            y += PET_CODEX_BODY_LINE_HEIGHT
        draw.text(
            (TEXT_X, y),
            "觉醒技能：" + format_pet_codex_awakening(entry.awakening_name),
            font=body_font,
            fill=BODY_COLOR,
            anchor="ls",
        )
        y += PET_CODEX_BODY_LINE_HEIGHT + 18
        if index < len(page_entries) - 1:
            draw.line(
                [(TEXT_X, y), (CODEX_WIDTH - TEXT_X, y)],
                fill=DIVIDER_COLOR,
                width=1,
            )
            y += 18

    footer = pet_codex_page_hint(page, total_pages)
    if footer:
        draw.text(
            (TEXT_X, height - 42),
            footer,
            font=body_font,
            fill=MUTED_COLOR,
            anchor="ls",
        )
    return png_bytes(image)


def build_skill_codex_entries() -> list[CodexEntry]:
    return [
        CodexEntry(command=skill.command, description=skill.description)
        for skill in pet.skill_definitions()
    ]


def build_awakening_codex_entries() -> list[CodexEntry]:
    from isekai import pet_progression

    return [
        CodexEntry(command=entry.command, description=entry.description)
        for entry in pet_progression.awakening_definitions()
    ]


def _render_codex_entries(
    title: str, subtitle: str, entries: list[CodexEntry]
) -> bytes:
    title_font = load_font(30)
    section_font = load_font(21)
    body_font = load_font(18)

    description_lines: list[list[str]] = []
    height_y = 142.0
    for entry in entries:
        lines = _wrap_codex_text(entry.description, body_font, TEXT_MAX_WIDTH)
        description_lines.append(lines)
        height_y += 34 + len(lines) * AWAKENING_CODEX_BODY_LINE_HEIGHT + 34
    height = max(MIN_HEIGHT, int(height_y + 24))

    image = Image.new("RGB", (CODEX_WIDTH, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((TEXT_X, 58), title, font=title_font, fill=TITLE_COLOR, anchor="ls")
    draw.text(
        (TEXT_X, 92),
        subtitle,
        font=body_font,
        fill=MUTED_COLOR,
        anchor="ls",
    )

    y = 142.0
    for index, entry in enumerate(entries):
        draw.text(
            (TEXT_X, y),
            entry.command,
            font=section_font,
            fill=NAME_COLOR,
            anchor="ls",
        )
        y += 34
        for line in description_lines[index]:
            draw.text((TEXT_X, y), line, font=body_font, fill=BODY_COLOR, anchor="ls")
            y += AWAKENING_CODEX_BODY_LINE_HEIGHT
        y += 34
    return png_bytes(image)


def render_skill_codex() -> bytes:
    return _render_codex_entries(
        "技能图鉴",
        "已注册宠物普通技能",
        build_skill_codex_entries(),
    )


def render_awakening_codex() -> bytes:
    return _render_codex_entries(
        "觉醒图鉴",
        "已注册宠物觉醒技",
        build_awakening_codex_entries(),
    )
