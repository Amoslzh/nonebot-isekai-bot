# 迁移规划：旧机器人模块清单与取舍对齐

> 状态：**取舍已对齐（2026-12-30）**：舍弃 M06 `deploy`、M07 `testmodule`、M17 `stock`、M24 `qa`；其余 20 个自研模块保留，M25 `memes`（表情包）改为通过现成插件 `nonebot-plugin-memes` 快速接入（不移植旧 Go 代码）。第 1–3 批已完成代码与测试（第 1 批 1a 已上线，1b/1c 及第 2、3 批待测试群验收），分批迁移规划与跨批待补齐清单见第 7 节。
> 迁移原则：**迁移的是功能，不是 Go 代码**。旧项目只作为行为、规则、数据表和素材的参考；Python 侧按 NoneBot2 的方式重写，能简化的直接简化，不照搬 Go 的分层与结构。
> 日期：2026-12-30（2026-12-31 补充第 3 批进度与跨批待补齐清单）
> 依据：`D:\bot\isekai-bot\docs\technical-design.md`、`internal/modules/*/module.go`、`internal/modules/provider.go`、`internal/schedule/jobs.go`。

## 1. 背景与当前进度

- 旧机器人：`D:\bot\isekai-bot`（Go + Kratos + PostgreSQL + SnowLuma OneBot 11）。
- 新机器人：`D:\bot\nonebot-isekai-bot`（NoneBot2 + OneBot V11 适配器 + asyncpg + Pillow + nonebot-plugin-htmlrender + nonebot-plugin-access-control + apscheduler）。
- 数据库：沿用旧 PostgreSQL schema，共 **67 张表**，当前已恢复为你提供的 2026-09-08 桌面备份数据；Python 侧不重建表结构。
- 已完成（第一批）：基础设施、`ping`、`help`、`shop`（1a 已上线，1b 完成代码与测试待验收）、`basic` 签到（1c 完成代码与测试待验收），详见第 7.3 节第 1 批。
- 已完成（第二批，代码与测试完成，待真机验收）：
  - M12 `season`：完整赛季规则与 10 条指令、赛季神器与状态图、赛季商店/兑换、3 个定时任务；旧赛季历史数据原样保留。
  - M04 `admin`：群级模块开关；`重置怪物`、`重置行动力` 先返回暂不可用占位。
  - M05 `gm`：`GM赠送星尘`（别名 `GM赠送金币`）、`GM赠送道具`、`GM回收道具`、管理员私聊 `GM重置赛季`；测试宠物已在第 3 批 3a 完成，`GM获取行动力`、`GM重置秘境` 留第 6 批。
  - 配置：`.env` 增加 `ISEKAI_ADMIN_USER_IDS`（为空回退 NoneBot `superusers`，**上线前需填写管理员 QQ**）、`ISEKAI_ALLOWED_GROUP_IDS`（为空不限制群）、`ISEKAI_SEASON_AUTO_RESET_ENABLED=false`（默认关闭自动重置，保护旧 `season_0`）。
- 已完成（第三批，分 3a/3b，代码与测试完成，待真机验收）：
  - 3a 宠物核心：宠物定义/形态/图鉴、召唤/封印/放逐/收养/祝福、测试宠物 GM 指令等。
  - 3b 宠物进阶与异界之树：觉醒/进阶、宠物与异界之树道具效果、异界之树全部指令与偷果结算、被放逐宠物清理定时任务；`移形换影` 目前只完成封印切换，带装备方案序号时按未开放处理并回滚不扣道具。
  - 尚未接通的跨批事项（动态技能/觉醒战斗、装备方案、有效属性展示、日常任务行动力回调等）已集中记录在第 7.6 节。
- 取舍结论（2026-12-30）：舍弃 M06 `deploy`、M07 `testmodule`、M17 `stock`、M24 `qa`；M25 `memes` 改为直接安装 `nonebot-plugin-memes` 插件复用（已接入）；其余 M01–M05、M08–M16、M18–M23 共 20 个模块保留。迁移原则是**迁移功能、用 Python/NoneBot 重写，不照搬 Go 代码**。

## 2. 模块总览（25 个注册模块）

> 编号仅用于本次取舍沟通，**与代码注册顺序无关**；代码行数为模块目录下非测试 Go 代码行数，不含 `internal/data`、`internal/render` 等公共层。
> 取舍列已按 2026-12-30 对齐结果填写：M06/M07/M17/M24 舍弃，M25 通过现成插件接入，其余保留；旧代码量仅反映功能体量，不代表 Python 重写工作量。

| 编号 | 注册名 | 帮助菜单名 | 分类 | 模块代码量 | 一句话说明 | 取舍/状态 |
| --- | --- | --- | --- | --- | --- | --- |
| M01 | `ping` | -（无 metadata） | 基础 | 12 行 | 连通性测试，`ping -> pong` | 已迁移 |
| M02 | `help` | 帮助 | 基础 | 84 行 | 模块列表与单模块用法（图片/文本兜底） | 已迁移 |
| M03 | `basic` | 基础玩法 | 基础 | 313 行 | 每日签到（星尘奖励、新手礼包、赛季经验） | 保留 |
| M04 | `admin` | 管理员 | 管理 | 215 行 | 群级模块开关、重置怪物、重置行动力 | 保留 |
| M05 | `gm` | -（不在帮助显示） | 管理 | 417 行 | GM 发放/回收星尘道具、测试宠物、重置赛季/秘境 | 保留 |
| M06 | `deploy` | 部署管理 | 管理 | 490 行 | 管理员私聊触发旧 Go 机器人 `同步代码`/`同步状态` | 舍弃（用户确认不需要） |
| M07 | `testmodule` | -（无 metadata） | 管理 | 13 行 | 开发联调：`@机器人 你好 -> 收到` | 舍弃（用户确认不需要） |
| M08 | `character` | 角色 | 角色养成 | 819 行 | `我的角色`（合成角色图）、`我的属性`（战斗属性汇总） | 保留 |
| M09 | `appearance` | 外观系统 | 角色养成 | 351 行 | 外观商店、购买/使用/卸下外观，含佐助系列特殊效果 | 保留 |
| M10 | `equipment` | 装备系统 | 角色养成 | 1,534 行 | 属性装备穿戴、词条、锻造台、洗练附魔、装备方案、装备交易 | 保留 |
| M11 | `title` | 称号系统 | 角色养成 | 206 行 | 称号列表/装备/隐藏/颜色渐变 | 保留 |
| M12 | `season` | 赛季 | 角色养成 | 1,280 行 | 赛季等级/经验/每日任务/赛季神器/赛季商店与兑换 | 保留 |
| M13 | `isekai` | 异世界 | 角色养成 + 副本 | 12,255 行 | 宠物、异界裂痕、深渊副本、赛季天赋、版本记录 | 保留 |
| M14 | `isekaitree` | 异界之树 | 角色养成 | 371 行 | 宠物照看、异界精华结果位、收获/偷果得经验果实 | 保留 |
| M15 | `treasure_artifact` | 秘境法宝 | 角色养成 | 367 行 | `我的法宝` 与动态法宝主动技能指令 | 保留 |
| M16 | `shop` | 商店 | 经济交易 | 1,538 行 | 商店/背包/星尘/道具使用/排行/赠送/个人商店/邮箱 | 保留 |
| M17 | `stock` | 异界商会 | 经济交易 | 1,039 行 | 星契（股票模拟）行情图、观星域、缔约/赎回、星契榜 | 舍弃（不迁移） |
| M18 | `lottery` | 抽奖 | 经济交易 | 1,314 行 | 裂痕/火影/星光/寻宝回响抽奖与保底、深渊商店与兑换 | 保留 |
| M19 | `farm` | 异界农场 | 独立玩法 | 937 行 | 播种/浇水/收菜/偷菜/守卫/农场订单 | 保留 |
| M20 | `parking` | 抢车位 | 独立玩法 | 883 行 | 买车/兜风/出车/停车/收车/拖车/罚单/划车 | 保留 |
| M21 | `rps` | 猜拳 | 独立玩法 | 751 行 | 星尘猜拳对决与胜率排行 | 保留 |
| M22 | `starwish` | 星轨签屋 | 独立玩法 | 524 行 | 每期星符提示、刻印、揭晓领取星尘回响、战绩 | 保留 |
| M23 | `treasure` | 秘境夺宝 | 独立玩法 + 副本 | 2,300 行 | 秘境地图探索、行动力、点位事件、宠物战斗、分支 Boss、双人组队 | 保留 |
| M24 | `qa` | 玩法答疑 | 答疑 | 754 行 | `@机器人 提问`（人工知识检索 + Qwen/Claude CLI 混合答疑与审核） | 舍弃（不迁移） |
| M25 | `memes` | 表情包 | 独立玩法 | 1,521 行 | 调用外部 meme-generator 模板制作表情包 | 已接入（nonebot-plugin-memes 插件） |

## 3. 模块明细

### 3.1 基础与管理

#### M01 ping（已迁移）
- 指令：`ping` → `pong`。
- 数据表：无。
- 新项目位置：`src/plugins/ping.py`。

#### M02 help（已迁移）
- 指令：`帮助`、`帮助 [模块名]`，别名 `help`、`菜单`。
- 功能：读取已注册模块元数据渲染帮助图，失败时回退文本。
- 新项目位置：`src/plugins/help.py`（当前读取 `src/plugins` 下各插件 `PluginMetadata`）。

#### M03 basic（基础玩法）
- 指令：`签到`。
- 功能：每日签到得星尘，绘制签到图（头像、昵称、签到天数、奖励、余额）；尝试发放 10 点普通赛季经验；首次签到（含老玩家补领）发新手大礼包：星尘 3000、召唤阵 2、异界萝卜 5、月光番茄 3、星辉南瓜 1、双倍经验卡(4次) 3、体力药水 5，并写入永久领取标记；签到成功后引导 `我的道具` / `使用道具 召唤阵` / `帮助`。
- 数据表：`user_accounts`、`coin_ledger`、`user_items`、`item_ledger`、`user_item_effects`。
- 依赖：道具/星尘底座、商品注册表（新手礼包道具）、赛季经验；图片素材 `assets/modules/basic/`。

#### M04 admin（管理员）
- 指令：`关闭全部模块`、`开启全部模块`、`关闭模块 [模块名]`、`开启模块 [模块名]`、`重置怪物`、`重置行动力`（仅管理员私聊）。
- 功能：按群开关模块（模块开关持久化在 `data/module_switches.json`，旧 `admin` 模块不可被关闭）；`重置怪物` 重置异界裂痕/深渊内存库存；`重置行动力` 把各群玩家秘境行动力恢复满。
- 数据表：`secret_treasure_explorations`（重置行动力）；无其他表。
- 依赖：`bot.admin_user_ids`、`bot.allowed_group_ids` 权限配置；新项目对应 access-control 插件。

#### M05 gm（GM，不在帮助菜单显示）
- 指令：`GM赠送星尘`（别名 `GM赠送金币`，可为负数）、`GM赠送道具`、`GM回收道具`、`GM获取测试宠物`、`GM获取行动力`、`GM重置赛季`（管理员私聊，可带赛季参数）、`GM重置秘境`（管理员私聊）。
- 功能：管理员发放/回收星尘与道具（可发未注册道具）、给测试宠物、补秘境行动力、手动切赛季、重置秘境状态。
- 数据表：通过各业务用例落库（账户、背包、赛季、宠物、秘境等表）。
- 依赖：管理员白名单、赛季重置/秘境重置/宠物/商店用例。

#### M06 deploy（部署管理）— 已舍弃（2026-12-30）
- 用户确认不再迁移部署管理。
- 指令：`同步代码`、`同步状态`（仅管理员私聊）。
- 功能：启动 `scripts/sync-code.ps1` 在旧 Go 仓库执行 `git pull` + 构建 + 重启 Go 机器人，把结果私聊给 82411981，并保留同步日志供查询；仅支持 Windows。
- 数据表：无（文件日志 `data/deploy/sync-code.log`、通知文件 `sync-code-notify.json`）。
- 备注：与旧 Go 进程/构建脚本强绑定，NoneBot 项目没有对应的 `data/dev/isekai-bot.exe`。

#### M07 testmodule（测试模块）— 已舍弃（2026-12-30）
- 用户确认不再迁移该开发联调模块。
- 指令：`@机器人 你好` → `收到`。
- 数据表：无。
- 备注：开发联调用，正式环境可移除。

### 3.2 角色养成与副本

#### M08 character（角色）
- 指令：`我的角色`、`我的属性`。
- 功能：`我的角色` 渲染角色合成图（外观 + 属性装备 + 称号 + 赛季等级/经验/体力/战斗力，以及外观加成、双倍经验卡/经验胶囊/龙息辣椒剩余次数）；`我的属性` 汇总并展示战斗属性（含上限标记与溢出值）。
- 数据表：读取 `user_accounts`、`user_pets`、`user_equipment_instances`、`user_appearances`、`user_equipped_appearance_parts`、`user_titles`、`user_title_settings`、`season_*`、`secret_treasure_artifacts`、`user_item_effects` 等。
- 依赖：外观、装备、称号、赛季、宠物、体力、法宝、渲染与角色素材（`assets/modules/character/`）；与多个养成模块强耦合。

#### M09 appearance（外观系统）
- 指令：`外观商店 [页码]`、`我的外观`、`购买外观 [外观商店序号]`、`使用外观 [我的外观序号]`、`卸下外观 [部位]`。
- 功能：外观购买/穿戴/卸下；初始背景、身体、头部为系统 fallback；隐藏外观（佐助身体/头部）通过 `火影道具自选箱` 获得；`SpecialEffect` 可按宠物系列提供加成（当前佐助系列总伤害 +5%）。
- 数据表：`user_appearances`、`user_equipped_appearance_parts`。
- 依赖：商店/星尘底座、火影自选箱道具、角色渲染与外观图片素材。

#### M10 equipment（装备系统）
- 指令：`我的装备 [页码]`、`当前装备`、`我的武器`、`我的头部`、`我的身体`、`穿戴装备 [序号]`、`卸下装备 [部位]`、`装备详情 [序号]`、`装备方案`、`保存装备方案 [名称]`、`切换装备方案 [名称/序号]`、`删除装备方案 [名称/序号]`、`锻造台`、`放入锻造台 [序号]`、`取出锻造台`、`洗练附魔词条 [材料序号]`、`分解装备 [序号]`、`一键分解 [序号.../品质]`、`装备图鉴`、`我的装备商店`、`查看装备商店 @成员`、`上架装备 [我的装备序号] [单价]`、`购买玩家装备 @成员 [装备商店序号]`、`下架装备 [装备商店序号]`。
- 功能：C/B/A/S 品质属性装备实例管理、固定/随机/附魔词条、同源之力（与宠物类型匹配时附魔双倍）、锻造台、洗练附魔、装备方案（每群最多 6 套）、装备图鉴永久属性、玩家装备商店；赛季重置会卸下并封印全部装备 30 天，破封石可推进解封。
- 数据表：`user_equipment_instances`、`equipment_presets`、`player_equipment_shop_listings`、`equipment_codex_progress`；星尘流水 `coin_ledger`。
- 依赖：核心 `internal/equipment`（约 3,169 行）、`internal/character`、商店/星尘、赛季重置与封印、宠物类型；高复杂度。

#### M11 title（称号系统）
- 指令：`我的称号[页码]`、`装备称号[称号序号]`、`隐藏称号`、`更换称号颜色#ffffff`、`更换称号颜色#ff0000 #00aaff`。
- 功能：称号分页查看、装备/隐藏、共享颜色（支持双颜色横向渐变）；称号由赛季双满级（赛季 Lv100 + 神器 Lv30）检测发放，按群排名为 `S0国服第一/第二/第三`、`S0王者`。
- 数据表：`user_titles`、`user_title_settings`、`season_completion_title_awards`。
- 依赖：角色图渲染、赛季双满级触发、字体素材。

#### M12 season（赛季）
- 指令：`赛季`、`我的赛季`、`今日任务`、`赛季神器`、`赛季神器 [裂刃/咒纹/磐守]`、`切换神器`、`强化神器`、`洗练神器词条[序号]`、`突破神器`、`赛季商店`、`赛季兑换 [序号/道具名] ?[数量]`。
- 功能：
  - 赛季等级 1-100、经验曲线、每日普通经验上限 90、每日任务（3 个，Lv49/Lv65 增加）、每日任务奖励与满级替换经验果实。
  - 赛季主题（裂刃/咒纹/磐守三赛季循环）与周主题增益；等级增益表覆盖体力、农场田地、停车位、封印位、异界之树结果位、任务个数、神器解锁等（Lv5~Lv100 大量档位）。
  - 赛季神器：Lv50 开放，三类型独立记录，强化/洗练/无限突破（最高 Lv30 后突破）、双满级检测发称号。
  - 赛季商店/兑换（远征印记）、祝福火种/辉尘祝福道具。
  - 赛季切换：发放结算邮件（远征印记、祝福火种、突破返还）、卸下并封印装备 30 天、清空旧赛季材料（破封石/断界辉尘/深渊碎片/装备宝箱等）。
- 数据表：`seasons`、`season_user_progress`、`season_user_artifacts`、`season_exchange_counts`、`season_user_daily_tasks`、`season_user_daily_xp`、`season_xp_ledger`、`season_user_talents`、`season_completion_title_awards`、`system_mails`、`system_mail_items`。
- 依赖：几乎所有养成/玩法模块都读取赛季等级与增益；包含 3 个定时任务（重置检查、重置前 10 分钟预告、每周主题轮换）。高耦合核心模块。

#### M13 isekai（异世界）

- 指令：`异界情报`、`异界裂痕`、`深渊副本`、`版本记录 [页码]`、`我的赛季天赋`、`加天赋 [编号] ?[点数]`、`发起组队`、`加入`、`退出组队`、`取消组队`、`讨伐怪物 [序号]`、`挑战深渊 [序号]`、`攻击`、`嘲讽`、`战斗状态`、`我的宠物`、`宠物图鉴 [页码]`、`技能图鉴`、`我的觉醒`、`觉醒图鉴`、`我的祝福`、`我的封印`、`召唤宠物 [封印序号]`、`封印宠物`、`移形换影[封印序号] ?[装备方案序号]`、`放逐宠物`、`放逐之地`、`收养宠物 [放逐之地序号]`；另按当前宠物动态注册技能/觉醒技指令（断魂击、低语诅咒、投石、千鸟、麒麟、多重影分身、螺旋丸、螺旋丸手里剑、豪火球之术、神威、钢岩束缚等）。
- 内部可拆分的子系统：
  1. **宠物系统**：召唤（召唤阵/火影召唤阵等）、封印/召唤/移形换影、放逐与收养、宠物图鉴/技能图鉴/觉醒图鉴、觉醒、转生祝福、宠物经验与四形态；6 类已注册宠物（C 级 3 只、A 级疾风传佐助/鸣人/带土）。
  2. **异界裂痕副本**：裂痕怪物列表与内存库存、最多 5 人组队、入场扣体力、宠物战斗（普攻/技能/觉醒/嘲讽/状态）、怪物掉落（裂痕之息、火影意志、火影道具自选箱等）、MVP 结算。
  3. **深渊副本**：6 只深渊怪（含水灵、牛头枪兵、亡灵指挥官、帕普拉图斯、撒旦、星渊魔师），含时钟答题、真假分身、特殊盾、尾兽弹、星坠等专属机制；周首通奖励、每日道具奖励、装备掉落、深渊碎片、终渊宝箱。
  4. **赛季天赋入口**：`我的赛季天赋`、`加天赋`（数据在 `season_user_talents`，规则在 `internal/season`）。
  5. **固定文本**：`异界情报`（图片）、`版本记录`（分页更新记录）。
- 数据表：`user_pets`、`user_pet_awakenings`、`user_pet_awakening_daily_uses`、`user_pet_blessings`、`abyss_first_clears`、`abyss_daily_rewards`、`season_user_talents`、`user_accounts`（体力）等；怪物库存为进程内存态。
- 依赖：模块层 12,255 行 + 核心 `internal/pet`（2,153 行）、`internal/dungeonbattle`（1,519 行），以及装备、外观、称号、赛季、法宝、商店道具（双倍经验卡、经验空胶囊、龙息辣椒等）、渲染与素材（`assets/modules/isekai/` 69 个文件）；**旧项目中体量最大、最复杂的模块**。

#### M14 isekaitree（异界之树）
- 指令：`异界之树`、`异界之树 @成员`、`照看异界之树`、`召回照看宠物`、`撒下精华 [结果位序号]`、`一键撒下精华`、`收获果实 [结果位序号]`、`偷果 @成员 [结果位序号]`。
- 功能：4 个结果位（按赛季 Lv11/20/30 逐步开放），宠物照看懒结算，异界精华种下果实，成熟收获经验果实（背包道具），偷果按照看宠物攻击结算；每日收获次数限制（Lv26/Lv57 +1）。
- 数据表：`isekai_tree_caretakers`、`isekai_tree_slots`、`isekai_tree_harvest_counts`、`isekai_tree_pet_harvest_counts`、`user_pets`（照看状态）。
- 依赖：宠物系统（照看宠物、战斗属性）、商店（异界精华/经验果实）、赛季增益、`assets/modules/isekai-tree/`。

#### M15 treasure_artifact（秘境法宝）
- 指令：`我的法宝`；另有法宝主动指令按已认可法宝动态注册（如 `至高圣书`、`玄霄剑轮` 的主动效果，冷却 1 小时，不列入 `帮助 秘境法宝`）。
- 功能：法宝品质 C/B/A/S、认可天数、法宝本体被动的属性加成、主动技能效果（回血/团队冷却与伤害加成）、法宝过期失效；`秘境法宝` 道具随机生成动态名称/UUID 的认可道具，确认后覆盖当前法宝。
- 数据表：`secret_treasure_artifacts`。
- 依赖：`internal/treasureartifact`、宠物/赛季/装备战斗属性、秘境与裂痕战斗状态、抽奖（寻宝回响 150 抽保底）、`assets/treasure-artifact/`。

### 3.3 经济与交易

#### M16 shop（商店）
- 指令：`商店`、`我的星尘`（usage 里还有 `我的金币`）、`我的道具`、`我的邮箱`、`领取邮件[邮箱列表序号]`、`购买道具 [名称/ID] ?[数量]`、`使用道具 [名称/ID] ?[数量]`、`星尘排行 ?[num=10]`、`赠送星尘 @成员 [星尘数]`、`赠送道具 @成员 [道具名] ?[数量]`、`上架道具 [道具名] [数量] [单价]`、`我的商店`、`查看商店 @成员`、`购买玩家道具 @成员 [道具名] ?[数量]`、`下架道具 [道具名]`。
- 功能：最核心经济底座——星尘账户（按 `group_id + qq_id` 隔离）、背包、商品购买（内存每日限购 + 数据库每日使用限制）、道具使用效果分发（召唤阵、封印胶囊、遗忘药水、经验空胶囊、双倍经验卡、赛季经验卡、体力药水、移形换影、破封石、火影道具自选箱等）、排行、赠送、个人商店、系统邮件领取。
- 数据表：`goods`、`user_accounts`、`user_items`、`item_ledger`、`coin_ledger`、`user_item_daily_uses`、`user_item_effects`、`player_shop_listings`、`system_mails`、`system_mail_items`。
- 依赖：旧 Go 启动时把代码注册表商品同步到 `goods` 表；道具使用回调横跨 isekai/season/farm/treasureartifact/treasure 等模块；**许多保留模块都依赖星尘/背包/道具数据层**（即使不做 shop 指令，公共数据层仍需保留）。

#### M17 stock（异界商会）— 已舍弃
- 指令：`异界商会`、`星图 [契印]`、`观星域 [关键词]`、`快速缔约 [星域序号] [星尘数]`、`缔结星契 [契印] [星尘数]`、`赎回星契 [契印] [份额/比例/全部]`、`赠契 @群友 [契印] [份额/全部]`、`我的星图`、`我的星图[序号]`、`星契榜`；快捷别名：`商会`、`观测星图`、`星域`、`缔约`、`赎回`、`星契` 相关兼容名、`我的星契`、`我的契约`、`契约榜`。
- 功能：模拟股票/基金玩法——腾讯日 K 行情与搜索（`smartbox.gtimg.cn`）、观星域候选缓存、缔约/赎回（工作日交易时段、T+1、手续费）、星愿预约单（非交易时段挂单，每分钟定时任务处理）、星图趋势图、星契榜。
- 数据表：`stock_symbols`、`stock_positions`、`stock_trades`、`stock_orders`、`stock_transfers`、`coin_ledger`。
- 依赖：外部行情网络（腾讯接口）、图表渲染（旧 go-echarts + chromedp，M17 已舍弃，不再需要）、定时任务 `stock.orders.process`、星尘底座。

#### M18 lottery（抽奖）
- 指令：`抽奖`、`裂痕回响`、`聆听回响 [次数]`、`十连回响`、`火影回响`、`聆听火影回响 [次数]`、`十连火影回响`、`星光回响`、`聆听星光回响 [次数]`、`十连星光回响`、`寻宝`、`寻宝回响 [次数]`、`十连寻宝回响`、`深渊商店 [页码]`、`深渊兑换 [序号/道具名] [数量]`。
- 功能：四个抽奖池（裂痕回响/火影回响/星光回响/寻宝回响），带权重、保底计数（火影 200 抽、星光 150 抽、寻宝 150 抽法宝保底，裂痕无保底）、批量 1-10 抽事务；深渊商店 9 个兑换项（每日/赛季/不限购）。
- 数据表：`lottery_draw_counts`、`daily_exchange_counts`、`season_exchange_counts`，道具/星尘走公共表。
- 依赖：商店道具（裂痕之息、火影意志、星光之影、寻宝令牌、深渊碎片、各宝箱/召唤阵/法宝）与符文道具效果；寻宝保底产出 `秘境法宝`；与 `treasure_artifact` 相连。

### 3.4 独立玩法

#### M19 farm（异界农场）
- 指令：`我的农场`、`查看农场 @成员`、`播种 [田地编号] [@成员]`、`浇水 [田地编号] [@成员]`、`收菜/收获 [田地编号]`、`帮收菜 @成员 [田地编号]`、`偷菜 @成员 [田地编号]`、`一键播种 [@成员]`、`一键浇水 [@成员]`、`一键收菜`、`一键帮收菜 @成员`、`一键偷菜 @成员`、`农场订单`、`提交订单 [编号] [数量]`。
- 功能：轻度种菜——异界种子播种、浇水、成熟懒结算、收菜、帮收菜、偷菜（恶犬/疯犬守卫、医药费扣至负数、每日 5 次划车类限制等）、订单换星尘；田地数量受赛季 Lv10/Lv25 增益；回血作物（异界萝卜/月光番茄/星辉南瓜）可在 `使用道具` 中给宠物回血；龙息辣椒增益。
- 数据表：`farm_plots`、`farm_daily_limits`、`farm_logs`、`user_item_effects`、`user_items`、`item_ledger`、`coin_ledger`。
- 依赖：商店（种子、回血作物、恶犬/疯犬、龙息辣椒、异界精华）、宠物（回血、偷菜攻击）、赛季任务与增益、战斗状态判断。

#### M20 parking（抢车位）
- 指令：`抢车位`、`车市 [页码]`、`买车 [车市序号]`、`我的车库`、`兜风 [车库序号]`、`我的车辆`、`出车 [车库序号]`、`当前出车`、`我的车位`、`查看车位 @成员`、`停车 [车位序号]`、`停车 @成员 [车位序号]`、`收车 [车位序号]`、`收车 @成员 [车位序号]`、`一键收车`、`拖车 [车位序号]`、`开罚单 [车位序号]`、`划车 [车位序号]`、`划车 @成员 [车位序号]`、`激活抢车位 @成员`。
- 功能：3 种车（卡罗拉/坦途/A7）购买、兜风展示、出车、停车（私人/开放车位、每分钟收益、最多 120 分钟）、收车、拖车（50% 收益分给被拖车主）、罚单、划车（每日 5 次、10% 收益）、赛季任务 `parking.park`/`parking.collect`；最大停车数受赛季 Lv16 +1。
- 数据表：`parking_players`、`parking_cars`、`parking_sessions`、`parking_scratch_daily_limits`、`coin_ledger`。
- 依赖：星尘底座、赛季增益与每日任务、车辆图片/车位图渲染。

#### M21 rps（猜拳）
- 指令：`猜拳 @成员 星尘数`、`接受猜拳`、`拒绝猜拳`、`取消猜拳`、`猜拳排行`；开始后双方私聊接收账号发送 `1`/`2`/`3` 或 `石头`/`剪刀`/`布`。
- 功能：群内发起、私聊出拳、超时/平局返还、胜者得双倍赌注、按群统计胜负与胜率排行图。
- 数据表：`rps_stats`、`coin_ledger`。
- 依赖：星尘底座、私聊收发、排行图渲染；对局状态主要在内存。

#### M22 starwish（星轨签屋）
- 指令：`星轨签屋`、`刻印星符4236`、`领取星尘回响`、`我的星轨战绩`（兼容 `我的彩票战绩`）、`我的星轨 [页码]`、`星轨旧盘 [页码]`。
- 功能：上海时区每日 08:00-23:40 共 47 期（08:00 起每 20 分钟一期），4 枚星符 1-6 带 3 条提示，刻印消耗 100 星尘/期/人，揭晓按命中数发放星尘与断界辉尘（0/1/2/3/4 命中 → 星尘 0/400/800/2000/5000，尘 0/1/2/3/4；Lv50 以下只发星尘），懒生成星盘，不依赖常驻定时器。
- 数据表：`starwish_draws`、`starwish_marks`、`coin_ledger`、`item_ledger`。
- 依赖：星尘/道具底座、赛季等级（Lv50 门槛与经验）、`internal/starwish` 领域规则（约 1,118 行）。

#### M23 treasure（秘境夺宝）
- 指令：`秘境`、`选择秘境宠物 [序号]`、`秘境组队 [@群成员]`、`退出秘境组队`、`探索秘境`、`精准探索 [-3~-1或1~3]`、`急救`、`急救队友`、`逃跑`。
- 功能：大富翁式秘境路线（0-34 步、7 个拐点、主线/支线分支 Boss C/B/A/S），行动力 5 点基础、每 20 分钟懒恢复 1 点、赛季 Lv22/Lv51/Lv82 上限提高到 6/7/8；点位事件（急救包、觉醒之力、怪物、星尘），宠物快照参战、战斗机制、双人组队、每日 00:00 重置。
- 数据表：`secret_treasure_explorations`、`secret_treasure_runs`、`secret_treasure_event_progress`、`secret_treasure_battles`、`secret_treasure_battle_members`、`secret_treasure_parties`、`secret_treasure_branch_boss_progress`、`secret_treasure_pet_completion_daily`、`secret_treasure_wild_monster_daily`、`secret_treasure_artifacts`、`coin_ledger`、`item_ledger`。
- 依赖：核心 `internal/treasure`（2,217 行）+ 模块 2,300 行 + 地图渲染、宠物/装备/称号/外观/赛季/法宝/商店/战斗内核；与 `isekai` 同级别的高复杂度副本玩法。

### 3.5 答疑与工具

#### M24 qa（玩法答疑）— 已舍弃
- 指令：`@机器人 [玩法问题]`；管理员：`未审核知识 [页码]`、`查看知识 [记录ID]`、`保留知识 [记录ID]`、`删除知识 [记录ID]`。
- 功能：群聊自然语言玩法答疑：艾特机器人提问，先返回“正在检索……”，基于 15 个玩法模块的人工知识 + 自动生成知识 + 源码索引（Bleve CJK/BM25），`provider=qwen` 或 `provider=hybrid`（Qwen 初步 + Claude CLI 只读源码核验）；引用消息追问、冷却/每日限额/缓存；管理审核自动知识。
- 数据表：`qa_generated_knowledge`。
- 依赖：`internal/qa`（2,226 行）、外部模型服务（千问 API key）与 Claude CLI、旧 Go 源码 AST 索引；此前已暂定不迁移；若要迁移需在 Python 侧重做检索与知识导入。

#### M25 memes（表情包）— 已通过插件接入（2026-12-30）
- 旧指令：`表情包列表 [页码]`（别名 `表情列表`、`表情包制作`）、`表情搜索 [关键词]`（`搜索表情`）、`表情详情 [关键词]`（`表情帮助`、`表情示例`）、`表情包 [关键词] [自己/@用户/图片/文字...]`（`表情生成`、`做表情`、`制作表情`）、`随机表情 [自己/@用户/图片/文字...]`。
- 接入方式：按用户决定直接安装现成插件 `nonebot-plugin-memes` v0.8.1（依赖 `meme-generator` 0.2.3 Rust 生成器），不迁移旧 Go 模块与自定义模板框架（`internal/modules/memes/custom.go`）。
- 自研表情：旧项目唯一自研模板「操」（2/3 头像槽位、头像画在带透明洞的底图下层、自动补发送者头像）已用 Pillow 迁入 `src/plugins/memes_custom.py`，指令 `操 自己` / `操 @某人` / `操 @A @B`；底图复制到 `assets/modules/memes/images/cao.png`、`cao_2targets.png`。
- 指令（插件版，无前缀）：`表情包制作`/`表情列表`/`表情包列表`/`头像表情包`/`文字表情包`、`表情详情 + 关键词`、`表情搜索 + 关键词`、`启用表情/禁用表情 + 关键词`、`全局启用表情/全局禁用表情 + 关键词`、`随机表情 + 图片/文字`、`[我的][全局]<时间段>表情调用统计 [表情名]`、`图片操作`（翻转/旋转/缩放/裁剪/灰度/反相/拼接/gif 等）；制作表情为 `关键词 + 图片/文字/@某人`（支持 `自己`、`@用户id`、回复消息、`#图片名`）。
- 数据表：插件使用独立本地 SQLite（`nonebot_plugin_orm`，`nb orm upgrade` 维护），不与业务 67 表交互。
- 依赖与配置：`.env` 需 `DRIVER=~fastapi+~httpx`（alconna 下载头像/图片需要 httpx 客户端驱动）；`pyproject.toml` 依赖 `nonebot_plugin_memes>=0.8.1` 与 `nonebot2[fastapi,httpx]`；模板字体/图片资源位于 `~/.meme_generator/resources`（约 402MB，首次启动自动校验/下载）；用户级开关与调用统计存于插件 `meme_manager.yml` 与 ORM SQLite。

## 4. 非模块能力与横切依赖

### 4.1 定时任务（`internal/schedule`）

| 任务 | 触发频率 | 说明 |
| --- | --- | --- |
| 赛季重置 | 每分钟检查 active 赛季 `ends_at` | 到点切下一赛季：远征印记（等级×2）、祝福火种、突破返还邮件，卸下并封印装备 30 天，清空旧赛季材料；向有进度群通知新主题 |
| 赛季重置预告 | 每分钟 | 重置前 10 分钟发一次预告，并拒绝裂痕/深渊入口、中止当前队伍和战斗 |
| 周主题轮换 | 每周一 00:00（上海时区） | 向有赛季数据的群发送本周主题与周增益提示 |
| 星愿预约单处理 | 每分钟 | 星门开启时处理 `stock_orders` 的 `PENDING`/`DEFERRED` 预约单，最多 3 次 |
| 被放逐宠物清理 | 每日 | 清理放逐之地过期宠物（`ClearExiledPets`） |
| 秘境每日重置 | 每日 00:00（上海时区） | 清空路线/队伍/战斗/临时物资/每日 Boss 领取进度，按动态上限恢复行动力；保留法宝 |

### 4.2 其他横切能力

- **星尘/背包/道具底座**：`user_accounts`、`user_items`、`coin_ledger`、`item_ledger`、`user_item_effects`、`user_item_daily_uses` 被绝大多数玩法依赖；即使舍弃 `shop` 指令模块，数据层与部分道具使用效果仍被其他保留模块需要。
- **商品注册表**：旧 Go 启动时把代码注册的商品同步到 `goods` 表（先全部置 inactive 再 upsert 当前注册项）；之前约定 Python 侧不做同步，直接沿用数据库现有 `goods` 数据（迁移具体模块时需再核对该模块用到的隐藏/商店商品是否齐全）。
- **群级模块开关**：旧项目存文件 `data/module_switches.json`，按群控制模块启停；新项目用 access-control 实现（数据库独立存储，不动业务表）。
- **管理员权限**：旧配置 `bot.admin_user_ids`、`bot.allowed_group_ids`；新项目用 access-control 配置。
- **图片渲染与素材**：旧项目用 `fogleman/gg` + `go-echarts/v2` + `snapshot-chromedp`，素材在 `assets/common` 与 `assets/modules/*`（`isekai` 69 个、`character` 30 个、`farm` 7 个、`treasure` 5 个、`memes` 4 个、`isekai-tree` 3 个、`parking` 3 个、`season` 3 个、`basic` 2 个、`shop` 1 个）；新项目采用混合渲染——**简单图用 Pillow**（帮助图、排行图、纯文本卡片），**复杂排版图用 htmlrender**（签到卡、商店卡、角色合成图、战报、图鉴、地图长图等 HTML/CSS 页面截图；签到卡毛玻璃方案已定稿，详见 `docs/card-design.md`）。字体随项目放在 `assets/fonts/`；Docker 部署时复杂图需要 Chromium（可用 Playwright 官方镜像或 `playwright install --with-deps chromium`），可接受镜像体积增加。
- **旧 HTTP/gRPC 控制面与 Buf/Wire**：属于旧 Kratos 服务框架，QQ 指令机器人本身不依赖，默认不迁移。

## 5. 数据库表归属速查（当前 67 张表）

| 归属 | 表名 |
| --- | --- |
| 公共/账户（11） | `schema_migrations`、`account_groups`、`user_accounts`、`goods`、`user_items`、`item_ledger`、`coin_ledger`、`user_item_daily_uses`、`user_item_effects`、`system_mails`、`system_mail_items` |
| 商店/交易（1） | `player_shop_listings` |
| 装备（4） | `user_equipment_instances`、`equipment_presets`、`equipment_codex_progress`、`player_equipment_shop_listings` |
| 外观（2） | `user_appearances`、`user_equipped_appearance_parts` |
| 称号 + 赛季（11） | `user_titles`、`user_title_settings`、`season_completion_title_awards`、`seasons`、`season_user_progress`、`season_user_artifacts`、`season_exchange_counts`、`season_user_daily_tasks`、`season_user_daily_xp`、`season_xp_ledger`、`season_user_talents` |
| 宠物 + 深渊（6） | `user_pets`、`user_pet_awakenings`、`user_pet_awakening_daily_uses`、`user_pet_blessings`、`abyss_first_clears`、`abyss_daily_rewards` |
| 抽奖（2） | `lottery_draw_counts`、`daily_exchange_counts` |
| 异界商会（5） | `stock_symbols`、`stock_positions`、`stock_trades`、`stock_orders`、`stock_transfers` |
| 农场（3） | `farm_plots`、`farm_daily_limits`、`farm_logs` |
| 抢车位（4） | `parking_cars`、`parking_players`、`parking_sessions`、`parking_scratch_daily_limits` |
| 猜拳（1） | `rps_stats` |
| 星轨签屋（2） | `starwish_draws`、`starwish_marks` |
| 异界之树（4） | `isekai_tree_caretakers`、`isekai_tree_slots`、`isekai_tree_harvest_counts`、`isekai_tree_pet_harvest_counts` |
| 秘境夺宝 + 法宝（10） | `secret_treasure_explorations`、`secret_treasure_runs`、`secret_treasure_event_progress`、`secret_treasure_battles`、`secret_treasure_battle_members`、`secret_treasure_parties`、`secret_treasure_branch_boss_progress`、`secret_treasure_pet_completion_daily`、`secret_treasure_wild_monster_daily`、`secret_treasure_artifacts` |
| 答疑（1） | `qa_generated_knowledge` |

> 合计：11+1+4+2+11+6+2+5+3+4+1+2+4+10+1 = 67 张表。
> 若某模块被舍弃，**不删除也不修改对应表**，只是新机器人不读写它；沿用现有 schema。

## 6. 取舍结论（2026-12-30 已确认）

- **舍弃（不迁移）**：M06 `deploy`（部署管理）、M07 `testmodule`（测试模块）、M17 `stock`（异界商会）、M24 `qa`（玩法答疑）。对应代码、指令、定时任务与外部依赖（旧 sync-code 脚本、腾讯行情、Qwen/Claude CLI）不再迁移。
- **插件接入**：M25 `memes`（表情包）于 2026-12-30 改用 `nonebot-plugin-memes` 插件直接接入（保留旧模块的 `meme-generator` 思路，使用 Rust 版生成器与官方模板库，不迁移旧 Go 代码与自定义模板）。
- **保留（21 个）**：M01–M05、M08–M16、M18–M23 共 20 个自研模块 + M25 插件接入。其中 M01 `ping`、M02 `help`、M16 `shop`、M03 `basic`、M04 `admin`（模块开关；重置怪物/重置行动力待后续批次）、M05 `gm`（星尘/道具/赛季/测试宠物；行动力/秘境重置待第 6 批）、M12 `season`、M13 宠物子系统（第 3 批）、M14 `isekaitree` 已迁移，其余模块按第 7 节分批重写，跨批待补齐项见第 7.6 节。
- **数据库**：沿用现有 67 张表；被舍弃模块的 `stock_*` 5 张表和 `qa_generated_knowledge` 表**保留不动、不删不改**，新机器人不读写。
- **随舍弃模块去掉的横切项**：`stock.orders.process` 定时任务、行情适配、qa 检索与模型配置。M25 表情包使用插件自带的 `meme-generator` 运行时与资源（`~/.meme_generator/resources`），不再复用旧 Go 的外部 Python 运行时调用。
- **开工对应批次时再确认的小项**：旧 `data/module_switches.json` 的群开关状态是否需要导入。

## 7. 迁移规划（功能重写版）

### 7.1 总原则

1. **迁移功能，不搬代码**：旧 Go 项目只当“功能说明书”——看指令、别名、规则、数值、交互文案、数据表和素材；Python 侧按 NoneBot2 习惯重新设计实现，不照搬 Go 的 `biz/data/core/adapter` 分层、结构体和依赖注入。
2. **能简则简**：优先用现成能力——access-control 做权限与群级模块开关、apscheduler 做定时任务、Pillow 画简单图、htmlrender 画复杂排版图、asyncpg 直接写 SQL、Pydantic 做配置校验、正则规则处理粘连指令；简单功能不引入抽象层。
3. **行为一致优先**：指令名、别名、关键规则、数值和数据库写入语义要和旧机器人一致（库里有线上数据，必须兼容）；内部实现可以更直接，例如旧的内存缓存可以换成内存字典或直接查 SQL。
4. **沿用现有 schema**：67 张表不增不删不改（需加索引/字段先确认）；`goods` 表沿用现有数据，不做旧 Go 的启动期 upsert；SQL 保持事务、`FOR UPDATE` 和唯一约束等并发语义。
5. **每批闭环**：每批开工前先确认范围；完成后给 nonebug 测试 + 独立测试库集成测试 + 真机冒烟结果，再进入下一批。

### 7.2 目录与公共部分（按需建立）

```text
src/
  isekai/                 # 少量真正共享的能力
    db.py                 # 已有：asyncpg 连接池
    render.py             # 已有：Pillow 绘制工具（字体/换行/PNG）+ htmlrender 复杂图封装
    ...                   # 按需增加：上海时区工具、星尘/背包通用操作、公用模型等
  plugins/
    ping.py help.py       # 已有
    ...                   # 每个保留模块一个插件；大模块用目录拆子文件（如 isekai/pet.py、rift.py、abyss.py）
assets/                   # 从旧项目按模块搬运的图片/字体/素材
tests/                    # nonebug 单测 + 独立测试库集成测试
```

- 不做通用 Repository 框架：每个模块直接写需要的 SQL，公共的星尘/背包/流水操作收敛成少量函数。
- 插件填 `PluginMetadata` 即可被 `帮助` 自动列出；群级开关、管理员权限、GM/部署私聊限制都用 access-control 配置。
- 大模块 `isekai` 拆成宠物、裂痕、深渊等子文件，但对外仍可作为一个「异世界」模块展示与开关。
- 定时任务只保留 5 个：赛季重置、重置前 10 分钟预告、周主题轮换、被放逐宠物清理、秘境每日 00:00 重置；`stock.orders.process` 随 M17 去掉。
- 道具使用效果用“道具别名/ID → 异步处理函数”注册表：各模块在自己的插件里注册，shop 的 `使用道具` 统一查表分发；未接入的效果给明确提示。
- 图片按复杂度选择渲染方式：**简单图用 Pillow** 直接绘制（字体已打包在 `assets/fonts/`）；**复杂排版图用 htmlrender**（HTML/CSS + Chromium 截图），参考旧图布局和旧项目素材重写，不移植 `gg`/go-echarts 代码。HTML 模板不引用外网资源，字体/背景用项目内资源或内嵌数据。
- 粘连参数指令（`刻印星符4236`、`更换称号颜色#ffffff`、`我的装备2`、`移形换影4`、`装备称号1` 等）用正则规则或消息规则处理。

### 7.3 分批计划

| 批次 | 主题 | 范围（保留模块/能力） | 前置 |
| --- | --- | --- | --- |
| 第 0 批 | 已完成 | 基础设施、ping、help、SnowLuma 真机、PG18 + 备份数据 | - |
| 第 1 批 | 经济底座 + 商店/邮箱 + 签到 | 星尘/背包/道具/商品/邮件/交易通用操作；M16 `shop`、M03 `basic` | 第 0 批 |
| 第 2 批 | 赛季体系 + 管理/运维（已完成代码与测试，待真机验收） | M12 `season` 全部 + 3 个赛季定时任务；M04 `admin`（模块开关等）；M05 `gm`（星尘/道具/赛季） | 第 1 批 |
| 第 3 批 | 宠物 + 异界之树（已完成代码与测试，待真机验收；分 3a 宠物核心、3b 宠物进阶与异界之树） | M13 宠物子系统（召唤/封印/放逐/收养/图鉴/觉醒/祝福/移形换影/动态技能命令）；M14 `isekaitree`；被放逐宠物清理任务；宠物与异界之树道具效果 | 第 1、2 批 |
| 第 4 批 | 角色养成与展示 | M09 `appearance`、M10 `equipment`、M11 `title`、M08 `character`；补齐移形换影装备方案、破封石/赛季装备封印道具、双满级称号、宠物有效属性与同源标识展示、角色属性汇总 `calc_stats` | 第 2、3 批 |
| 第 5 批 | 抽奖 + 秘境法宝 + 异界裂痕/深渊副本 | M18 `lottery`、M15 `treasure_artifact`、M13 副本部分（异界裂痕 + 深渊）；admin 重置怪物；接入宠物动态技能/觉醒战斗、双倍经验/胶囊消耗、重置预告中止副本（GM 测试宠物已在 3a 完成；建议开工前确认拆 5a/5b） | 第 1–4 批 |
| 第 6 批 | 独立玩法 + 收尾 | M21 `rps`、M22 `starwish`、M20 `parking`、M19 `farm`、M23 `treasure`；GM 行动力/重置秘境、admin 重置行动力、每日任务 +2 行动力回调、各玩法日常任务埋点、秘境每日重置任务与对应道具效果；全量回归 | 第 1–5 批 |

#### 第 1 批：经济底座 + 商店/邮箱 + 签到

- **功能范围**：
  - 通用底座：按 `group_id + qq_id` 的星尘账户、背包物品、商品购买与每日限购、道具使用、星尘排行、赠送星尘/道具、个人商店上架/购买/下架、系统邮件查看领取。
  - M03 `签到`：签到星尘、10 点赛季经验、首次签到新手大礼包、签到图与引导文案。
  - M16 `shop` 全部指令（含 `我的邮箱` 等）。
- **重写方式**：先把「加减星尘 + 背包增减 + 流水」「商品目录/别名」「道具效果注册表」做成简单函数；商品目录直接只读使用 `goods` 表在售数据（不做启动同步，不使用 `goods.icon`）；签到图与商店卡均走已定稿的 **htmlrender 毛玻璃卡方案**（规范见 `docs/card-design.md`）；依赖宠物/装备/农场/秘境的道具效果先返回提示且不扣道具，随对应批次注册。
- **子批进度**：
  - **1a（已完成并上线，2026-12-30）**：`src/isekai/economy.py`（星尘/背包/流水/持久化每日限购/邮件领取）、`src/isekai/item_effects.py`（道具效果注册表与事务扣减）、`src/plugins/shop.py` 的 `商店`（猫耳毛玻璃卡+翻页）、`我的星尘`（别名 `我的金币`）、`我的道具`、`购买道具`、`使用道具`、`我的邮箱`、`领取邮件`。修正点：数字序号统一 1-based（旧 `我的道具` 从 0 开始为 bug）；每日购买限购由内存改为按上海自然日查 `item_ledger` 流水；未注册道具效果不再删除玩家道具。
  - **1b（已完成代码与测试，待真机验收，2026-12-30）**：`src/plugins/shop.py` 新增 8 条指令并更新 usage：`赠送星尘`、`赠送道具`、`上架道具`、`我的商店`、`查看商店`、`购买玩家道具`、`下架道具`、`星尘排行`（解析 @ 段与参数，文案/错误与旧版一致）。
    - `economy.py`：`transfer_gold`/`transfer_item` 双方账户按 qq_id 排序 ensure 防死锁，写 `TRANSFER_OUT`/`TRANSFER_IN`（`source='player_trade'`）；个人商店上架扣背包写负 `PLAYER_SHOP_LIST`，同商品追加合并数量并覆盖单价，下架返还写 `PLAYER_SHOP_CANCEL`，购买写买家 `PLAYER_SHOP_BUY`、卖家 `PLAYER_SHOP_SELL`（`source='player_shop'`）与 `item_ledger` `PLAYER_SHOP_BUY`（`gold=cost`）；校验自交易/无效成员/数量/单价/库存/余额及 `price*quantity` int64 溢出回滚。`list_player_shop` 为只读查询（不再像旧版读时创建账户）。
    - `src/isekai/rank_card.py`：Pillow 深色排行图（宽 900 动态高度、行高 64、前三金/银/铜徽章、当前排名行金边高亮、圆形 QQ 头像 3s 超时 + 96px JPEG 缓存 600s/512 条、失败或缺失剪影占位；昵称优先群名片、其次 QQ 昵称，经 `get_group_member_info` 并发获取并缓存，超长省略号截断，获取失败回退 `QQ 号`）；拉取/渲染异常回退 `format_gold_rank_text` 文本（同样显示昵称）。分辨率与排版见 `docs/card-design.md` 第 4 节，预览 `prototypes/rank-card-preview.png`。
    - 测试：`tests/test_shop.py` 覆盖解析/格式化、nonebug @ 消息指令、排行图真实 Pillow 渲染、昵称获取优先级与缓存、排行图失败与空榜；`tests/test_economy_db.py` 新增真实 PG 集成测试（转星尘/转道具与流水、上架合并/购买/售罄下架/下架返还、校验与回滚、排行并列排序与新账户兜底），测试清理显式删除测试群 `player_shop_listings`；全套 33 pytest 通过，ruff format/check 通过。
  - **1c（已完成代码与测试，待真机验收，2026-12-30）**：正式签到替换假签到预览，新增 `src/isekai/signin.py`、`src/isekai/season.py`，重写 `src/plugins/signin.py`。
    - 签到：按上海自然日，发放星尘 +100（`coin_ledger kind='GET' source='signin'`），同日重复签到不重复发奖；首次签到与已签到老玩家补领新手礼包（星尘 3000 + 召唤阵×2、异界萝卜×5、月光番茄×3、星辉南瓜×1、双倍经验卡(4次)×3、体力药水×5，写 `SIGNIN_NEWBIE_GIFT` 流水与 `user_item_effects` 标记，任一已存在即视为已领防重复）；引导文案与旧版逐字一致。新账户沿用 `user_accounts.gold` 默认 100，故首次签到后余额 3200。
    - 最小赛季经验：`grant_season_xp` 对齐旧 `GrantXP` 的基础经验语义，每日普通经验上限 90、等级曲线（1–9 级 10 / 10–89 级 30 / 90–99 级 120，满级 100 总经验 3690），写 `season_user_progress`/`season_user_daily_xp`/`season_xp_ledger`，含 50 级神器解锁提示；日常任务与称号留第 2 批。赛季查询/发放失败不阻塞签到。
    - 签到卡：三张底图每次随机（预压 JPG，输出 262–320KB）；展示真实状态、奖励、余额、累计天数、赛季名、本周打卡（按 `coin_ledger` 实际签到日期）；模板新增 `__WEEK_COUNT__`，提示改「每日签到点亮一格」；预览 `prototypes/signin-card-preview.jpg`。
    - 测试：`tests/test_signin.py`（文案、卡片 HTML、底图选择、nonebug 成功发图+附文、已签到不授经验、渲染回退、容错）、`tests/test_season.py`（等级曲线与文案）、`tests/test_signin_db.py`（真实 PG：首次签到与礼包、同日幂等、老玩家补领、三种已领判定、每日上限/次日重置、满级截断、50 级提示、本周签到查询）；全套 55 pytest 通过，ruff format/check 通过。
- **说明**：签到要发赛季经验，因此本批包含最小赛季经验发放（等级/经验曲线 + 每日普通经验上限写入）；完整赛季规则放第 2 批。
- **验收**：nonebug 覆盖指令解析、数量/权限校验；测试库验证购买、每日限购、赠送、个人商店、邮件、签到礼包的事务与幂等；真机实测签到、商店、购买/使用道具、赠送、邮箱。

#### 第 2 批：赛季体系 + 管理/运维

- **功能范围**：
  - M12 `season`：`赛季`、`我的赛季`、`今日任务`、赛季神器全部指令、`赛季商店`/`赛季兑换`；赛季等级经验、每日任务、增益表、神器强化/洗练/突破、双满级检测；赛季重置（结算/封印装备/清理旧材料）、重置前预告、周主题轮换 3 个定时任务。
  - M04 `admin`：`关闭/开启全部模块`、`关闭/开启模块`（用 access-control 按群开关，不照搬 JSON 文件）；`重置怪物`、`重置行动力` 在对应模块上线时补。
  - M05 `gm`：`GM赠送星尘`、`GM赠送道具`、`GM回收道具`、`GM重置赛季`（测试宠物已在第 3 批 3a 完成；`GM获取行动力`、`GM重置秘境` 留第 6 批）。
  - M06 `deploy` 与 M07 `testmodule`：用户已确认不需要，不迁移。
- **重写方式**：赛季规则集中为一组纯函数 + 数据操作，供所有模块查询增益；重置逻辑写成可重复执行的服务函数，定时任务与 GM 重置共用；测试环境支持干跑。
- **完成情况（2026-12-30，代码与测试完成，待真机验收）**：
  - **M12 `season`**：
    - 规则与数据：`src/isekai/season.py`（等级/经验曲线、每日普通经验、每日任务、增益与主题轮换、重置预警/到期/赛季 ID 推导、全部文案格式化）、`src/isekai/artifact.py`（三类神器、强化/洗练/突破/切换、词条与随机、状态图映射）、`src/isekai/season_shop.py`（13 项赛季兑换、限购、远征印记余额、错误文案）、`src/isekai/season_reset.py`（事务化重置：结算邮件、装备卸下/清附魔/封印 30 天、回收旧赛季材料）。
    - 指令（`src/plugins/season.py`）：`赛季`、`我的赛季`、`今日任务`、`赛季神器`、`切换神器`（别名 `切换赛季神器`）、`强化神器`、`突破神器`、`洗练神器词条`、`赛季商店`（别名 `遗产商店`/`远征商店`）、`赛季兑换`（别名 `远征兑换`/`遗产兑换`）；`赛季神器`/`切换神器` 支持 30 秒对话选择、取消与超时，选中神器状态回复附带旧图转存的压缩 JPG（`assets/modules/season/images/sq_*.jpg`）。
    - 定时任务（`src/plugins/season_jobs.py`，APScheduler 3 / Asia/Shanghai）：`isekai.season.reset` 每分钟检查到期（受自动重置开关控制）、`isekai.season.reset_warning` 每分钟检查重置前 10 分钟并内存去重、`isekai.season.weekly_theme_rotation` 每周一 00:00；群通知发送失败只记日志，不中断其他群。
    - **旧赛季数据策略**：不清理、不转换、不迁移任何旧赛季历史行；新赛季从新 ID 开始（`season_0 -> season_1` 等）。为避免重启后自动把已过期的旧 `season_0` 切走，`ISEKAI_SEASON_AUTO_RESET_ENABLED` 默认/当前为 `false`，仅由管理员私聊 `GM重置赛季`（或显式开启自动重置）触发切赛季；`reset_season` 只将当前 active 置为 ended 并插入新 active，旧进度/神器/流水保留。
    - 说明：双满级称号检测与发称号依赖第 4 批 `title` 模块，按计划留到第 4 批接通；本批已完成神器满级/突破数据与重置时的装备封印/解封参数写入。
  - **M04 `admin`**（`src/plugins/admin.py`）：`关闭全部模块`、`开启全部模块`、`关闭模块`、`开启模块`（群内/管理员私聊；模块名支持 ID/中文名、大小写与括号；按群调用 access-control `qq:g<群号>` 持久化开关，不再写 JSON；管理员模块不可关闭；批量操作失败统一提示）；`重置怪物`、`重置行动力` 先返回“暂不可用”占位，随对应模块批次补真实逻辑。管理员白名单取 `ISEKAI_ADMIN_USER_IDS`，为空回退 NoneBot `superusers`；`ISEKAI_ALLOWED_GROUP_IDS` 为空不限制群。
  - **M05 `gm`**（`src/isekai/gm.py`、`src/plugins/gm.py`，无帮助菜单元数据）：`GM赠送星尘`（别名 `GM赠送金币`，`@成员` + 非零 int64，可负；写 `GM_ADJUST`/`gm` 流水，允许负余额，同步累计 earned/spent）、`GM赠送道具`（支持 `@成员`、道具名可含空格、数量 1-999；已有在售道具直接发，不存在时创建 `unregistered:<名称>` 隐藏/未激活/0 价未注册道具并复用）、`GM回收道具`（按名称精确匹配或 1-based 背包序号；数量归零删除 `user_items` 行；写 `kind='gm'` 负流水）、`GM重置赛季`（仅管理员私聊；不带参数按 `season_0 -> season_1` 生成下一赛季，带 `[赛季ID] [赛季名称]` 显式重置；与定时任务共用 `reset_season`）。非管理员静默不回复；测试宠物已在第 3 批 3a 完成，行动力/秘境重置留第 6 批。
  - **测试与验证**：新增 `tests/test_season.py` 扩展、`test_artifact.py`、`test_season_shop.py`、`test_season_jobs.py`、`test_season_plugin.py`、`test_admin.py`、`test_gm.py`、`test_gm_db.py`（真实 PG 仅使用测试群/测试账号并在前后清理，验证星尘/道具/未注册商品/按名与按序号回收/校验错误）；全套 **120 pytest 通过**，`ruff format/check` 通过；重启后 `admin`/`season`/`season_jobs`/`gm` 等插件加载成功、OneBot 2377821728 已连接、8080 监听、错误日志为空。
  - **验收**：赛季各指令 nonebug；测试库干跑重置并验证幂等、邮件、清理；真机验证 `赛季`、`我的赛季`、`今日任务`、模块开关。

#### 第 3 批：宠物 + 异界之树

- **功能范围**：M13 宠物子系统全部指令（`我的宠物`、`宠物图鉴`、`技能图鉴`、`我的觉醒`、`觉醒图鉴`、`我的祝福`、`我的封印`、`召唤宠物`、`封印宠物`、`移形换影`、`放逐宠物`、`放逐之地`、`收养宠物` 及动态技能指令）；M14 `异界之树` 全部 8 条指令；每日被放逐宠物清理任务；宠管道具（召唤阵、经验胶囊等）。
- **重写方式**：宠物定义、形态/经验、技能与觉醒、祝福按旧规则重写为纯函数与配置数据；`移形换影` 的装备方案部分留第 4 批接通；异界之树照看/生长按时间懒结算，不设定时器。
- **完成情况（2026-12-30，分 3a/3b，代码与测试完成，待真机验收）**：
  - 3a 宠物核心：`src/isekai/pet.py`、`pet_codex.py`、`src/plugins/pet.py`、`pet_jobs.py`，覆盖宠物定义/形态、图鉴、召唤/封印/放逐/收养等指令；`GM获取测试宠物` 同步完成。
  - 3b 宠物进阶与异界之树：`src/isekai/pet_progression.py`、`pet_items.py`、`isekai_tree.py` 与 `src/plugins/isekai_tree.py`，覆盖宠物进阶/觉醒数据、宠物与异界之树道具效果注册（召唤阵、封印胶囊、转生石、觉醒石/觉醒之力、遗忘药水、双倍经验卡、赛季经验卡、经验胶囊、移形换影、祝福火种、辉尘祝福、经验果实等）、异界之树全部指令与偷果结算；被放逐宠物清理定时任务已接通。
  - 已知留后续：`移形换影 [封印序号] [装备方案序号]` 当前先执行封印切换，遇到非 0 装备方案时抛错并回滚，回复未开放文案且不扣道具；宠物动态技能/觉醒指令已注册但统一返回无进行中战斗，待第 5 批接入战斗；`我的宠物`/`我的封印` 暂未展示装备后的有效生命、同源标识与战斗阵亡提示，待第 4 批 `calc_stats` 接入。完整清单见第 7.6 节。
  - 测试与验证：全套 **219 pytest 通过**，`ruff format/check` 通过；机器人已重启加载新插件并验证 OneBot 连接。
- **验收**：nonebug + 测试库事务覆盖召唤/封印/放逐/收养/收果/偷果；宠物关键数值样例与旧版一致；真机冒烟 `我的宠物`、`宠物图鉴`、`异界之树`。

#### 第 4 批：外观 + 装备 + 称号 + 角色展示

- **功能范围**：M09 `appearance`、M10 `equipment`、M11 `title`、M08 `character` 全部指令；角色属性汇总（`我的属性`）与合成图（`我的角色`）；补齐与前面批次的联动（移形换影装备方案、赛季封印/破封石、双满级称号发放、相关道具效果）。
- **重写方式**：装备词条/同源之力/方案/图鉴规则重写；角色属性用一个集中的 `calc_stats` 汇总；角色图属于复杂合成图，用 htmlrender 排版绘制（参考旧图布局，不搬 Go 绘制代码）；简单数值图可用 Pillow；素材从旧项目搬入。
- **验收**：指令全覆盖；属性/同源/上限/溢出等关键样例与旧版一致；图片渲染正常；真机冒烟。

#### 第 5 批：抽奖 + 秘境法宝 + 异界裂痕/深渊副本

- **功能范围**：M18 `lottery`（四池抽奖/保底、深渊商店/兑换）；M15 `treasure_artifact`；M13 副本部分（异界裂痕：怪物、组队、讨伐、掉落/MVP；深渊副本：特殊机制、周首通、每日奖励）；admin 重置怪物（GM 测试宠物已在第 3 批 3a 完成）。
- **重写方式**：战斗做成一套可复用的回合/状态机（基于角色+宠物属性快照），裂痕、深渊、后续秘境共用；怪物/技能/Boss 机制用配置数据 + 小函数表达，不照搬 Go 的大量分支；怪物库存按旧行为放内存。
- **拆分建议**：本批最重，开工前确认是否拆成 **5a（抽奖 + 法宝 + 裂痕）** 与 **5b（深渊副本与特殊机制）**。
- **验收**：抽奖概率与保底边界测试、事务一致性；战斗流程 nonebug 模拟；关键 Boss 机制逐项真机验证。

#### 第 6 批：独立玩法 + 收尾

- **功能范围**：M21 `rps`、M22 `starwish`、M20 `parking`、M19 `farm`、M23 `treasure`；GM 获取行动力/重置秘境、admin 重置行动力；秘境每日 00:00 重置任务；全量回归。
- **建议顺序**：`rps`（最简单，验证经济+私聊交互+排行图）→ `starwish` → `parking` → `farm` → `treasure`（最复杂，依赖宠物/装备/法宝/战斗内核）。独立小玩法也可在任意批次间提前插入，不影响依赖关系。
- **收尾**：所有保留指令真机回归；确认旧群开关是否导入；整理运行/部署说明。

### 7.4 测试与验收

- nonebug：每个插件的命令匹配（含粘连参数、@成员、私聊）、权限与边界参数。
- 集成测试：使用独立测试库（如 `isekai_bot_test`，从当前库复制 schema 与少量数据），不直接写现在这份 `isekai_bot` 备份数据。
- 数值核对：宠物/战斗/装备/赛季等有精确数值的部分，只针对关键样例与旧行为对齐，不逐行搬旧测试。
- 真机冒烟：每批用 `scripts/restart-bot.ps1` 重启后在测试群/私聊逐条验证；日志与源码不出现 token、口令。
- 质量检查：`ruff`、`pyright`、`pytest`。

### 7.5 风险与注意点

- 跨模块耦合重的部分（shop 道具效果、赛季任务/增益、角色属性）：公共规则收敛成少量共享函数，其余按模块拆开，避免循环依赖。
- `goods` 表不做启动 upsert：迁移各模块前先核对该模块用到的商品在库中存在且数据符合预期。
- 跨批联动的功能（装备封印、移形换影、双满级称号等）先留接口，依赖批次完成后再接通联调；集中清单见第 7.6 节，开工对应批次时逐项销账。
- 战斗/副本（第 5 批与 `treasure`）复杂度最高：机制逐个实现逐项验收，必要时拆批。
- 图片素材重画是工作量集中区：先保证信息完整可用，再逐步美化；简单图用 Pillow，复杂排版用 htmlrender。
- Docker 部署图片能力：Pillow 无额外系统依赖；htmlrender 需要 Chromium，Dockerfile 可基于 Playwright 官方 Python 镜像或执行 `playwright install --with-deps chromium`，并补中文字体（或用项目 `assets/fonts/`），镜像会增大（约 1GB 级别），注意非 root 运行或 Chromium `--no-sandbox` 配置。

### 7.6 跨批待补齐与跨模块联动清单

> 用途：集中记录“前批先落地、依赖后续模块完成后再补齐/接通”的事项，以及对照旧代码审计发现的缺口。每批开工前先逐项核对，补齐后在条目后标注完成状态；只影响新数据或新交互的，注意不要改动旧赛季已有行。

#### 7.6.1 当前已知、不依赖后续批次的缺口

当前无。以下两项已于 2026-12-31 修复并补回归测试：
- 每日任务：从 `_TASK_CATALOG` 移除已舍弃的 `stock.star_domain.observe`、`stock.contract.buy`，任务目录保留 14 项，不再抽到无法完成的任务。
- 被动道具提示：`use_item` 改为先返回显式 `use_hint` 再做被动拒绝；补注册 `远征印记`、`断界辉尘` 的旧提示文案，带参数主动使用时仍按被动拒绝且不扣道具。

#### 7.6.2 第 4 批需补齐（外观 + 装备 + 称号 + 角色展示）

| 待补齐项 | 现状 | 补齐要求 |
| --- | --- | --- |
| 移形换影装备方案 | `src/isekai/pet_items.py` 的 `use_shadow_shift` 在 `preset_index > 0` 时先执行封印切换、再抛 `EquipmentUnavailableError` 回滚，回复“装备方案暂时无法切换，移形换影未消耗。” | 装备方案完成后在同一事务校验并应用方案；保留 `InvalidPresetNameError`、`PresetNotFoundError`、`PresetUnavailableError` 的分类文案；成功文案提及方案部分与旧版一致 |
| 破封石 / 赛季装备封印道具 | 赛季重置已写入装备卸下、清附魔、封印 30 天及解封参数；`isekai-unseal-stone` 未注册使用效果 | 注册破封石：按指定装备序号推进解封进度 +1，前置校验与文案对齐；与装备详情/当前装备展示打通 |
| 双满级称号 | `season_completion_title_awards` 表保留，但无检测/发奖逻辑，M11 `title` 尚未实现 | 实现称号指令与双满级检测（赛季 Lv100 + 神器 Lv30）；在 `grant_season_xp`/`grant_special_xp` 处接入发奖，按群排名发放 `S{赛季}国服第一/第二/第三`、`S{赛季}王者`，写入 `season_completion_title_awards` 并通知旧版文案 |
| 角色属性汇总 `calc_stats` | 目前只有宠物/树局部属性；旧版合并默认属性、赛季天赋/等级/主题、神器（含法宝生效百分比与护盾压制）、装备/图鉴（同源附魔双倍）、外观特殊效果（佐助系列总伤害 +5%）、祝福、战斗法宝临时增益，并考虑出场宠物类型/系列 | 集中实现为统一属性入口，供 `我的属性`、`我的宠物`、`我的角色`、异界之树与第 5/6 批战斗复用；支持法宝生效百分比、护盾压制与临时战斗增益参数 |
| 宠物有效属性展示与阵亡提示 | `src/plugins/pet.py` 调用 `format_active_pet(view)` 未传有效生命上限、同源标识与阵亡提示；`我的封印` 使用基础生命而非有效生命 | 第 4 批接入 `calc_stats` 后传入有效生命、同源标识；战斗内/外阵亡提示对齐旧版（战斗内：`当前出场宠物已阵亡，请先使用星辉南瓜复活，或封印后召唤其他有生命值的宠物。`） |
| 异界之树偷果攻击属性 | `isekai_tree._role_stats_for_pet_tx` 已合并赛季等级/主题/天赋/神器，但未合并装备/图鉴属性 | 补装备与同源之力，保持与旧 `CombinedRoleStatsProvider` 一致；回归偷果伤害样例 |
| `我的角色` 特效展示与效果键 | 角色图未实现；旧版展示双倍经验卡剩余、经验胶囊进度/剩余、龙息辣椒剩余；新代码缺 `isekai.experience_capsule_progress` 常量/读写 | 按旧键对齐 `user_item_effects`（`isekai.double_monster_pet_xp`、`isekai.experience_capsule_active`、`isekai.experience_capsule_progress`、`farm.dragon_pepper_attack_boost` 等），在 `我的角色` 中展示 |
| 外观/装备/角色相关未注册道具 | `isekai-ninja-tool-choice-box`（佐助身体/头部外观、限定召唤阵与火影随机召唤阵自选）、`isekai-starlight-choice-box-1`（3 个外观自选，重复外观按旧规则折算）、`isekai-abyss-equipment-chest-c/b/a/s`（随机品质装备）、`isekai-enchant-gem`（洗练附魔提示）、`isekai-unseal-stone`、`isekai-stamina-potion`（可批量 +1 体力）未注册 | 第 4 批按旧规则注册效果：箱体二次确认/重复折算、装备宝箱随机品质、洗练提示、破封石、批量体力药水；深渊宝箱的实际掉落在第 5 批接入，但道具效果随装备模块先行注册；每项补解析/扣减/提示测试 |

#### 7.6.3 第 5 批需补齐（抽奖 + 秘境法宝 + 异界裂痕/深渊）

| 待补齐项 | 现状 | 补齐要求 |
| --- | --- | --- |
| 宠物动态技能/觉醒战斗接入 | 动态技能与觉醒指令 matcher 已注册，但目前统一回复无进行中战斗；冷却、觉醒每日次数等未接战斗 | 战斗内核接入技能/觉醒/嘲讽/状态，校验冷却、觉醒每日使用次数、宠物存活与阵亡提示；关键数值与技能图鉴一致 |
| 双倍经验卡/经验胶囊战斗消耗 | 使用卡片已写入 `isekai.double_monster_pet_xp`、`isekai.experience_capsule_active`（旧版还有 `isekai.experience_capsule_progress`）；暂无怪物战斗消费逻辑 | 怪物战斗结算时消耗双倍经验次数、推进/完成经验胶囊充能并按旧规则落库；与第 4 批 `我的角色` 读取同一批键名 |
| `admin 重置怪物` | `src/plugins/admin.py` 仍为占位“怪物数量重置暂不可用。” | 裂痕/深渊内存怪物库存上线后实现重置，回复旧版统计文案：`已重置怪物数量：异界裂痕 X 个群，深渊副本 Y 个群。` |
| 重置预告/赛季重置中止副本 | `season_jobs` 预告任务只发通知并内存去重，但预告文案声称“裂痕和深渊入口已暂时关闭；如有进行中的副本队伍或战斗，已中止。” | 第 5 批提供入口关闭与中止队伍/战斗接口；`run_season_reset_warning_job` 和 `reset_season`（含管理员 `GM重置赛季`）都调用，避免预告后仍可进入或残留战斗 |
| 抽奖/法宝/裂痕/深渊未注册道具 | `secret-treasure-artifact`（随机法宝认可，产生动态 `secret-treasure-artifact:*` 认可道具并覆盖当前法宝、带到期时间）、`isekai-rift-breath`、`isekai-fire-will`、`isekai-abyss-fragment`、`isekai-end-abyss-chest`（Lv50+ 奖励）未注册 | 按旧 `UseHint`/被动提示、动态商品解析与到期覆盖、终渊宝箱奖励注册；同时核对 `goods` 表动态商品记录策略与抽奖保底产出 |
| 日常任务埋点（抽奖/裂痕） | 目录已有 `lottery.rift_echo.listen`、`isekai.rift.defeat.green_water_spirit`/`zombie_mushrooms`/`forest_lord`，尚无触发点 | 抽奖/裂痕结算成功后按对应 key 与基础经验调用 `grant_season_xp`；触发条件、次数上限与旧版一致 |
| 法宝生效百分比与战斗主动效果 | 第 4 批 `calc_stats` 预留法宝参数，但法宝主动技能、1 小时冷却、团队增益、护盾压制（生效 0%）尚未实现 | 第 5 批实现法宝主动/被动与战斗状态衔接，裂痕/深渊按旧规则传入生效百分比，复用 `calc_stats` |

#### 7.6.4 第 6 批需补齐（独立玩法 + 收尾）

| 待补齐项 | 现状 | 补齐要求 |
| --- | --- | --- |
| 日常任务 +2 行动力回调 | 旧 `treasure.Usecase.OnDailyTaskCompleted` 在每日任务领取时 +2 行动力；新 `grant_season_xp` 无回调/返回字段，但奖励文案仍写 +2 行动力 | 第 6 批为 `season` 提供任务完成回调/返回值（或事件钩子），`treasure` 在领取任务奖励时增加行动力并落库，补跨模块测试 |
| `GM获取行动力` / `GM重置秘境` | `src/plugins/gm.py` 尚未注册这两条指令；旧版分别为群内查询/补充行动力与管理员私聊重置秘境 | 第 6 批随 `treasure` 实现：重置秘境清理路线/队伍/战斗/每日奖励进度并保留法宝，权限与文案对齐旧版 |
| `admin 重置行动力` | `src/plugins/admin.py` 仍为占位“秘境行动力重置暂不可用。” | 按 `secret_treasure_explorations` 动态上限恢复满行动力，回复旧版统计文案 |
| 秘境每日 00:00 重置任务 | 计划内 5 个定时任务当前只有赛季 3 个 + 被放逐宠物清理 1 个，秘境重置尚未创建 | 增加 `isekai.treasure.daily_reset`（Asia/Shanghai 00:00）：清路线/队伍/战斗/临时物资/每日 Boss 领取进度，按动态上限恢复行动力，保留法宝；补测试与日志 |
| 农场/停车/星轨日常任务埋点 | 目录已有 `farm.harvest`/`farm.plant`/`farm.water`/`farm.steal`/`farm.order.submit`、`parking.park`/`parking.collect`、`starwish.mark`/`starwish.claim`，尚无触发 | 各玩法在成功结算后调用 `grant_season_xp`，触发条件与基础经验对齐目录及旧版 |
| 农场/星轨/寻宝未注册道具 | `farm-crop-isekai-radish`（25% 最大生命，最低 100）、`farm-crop-moon-tomato`（50%，最低 250）、`farm-crop-star-pumpkin`（100%，最低 500；怪物战斗中仅它可复活）、`farm-crop-dragon-pepper`（设置 2 次攻击增益）、`farm-guard-vicious-dog`/`farm-guard-mad-dog`（5 次/8 小时、互相替换、医药费 500/1000）、`farm-seed-isekai`（被动无使用效果）、`isekai-action-power-potion`（可批量，每个 +2 行动力）、`starwish-starlight-shadow`（星光回响提示）、`secret-treasure-token`（旧提示“寻宝令牌玩法开发中，暂不支持使用。”）未注册 | 第 6 批注册对应效果与提示；回血/复活需区分战斗内外与怪物战斗限制；守卫/辣椒效果键与第 4/5 批读取一致（`farm.dragon_pepper_attack_boost`、`farm.vicious_dog_guard`、`farm.mad_dog_guard`）；被动提示与 7.6.1 联动 |
| 秘境战斗与宠物/法宝联动 | `treasure` 尚未实现，依赖第 4 批 `calc_stats`、第 5 批战斗内核、法宝主动、双倍经验/胶囊与复活规则 | 复用统一属性与战斗内核，验证宠物技能/觉醒、阵亡提示、回血复活、法宝效果、赛季重置中止均生效 |

#### 7.6.5 已补齐项与统一检查口径

已完成的跨批前置（避免重复开工）：
- `GM获取测试宠物` 已接通（3a）。
- 被放逐宠物清理定时任务已接通（3b）。
- 赛季重置时的装备卸下、清附魔、封印 30 天与解封参数数据写入已完成（第 2 批）；破封石道具用法留第 4 批。
- 召唤阵/封印胶囊/转生石/觉醒石/觉醒之力/遗忘药水/双倍经验卡/赛季经验卡/经验胶囊/移形换影（封印部分）/祝福火种/辉尘祝福/经验果实等宠物、赛季、树道具效果已注册（第 2、3 批）。
- 第 3 批后补修（2026-12-31）：移除赛季每日任务中的 `stock.*` 两项；恢复被动道具 `use_hint`（`远征印记`、`断界辉尘`），补回归测试。
- 异界之树攻击属性已合并赛季等级/主题/天赋/神器（还差装备，见 7.6.2）。

每批完工/开工检查口径：
- 任何新模块调用 `grant_season_xp` 必须使用任务目录中的 key，核对基础经验、每日上限和触发条件。
- 任何新道具效果都要在 `register_item_effect` 注册；被动道具的 `use_hint` 不能被通用被动拒绝覆盖。
- 战斗/属性统一走 `calc_stats`，显式传入法宝生效百分比、护盾压制、出场宠物类型/系列与临时增益。
- 裂痕/深渊/秘境入口需响应赛季重置预告的关闭与中止；新区启用的定时任务要同步补测试与启动日志。
- `user_item_effects` 跨模块读取的键名必须与旧版一致。

### 7.7 下一步

第 3 批（3a 宠物核心、3b 宠物进阶与异界之树）代码与测试已完成（全套 **219 pytest 通过**，`ruff format/check` 通过），机器人已重启加载新插件；7.6.1 的两个缺口已修复。等待你在测试群验收第 2、3 批（赛季、模块开关、GM 测试宠物、宠物与异界之树相关指令）。验收通过后再对齐第 4 批（外观 + 装备 + 称号 + 角色展示）的范围并开工。
