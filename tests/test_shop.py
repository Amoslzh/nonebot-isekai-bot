from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from io import BytesIO

import pytest
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebug import App
from PIL import Image

from isekai import economy

EventFactory = Callable[[str | Message], GroupMessageEvent]


def _at_message(prefix: str, qq: int, suffix: str = "") -> Message:
    segments = [MessageSegment.text(prefix), MessageSegment.at(qq)]
    if suffix:
        segments.append(MessageSegment.text(suffix))
    return Message(segments)


def _goods(
    goods_id: int = 1,
    name: str = "异界种子",
    *,
    price: int = 20,
    discount: float = 1.0,
    daily_limit: int = 0,
    description: str = "异界农场专用种子。",
) -> economy.Goods:
    return economy.Goods(
        id=goods_id,
        uuid=f"uuid-{goods_id}",
        name=name,
        price=price,
        description=description,
        discount=discount,
        limit_time=0,
        daily_limit=daily_limit,
        daily_use_limit=0,
        is_passive=False,
        partition="异界农场",
        active=True,
        show_in_shop=True,
    )


def test_shop_html_fills_tokens_and_escapes() -> None:
    from src.plugins import shop as shop_plugin

    items = [
        _goods(1, "<异界种子>", discount=0.5),
        _goods(2, "异界萝卜", price=200, daily_limit=5),
    ]
    html = shop_plugin.build_shop_html(
        items,
        page=1,
        total_pages=3,
        total_count=11,
        player_gold=12580,
        start_index=0,
    )
    assert "<异界种子>" not in html
    assert "&lt;异界种子&gt;" in html
    assert "12,580" in html
    assert "共 11 件商品" in html
    assert "第 1 / 3 页" in html
    assert '<del class="price-origin">20</del>' in html
    assert "每日限购 5" in html
    assert "发送「商店 2」查看下一页" in html
    assert "__" not in html


def test_shop_html_last_page_tip_and_continuous_index() -> None:
    from src.plugins import shop as shop_plugin

    items = [_goods(i) for i in range(1, 2)]
    html = shop_plugin.build_shop_html(
        items,
        page=3,
        total_pages=3,
        total_count=11,
        player_gold=0,
        start_index=10,
    )
    assert '<span class="item-index">11</span>' in html
    assert "已是最后一页" in html


def test_shop_parsers() -> None:
    from src.plugins import shop as shop_plugin

    assert shop_plugin.parse_target_and_quantity("异界萝卜 3") == ("异界萝卜", 3)
    assert shop_plugin.parse_target_and_quantity("1") == ("1", 1)
    assert shop_plugin.parse_target_and_quantity("1 5") == ("1", 5)
    assert shop_plugin.parse_target_and_quantity("异界萝卜 0") == ("异界萝卜", 0)
    assert shop_plugin.parse_target_and_quantity("") == ("", 1)

    assert shop_plugin.parse_shop_page("2") == 2
    assert shop_plugin.parse_shop_page("-1") == 1
    assert shop_plugin.parse_shop_page("abc") == 1
    assert shop_plugin.parse_shop_page("") == 1

    assert shop_plugin.parse_mail_index("1") == 1
    assert shop_plugin.parse_mail_index(" 2 ") == 2
    assert shop_plugin.parse_mail_index("0") is None
    assert shop_plugin.parse_mail_index("abc") is None


async def test_shop_command_sends_card_image(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    async def fake_goods() -> list[economy.Goods]:
        return [_goods(1, "异界种子"), _goods(2, "异界萝卜", price=200, daily_limit=5)]

    async def fake_account(_qq_id: int, _group_id: int) -> economy.Account:
        return economy.Account(
            qq_id=10, group_id=100, gold=888, earned_gold=900, spent_gold=12
        )

    async def fake_render(html: str) -> bytes:
        assert "我的星尘" in html and ">888</strong>" in html
        assert "第 1 / 1 页" in html
        return b"shop-card-jpeg"

    monkeypatch.setattr(shop_plugin, "list_shop_goods", fake_goods)
    monkeypatch.setattr(shop_plugin, "get_account", fake_account)
    monkeypatch.setattr(shop_plugin, "render_shop_card", fake_render)

    async with app.test_matcher(shop_plugin.shop_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("商店")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(b"shop-card-jpeg")), result=True
        )


async def test_shop_command_clamps_page_and_text_fallback(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    goods = [_goods(i, f"商品{i}") for i in range(1, 12)]

    async def fake_goods() -> list[economy.Goods]:
        return goods

    async def fake_account(_qq_id: int, _group_id: int) -> economy.Account:
        return economy.Account(
            qq_id=10, group_id=100, gold=0, earned_gold=0, spent_gold=0
        )

    async def failing_render(_html: str) -> bytes:
        raise RuntimeError

    monkeypatch.setattr(shop_plugin, "list_shop_goods", fake_goods)
    monkeypatch.setattr(shop_plugin, "get_account", fake_account)
    monkeypatch.setattr(shop_plugin, "render_shop_card", failing_render)

    async with app.test_matcher(shop_plugin.shop_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("商店 99")
        ctx.receive_event(bot, event)
        expected = shop_plugin._format_shop_fallback(goods[10:], 3, 3, 10)
        ctx.should_call_send(event, expected, result=True)


async def test_buy_command_success_and_error(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    async def fake_buy(
        _qq_id: int, _group_id: int, target: str, quantity: int
    ) -> economy.PurchaseResult:
        assert (target, quantity) == ("异界萝卜", 2)
        return economy.PurchaseResult(
            goods_name="异界萝卜", quantity=2, cost=400, balance_after=600
        )

    monkeypatch.setattr(shop_plugin, "buy_item", fake_buy)
    async with app.test_matcher(shop_plugin.buy_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("购买道具 异界萝卜 2")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "花费 400 星尘购买 异界萝卜 ×2 成功！当前余额: 600",
            result=True,
        )

    async def fail_buy(
        _qq_id: int, _group_id: int, _target: str, _quantity: int
    ) -> economy.PurchaseResult:
        raise economy.DailyLimitError

    monkeypatch.setattr(shop_plugin, "buy_item", fail_buy)
    async with app.test_matcher(shop_plugin.buy_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("购买道具 异界萝卜 2")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "今天的购买已达限制了喔!", result=True)


async def test_mailbox_and_claim_command(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    mail = economy.Mail(
        id=1,
        title="赛季结算奖励",
        source="SEASON_RESET",
        items=[economy.MailItem(goods_id=2, name="异界萝卜", quantity=3)],
    )

    async def fake_list(_qq_id: int, _group_id: int) -> list[economy.Mail]:
        return [mail]

    monkeypatch.setattr(shop_plugin, "list_mails", fake_list)
    async with app.test_matcher(shop_plugin.mailbox_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("我的邮箱")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "我的邮箱：\n1. 赛季结算奖励\n   附件：异界萝卜 ×3\n\n"
            "发送 领取邮件[序号] 领取附件",
            result=True,
        )

    async def fake_claim(
        _qq_id: int, _group_id: int, index: int
    ) -> economy.MailClaimResult:
        assert index == 1
        return economy.MailClaimResult(mail=mail)

    monkeypatch.setattr(shop_plugin, "claim_mail", fake_claim)
    async with app.test_matcher(shop_plugin.claim_mail_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("领取邮件1")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "领取邮件成功：赛季结算奖励\n获得：异界萝卜 ×3",
            result=True,
        )


def test_goods_dataclass_replace_for_discount() -> None:
    g = _goods(price=100, discount=0.5)
    assert replace(g, price=101, discount=0.5).unit_price == 51


def test_trade_and_shop_parsers() -> None:
    from src.plugins import shop as shop_plugin

    assert shop_plugin.extract_at_target(_at_message("赠送星尘 ", 200, " 100")) == 200
    all_msg = Message([MessageSegment("at", {"qq": "all"}), MessageSegment.text(" hi")])
    assert shop_plugin.extract_at_target(all_msg) is None
    assert shop_plugin.extract_at_target(Message("赠送星尘 100")) is None

    assert shop_plugin.parse_positive_int(" 100") == 100
    assert shop_plugin.parse_positive_int("0") is None
    assert shop_plugin.parse_positive_int("abc") is None
    assert shop_plugin.parse_positive_int(str(economy.INT64_MAX + 1)) is None

    assert shop_plugin.parse_list_player_shop_args("异界萝卜 2 150") == (
        "异界萝卜",
        2,
        150,
    )
    assert shop_plugin.parse_list_player_shop_args("超级 萝卜 2 150") == (
        "超级 萝卜",
        2,
        150,
    )
    assert shop_plugin.parse_list_player_shop_args("异界萝卜 0 150") == ("", 0, 0)
    assert shop_plugin.parse_list_player_shop_args("异界萝卜 2 0") == ("", 0, 0)
    assert shop_plugin.parse_list_player_shop_args("异界萝卜 2") == ("", 0, 0)
    assert shop_plugin.parse_list_player_shop_args(
        "异界萝卜 2 99999999999999999999"
    ) == ("", 0, 0)

    assert shop_plugin.parse_rank_limit("") == 10
    assert shop_plugin.parse_rank_limit("5") == 5
    assert shop_plugin.parse_rank_limit("abc") == 10
    assert shop_plugin.parse_rank_limit("0") == 10
    assert shop_plugin.parse_rank_limit("-3") == 10
    assert shop_plugin.parse_rank_limit("100") == 50


def test_player_shop_and_rank_text_format() -> None:
    from src.plugins import shop as shop_plugin

    listing = economy.PlayerShopListing(
        id=7,
        group_id=100,
        seller_qq_id=200,
        goods_id=2,
        goods_uuid="u",
        goods_name="异界萝卜",
        quantity=3,
        price=120,
    )
    assert (
        shop_plugin.format_player_shop_text(200, 200, [])
        == "你的个人商店还没有上架道具。"
    )
    assert (
        shop_plugin.format_player_shop_text(200, 10, [])
        == "200 的个人商店还没有上架道具。"
    )
    assert shop_plugin.format_player_shop_text(200, 200, [listing]) == (
        "你的个人商店：\n1. 异界萝卜 ×3，单价 120 星尘\n\n发送 下架道具 [道具名] 下架"
    )
    assert shop_plugin.format_player_shop_text(200, 10, [listing]) == (
        "200 的个人商店：\n1. 异界萝卜 ×3，单价 120 星尘\n\n"
        "发送 购买玩家道具 @TA [道具名] ?[数量] 购买"
    )

    assert shop_plugin.format_my_rank_tip(0) == "你的排名未统计哦!"
    assert shop_plugin.format_my_rank_tip(3) == "你的排名在本群第 3 位哦!"
    result = economy.RankResult(
        entries=[
            economy.RankEntry(qq_id=200, gold=900),
            economy.RankEntry(qq_id=10, gold=500),
        ],
        my_rank=2,
    )
    assert shop_plugin.format_gold_rank_text(
        result, {200: "星尘旅人", 10: "老船长"}
    ) == ("星尘群组内排行\n1. 星尘旅人 - 900\n2. 老船长 - 500\n\n你的排名：第 2 位")
    assert shop_plugin.format_gold_rank_text(result) == (
        "星尘群组内排行\n1. QQ 200 - 900\n2. QQ 10 - 500\n\n你的排名：第 2 位"
    )


def test_render_gold_rank_png_with_avatar_and_placeholder() -> None:
    from isekai.rank_card import render_gold_rank_png

    result = economy.RankResult(
        entries=[
            economy.RankEntry(qq_id=200, gold=1234567),
            economy.RankEntry(qq_id=10, gold=500),
            economy.RankEntry(qq_id=30, gold=0),
        ],
        my_rank=2,
    )
    avatar_buffer = BytesIO()
    Image.new("RGB", (64, 64), (240, 120, 80)).save(avatar_buffer, format="JPEG")
    data = render_gold_rank_png(
        result,
        {200: avatar_buffer.getvalue()},
        names={200: "这是一位名字非常非常非常非常长的旅人", 10: "老船长"},
        title="星尘群组内排行",
        tip="你的排名在本群第 2 位哦!",
    )
    with Image.open(BytesIO(data)) as img:
        assert img.format == "PNG"
        assert img.width == 900
        assert img.height > 3 * 64


async def test_fetch_rank_names_prefers_card_and_caches() -> None:
    from isekai import rank_card

    class FakeBot:
        def __init__(self) -> None:
            self.calls: list[tuple[int, int]] = []
            self.infos = {
                200: {"card": "群名片甲", "nickname": "昵称甲"},
                10: {"card": "", "nickname": "昵称乙"},
                30: {"card": "  ", "nickname": ""},
            }

        async def get_group_member_info(
            self, *, group_id: int, user_id: int
        ) -> dict[str, str]:
            self.calls.append((group_id, user_id))
            if user_id == 40:
                raise RuntimeError("api down")
            return self.infos[user_id]

    fake_bot = FakeBot()
    names = await rank_card.fetch_rank_names(
        fake_bot,
        880099,
        [200, 10, 30, 40, 200],  # type: ignore[arg-type]
    )
    assert names == {200: "群名片甲", 10: "昵称乙"}
    assert sorted(fake_bot.calls) == [
        (880099, 10),
        (880099, 30),
        (880099, 40),
        (880099, 200),
    ]
    fake_bot.calls.clear()
    names_again = await rank_card.fetch_rank_names(
        fake_bot,
        880099,
        [200, 10],  # type: ignore[arg-type]
    )
    assert names_again == {200: "群名片甲", 10: "昵称乙"}
    assert fake_bot.calls == []


async def test_transfer_gold_and_item_commands(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    async def fake_transfer_gold(
        from_qq_id: int, to_qq_id: int, group_id: int, amount: int
    ) -> economy.GoldTransferResult:
        assert (from_qq_id, to_qq_id, group_id, amount) == (10, 200, 100, 500)
        return economy.GoldTransferResult(
            from_qq_id=10,
            to_qq_id=200,
            amount=500,
            from_balance_after=600,
            to_balance_after=700,
        )

    monkeypatch.setattr(shop_plugin, "transfer_gold", fake_transfer_gold)
    async with app.test_matcher(shop_plugin.transfer_gold_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("赠送星尘 ", 200, " 500"))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "已赠送 500 星尘给 200。你的余额：600，对方余额：700。",
            result=True,
        )

    async with app.test_matcher(shop_plugin.transfer_gold_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("赠送星尘 500")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "请发送：赠送星尘 @成员 [星尘数]", result=True)

    async def self_transfer_gold(
        _from_qq_id: int, _to_qq_id: int, _group_id: int, _amount: int
    ) -> economy.GoldTransferResult:
        raise economy.CannotTradeSelfError

    monkeypatch.setattr(shop_plugin, "transfer_gold", self_transfer_gold)
    async with app.test_matcher(shop_plugin.transfer_gold_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("赠送星尘 ", 10, " 100"))
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "不能和自己交易", result=True)

    async def fake_transfer_item(
        from_qq_id: int,
        to_qq_id: int,
        group_id: int,
        target: str,
        quantity: int,
    ) -> economy.ItemTransferResult:
        assert (from_qq_id, to_qq_id, group_id, target, quantity) == (
            10,
            200,
            100,
            "异界萝卜",
            2,
        )
        return economy.ItemTransferResult(
            from_qq_id=10,
            to_qq_id=200,
            goods_name="异界萝卜",
            quantity=2,
            from_quantity_after=1,
            to_quantity_after=2,
        )

    monkeypatch.setattr(shop_plugin, "transfer_item", fake_transfer_item)
    async with app.test_matcher(shop_plugin.transfer_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("赠送道具 ", 200, " 异界萝卜 2"))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "已赠送 异界萝卜 ×2 给 200。你剩余：1，对方现有：2。",
            result=True,
        )

    async with app.test_matcher(shop_plugin.transfer_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("赠送道具 ", 200))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, "请发送：赠送道具 @成员 [道具名] ?[数量]", result=True
        )


async def test_list_and_view_shop_commands(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    listing = economy.PlayerShopListing(
        id=9,
        group_id=100,
        seller_qq_id=10,
        goods_id=2,
        goods_uuid="u",
        goods_name="异界萝卜",
        quantity=2,
        price=150,
    )

    async def fake_upsert(
        seller_qq_id: int, group_id: int, target: str, quantity: int, price: int
    ) -> economy.PlayerShopListing:
        assert (seller_qq_id, group_id, target, quantity, price) == (
            10,
            100,
            "异界萝卜",
            2,
            150,
        )
        return listing

    monkeypatch.setattr(shop_plugin, "upsert_player_shop_listing", fake_upsert)
    async with app.test_matcher(shop_plugin.list_shop_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("上架道具 异界萝卜 2 150")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "已上架 异界萝卜 ×2，单价 150 星尘。当前上架数量：2。",
            result=True,
        )

    async with app.test_matcher(shop_plugin.list_shop_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("上架道具 异界萝卜 2")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, "请发送：上架道具 [道具名] [数量] [单价]", result=True
        )

    async def fake_list(
        seller_qq_id: int, group_id: int
    ) -> list[economy.PlayerShopListing]:
        assert group_id == 100
        assert seller_qq_id in (10, 200)
        return [listing]

    monkeypatch.setattr(shop_plugin, "list_player_shop", fake_list)
    async with app.test_matcher(shop_plugin.my_shop_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("我的商店")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "你的个人商店：\n1. 异界萝卜 ×2，单价 150 星尘\n\n"
            "发送 下架道具 [道具名] 下架",
            result=True,
        )

    async with app.test_matcher(shop_plugin.view_shop_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("查看商店 ", 200))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "200 的个人商店：\n1. 异界萝卜 ×2，单价 150 星尘\n\n"
            "发送 购买玩家道具 @TA [道具名] ?[数量] 购买",
            result=True,
        )

    async with app.test_matcher(shop_plugin.view_shop_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("查看商店")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "请发送：查看商店 @成员", result=True)


async def test_buy_player_and_cancel_commands(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    listing = economy.PlayerShopListing(
        id=9,
        group_id=100,
        seller_qq_id=10,
        goods_id=2,
        goods_uuid="u",
        goods_name="异界萝卜",
        quantity=2,
        price=150,
    )

    async def fake_buy_player(
        buyer_qq_id: int,
        seller_qq_id: int,
        group_id: int,
        target: str,
        quantity: int,
    ) -> economy.PlayerShopPurchaseResult:
        assert (buyer_qq_id, seller_qq_id, group_id, target, quantity) == (
            10,
            200,
            100,
            "异界萝卜",
            1,
        )
        return economy.PlayerShopPurchaseResult(
            seller_qq_id=200,
            buyer_qq_id=10,
            goods_name="异界萝卜",
            quantity=1,
            cost=150,
            buyer_balance_after=850,
            seller_balance_after=250,
        )

    monkeypatch.setattr(shop_plugin, "buy_player_shop_item", fake_buy_player)
    async with app.test_matcher(shop_plugin.buy_player_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("购买玩家道具 ", 200, " 异界萝卜 1"))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "购买成功：从 200 购买 异界萝卜 ×1，花费 150 星尘。"
            "你的余额：850，对方余额：250。",
            result=True,
        )

    async with app.test_matcher(shop_plugin.buy_player_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event(_at_message("购买玩家道具 ", 200))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            "请发送：购买玩家道具 @成员 [道具名] ?[数量]",
            result=True,
        )

    async def fake_cancel(
        seller_qq_id: int, group_id: int, target: str
    ) -> economy.PlayerShopListing:
        assert (seller_qq_id, group_id, target) == (10, 100, "异界萝卜")
        return listing

    monkeypatch.setattr(shop_plugin, "cancel_player_shop_listing", fake_cancel)
    async with app.test_matcher(shop_plugin.cancel_shop_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("下架道具 异界萝卜")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, "已下架 异界萝卜 ×2，已返还到你的道具。", result=True
        )

    async with app.test_matcher(shop_plugin.cancel_shop_item_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("下架道具")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "请发送：下架道具 [道具名]", result=True)


async def test_gold_rank_command_image_fallback_and_empty(
    app: App, group_event: EventFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.plugins import shop as shop_plugin

    rank_result = economy.RankResult(
        entries=[
            economy.RankEntry(qq_id=200, gold=900),
            economy.RankEntry(qq_id=10, gold=500),
        ],
        my_rank=2,
    )

    async def fake_rank(
        group_id: int, limit: int, current_qq_id: int
    ) -> economy.RankResult:
        assert (group_id, limit, current_qq_id) == (100, 5, 10)
        return rank_result

    async def fake_avatars(qq_ids: Iterable[int]) -> dict[int, bytes]:
        assert list(qq_ids) == [200, 10]
        return {200: b"a"}

    async def fake_names(
        _bot: Bot, group_id: int, qq_ids: Iterable[int]
    ) -> dict[int, str]:
        assert group_id == 100
        assert list(qq_ids) == [200, 10]
        return {200: "老船长", 10: "tester"}

    def fake_render(
        result: economy.RankResult,
        avatars: Mapping[int, bytes],
        *,
        names: Mapping[int, str] | None = None,
        title: str,
        tip: str,
    ) -> bytes:
        assert result == rank_result
        assert avatars == {200: b"a"}
        assert names == {200: "老船长", 10: "tester"}
        assert title == "星尘群组内排行"
        assert tip == "你的排名在本群第 2 位哦!"
        return b"rank-png"

    monkeypatch.setattr(shop_plugin, "gold_rank", fake_rank)
    monkeypatch.setattr(shop_plugin, "fetch_rank_avatars", fake_avatars)
    monkeypatch.setattr(shop_plugin, "fetch_rank_names", fake_names)
    monkeypatch.setattr(shop_plugin, "render_gold_rank_png", fake_render)
    async with app.test_matcher(shop_plugin.gold_rank_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("星尘排行 5")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event, Message(MessageSegment.image(b"rank-png")), result=True
        )

    def failing_render(
        _result: economy.RankResult,
        _avatars: Mapping[int, bytes],
        *,
        names: Mapping[int, str] | None = None,
        title: str,
        tip: str,
    ) -> bytes:
        raise RuntimeError(title + tip + str(names))

    monkeypatch.setattr(shop_plugin, "render_gold_rank_png", failing_render)
    async with app.test_matcher(shop_plugin.gold_rank_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("星尘排行 5")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            shop_plugin.format_gold_rank_text(
                rank_result, {200: "老船长", 10: "tester"}
            ),
            result=True,
        )

    async def empty_rank(
        _group_id: int, _limit: int, _current_qq_id: int
    ) -> economy.RankResult:
        return economy.RankResult(entries=[], my_rank=0)

    monkeypatch.setattr(shop_plugin, "gold_rank", empty_rank)
    async with app.test_matcher(shop_plugin.gold_rank_matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=ctx.create_adapter(base=Adapter))
        event = group_event("星尘排行")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "当前还没有人拥有星尘哦...", result=True)
