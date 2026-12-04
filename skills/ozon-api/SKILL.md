---
name: ozon-api
version: 1.0.0
description: Ozon 官方 API 统一目录与调用工具（dev.ozon.ru / docs.ozon.ru 全量）：Seller API（api-seller.ozon.ru，483 个操作——商品、价格库存、订单 FBO/FBS/rFBS、发货、退货、财务报表、分析、评论、聊天、条码、促销）+ Performance API（api-performance.ozon.ru，48 个操作——广告 campaigns、统计、出价）。凡是需要查 Ozon API 端点、看某个方法参数/响应 schema、构造或调试对 api-seller / api-performance 的请求、或问"Ozon 有没有 XX 接口"时，都用本技能。市场公开情报（竞品榜单/市场关键词）用 ozon-market-data，不是本技能。
---

# Ozon 官方 API 统一目录（Seller + Performance）

dev.ozon.ru 是 Ozon 开发者门户，实际 API 文档挂在 docs.ozon.ru。现役且面向卖家的 API 只有两个，
本技能内置两份官方 OpenAPI 3.0 spec 快照与查询工具，全量端点以这里为准：

| API | Host | 认证 | 规模 | spec 快照 |
|---|---|---|---|---|
| **Seller API** — 店铺一切业务 | `https://api-seller.ozon.ru` | `Client-Id` + `Api-Key` 双 header | 483 操作 / 56 分区 | 2026-10-03 官方 swagger.json，2026-10-17 对照当日目录爬取校准（+2 stub、3 处改名） |
| **Performance API** — 广告 | `https://api-performance.ozon.ru` | OAuth2 client_credentials → Bearer | 48 操作 / 6 分区 | 2026-10-03 官方 swagger.json |

门户完整产品地图（含已下线的 retail/statistics/egift-card 等，避免踩坑）：[references/portal-map.md](references/portal-map.md)。

## 第一步永远是查端点，勿凭记忆拼请求

spec 太大（Seller 4.3MB）不要整读。用查询脚本按需取：

```bash
cd ~/.agents/skills/ozon-api   # 以下脚本路径均相对本技能根目录

# 1) 全部分区及端点数
python3 scripts/lookup_endpoint.py tags
python3 scripts/lookup_endpoint.py tags --api performance

# 2) 关键词搜端点（匹配路径/摘要/tag，大小写不敏感；俄语词尾自动截短容错）
python3 scripts/lookup_endpoint.py search остатки          # 库存
python3 scripts/lookup_endpoint.py search /product/info
python3 scripts/lookup_endpoint.py search --tag FBS
python3 scripts/lookup_endpoint.py search статистика --api performance

# 3) 看某端点完整定义（含请求/响应 schema，$ref 解一层）
python3 scripts/lookup_endpoint.py show /v3/product/info/list
python3 scripts/lookup_endpoint.py show /v2/posting/fbs/get --method post
python3 scripts/lookup_endpoint.py show /api/client/campaign --api performance

# 4) 读纯文档 tag（鉴权流程、限流规则等说明文）
python3 scripts/lookup_endpoint.py tag-info Limits
python3 scripts/lookup_endpoint.py tag-info Token --api performance
```

分类总览（全部端点扁平列表，含 deprecated 标记）：Seller 见
[references/index.md](references/index.md)，Performance 见
[references/index-performance.md](references/index-performance.md)。
高频端点的中文字段速查：[references/core-endpoints.md](references/core-endpoints.md)。

**为什么要查**：同一方法常有多个版本并存（`/v2`、`/v3`、`/v4`），旧版已 deprecated 且字段/上限不同；
三个商品标识 `offer_id`/`product_id`/`sku` 不通用；分页方式按分区各异（cursor `last_id`、`offset`、`page`）。
猜出来的请求就是 404 或脏数据。

## 调用

统一脚本 `scripts/ozon-call.sh`（key=value 自动识别类型，复杂 body 用 `--json` 原样传）：

```bash
# Seller：商品信息（默认 POST）
bash scripts/ozon-call.sh /v3/product/info/list offer_id=АРТИКУЛ-123
# Seller：dry-run 只打印不发送
bash scripts/ozon-call.sh --dry-run /v1/rating/summary
# Performance：GET 端点显式 -X GET
bash scripts/ozon-call.sh --api performance /api/client/campaign/list -X GET
# Performance：统计（异步，见下）
bash scripts/ozon-call.sh --api performance /api/client/statistics \
  --json '{"campaign_id":[12345],"date_from":"2026-10-01","date_to":"2026-10-10"}'
```

不经过脚本直接 curl 也行——Seller 就是双 header 的普通 JSON POST：

```bash
curl -s -X POST "https://api-seller.ozon.ru/v3/product/info/list" \
  -H "Client-Id: $OZON_CLIENT_ID" -H "Api-Key: $OZON_API_KEY" \
  -H "Content-Type: application/json" -d '{"offer_id":["АРТИКУЛ-123"]}'
```

## 认证

**Seller API**（与 `1688-distribution-ozon-stock`、`ozon-seller-api` 技能同一套凭证）：

| 环境变量 | 请求头 | 获取 |
|---|---|---|
| `OZON_CLIENT_ID` | `Client-Id` | seller.ozon.ru → Настройки → API-ключи |
| `OZON_API_KEY` | `Api-Key` | 同页生成，**只在创建时显示一次**，创建时选权限角色（只读 key 对写操作 403），新 key 3 个月过期 |

也可走 OAuth Bearer（仅当给 Ozon「应用」开发、代卖家操作时用，见 spec 的 `OAuth-token` tag 说明）。
无沙箱环境——所有写操作直接生效于线上店铺。

**Performance API**：同在 seller.ozon.ru → Настройки → API-ключи，切到 **Performance API 标签页**建服务账号，
得 `client_id`（形如 `XYZ@advertising.performance.ozon.ru`）+ `client_secret`：

| 环境变量 | 用途 |
|---|---|
| `OZON_PERF_CLIENT_ID` | 换 token |
| `OZON_PERF_CLIENT_SECRET` | 换 token |

`ozon-call.sh --api performance` 会自动 `POST /api/client/token` 换取并缓存 token
（`~/.cache/ozon-api/perf-token.json`，提前 60s 过期），401 时删缓存重试。手动换：

```bash
curl -s -X POST "https://api-performance.ozon.ru/api/client/token" -H "Content-Type: application/json" \
  -d '{"client_id":"...","client_secret":"...","grant_type":"client_credentials"}'
# {"access_token":"...","expires_in":1800,"token_type":"Bearer"} → Authorization: Bearer <token>
```

凭证缺失时向用户索取，勿硬编码；密钥不要出现在聊天记录与命令回显里。

## Seller API 关键坑

- **几乎全是 POST**（483 个里 475 个），纯查询也用 POST + JSON body；个别 GET 是文件下载（标签 PDF）。
- **空 body 也要发 `{}`**，带 `Content-Type: application/json`。
- **限流**：未单独声明时默认 50 req/s per Client-Id；`/v1/analytics/data` 仅 1 req/min，无 Premium 时 50 req/天、数据窗口 3 个月。看 `Ratelimit-Remaining`，429 按 `Retry-After` 退避。
- **Premium 墙**：`/v1/analytics/data` 的 `revenue`、`ordered_units` 全员可用；`hits_view_search`、`conv_tocart`、`position_category` 等需 Premium Plus。`/v1/search-queries/*`、`ReviewAPI`（评论）、每日实现报表同属订阅方法——403 先想订阅不是 key 坏。
- **Beta 方法**（FBP、卖家促销、 грузоместа 等，spec 里 x-ozon-section 组 «Бета-методы»）可能无通知变更。
- **时间**：RFC3339 UTC（`2026-10-01T00:00:00Z`）。字段 snake_case。
- **错误体是 google.rpc 风格**：`{"code":5,"message":"NOT_FOUND"}` 里 code 是 gRPC 码不是 HTTP 码（3=InvalidArgument、5=NotFound、7=PermissionDenied、8=ResourceExhausted、16=Unauthenticated）。先看 HTTP 状态再看 message。
- 近期变更：促销 v1→v2（2026-10-13 切换）、FBS 标签 scanit（2026-10-05 起）、`/v1/product/certificate/products/list` 分页改 `last_id`/`limit`。老版本路径即使 spec 里还在也可能已关停——优先用 deprecated 标记指向的新版。

## Performance API 关键坑

- 路径已含 `/api/client/...` 前缀，直接拼 host，不要再加前缀。
- **统计是异步三步**：`POST /api/client/statistics`（或 `/statistics/video`、`/statistics/attribution`）拿 UUID → 轮询 `GET /api/client/statistics/{UUID}` 至 ready → `GET /api/client/statistics/report?UUID=...` 下载。单 campaign 出 CSV，多个出 CSV 的 ZIP。
- **GET 用得多**（48 个里 22 个），别照搬 Seller 的"全 POST"习惯。
- **限额**：10 万请求/天；统计导出单次最长 62 天、单报告最多 10 个 campaign、**账号并发导出仅 1 个**（组织 5 个），每日导出配额 = 活动数×240 且 ≤2000。详情 `tag-info Limits --api performance`。
- 这边 deprecated 方法不一定写明接替者（如按 SKU 出价的 Search-Promo 旧方法）——别猜替代端点，先 `search --tag Search-Promo` 看同组现存方法再和用户确认。

## 数据来源与刷新

两份 spec 均来自官方 swagger.json（`docs.ozon.ru/api/seller|performance/swagger.json`），溯源
（url / checked_at / sha256）写在 spec 的 `x-source` 字段。Seller spec 于 2026-10-17 用当日目录爬取
（`references/endpoints-full-seller.tsv`，483 路径）校准：`local-sale`→`local_sale` 3 处改名、新增
`/v1/barcode/delete` 与 `/v1/supply-order/shipment-plan-compliance/get` 两个 stub（标记 `x-patched-stub`，无 schema，用前先对官方文档校准）。

注意：本机直连 docs.ozon.ru 有 antibot 拦截，刷新方法（浏览器存 JSON → `scripts/build_spec.py` 重建）见
[references/portal-map.md](references/portal-map.md)。以官方站为最终准；字段细节以 `show` 输出 + 实际响应校准。

## 与其他技能的分工

- `ozon-seller-api` — 日常 Seller 快捷调用入口（保留，凭证同套）；端点目录与 schema 查询统一走本技能。
- `ozon-market-data` — 市场公开情报（竞品榜单、全平台关键词），官方 API 不提供这类数据。
- `1688-distribution-ozon-stock` — 与本技能共用 `OZON_CLIENT_ID`/`OZON_API_KEY`。
- `ozon-profit-ledger`、`ozon-listing-gen` 等业务技能的底层取数都落到本技能的端点。
