---
name: ozon-price-ops
version: 1.1.0
description: Ozon 店铺的改价与改促销限制价（min_price，自动促销价格下限）操作，含系列(Платье/连衣裙等)商品价格体检与低价排查，并内置防价格冻结护栏（幂等跳过、划线价虚高拦截、改价冷却）。当用户要改 Ozon 商品售价、改划线价、改"促销限制价/最低价/价格下限/min_price"、给某系列(品类/类目)批量改价、担心商品价格出错导致亏本出单、或遇到 Ozon"异常价格变动/价格冻结/商品被隐藏"时使用本技能。也用于查 Ozon 商品当前价格/促销状态、找出价格异常偏低或低于保本价的商品。凭证只认用户自己的 OZON_CLIENT_ID / OZON_API_KEY。
---

# Ozon 改价 / 促销限制价

一套脚本把"改价"这件事变成可复核的流水线：**先看现状 → 出方案 → 用户确认 → 落库 → 回读校验**。
所有写操作默认只出方案，必须显式 `--apply` 才提交到 Ozon。

## 核心概念（搞错会写坏数据）

| 说法 | Ozon 里的东西 | 说明 |
|---|---|---|
| 促销限制价 / 最低促销价 / 价格下限 | `price.min_price` | Ozon 自动促销（акции）不得把价格打到它以下。**它不是商品售价**，是售价的地板 |
| 商品售价 | `price.price` | 客户实际付的钱 |
| 划线价 | `price.old_price` | 展示用原价 |
| 系列 / 品类 / 品种 | `type_id` | Ozon 类目树第三层（`Платье`=93182=连衣裙）。`description_category_id` 只到 L2（服装），粒度太粗 |
| 货币 | `company.currency` | 主体在国内的店是 **CNY**，别按 ₽ 算 |

系列名是俄语（`Платье`）或中文（`连衣裙`）都能查：`series` 子命令会同时拉俄语树和中文树做匹配。

## 工作流

```bash
cd .agents/skills/ozon-price-ops

# 0. 导出自己的店铺 Key（Ozon Seller API 的 Client-Id / Api-Key）
export OZON_CLIENT_ID=... OZON_API_KEY=...

# 1. 认系列（俄语名或中文名 → type_id）
python3 scripts/ozon_price_ops.py series YIWU Платье
#    或： python3 scripts/ozon_price_ops.py series YIWU 连衣裙

# 2. 看现状（价格 / 限制价 / 划线价 / 是否在促销中）
python3 scripts/ozon_price_ops.py list YIWU --type 93182

# 3. 体检（找出价格低于阈值的商品，防"价格错误出单"）
python3 scripts/ozon_price_ops.py low YIWU --type 93182 --below 20

# 4a. 改促销限制价（先预览）
python3 scripts/ozon_price_ops.py set-min-price YIWU --type 93182 --min-price 68
# 4b. 确认无误后加 --apply 落库
python3 scripts/ozon_price_ops.py set-min-price YIWU --type 93182 --min-price 68 --apply

# 4c. 改售价（划线价默认沿用现值，要清空加 --clear-old-price）
#     改价默认带三道护栏：幂等跳过 / 划线价虚高拦截 / 30 分钟改价冷却
python3 scripts/ozon_price_ops.py set-price YIWU --type 93182 --price 68.35
python3 scripts/ozon_price_ops.py set-price YIWU --type 93182 --multiply 0.95 --apply
#     确认要强推时才放行：--allow-high-old（真实高原价）/ --force-recent（忽略冷却）
```

子命令完整参数：`python3 scripts/ozon_price_ops.py <子命令> -h`。
`--offer-ids A B C` 可在任何子命令里把范围缩到指定 SKU（体检归档品时用得上，省掉全量扫描）。
`set-price` 的护栏阈值可用环境变量 `OZON_MAX_OLD_RATIO`（默认 1.3）、
`OZON_REPRICE_COOLDOWN_MIN`（默认 30，0=关）调整。

## 必须守住的规矩

1. **写 min_price 时必须同时带 price / old_price / vat，且都是字符串。**
   Ozon 拿**本次请求里的 price** 去校验 `min_price`：只发 `min_price`（哪怕是 1）也会报
   `VALIDATION: value of MinPrice must be less or equals than Price`；`price` 传数字则 400
   `invalid value for string field price`。脚本已经按现状回填这几个字段，**别手写裸请求绕过它**。

2. **只改 min_price 就不要动 price。** 脚本会原样回填现价与划线价，落库后回读校验
   `price`/`old_price` 未变。改售价是另一件事、要单独确认。

3. **`min_price` 必须 ≤ 当前售价**，否则整条被 Ozon 拒。脚本会把这类商品挑出来单独列，
   不要自作主张把它们的价格也改了——那是改售价，要用户点头。

4. **先出方案，用户确认再 `--apply`。** 这是真实店铺，改价直接影响出单与毛利。
   把方案表（哪个 SKU、旧值→新值、哪些被跳过）贴给用户看。

5. **归档商品要用 `--visibility ARCHIVED`。** `ALL` 只含在售。归档品不产生订单，
   但重新上架就会按旧价卖——做低价体检时两个都要扫。归档目录很大（单店几十万级），
   全量扫很慢，要放后台跑；已知 SKU 用 `--offer-ids` 定向查。
   批量扫描优先按 offer_id 分批（`filter.offer_id`），别用 cursor 翻页（会死循环）。

6. **别把 api_key 打进日志或回复。** 凭证来自环境变量 `OZON_CLIENT_ID` / `OZON_API_KEY`，
   明文只在内存里用，不落盘、不贴进对话。本技能不连任何生产库、不解析他人店铺凭证。

7. **产物写 `~/.cache/ozon-price-ops/runs/`，别写 `/tmp`**（沙箱会清掉 `/tmp`，
   上一轮会话的归档扫描结果就是这么丢的）。

8. **避免频繁改价——改价有多道护栏，默认全开，别关。**
   Ozon 价格监控会抓"异常价格变动"，新品期同一 SKU 短时间多次改价、或挂虚构的高倍划线价，
   会被判 **Price Freeze（价格冻结）**：商品被隐藏、不可售，要去卖家后台手动解锁。这不是下架但很麻烦。
   `set-price` 默认启用三道护栏（可用参数临时放行，但要先想清楚后果）：
   - **幂等**：目标售价/划线价都与现值一致 → 跳过，不写（避免无意义重写）。`--no-idempotent` 可关。
   - **划线价虚高**：`old_price / price > 1.3`（可用 `OZON_MAX_OLD_RATIO` / `--max-old-ratio` 调）
     → 拦截。划线价必须是**真实存在过、通常需持续展示 30 天**的价格，新品直接挂 1.8 倍制造假折扣
     就是典型违规。`--allow-high-old` 可放行（仅当真实原价确实是高倍）。
   - **改价冷却**：同一 offer_id 距上次改价 < 30 分钟（可用 `OZON_REPRICE_COOLDOWN_MIN` /
     `--cooldown-min` 调，0=关）→ 拦截。历史落 `~/.cache/ozon-price-ops/price-guard/`，
     只记真正 updated 的项。`--force-recent` 可强推。
   方案表会分「将写入 / 幂等跳过 / 风控拦截」三段打印，把这张表给用户看过再 `--apply`。

9. **改售价是一次性动作，不要在修属性/修类目的过程中反复带价格提交。** 具体见下一节事故复盘。

## 血泪教训：一次价格冻结是怎么发生的（2026-12-04 YIWU）

真实事故，务必读完——它解释了上面为什么要有护栏。

**经过**：给 offer `950854569733`（三件套）上架时，用户要求"划线价=售价×1.8"。
修类目（帽子→围巾）、补必填属性期间，同一批 6 个 SKU 的价格被**反复写了 6 次**：
`PUT /draft` ×1 + `import` ×3 + `publish` ×2，每次都带 `售价 109.99 / 划线 197.98`。
结果黑/红/灰 3 个 SKU 被 Ozon 判"检测到异常价格变动"隐藏（Price Freeze），需后台解锁。

**两个触发点**：
1. **虚构原价**：新品从未以 ¥197.98 成交过，却直接挂 1.8 倍划线价制造 44% 折扣——Ozon 价格监控
   （约每 6 小时抓快照）判为价格操纵。
2. **短时间高频写价**：约 10 分钟内价格推送 6 次，且 AI 初稿 ¥84.44 → 手改 ¥109.99 是 +30% 跳变。

**为什么偏偏这 3 个**：它们创建状态反复（`is_created=False` → `sku_created`），价格写入发生在卡片
尚未完成创建期间，Ozon 看到的是"新建卡片价格剧烈变动"，所以唯独这 3 个被冻结。

### SPE 采集箱→草稿→上架链路的正确写价顺序

这次走的是 SPE 的 `source-products` 链路（不是本脚本的直连 Ozon），护栏脚本管不到，
所以要靠人守规矩。**核心原则：价格只在草稿里定一次，后续步骤不要再带价格提交。**

```
1. PUT /draft              定售价 + 划线价（这次唯一一次写价）
2. POST generate-listing   生成草稿（AI 可能自带初稿价，随后用第 1 步覆盖）
3. changeCategory          改类目——会重建变体属性，但保留价格，不要再写价
4. PUT /draft 补主属性     只传 attributes，不要带 priceRub/oldPriceRub
5. POST /import            逐变体补 aspect 属性时，价格字段沿用草稿现值即可；
                           ⚠️ 一旦带价格重写，就等于又一次改价
6. POST /publish           从草稿推送——会再次写价！和 import 二选一作为最终态
```

**关键坑**：`publish`（走 draft）和 `import`（直接提 Ozon）会**互相覆盖**。
若两者都做，务必 **先 publish 再 import**，import 作为最终态，之后不要再 publish。
本次就是 publish/import 交替导致部分 SKU 被旧属性覆盖、状态反复，叠加重复写价触发冻结。

**划线价合规口径**：新品/新卡不要上来就挂高倍划线价。要么不设划线（`old_price=0`），
要么用真实成交过的价格。要打折走 Ozon 官方促销工具 gradual 设置，别靠虚构原价。
用户明确要求高倍划线价时，先把风险讲清楚（会触发价格冻结），让用户知情决定。

## 复核与回报

落库后脚本会回读 `/v5/product/info/prices` 并打印
`updated=N/M`、`回读校验: X/Y`，失败项带 Ozon 原始 `errors`。
回报给用户时给出：**改了哪几个系列、多少 SKU、限制价从多少到多少、售价/划线价是否被动过、
有没有被跳过或失败的、以及低价体检结论**。

## 深入资料

- `references/api-notes.md` — 端点、字段、坑（价格对象结构、促销 actions、visibility 分页、
  限流、货币）
- 端点权威定义另有全局技能 `ozon-api`（`lookup_endpoint.py search|show <路径>`），
  本技能只覆盖价格相关操作，不要和它抢活。
