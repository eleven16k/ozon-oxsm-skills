---
name: ozon-seller-api
version: 1.0.0
description: 调用 Ozon 官方 Seller API（api-seller.ozon.ru）的日常快捷入口：订单（FBO/FBS 拉单/详情）、商品信息、库存价格、财务流水、分析报表、热搜词等 483 个接口的统一 curl 脚本。凡是需要操作或查询自己 Ozon 店铺数据（订单、利润核算、财务、库存、评分、自有商品分析）时使用本技能。端点目录、参数与响应 schema 的权威查询已统一收敛到 ozon-api 技能（内置官方 OpenAPI spec + lookup_endpoint.py）；查市场公开情报（竞品榜单/竞店/市场关键词）用 ozon-market-data（clawEC 数据源），不要混用。
---

# Ozon Seller API（官方）

自有店铺的官方 REST API。认证用 **两个请求头**（与 `1688-distribution-ozon-stock` 技能同一套凭证）：

| 环境变量 | 请求头 | 说明 |
|---|---|---|
| `OZON_CLIENT_ID` | `Client-Id` | 卖家后台 → Настройки → API 中查看 |
| `OZON_API_KEY` | `Api-Key` | 同上页面生成 |

- **Base URL**: `https://api-seller.ozon.ru`
- 全部接口均为 `POST`（个别 `GET`，见端点表），body JSON。
- 未配置环境变量时先向用户索取，勿硬编码。
- 官方限流默认 50 请求/分钟（按 Key）；批量拉数据注意分页节奏。

## 快速开始

统一脚本 `scripts/call.sh`：

```bash
# 商品信息（顶层 key=value，数字/布尔自动识别类型）
bash scripts/call.sh /v3/product/info/list product_id=3339791176800

# FBS 已签收订单（复杂嵌套 body 用 --json 原样传）
bash scripts/call.sh /v4/posting/fbs/list --json '{
  "filter": {"since": "2026-10-01T00:00:00Z", "to": "2026-10-17T00:00:00Z",
             "statuses": ["delivered"]},
  "limit": 100, "with": {"financial_data": true}
}'

# 只打印请求不发送
bash scripts/call.sh --dry-run /v1/rating/summary
```

**构造请求前先查参数**（权威来源已收敛到 `ozon-api` 技能）：端点搜索与 schema 用
`python3 ~/.agents/skills/ozon-api/scripts/lookup_endpoint.py search|show <关键词|路径>`；
本技能目录下 `references/core-endpoints.md`（核心端点中文字段速查）与
`references/endpoints-full.tsv`（483 路径扁平清单，可 grep）是其 Seller 部分的快照副本，
如与 ozon-api 内 spec 冲突以 ozon-api 为准。勿凭记忆臆造字段。

## 核心端点速查

| 用途 | 端点 |
|---|---|
| FBO 订单列表 | `/v3/posting/fbo/list`（游标分页 cursor） |
| FBO 订单详情 | `/v2/posting/fbo/get` |
| FBS 订单列表 | `/v4/posting/fbs/list`（filter.since/to 必填） |
| FBS 订单详情 | `/v3/posting/fbs/get` |
| 批量商品信息 | `/v3/product/info/list`（product_id / offer_id / sku 三选一） |
| 财务流水 | `/v3/finance/transaction/list`（按 posting_number 可查单笔） |
| 财务汇总 | `/v3/finance/transaction/totals` |
| 卖家评分 | `/v1/rating/summary` |
| 自有商品分析 | `/v1/analytics/data`（dimension+metrics 透视） |
| 商品搜索词 | `/v1/analytics/product-queries`（按 SKU） |
| 热搜词榜 | `/v1/search-queries/top`；按文本搜词 `/v1/search-queries/text` |
| 仓库列表 | `/v1/warehouse/list`；改库存 `/v2/products/stocks`；改价 `/v1/product/import/prices` |

## 能力边界（重要）

1. **本 API 只覆盖自己店铺**。市场级数据（竞品爆品榜、竞店货盘、全平台关键词趋势）官方不提供，需用 `ozon-market-data`（clawEC，另需其 Key）。
2. **Premium 分层**：`/v1/analytics/data` 中所有卖家可用 `revenue`、`ordered_units` 两项指标；`hits_view_search`、`conv_tocart`、`position_category` 等指标需卖家 Premium Plus 订阅，否则报错。`/v1/search-queries/*` 同属 Premium 方法。
3. **时区**：filter 时间为 ISO 8601 UTC（`2026-10-01T00:00:00.000Z`）。

## 常用分析维度（/v1/analytics/data）

dimension：`sku`/`spu`/`day`/`week`/`month`/`year`/`category1`/`category2`/`brand`/`modelID`/`descriptionType`

## 响应处理

- 成功返回 JSON（结构随端点不同）；错误返回 `{"code": <int>, "message": "..."}`
- 常见错误：401 → Client-Id/Api-Key 无效；403 → 无权限（含 Premium 壁垒）；429 → 触发限流，退避后重试
- 大列表用 `cursor`（FBO）或 `page/page_size`（FBS、财务）翻页，不要一次拉全量

## 数据来源

端点与参数整理自官方文档 https://docs.ozon.ru/api/seller/ （2026-10 爬取，spec 版本 2.1，483 路径）。以官方站为准；字段细节以 core-endpoints.md 与实际响应校准。全量端点目录（Seller 483 + Performance 广告 48，官方 OpenAPI spec 与查询脚本）已统一收敛到 `ozon-api` 技能，本技能保留 Seller 日常快捷调用。

> 关于 MCP：`Ozon-Profit-Skills` 等仓库提到的 "Ozon MCP Server"（工具名如 `fbo_posting_list`）为第三方对官方 API 的封装；官方目前未在 Seller 文档中提供 MCP 端点（mcp.ozon.ru 不存在）。本 skill 直接走官方 REST，若日后配置了此类 MCP 封装，工具名与上表端点一一对应（如 `fbo_posting_list` ↔ `/v3/posting/fbo/list`）。
