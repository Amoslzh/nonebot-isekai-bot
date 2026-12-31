import asyncio
import base64
import math
import re
from collections.abc import Mapping
from functools import lru_cache
from html import escape

import asyncpg
from nonebot import on_command
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.log import logger
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata

from isekai import economy
from isekai.economy import (
    INT64_MAX,
    RANK_DEFAULT_LIMIT,
    RANK_MAX_LIMIT,
    SHOP_ITEMS_PER_PAGE,
    ShopError,
    buy_item,
    buy_player_shop_item,
    cancel_player_shop_listing,
    claim_mail,
    get_account,
    gold_rank,
    list_inventory,
    list_mails,
    list_player_shop,
    list_shop_goods,
    transfer_gold,
    transfer_item,
    upsert_player_shop_listing,
)
from isekai.item_effects import use_item
from isekai.rank_card import (
    fetch_rank_avatars,
    fetch_rank_names,
    render_gold_rank_png,
)
from isekai.render import ASSETS_DIR, render_html_image

__plugin_meta__ = PluginMetadata(
    name="商店",
    description="商店、背包、星尘、邮箱、赠送、个人商店与星尘排行",
    usage=(
        "商店 ?[页码]\n"
        "我的星尘（我的金币）\n"
        "我的道具\n"
        "购买道具 [序号/名称] ?[数量]\n"
        "使用道具 [名称/序号] ?[数量]\n"
        "我的邮箱\n"
        "领取邮件[序号]\n"
        "星尘排行 ?[数量=10]\n"
        "赠送星尘 @成员 [星尘数]\n"
        "赠送道具 @成员 [道具名] ?[数量]\n"
        "上架道具 [道具名] [数量] [单价]\n"
        "我的商店\n"
        "查看商店 @成员\n"
        "购买玩家道具 @成员 [道具名] ?[数量]\n"
        "下架道具 [道具名]"
    ),
)

shop_matcher = on_command("商店")
my_gold_matcher = on_command("我的星尘", aliases={"我的金币"})
my_props_matcher = on_command("我的道具")
buy_matcher = on_command("购买道具")
use_matcher = on_command("使用道具")
mailbox_matcher = on_command("我的邮箱")
claim_mail_matcher = on_command("领取邮件")
gold_rank_matcher = on_command("星尘排行")
transfer_gold_matcher = on_command("赠送星尘")
transfer_item_matcher = on_command("赠送道具")
list_shop_item_matcher = on_command("上架道具")
my_shop_matcher = on_command("我的商店")
view_shop_matcher = on_command("查看商店")
buy_player_item_matcher = on_command("购买玩家道具")
cancel_shop_item_matcher = on_command("下架道具")

_TEMPLATE_PATH = ASSETS_DIR / "modules" / "shop" / "shop-card.html"
_BG_PATH = ASSETS_DIR / "modules" / "shop" / "images" / "shop-bg-1.jpg"
_FONT_DIR = ASSETS_DIR / "fonts"
_INT_RE = re.compile(r"^[+-]?\d+$")
_LIST_SHOP_MIN_FIELDS = 3

_STAR_SVG = (
    '<svg width="15" height="15" viewBox="0 0 24 24" fill="#ffd484" aria-hidden="true">'
    '<path d="M12 2.6L14.75 8.35L21.05 9.25L16.52 13.68L17.6 19.95L12 16.98L6.4 19.95L'
    '7.48 13.68L2.95 9.25L9.25 8.35L12 2.6Z" /></svg>'
)


@lru_cache(maxsize=1)
def _font_data_uris() -> tuple[str, str]:
    regular = base64.b64encode(
        (_FONT_DIR / "NotoSansSC-Signin-Regular.woff2").read_bytes()
    ).decode("ascii")
    bold = base64.b64encode(
        (_FONT_DIR / "NotoSansSC-Signin-Bold.woff2").read_bytes()
    ).decode("ascii")
    return f"data:font/woff2;base64,{regular}", f"data:font/woff2;base64,{bold}"


@lru_cache(maxsize=1)
def _bg_data_uri() -> str:
    encoded = base64.b64encode(_BG_PATH.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


@lru_cache(maxsize=1)
def _template() -> str:
    return _TEMPLATE_PATH.read_text(encoding="utf-8")


def parse_target_and_quantity(text: str) -> tuple[str, int]:
    fields = text.split()
    if not fields:
        return "", 1
    if len(fields) >= 2 and _INT_RE.match(fields[-1]):  # noqa: PLR2004
        return " ".join(fields[:-1]).strip(), int(fields[-1])
    return " ".join(fields), 1


def parse_shop_page(text: str) -> int:
    fields = text.split()
    if fields and fields[0].isdigit() and int(fields[0]) > 0:
        return int(fields[0])
    return 1


def parse_mail_index(text: str) -> int | None:
    stripped = text.strip()
    if stripped.isdigit() and int(stripped) > 0:
        return int(stripped)
    return None


def extract_at_target(message: Message) -> int | None:
    for segment in message:
        if segment.type != "at":
            continue
        qq = str(segment.data.get("qq", ""))
        if qq.isdigit() and int(qq) > 0:
            return int(qq)
    return None


def parse_positive_int(text: str) -> int | None:
    fields = text.split()
    if not fields or not _INT_RE.match(fields[-1]):
        return None
    value = int(fields[-1])
    if value <= 0 or value > INT64_MAX:
        return None
    return value


def parse_list_player_shop_args(text: str) -> tuple[str, int, int]:
    fields = text.split()
    if len(fields) < _LIST_SHOP_MIN_FIELDS:
        return "", 0, 0
    if not (_INT_RE.match(fields[-2]) and _INT_RE.match(fields[-1])):
        return "", 0, 0
    quantity = int(fields[-2])
    price = int(fields[-1])
    target = " ".join(fields[:-2]).strip()
    if not target or quantity <= 0 or price <= 0 or price > INT64_MAX:
        return "", 0, 0
    return target, quantity, price


def parse_rank_limit(text: str) -> int:
    fields = text.split()
    if not fields or not _INT_RE.match(fields[0]):
        return RANK_DEFAULT_LIMIT
    limit = int(fields[0])
    if limit <= 0:
        return RANK_DEFAULT_LIMIT
    return min(limit, RANK_MAX_LIMIT)


def format_player_shop_text(
    owner_qq_id: int, viewer_qq_id: int, listings: list[economy.PlayerShopListing]
) -> str:
    title = f"{owner_qq_id} 的个人商店："
    empty = f"{owner_qq_id} 的个人商店还没有上架道具。"
    if owner_qq_id == viewer_qq_id:
        title = "你的个人商店："
        empty = "你的个人商店还没有上架道具。"
    if not listings:
        return empty
    lines = [title]
    lines.extend(
        f"{i}. {listing.goods_name} ×{listing.quantity}，单价 {listing.price} 星尘"
        for i, listing in enumerate(listings, 1)
    )
    lines.append("")
    if owner_qq_id == viewer_qq_id:
        lines.append("发送 下架道具 [道具名] 下架")
    else:
        lines.append("发送 购买玩家道具 @TA [道具名] ?[数量] 购买")
    return "\n".join(lines)


def format_my_rank_tip(rank: int) -> str:
    if rank <= 0:
        return "你的排名未统计哦!"
    return f"你的排名在本群第 {rank} 位哦!"


def _display_name(qq_id: int, names: Mapping[int, str] | None) -> str:
    name = (names or {}).get(qq_id)
    return name or f"QQ {qq_id}"


def format_gold_rank_text(
    result: economy.RankResult, names: Mapping[int, str] | None = None
) -> str:
    lines = ["星尘群组内排行"]
    lines.extend(
        f"{i}. {_display_name(entry.qq_id, names)} - {entry.gold}"
        for i, entry in enumerate(result.entries, 1)
    )
    if result.my_rank > 0:
        lines.append("")
        lines.append(f"你的排名：第 {result.my_rank} 位")
    return "\n".join(lines)


def _item_card_html(goods: economy.Goods, seq: int) -> str:
    tags = []
    if goods.partition and goods.partition != "默认分区":
        tags.append(f'<span class="tag tag-partition">{escape(goods.partition)}</span>')
    if goods.daily_limit > 0:
        tags.append(f'<span class="tag tag-limit">每日限购 {goods.daily_limit}</span>')
    tags_html = "".join(tags)

    origin_html = ""
    if goods.discount > 0 and goods.discount != 1:
        origin_html = f'<del class="price-origin">{goods.price:,}</del>'

    return (
        f'<article class="glass item-card" data-goods-id="{goods.id}">'
        '<div class="item-top"><div class="item-meta">'
        f'<span class="item-index">{seq:02d}</span>'
        f'<span class="item-name">{escape(goods.name)}</span>{tags_html}'
        '</div><div class="item-price">'
        f"{_STAR_SVG}{origin_html}<strong>{goods.unit_price:,}</strong><span>星尘</span>"
        "</div></div>"
        f'<div class="item-desc">{escape(goods.description or "暂无描述")}</div>'
        "</article>"
    )


def build_shop_html(  # noqa: PLR0913
    page_goods: list[economy.Goods],
    *,
    page: int,
    total_pages: int,
    total_count: int,
    player_gold: int,
    start_index: int,
) -> str:
    cards_html = "".join(
        _item_card_html(goods, start_index + offset + 1)
        for offset, goods in enumerate(page_goods)
    )
    next_tip = (
        f"发送「商店 {page + 1}」查看下一页"
        if page < total_pages
        else "已是最后一页 · 发送「商店 1」返回首页"
    )
    font_regular, font_bold = _font_data_uris()
    return (
        _template()
        .replace("__FONT_REGULAR_SRC__", font_regular)
        .replace("__FONT_BOLD_SRC__", font_bold)
        .replace("__BG_SRC__", _bg_data_uri())
        .replace("__TOTAL_COUNT__", str(total_count))
        .replace("__PLAYER_GOLD__", f"{player_gold:,}")
        .replace("__PAGE_CURRENT__", str(page))
        .replace("__PAGE_TOTAL__", str(total_pages))
        .replace("__ITEM_LIST_HTML__", cards_html)
        .replace("__NEXT_PAGE_TIP__", next_tip)
    )


async def render_shop_card(html_text: str) -> bytes:
    return await render_html_image(
        html_text,
        width=960,
        height=540,
        device_pixel_ratio=2.0,
        image_format="jpeg",
        quality=90,
    )


def _format_price_text(goods: economy.Goods) -> str:
    if goods.discount > 0 and goods.discount != 1:
        return f"{goods.unit_price}星尘（原价{goods.price}）"
    return f"{goods.unit_price}星尘"


def _format_shop_fallback(
    page_goods: list[economy.Goods], page: int, total_pages: int, start_index: int
) -> str:
    lines = [f"异界商店（第 {page}/{total_pages} 页）"]
    for offset, goods in enumerate(page_goods):
        tags = f"（每日限购 {goods.daily_limit}）" if goods.daily_limit > 0 else ""
        lines.append(
            f"{start_index + offset + 1}. {goods.name} "
            f"- {_format_price_text(goods)}{tags}"
        )
        if goods.description:
            lines.append(f"   {goods.description}")
    lines.append("发送 购买道具 [序号或名称] ?[数量] 购买")
    return "\n".join(lines)


def _format_mail_items(items: list[economy.MailItem]) -> str:
    if not items:
        return "无"
    return "、".join(f"{item.name} ×{item.quantity}" for item in items)


@shop_matcher.handle()
async def handle_shop(event: GroupMessageEvent, arg: Message = CommandArg()) -> None:
    try:
        goods_list = await list_shop_goods()
        account = await get_account(event.user_id, event.group_id)
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询商店列表失败：{e}")
        await shop_matcher.finish("商店系统暂不可用")

    if not goods_list:
        await shop_matcher.finish("商店暂时没有商品")

    total_count = len(goods_list)
    total_pages = max(1, math.ceil(total_count / SHOP_ITEMS_PER_PAGE))
    page = min(max(parse_shop_page(arg.extract_plain_text()), 1), total_pages)
    start_index = (page - 1) * SHOP_ITEMS_PER_PAGE
    page_goods = goods_list[start_index : start_index + SHOP_ITEMS_PER_PAGE]
    text_fallback = _format_shop_fallback(page_goods, page, total_pages, start_index)

    html_text = build_shop_html(
        page_goods,
        page=page,
        total_pages=total_pages,
        total_count=total_count,
        player_gold=account.gold,
        start_index=start_index,
    )
    try:
        image = await render_shop_card(html_text)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"商店卡片渲染失败，改为发送文本：{e}")
        await shop_matcher.finish(text_fallback)
    await shop_matcher.finish(Message(MessageSegment.image(image)))


@my_gold_matcher.handle()
async def handle_my_gold(event: GroupMessageEvent) -> None:
    try:
        account = await get_account(event.user_id, event.group_id)
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询星尘余额失败：{e}")
        await my_gold_matcher.finish("商店系统暂不可用")
    await my_gold_matcher.finish(
        f"你的当前余额: {account.gold}\n"
        f"已赚取星尘: {account.earned_gold}\n"
        f"已花费星尘: {account.spent_gold}"
    )


@my_props_matcher.handle()
async def handle_my_props(event: GroupMessageEvent) -> None:
    try:
        items = await list_inventory(event.user_id, event.group_id)
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询背包道具失败：{e}")
        await my_props_matcher.finish("商店系统暂不可用")
    if not items:
        await my_props_matcher.finish("你的道具为空捏...")

    lines = ["你的道具："]
    lines.extend(
        f"{i}. {item.name} ×{item.quantity}" for i, item in enumerate(items, 1)
    )
    lines.append("\n发送 使用道具 [名称/序号] ?[数量] 使用")
    await my_props_matcher.finish("\n".join(lines))


@buy_matcher.handle()
async def handle_buy(event: GroupMessageEvent, arg: Message = CommandArg()) -> None:
    target, quantity = parse_target_and_quantity(arg.extract_plain_text())
    if not target:
        await buy_matcher.finish(
            "请在指令后跟需要购买的商品序号或名称，\n"
            "例如：购买道具 1 或 购买道具 异界萝卜"
        )
    try:
        result = await buy_item(event.user_id, event.group_id, target, quantity)
    except ShopError as e:
        await buy_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"购买道具失败：{e}")
        await buy_matcher.finish("商店系统出错了，请稍后再试")

    await buy_matcher.finish(
        f"花费 {result.cost} 星尘购买 {result.goods_name} ×{result.quantity} 成功！"
        f"当前余额: {result.balance_after}"
    )


@use_matcher.handle()
async def handle_use(event: GroupMessageEvent, arg: Message = CommandArg()) -> None:
    target, quantity = parse_target_and_quantity(arg.extract_plain_text())
    if not target:
        await use_matcher.finish(
            "请在指令后跟需要使用的道具名称或序号，\n"
            "例如：使用道具 异界萝卜 或 使用道具 1"
        )
    try:
        result = await use_item(event.user_id, event.group_id, target, quantity)
    except ShopError as e:
        await use_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"使用道具失败：{e}")
        await use_matcher.finish("商店系统出错了，请稍后再试")

    await use_matcher.finish(result.message)


@mailbox_matcher.handle()
async def handle_mailbox(event: GroupMessageEvent) -> None:
    try:
        mails = await list_mails(event.user_id, event.group_id)
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询邮箱失败：{e}")
        await mailbox_matcher.finish("商店系统暂不可用")
    if not mails:
        await mailbox_matcher.finish("你的邮箱没有未领取邮件。")

    lines = ["我的邮箱："]
    for index, mail in enumerate(mails, 1):
        lines.append(f"{index}. {mail.title}")
        lines.append(f"   附件：{_format_mail_items(mail.items)}")
    lines.append("\n发送 领取邮件[序号] 领取附件")
    await mailbox_matcher.finish("\n".join(lines))


@claim_mail_matcher.handle()
async def handle_claim_mail(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    index = parse_mail_index(arg.extract_plain_text())
    if index is None:
        await claim_mail_matcher.finish(
            "请发送：领取邮件[邮箱列表序号]\n例如：领取邮件1"
        )
    try:
        result = await claim_mail(event.user_id, event.group_id, index)
    except ShopError as e:
        await claim_mail_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"领取邮件失败：{e}")
        await claim_mail_matcher.finish("商店系统出错了，请稍后再试")

    await claim_mail_matcher.finish(
        f"领取邮件成功：{result.mail.title}\n获得：{_format_mail_items(result.mail.items)}"
    )


@gold_rank_matcher.handle()
async def handle_gold_rank(
    bot: Bot, event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    limit = parse_rank_limit(arg.extract_plain_text())
    try:
        result = await gold_rank(event.group_id, limit, event.user_id)
    except ShopError as e:
        await gold_rank_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询星尘排行失败：{e}")
        await gold_rank_matcher.finish("商店系统暂不可用")
    if not result.entries:
        await gold_rank_matcher.finish("当前还没有人拥有星尘哦...")
    entry_qq_ids = [entry.qq_id for entry in result.entries]
    names: dict[int, str] = {}
    try:
        avatars, names = await asyncio.gather(
            fetch_rank_avatars(entry_qq_ids),
            fetch_rank_names(bot, event.group_id, entry_qq_ids),
        )
        sender_name = event.sender.card or event.sender.nickname
        if sender_name:
            names.setdefault(event.user_id, sender_name)
        image = render_gold_rank_png(
            result,
            avatars,
            names=names,
            title="星尘群组内排行",
            tip=format_my_rank_tip(result.my_rank),
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"星尘排行图渲染失败，改为发送文本：{e}")
        await gold_rank_matcher.finish(format_gold_rank_text(result, names))
    await gold_rank_matcher.finish(Message(MessageSegment.image(image)))


@transfer_gold_matcher.handle()
async def handle_transfer_gold(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    to_qq_id = extract_at_target(arg)
    amount = parse_positive_int(arg.extract_plain_text())
    if to_qq_id is None or amount is None:
        await transfer_gold_matcher.finish("请发送：赠送星尘 @成员 [星尘数]")
    try:
        result = await transfer_gold(event.user_id, to_qq_id, event.group_id, amount)
    except ShopError as e:
        await transfer_gold_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"赠送星尘失败：{e}")
        await transfer_gold_matcher.finish("商店系统出错了，请稍后再试")
    await transfer_gold_matcher.finish(
        f"已赠送 {result.amount} 星尘给 {result.to_qq_id}。"
        f"你的余额：{result.from_balance_after}，对方余额：{result.to_balance_after}。"
    )


@transfer_item_matcher.handle()
async def handle_transfer_item(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    to_qq_id = extract_at_target(arg)
    target, quantity = parse_target_and_quantity(arg.extract_plain_text())
    if to_qq_id is None or not target:
        await transfer_item_matcher.finish("请发送：赠送道具 @成员 [道具名] ?[数量]")
    try:
        result = await transfer_item(
            event.user_id, to_qq_id, event.group_id, target, quantity
        )
    except ShopError as e:
        await transfer_item_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"赠送道具失败：{e}")
        await transfer_item_matcher.finish("商店系统出错了，请稍后再试")
    await transfer_item_matcher.finish(
        f"已赠送 {result.goods_name} ×{result.quantity} 给 {result.to_qq_id}。"
        f"你剩余：{result.from_quantity_after}，对方现有：{result.to_quantity_after}。"
    )


@list_shop_item_matcher.handle()
async def handle_list_shop_item(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    target, quantity, price = parse_list_player_shop_args(arg.extract_plain_text())
    if not target or quantity <= 0 or price <= 0:
        await list_shop_item_matcher.finish("请发送：上架道具 [道具名] [数量] [单价]")
    try:
        listing = await upsert_player_shop_listing(
            event.user_id, event.group_id, target, quantity, price
        )
    except ShopError as e:
        await list_shop_item_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"上架道具失败：{e}")
        await list_shop_item_matcher.finish("商店系统出错了，请稍后再试")
    await list_shop_item_matcher.finish(
        f"已上架 {listing.goods_name} ×{quantity}，单价 {listing.price} 星尘。"
        f"当前上架数量：{listing.quantity}。"
    )


@my_shop_matcher.handle()
async def handle_my_shop(event: GroupMessageEvent) -> None:
    try:
        listings = await list_player_shop(event.user_id, event.group_id)
    except ShopError as e:
        await my_shop_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查询我的商店失败：{e}")
        await my_shop_matcher.finish("商店系统暂不可用")
    await my_shop_matcher.finish(
        format_player_shop_text(event.user_id, event.user_id, listings)
    )


@view_shop_matcher.handle()
async def handle_view_shop(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    seller_qq_id = extract_at_target(arg)
    if seller_qq_id is None:
        await view_shop_matcher.finish("请发送：查看商店 @成员")
    try:
        listings = await list_player_shop(seller_qq_id, event.group_id)
    except ShopError as e:
        await view_shop_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"查看玩家商店失败：{e}")
        await view_shop_matcher.finish("商店系统暂不可用")
    await view_shop_matcher.finish(
        format_player_shop_text(seller_qq_id, event.user_id, listings)
    )


@buy_player_item_matcher.handle()
async def handle_buy_player_item(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    seller_qq_id = extract_at_target(arg)
    target, quantity = parse_target_and_quantity(arg.extract_plain_text())
    if seller_qq_id is None or not target:
        await buy_player_item_matcher.finish(
            "请发送：购买玩家道具 @成员 [道具名] ?[数量]"
        )
    try:
        result = await buy_player_shop_item(
            event.user_id, seller_qq_id, event.group_id, target, quantity
        )
    except ShopError as e:
        await buy_player_item_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"购买玩家道具失败：{e}")
        await buy_player_item_matcher.finish("商店系统出错了，请稍后再试")
    await buy_player_item_matcher.finish(
        f"购买成功：从 {result.seller_qq_id} 购买 {result.goods_name} "
        f"×{result.quantity}，花费 {result.cost} 星尘。"
        f"你的余额：{result.buyer_balance_after}，"
        f"对方余额：{result.seller_balance_after}。"
    )


@cancel_shop_item_matcher.handle()
async def handle_cancel_shop_item(
    event: GroupMessageEvent, arg: Message = CommandArg()
) -> None:
    target = arg.extract_plain_text().strip()
    if not target:
        await cancel_shop_item_matcher.finish("请发送：下架道具 [道具名]")
    try:
        listing = await cancel_player_shop_listing(
            event.user_id, event.group_id, target
        )
    except ShopError as e:
        await cancel_shop_item_matcher.finish(str(e))
    except (asyncpg.PostgresError, OSError) as e:
        logger.warning(f"下架道具失败：{e}")
        await cancel_shop_item_matcher.finish("商店系统出错了，请稍后再试")
    await cancel_shop_item_matcher.finish(
        f"已下架 {listing.goods_name} ×{listing.quantity}，已返还到你的道具。"
    )
