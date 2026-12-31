import asyncio
import base64
import random
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from html import escape
from io import BytesIO

import asyncpg
import httpx
from nonebot import on_command
from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message, MessageSegment
from nonebot.log import logger
from nonebot.plugin import PluginMetadata
from PIL import Image

from isekai.economy import TZ_SHANGHAI
from isekai.render import ASSETS_DIR, render_html_image
from isekai.season import (
    SEASON_SIGNIN_BASE_XP,
    SEASON_SIGNIN_TASK_KEY,
    ActiveSeason,
    SeasonXPGrantResult,
    format_season_xp_text,
    get_active_season,
    grant_season_xp,
)
from isekai.signin import (
    SIGNIN_REWARD_GOLD,
    SigninError,
    format_newbie_gift_text,
    format_signin_post_text,
    format_signin_text,
    list_week_signin_dates,
    sign_in,
)

__plugin_meta__ = PluginMetadata(
    name="签到",
    description="每日签到领取星尘、赛季经验与新手大礼包",
    usage="签到",
)

signin_matcher = on_command("签到")

_TEMPLATE_PATH = ASSETS_DIR / "modules" / "basic" / "signin-card.html"
_BG_DIR = ASSETS_DIR / "modules" / "basic" / "images"
_FONT_DIR = ASSETS_DIR / "fonts"
_AVATAR_CACHE_TTL = 600.0
_AVATAR_CACHE_MAX = 512
_avatar_cache: dict[int, tuple[float, str]] = {}
_AVATAR_PLACEHOLDER_SVG = (
    '<svg width="64" height="64" viewBox="0 0 64 64" fill="none" aria-hidden="true">'
    '<circle cx="32" cy="24" r="12" fill="rgba(190, 224, 255, 0.78)" />'
    '<path d="M10 58C10 45.85 19.85 36 32 36C44.15 36 54 45.85 54 58" '
    'fill="rgba(190, 224, 255, 0.78)" />'
    "</svg>"
)
_WEEKDAY_LABELS = ("一", "二", "三", "四", "五", "六", "日")
SIGNIN_BACKGROUNDS = (
    "signin-bg-1.jpg",
    "signin-bg-2.jpg",
    "signin-bg-3.jpg",
)


@dataclass(frozen=True, slots=True)
class SigninCardData:
    nickname: str
    gold: int
    signin_days: int
    already_signed: bool = False
    reward_gold: int = SIGNIN_REWARD_GOLD
    season_name: str = "异世界"
    season_xp_awarded: int = 0
    week_signed: frozenset[int] = frozenset()
    avatar_data_uri: str | None = None
    power_text: str = "--"


def pick_signin_background() -> str:
    return random.choice(SIGNIN_BACKGROUNDS)


@lru_cache(maxsize=1)
def _font_data_uris() -> tuple[str, str]:
    regular = base64.b64encode(
        (_FONT_DIR / "NotoSansSC-Signin-Regular.woff2").read_bytes()
    ).decode("ascii")
    bold = base64.b64encode(
        (_FONT_DIR / "NotoSansSC-Signin-Bold.woff2").read_bytes()
    ).decode("ascii")
    return f"data:font/woff2;base64,{regular}", f"data:font/woff2;base64,{bold}"


@lru_cache(maxsize=4)
def _bg_data_uri(filename: str) -> str:
    encoded = base64.b64encode((_BG_DIR / filename).read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


@lru_cache(maxsize=1)
def _template() -> str:
    return _TEMPLATE_PATH.read_text(encoding="utf-8")


def _week_dots_html(week_signed: frozenset[int], today_weekday: int) -> str:
    dots = []
    for index, label in enumerate(_WEEKDAY_LABELS):
        cls = "day-dot"
        if index == today_weekday:
            cls += " today"
        elif index in week_signed:
            cls += " done"
        dots.append(f'<div class="{cls}">{label}</div>')
    return "".join(dots)


def _signin_title_html(data: SigninCardData) -> str:
    if data.already_signed:
        return f'今日已经签到过啦，当前星尘 <span class="reward">{data.gold:,}</span>'
    return (
        f'欢迎回到异世界，今日奖励 <span class="reward">星尘 +{data.reward_gold}</span>'
    )


def _signin_message_text(data: SigninCardData) -> str:
    if data.already_signed:
        return f"已签到 {data.signin_days} 天 · 明天再来领取签到奖励吧"
    parts: list[str] = []
    if data.season_xp_awarded > 0:
        parts.append(f"赛季经验 +{data.season_xp_awarded}")
    parts.append(f"当前星尘余额 {data.gold:,}")
    return " · ".join(parts)


def build_signin_html(
    data: SigninCardData,
    *,
    now: datetime,
    background: str = SIGNIN_BACKGROUNDS[0],
) -> str:
    if data.avatar_data_uri:
        avatar_html = f'<img src="{data.avatar_data_uri}" alt="" />'
    else:
        avatar_html = _AVATAR_PLACEHOLDER_SVG
    season_label = data.season_name.strip() or "异世界"
    week_signed = frozenset(
        index for index in data.week_signed if 0 <= index < len(_WEEKDAY_LABELS)
    )
    font_regular, font_bold = _font_data_uris()
    return (
        _template()
        .replace("__FONT_REGULAR_SRC__", font_regular)
        .replace("__FONT_BOLD_SRC__", font_bold)
        .replace("__BG_SRC__", _bg_data_uri(background))
        .replace("__AVATAR_CONTENT__", avatar_html)
        .replace("__NICKNAME__", escape(data.nickname))
        .replace("__SEASON__", escape(season_label))
        .replace("__STARDUST__", f"{data.gold:,}")
        .replace("__POWER__", escape(data.power_text))
        .replace(
            "__SIGNIN_STATUS__",
            "今日已签到" if data.already_signed else "签到成功",
        )
        .replace("__DATE__", now.strftime("%Y.%m.%d"))
        .replace("__SIGNIN_TITLE_HTML__", _signin_title_html(data))
        .replace("__SIGNIN_MESSAGE__", escape(_signin_message_text(data)))
        .replace("__TOTAL_DAYS__", str(data.signin_days))
        .replace("__WEEK_DOTS_HTML__", _week_dots_html(week_signed, now.weekday()))
        .replace("__WEEK_COUNT__", f"{len(week_signed)}/{len(_WEEKDAY_LABELS)}")
    )


async def render_signin_card(html_text: str) -> bytes:
    return await render_html_image(
        html_text,
        width=960,
        height=540,
        device_pixel_ratio=2.0,
        image_format="jpeg",
        quality=90,
    )


async def fetch_avatar_data_uri(qq_id: int) -> str | None:
    cached = _avatar_cache.get(qq_id)
    now_mono = time.monotonic()
    if cached is not None and now_mono - cached[0] < _AVATAR_CACHE_TTL:
        return cached[1]

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(
                "https://q1.qlogo.cn/g",
                params={"b": "qq", "nk": str(qq_id), "s": "640"},
            )
            response.raise_for_status()
            with Image.open(BytesIO(response.content)) as img:
                avatar = img.convert("RGB")
                avatar.thumbnail((240, 240))
                buffer = BytesIO()
                avatar.save(buffer, format="JPEG", quality=88)
    except (httpx.HTTPError, OSError, ValueError) as e:
        logger.warning(f"获取 QQ {qq_id} 头像失败，使用默认头像：{e}")
        return None

    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    uri = f"data:image/jpeg;base64,{encoded}"
    if len(_avatar_cache) >= _AVATAR_CACHE_MAX:
        oldest_key = min(_avatar_cache, key=lambda k: _avatar_cache[k][0])
        _avatar_cache.pop(oldest_key, None)
    _avatar_cache[qq_id] = (now_mono, uri)
    return uri


async def _load_active_season() -> ActiveSeason | None:
    try:
        return await get_active_season()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"读取当前赛季失败，签到卡将使用默认赛季名：{e}")
        return None


async def _grant_signin_season_xp(
    season: ActiveSeason, group_id: int, qq_id: int
) -> SeasonXPGrantResult | None:
    try:
        return await grant_season_xp(
            season,
            group_id,
            qq_id,
            SEASON_SIGNIN_BASE_XP,
            key=SEASON_SIGNIN_TASK_KEY,
            source=SEASON_SIGNIN_TASK_KEY,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"签到发放赛季经验失败（QQ {qq_id}）：{e}")
        return None


async def _safe_week_signin_dates(qq_id: int, group_id: int, today: date) -> set[date]:
    try:
        return await list_week_signin_dates(qq_id, group_id, today)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"读取本周签到记录失败（QQ {qq_id}）：{e}")
        return set()


@signin_matcher.handle()
async def handle_signin(event: GroupMessageEvent) -> None:
    now = datetime.now(TZ_SHANGHAI)
    today = now.date()
    try:
        result = await sign_in(event.user_id, event.group_id, today=today)
    except SigninError as e:
        await signin_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"签到失败（QQ {event.user_id}，群 {event.group_id}）：{e}")
        await signin_matcher.finish(SigninError.default_message)

    season = await _load_active_season()
    season_result: SeasonXPGrantResult | None = None
    if not result.already_signed and season is not None:
        season_result = await _grant_signin_season_xp(
            season, event.group_id, event.user_id
        )
    season_name = (season.name.strip() if season is not None else "") or "异世界"
    display_name = (
        (event.sender.card or "").strip()
        or (event.sender.nickname or "").strip()
        or str(event.user_id)
    )
    season_text = format_season_xp_text(display_name, season_result)
    avatar_uri, week_dates = await asyncio.gather(
        fetch_avatar_data_uri(event.user_id),
        _safe_week_signin_dates(event.user_id, event.group_id, today),
    )
    week_start = today - timedelta(days=today.weekday())
    week_signed = frozenset(
        day.weekday() for day in week_dates if week_start <= day <= today
    ) | {today.weekday()}
    season_xp_awarded = (
        season_result.base_xp_awarded if season_result is not None else 0
    )
    card = SigninCardData(
        nickname=display_name,
        gold=result.balance_after,
        signin_days=result.signin_days,
        already_signed=result.already_signed,
        reward_gold=result.reward_gold,
        season_name=season_name,
        season_xp_awarded=season_xp_awarded,
        week_signed=week_signed,
        avatar_data_uri=avatar_uri,
    )
    text_fallback = format_signin_text(result)
    gift_text = format_newbie_gift_text(result.newbie_gift)
    if gift_text:
        text_fallback += "\n\n" + gift_text
    if season_text:
        text_fallback += "\n" + season_text
    background = pick_signin_background()
    try:
        image = await render_signin_card(
            build_signin_html(card, now=now, background=background)
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"签到卡片渲染失败，改为发送文本：{e}")
        await signin_matcher.finish(text_fallback)

    await signin_matcher.send(Message(MessageSegment.image(image)))
    post_text = format_signin_post_text(result, season_text)
    if post_text:
        await signin_matcher.finish(post_text)
    await signin_matcher.finish()
