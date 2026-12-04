---
name: spe-product-image
version: 1.0.0
description: 用 SPE 自家的生图能力做 Ozon 商品图——白底图、卖点图（旧版卖点图）、场景图、特写图、A+详情图、尺寸图，以及 AI 套图工坊（两阶段：分析→规划→出图，板块可选）。当用户要生图、做 Ozon 主图/套图/详情图/活动图、要白底合规图、要俄文卖点图、给一条 1688 链接或 Ozon 链接直接出套图、上传商品图出图、或要把生成图上架/换到 Ozon 商品上时使用本技能。走 SPE 自己的后端（zenmux / seedream 引擎，可管理员热切），按租户积分计费，产物托管在 cdn.oxsm.gz.cn 的公网地址。不依赖任何外部第三方生图服务。
---

# SPE 自家生图：Ozon 商品图 / 套图

两种产出路径，都走 SPE 自己的后端（zenmux `openai/gpt-image-2` / seedream `doubao-seedream-5.0-pro`），
产物托管成 `cdn.oxsm.gz.cn` 公网地址（可直接上架 Ozon）。

## 一、输入：三条路，都不用先进采集箱

| 输入 | 命令 | 可靠性 |
|---|---|---|
| **Ozon 链接 / 货号** | `studio_suite.py input "<ozon链接>" --store <店铺>` | ✅ 走 Ozon 官方 API，取自家店商品图/标题/属性 |
| **本地商品图** | `studio_suite.py input ./a.jpg ./b.jpg` | ✅ 上传到图床拿公网 URL |
| **1688 链接** | `studio_suite.py input "<1688链接>"` | ⚠️ 见下方「1688 直采的现实约束」 |

`input` 会落一份**商品简报** JSON（标题/类目/卖点/参考图 URL），后续步骤都基于它。
也可用 `--ref <图片URL>` 直接指定参考图（与链接/上传并存时以 `--ref` 为准）。

## 二、产出：两条路

| 路径 | 命令 | 板块（用户可选） | 特点 |
|---|---|---|---|
| **直生成** | `spe_image.py generate --type ...` | 7 类固定词表：`selling_point` 旧版卖点图 / `white_bg` 白底图 / `lifestyle` 场景图 / `closeup` 特写图 / `closeup_white_bg` 白底特写图 / `a_plus` A+详情图 / `dimension_chart` 尺寸图 | 快（每张 1 分钟内）、**板块顺序 = 上架顺序**，第 1 张即主图；与货源套图同一套 type 词表 |
| **AI 套图工坊** | `studio_suite.py run` | 行业模块（如 `hero_visual` 首屏主视觉 / `scene` 场景氛围图 / `detail` 细节图 / `spec_table` 详细参数表 / `comparison` 效果对比图 / `after_sales` 售后保障图…），带租户风格锚点 | 两阶段：LLM 先出设计规范→规划每张图的板块→出图；板块集由**租户画像的行业**决定 |

选板块：`python3 scripts/studio_suite.py modules [--industry hair_appliance|furniture|general]`

## 三、标准工作流（与货源 / AI 套图保持一致）

```
解析输入 → 选板块 → 报价 → 用户确认 → 生成 → 交付 →（可选）上架 Ozon
```

```bash
cd .agents/skills/spe-product-image

# 1. 解析输入 → 商品简报
python3 scripts/studio_suite.py input "https://detail.1688.com/offer/602632318489.html"
python3 scripts/studio_suite.py input "https://www.ozon.ru/product/xxx-123456/?offer_id=602632318489-001" --store MANTUN4
python3 scripts/studio_suite.py input ./商品图1.jpg ./商品图2.jpg

# 2. 选板块
python3 scripts/studio_suite.py modules --tenant 1

# 3-5. 报价 → 确认 → 分析 → 规划 → 生成（默认只预览，--apply 才提交）
python3 scripts/studio_suite.py run --brief <简报.json> --modules hero_visual,scene --count 2
python3 scripts/studio_suite.py run --brief <简报.json> --modules hero_visual,scene --count 2 --apply --generate

# 直生成（快路径）
python3 scripts/spe_image.py generate --tenant 1 --type selling_point --type white_bg --type lifestyle \
        --ref <参考图URL> --desc "俄语描述" --point "卖点" --apply

# 6. 交付/上架：结果顺序即上架顺序（第 1 张 = 主图）
python3 scripts/studio_suite.py publish --task-uuid <uuid> --offer 602632318489-001 --store MANTUN4 --apply
```

采集箱（货源草稿）链路仍然可用，适合已有货源草稿的批量套图：
`python3 scripts/spe_image.py batch-start --tenant 1 --draft <货源id> --type selling_point --type white_bg --apply`

**已上架的 Ozon 商品要换套图**（重新生成 + 按顺序替换商品图）用专用脚本：
```bash
python3 scripts/regen_suite.py --store MANTUN4 --prefix "602632318489-"          # 预览
python3 scripts/regen_suite.py --store MANTUN4 --prefix "602632318489-" --apply  # 生成 + 上传
```
它会自动按 offer_id 前缀挑商品、生成 3 张（卖点图排第一）、再逐个上传并校验。

## 四、1688 直采的现实约束（2026-12 实测）

1688 链接**不能稳定直采**，两条路都不通时不要硬试，按下面选：

1. **SPE 采集接口（`/api/v1/products/collect/sku`）** 依赖插件会话；无会话时返回「请升级插件」的空壳记录（无标题无图）。
2. **直接抓 1688 商品页** 会被反爬/限流（同一 IP 抓几次就只回 2KB 的拦截页），且必须用 curl（urllib 拿到的是反爬页）。

可行替代：
- **Chrome 插件采集该链接** → 进采集箱 → 走 `batch-start`（货源 AI 套图流程）；
- **把 1688 商品图存到本地** → `input ./图.jpg` 上传；
- **已上架的 Ozon 商品** → `input "<ozon链接>" --store <店铺>`（最稳）。

## 五、硬规则

1. **消耗积分前必须让用户明确同意。** 脚本默认只出方案，`--apply` 才提交；提交前把「输入 / 板块 / 张数 / 规格 / 预计消耗」一次性列给用户等确认。
2. **消耗积分的动作必须显式 `--tenant`。** 积分记在谁头上不能猜；平台租户余额通常是 0。
3. **报告实扣，不要报预计。** 脚本用生成前后的余额差算真实消耗，一并报给用户。
4. **不要自己写合规词。** 服务端会自动注入 Ozon 俄区合规词与负面关键词
   （`GET /api/v1/ai/image/sensitive-words/injection?platform=ozon`），提示词里重复写只会互相干扰。
5. **参考图必须是公网可下载 URL**（≤5 张）。服务端自己下载参考图再送模型。
6. **上传 Ozon 前把图压到 1.5MB 以内。** Ozon 拉图超时（~2MB 的 PNG 会被拉取超时），
   图片没达卡时 Ozon 会把商品图**回滚成旧的**；而且连续多次 import 会互相覆盖、
   出现"此起彼伏"的翻转。做法：压成 JPEG（质量 82，1024×1360 只有 30–190KB），
   **一次只导一个商品**，导完等 2–3 分钟再校验，别并发。
7. **产物落 `~/.cache/spe-product-image/runs/`**，别写 `/tmp`（沙箱会清）。
8. **卖点润色接口当前恒 500**（后端 `maxSuggestions` 误用 `@Size`）——卖点直接用 `--desc` / `--point` 写俄语。

## 六、俄区适配要点

- 白底图是 Ozon 上架硬要求：纯白背景、无文字、无 logo、无水印、无边框。
- 卖点图文字用**俄语**（`--desc` 写俄语最稳）。
- 审美偏沉稳实用、不花哨；场景图避免夸张促销元素与过度摆拍。
- 俄罗斯用户在意**实物还原度与参数信息**（尺寸、材质、版型）——`--desc` 里写清比让模型自由发挥有效。

## 七、深入资料

- `references/api-notes.md` — 端点、DTO、计费单位（厘）、引擎、提示词注入、Ozon 上传坑、两条生图通路的口径差异
- `references/auth.md` — 认证（铸造 JWT）、租户选择、权限要求
- `references/workflow.md` — 货源 / AI 套图 / 直生成 三条链路的字段与状态机对照
