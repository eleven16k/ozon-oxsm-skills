# dev.ozon.ru 门户与 docs.ozon.ru API 产品地图

> 考证时间 2026-10-17。当天 dev.ozon.ru / docs.ozon.ru 对本机网络有 antibot 拦截，此地图由
> Wayback Machine CDX 索引（web.archive.org，检索 `dev.ozon.ru*` 与 `docs.ozon.ru/api/*`）、
> 当天新鲜的 Seller 目录爬取（483 路径，见 `endpoints-full-seller.tsv`）与 2026-10-03 官方
> swagger 快照交叉核实。portal 本体是 Nuxt SPA，文档实际都挂在 docs.ozon.ru。

## dev.ozon.ru（开发者门户）

Nuxt SPA，含新闻（`/news/`）、案例（`/case/`）、活动（`/event/`）、开放 backlog 规约（`/start/`）。
门户自身的内部内容 API：`GET dev.ozon.ru/api/v2/guide/get?id=<文章id>`（返回文章 JSON，门户内部用，非卖家 API）。
导航把用户引到 docs.ozon.ru 的各 API 文档站。

## docs.ozon.ru/api/ 下的 API 文档产品

### 现役（本技能覆盖）

| 产品 | 文档 | Host | OpenAPI | 规模 |
|---|---|---|---|---|
| Seller API（卖家全部业务） | docs.ozon.ru/api/seller | api-seller.ozon.ru | `…/api/seller/swagger.json` | 483 操作，spec 2.1（2026-10-17 校准） |
| Performance API（广告） | docs.ozon.ru/api/performance | api-performance.ozon.ru | `…/api/performance/swagger.json` | 48 操作，spec 2.0（2026-10-03 快照） |

「Ozon Доставка」（外部店铺通过 Ozon 发货的配送集成）在 Seller spec 里是独立分组
（`OrderAPI`/`DeliveryAPI`，15 操作），不是单独文档站。

### 现役但本技能未收录 spec

- **acquiring**（Ozon 收单/Озон Кошелёк 收款，面向收单伙伴）：`docs.ozon.ru/api/acquiring/` 2026-08 仍在（快照全是 antibot 307，说明页面活着的被保护状态）。需要时再单独抓。
- **ord**（广告数据operator ОРД，面向广告平台方）：301 跳转，非卖家向。

### 遗留/下线（2021-2023 年后无更新，勿再对接）

`retail`（2021 后停更，功能并入 Seller）、`statistics`、`logistic-platform`/`export-logistic-platform`（内部物流平台）、
`egift-card`、`agent`、`comms`、`referral`、`rocket`、`transport`、`tracker`——均为 Wayback 上 2021-2023 的旧快照，
现网多已 301/307 或消失。查端点别往这些产品里找。

## 刷新本技能 spec 的方法

本机网络直连 docs.ozon.ru 会被 antibot 拦（307 → JS challenge；走系统代理 127.0.0.1:17891 也可能被
判 VPN 硬拦「Похоже, нет соединения」）。可行路径按序尝试：

1. 浏览器（能过 JS challenge）打开 `https://docs.ozon.ru/api/<api>/swagger.json`，另存为 JSON；
2. 或换代理出口节点（俄区/住宅 IP 成功率高）再 curl；
3. 拿到原始 JSON 后：

```bash
cd ~/.agents/skills/ozon-api
python3 scripts/build_spec.py --api seller --input /path/to/swagger.json --checked-at 2026-XX-XX
# 会重写 references/ozon-seller-openapi.json 并重建 index.md（含 x-source 溯源: url/checked_at/sha256）
```

改动过 patch 脚本里的增量（stub 等）需重新应用——先跑 `git diff` 思路：对比新 spec 路径集与
`endpoints-full-seller.tsv`（每次刷新时也应重新爬一份 TSV 校准）。
