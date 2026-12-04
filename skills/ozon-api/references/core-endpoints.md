# Ozon Seller API 核心端点参数（2026-10 自官方文档爬取）

认证：所有请求带 `Client-Id` 与 `Api-Key` 请求头。时间为 UTC ISO 8601。

## /v4/posting/fbs/list — FBS 订单列表（拉单主力）

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| filter | ✅ | object | 过滤器 |
| filter.since | ✅ | string | 起始时间 `2026-10-01T00:00:00.000Z` |
| filter.to | ✅ | string | 结束时间 |
| filter.statuses | | string[] | `awaiting_registration`/`acceptance_in_progress`/`awaiting_packaging`/`awaiting_deliver`/`delivering`/`delivered`/`cancelled` 等 |
| filter.order_numbers | | string[] | 按订单号 |
| filter.warehouse_ids | | string[] | 按仓库（`/v1/warehouse/list` 取） |
| filter.delivery_method_ids | | string[] | 按配送方式 |
| limit | ✅ | integer | 每页数量 |
| cursor | | string | 翻页游标，首次空串 |
| sort_dir | | string | `ASC`/`DESC` |
| with | | object | `analytics_data`/`financial_data`/`barcodes`/`legal_info` 布尔，加详细数据 |

官方示例：
```json
{"sort_dir":"asc","filter":{"since":"2026-04-01T19:47:39.878Z","to":"2026-04-02T11:47:39.878Z","statuses":["delivered"]},"limit":100,"cursor":"","with":{"financial_data":true}}
```

## /v3/posting/fbo/list — FBO 订单列表

| 字段 | 必填 | 说明 |
|---|---|---|
| filter.since / filter.to | | 时间范围 |
| filter.statuses | | 同上取值 |
| filter.posting_numbers | | 按发送单号 |
| limit | | 每页数量 |
| cursor | | 翻页游标 |
| with.analytics_data / with.financial_data / with.legal_info | | 附加数据布尔 |

官方示例：
```json
{"cursor":"","filter":{"since":"2026-05-10T11:51:30.106Z","statuses":["delivering","delivered"],"to":"2026-05-15T11:51:30.106Z"},"limit":100,"sort_dir":"ASC","with":{"analytics_data":true,"financial_data":true}}
```

## /v3/posting/fbs/get — FBS 订单详情

| 字段 | 必填 | 说明 |
|---|---|---|
| posting_number | ✅ | 发送单号 |
| with.* | | `analytics_data`/`financial_data`/`barcodes`/`legal_info`/`product_exemplars`/`related_postings` |

## /v2/posting/fbo/get — FBO 订单详情

`posting_number`（✅）、`translit`、`with.analytics_data`/`with.financial_data`/`with.legal_info`。

## /v3/product/info/list — 批量商品信息

三选一：`offer_id[]`（卖家自编 SKU）/ `product_id[]`（Ozon 商品 ID）/ `sku[]`。

官方示例：`{"offer_id":["2026113PDF"],"product_id":["3339791176800"],"sku":["33373353831"]}`

## /v3/finance/transaction/list — 财务流水

| 字段 | 必填 | 说明 |
|---|---|---|
| filter.date.from / filter.date.to | | 时间范围 |
| filter.posting_number | | 按发送单号查单笔（利润核算关键） |
| filter.transaction_type | | `all`/`orders`/`returns`/`services` |
| filter.operation_type | | 操作类型数组（`ClientReturnAgentOperation` 等） |
| page | ✅ | 页码 |
| page_size | ✅ | 每页（最大 1000） |

官方示例：
```json
{"filter":{"date":{"from":"2021-11-01T00:00:00.000Z","to":"2021-11-02T00:00:00.000Z"},"operation_type":[],"posting_number":"","transaction_type":"all"},"page":1,"page_size":1000}
```

## /v3/finance/transaction/totals — 财务汇总

`date.from`/`date.to`、`posting_number`、`transaction_type`。

## /v1/analytics/data — 自有商品分析（透视）

| 字段 | 必填 | 说明 |
|---|---|---|
| date_from / date_to | ✅ | `yyyy-MM-dd`（无 Premium 时最多近 90 天内） |
| dimension | ✅ | 分组：`sku`/`spu`/`day`/`week`/`month`/`year`/`category1`/`category2`/`brand` |
| metrics | ✅ | ≤14 个指标 |
| limit | ✅ | ≤1000 |
| offset | | 偏移 |
| filters | | `{key, op(EQ/GT/GTE/LT/LTE), value}` 数组 |
| sort | | `{key, order(ASC/DESC)}` 数组 |

**指标可用性**：所有卖家可用 `revenue`（订购金额）、`ordered_units`（订购件数）；以下需 **Premium Plus**：`hits_view_search`（搜索/类目展示）、`hits_view_pdp`、`hits_view`、`hits_tocart_search`、`hits_tocart_pdp`、`hits_tocart`、`session_view_search`、`session_view_pdp`、`session_view`、`conv_tocart_search`、`conv_tocart_pdp`、`conv_tocart`、`returns`、`cancellations`、`delivered_units`、`position_category`。

官方示例：
```json
{"date_from":"2026-09-01","date_to":"2026-10-15","metrics":["revenue","ordered_units"],"dimension":["sku","day"],"filters":[],"sort":[{"key":"revenue","order":"DESC"}],"limit":1000,"offset":0}
```

## /v1/analytics/product-queries — 自有商品搜索词（Premium）

| 字段 | 必填 | 说明 |
|---|---|---|
| date_from | ✅ | 起始 |
| date_to | | 结束 |
| skus | ✅ | SKU 列表 |
| page_size | ✅ | 页大小 |
| page | | 页码 |
| sort_by | | `BY_SEARCHES`/`BY_VIEWS`/`BY_POSITION`/`BY_CONVERSION`/`BY_GMV` |
| sort_dir | | `DESCENDING`/`ASCENDING` |

## /v1/search-queries/top — 热搜词榜（Premium）

`limit`（✅）、`offset`（✅），值传字符串形式（官方示例 `"50"`）。

## /v1/search-queries/text — 按文本搜热搜词（Premium）

| 字段 | 必填 | 说明 |
|---|---|---|
| text | ✅ | 搜索文本 |
| limit / offset | ✅ | 分页（字符串） |
| sort_by | | `CLIENT_COUNT`(热度)/`ADD_TO_CART`/`CONVERSION_TO_CART`/`AVG_PRICE` |
| sort_dir | | `ASC`/`DESC` |
