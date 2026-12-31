# 图片卡片设计规范

本文记录 QQ 群机器人图片卡片的渲染口径、性能约束与已定稿卡片的设计参数。迁移总体计划见 `docs/migration-plan.md`。

## 1. 渲染与出图通用规范

- **混合渲染**：简单图形用 Pillow；需要毛玻璃遮罩、复杂排版（签到卡、商店卡、角色合成图等）用 `nonebot-plugin-htmlrender`（Playwright 驱动 Chrome 渲染 HTML/CSS）。
- **尺寸**：CSS 画布 `960px × 540px`，调用 `render_html_image(..., width=960, height=540, device_pixel_ratio=2.0)`，输出精确 `1920×1080`（必须传 `height`，否则 htmlrender 默认 `full_page=True` 会多出几像素高度）。
- **图片格式与体积**：发群图优先 JPEG（`image_format="jpeg", quality=90`），不直接发无损 PNG。目标单图 **小于 1MB**（签到卡实测约 281KB）。
- **字体**：
  - 不把完整大字体转成 base64 内嵌（原 `NotoSansSC-VF.ttf` 转 base64 约 24MB，会显著拖慢 Chrome 传输与解析）。
  - 使用预生成的固定字重 WOFF2 子集资产：
    - `assets/fonts/NotoSansSC-Signin-Regular.woff2`（weight 400）
    - `assets/fonts/NotoSansSC-Signin-Bold.woff2`（weight 700）
  - 子集范围：ASCII + 常用全角标点 + GB2312 一级常用汉字（3755 字）。生僻字回退 `"Noto Sans SC", "Microsoft YaHei", sans-serif`。
  - CSS 标题/数字字重统一使用 `700`（不用 `800`，静态子集只有 400/700）。
  - 字体与底图 data URI 用 `@lru_cache` 缓存在进程内，每次只替换文本 token。
- **底图**：原始 PNG 留在素材目录，内嵌渲染用预压 JPG（quality≈88），把单次 HTML 控制在约 2MB 级。
- **外部资源**：渲染 HTML 内不引用外网 URL（头像先由后端下载转成 JPEG base64 data URI）。
- **文本安全与溢出**：昵称等用户输入必须 `html.escape` 后再替换模板 token；文本容器加 `overflow: hidden; text-overflow: ellipsis; white-space: nowrap`（或 `wrap_text`）防超长内容撑破布局。
- **头像获取**：`https://q1.qlogo.cn/g?b=qq&nk={qq_id}&s=640` → PIL 转 RGB、缩放到 240px 内、存 JPEG base64；10 分钟内存缓存，单次超时 3s，失败回退内嵌 SVG 默认头像；与数据库查询用 `asyncio.gather` 并发。

## 2. 签到卡片（已定稿，2026-12-30）

- **状态**：正式签到已接入（1c，2026-12-30）：按上海自然日写库，发放星尘 +100、10 点赛季基础经验（每日上限 90、满级 100 级截断）与首次新手大礼包（含老玩家补领）；卡片展示真实状态/奖励/余额/累计天数/本周打卡，三张底图每次随机。战斗力仍显示 `--` 占位，待宠物/角色模块上线后接入。
- **文件**：
  - 模板：`assets/modules/basic/signin-card.html`（`__TOKEN__` 占位 + `data-field` 标记）
  - 插件：`src/plugins/signin.py`（`on_command("签到")`）
  - 数据与规则：`src/isekai/signin.py`（签到/礼包/本周打卡查询）、`src/isekai/season.py`（最小赛季经验发放）
  - 原型参考：`prototypes/signin-card.html`、`prototypes/signin-card-preview.jpg`
  - 测试：`tests/test_signin.py`、`tests/test_signin_db.py`、`tests/test_season.py`
- **底图**：`assets/modules/basic/images/signin-bg-1.png` ~ `signin-bg-3.png`（异世界未来末日风、1792×1024、无文字无面板框），内嵌 JPG 为同目录 `.jpg`（预压 quality≈88，约 336–454KB）；每次签到随机选一张，输出实测 262–320KB。
- **卡片数据**：
  - 状态胶囊：`签到成功` / `今日已签到`；赛季名取当前 active season，无则 `异世界`。
  - 标题：成功为 `欢迎回到异世界，今日奖励 星尘 +100`（金色高亮）；已签为 `今日已经签到过啦，当前星尘 N`。
  - 说明：成功为 `赛季经验 +10 · 当前星尘余额 N`（无赛季经验时只显示余额）；已签为 `已签到 X 天 · 明天再来领取签到奖励吧`。
  - 本周打卡：7 格按 `coin_ledger` 当周 `kind='GET' AND source='signin'` 的实际签到日期点亮（今日格金色高亮），右上角计数 `N/7`（token `__WEEK_COUNT__`），下方提示 `每日签到点亮一格`。
- **布局**（960×540 CSS 像素坐标）：
  - 左上头像昵称面板：`left:36, top:30, 552×168, radius 24`，含渐变光环头像（116px）+ `DAILY SIGN-IN` 眉标 + 昵称（34px/700）+ 赛季/称号小字。
  - 右上星尘卡：`left:604, top:30, 320×78`；战斗力卡：`left:604, top:120, 320×78`。
  - 中部（约 y=198~348）留白透出底图风景，不铺面板。
  - 底部签到信息横幅：`left:36, bottom:28, 888×164`；左侧状态胶囊 + 日期 + 主文案（奖励金色高亮）+ 说明文案，右侧分隔线 + 累计签到天数 + 本周打卡 7 格进度。
- **毛玻璃视觉参数**：
  - 背景渐变：`linear-gradient(135deg, rgba(18,32,54,.56), rgba(12,23,40,.42))`（底部横幅用 `rgba(14,27,46,.62) → rgba(22,38,58,.4)`）
  - 模糊：`backdrop-filter: blur(22px) saturate(150%)`（同时写 `-webkit-backdrop-filter`）
  - 描边/高光：`1px solid rgba(255,255,255,.2)`，内阴影 `inset 0 1px 0 rgba(255,255,255,.22)`，外阴影 `0 18px 44px rgba(3,9,20,.42)`
  - 左上角径向微光：`radial-gradient(... rgba(134,220,255,.12) ...)`，圆角 `overflow:hidden` 防溢出
  - 主题色：主文字 `#f4f8ff`、次文字 `rgba(206,222,242,.82)`、点缀青 `#86dcff`、点缀金 `#ffd484`、状态绿 `#8ef2c6`；背景叠一层上/下轻微暗角 `.vignette` 提升对比度。

## 3. 商店卡片（已定稿，2026-12-30）

- **状态**：用户确认原型图并批准交付。已接入真实 `goods` 在售列表、真实玩家星尘余额（`user_accounts.gold`）。
- **文件**：
  - 模板：`assets/modules/shop/shop-card.html`
  - 插件：`src/plugins/shop.py`（`on_command("商店")`，参数 `?[页码]`）
  - 底图：`assets/modules/shop/images/shop-bg-1.jpg`（猫耳少女老板 v1，左侧老板完整露出）
  - 预览参考：`prototypes/shop-card-preview.jpg`（真实第一页数据渲染）
  - 测试：`tests/test_shop.py`
- **布局**（960×540 CSS 像素坐标）：
  - 右侧毛玻璃商品区 `.shop-zone`：`left: 258px; top: 20px; width: 678px; height: 500px`（占宽 70.6%，≥ 70% 要求），flex 纵向布局。
  - 顶部栏 `.shop-header`：高 54px、圆角 18px；左侧猫爪徽章 +「异界商店」+ `共 N 件商品` 胶囊，右侧 `我的星尘 ★ <余额>`（千分位）+ `第 X / Y 页`。
  - 商品卡 `.item-card`：每页 5 件，每张高 76px、间距 7px、圆角 16px、毛玻璃 `blur(20px) saturate(145%)`；左侧 3px 金青渐变竖条。
    - 序号徽章：两位数补零（`01`~`05`），**跨页连续**（第 2 页 `06`~`10`），语义为「当前在售列表 1-based 序号」。
    - 名称 `18px/700`（`max-width: 260px` 省略号，HTML 转义）；非默认分区显示蓝色分区 tag；`daily_limit > 0` 显示 `每日限购 N` 金色 tag。
    - 右侧价格：星星 SVG + 折扣时显示 `<del>` 原价 + 折后单价（千分位，`unit_price`）+ `星尘`。
    - 描述：`12px`、最多 2 行 line-clamp；**不绘制商品图标**（`goods.icon` 为废弃字段）。
  - 底部提示条 `.shop-footer`：固定在商品区底部（`margin-top: auto`，高 28px、圆角 9px），自带深色毛玻璃底条保证商品少时文字可读；左 `发送「购买道具 序号或名称 数量」购买`，右下一页提示（最后一页显示 `已是最后一页 · 发送「商店 1」返回首页`）。
- **模板 token**：`__FONT_REGULAR_SRC__`、`__FONT_BOLD_SRC__`、`__BG_SRC__`、`__TOTAL_COUNT__`、`__PLAYER_GOLD__`、`__PAGE_CURRENT__`、`__PAGE_TOTAL__`、`__ITEM_LIST_HTML__`、`__NEXT_PAGE_TIP__`。
- **渲染参数**：`render_html_image(width=960, height=540, device_pixel_ratio=2.0, image_format="jpeg", quality=90)`；实测第 1 页约 389KB、第 3 页约 443KB；渲染异常时回退纯文本列表。

## 4. 星尘排行图（Pillow，2026-12-30）

- **状态**：1b 已接入 `星尘排行` 指令，图片渲染失败或无头像时仍可正常出图/回退文本。
- **文件**：渲染模块 `src/isekai/rank_card.py`（`render_gold_rank_png`、`fetch_rank_avatars`）；预览 `prototypes/rank-card-preview.png`；测试 `tests/test_shop.py`。
- **规格**：固定宽 900px，高度动态（上边距 26 + 标题/副标题 + N 行 × 64px、行间距 8px + 下边距 26；10 人约 900×846，PNG 约 58KB）。
- **视觉**：
  - 深色纵向渐变背景 `(15,20,32) → (28,35,54)`；每行圆角 14px 卡片 `(31,39,56)` + 描边 `(48,60,82)`；当前用户所在行金色描边 `(255,212,132)` 高亮。
  - 每行从左到右：排名圆徽章（直径 36px，前三名金/银/铜底深色字，其余深色底浅色字）→ 44px 圆形头像 → 昵称（18px Bold 浅色，群名片优先、无则 QQ 昵称，超长省略号截断，获取失败回退 `QQ 号`）→ 右对齐金色 `★ 千分位星尘`（19px Bold）+ 小字「星尘」（13px 次要色）。
  - 顶部居中标题「星尘群组内排行」30px Bold，副标题 16px 次要色：`你的排名在本群第 X 位哦!` / `你的排名未统计哦!`。
- **头像与昵称**：头像从 `q1.qlogo.cn` 拉取（3s 超时），裁切转 96×96 JPEG q88 后按 `qq_id` 缓存 600s/最多 512 条；拉取失败或缺失时绘制圆形底色 + 人形剪影占位；头像圆外圈 1px 描边。昵称通过 OneBot `get_group_member_info` 并发获取群名片/昵称（`(group_id, qq_id)` 缓存 600s/最多 512 条，当前发送者用 `event.sender` 兜底；文本回退同样显示昵称）。字体复用 `assets/fonts/NotoSansSC-VF.ttf`。
