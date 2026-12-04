---
name: ozon-profit-ledger
version: 1.0.0
description: Ozon 利润账本：自动拉取已签收订单（FBO/FBS）、拆解全成本（售价/佣金/末公里/国际运费/收单费）、RUB 自动折算 RMB、按追踪号匹配运费与进货价、计算每笔利润写入 Excel。触发词：更新账本、查账、看看利润、算利润、对账。数据通过 ozon-seller-api 技能调用官方 Seller API 获取。
---

# Ozon 利润账本

> 改造自 [Ozon-Profit-Skills](https://github.com/coral870921-source/Ozon-Profit-Skills)（MIT）：原版依赖不存在的 "Ozon MCP Server"，本版直接走官方 Seller API（通过 `ozon-seller-api` 技能的 `scripts/call.sh`）。

## 前置条件

1. **环境变量** `OZON_CLIENT_ID` + `OZON_API_KEY`（与 `1688-distribution-ozon-stock` 同一套）
2. Python + openpyxl（读写 Excel）
3. 汇率：WebSearch 查实时 RUB→CNY；查不到用默认值并在备注标注

**API 调用对应关系**（原 MCP 工具名 → 官方端点，均经 `ozon-seller-api/scripts/call.sh`）：

| 原工具名 | 官方端点 | 用途 |
|---|---|---|
| fbo_posting_list | `/v3/posting/fbo/list` | FBO 订单列表 |
| fbs_posting_list | `/v4/posting/fbs/list` | FBS 订单列表 |
| fbo_posting_get | `/v2/posting/fbo/get` | FBO 订单详情 |
| fbs_posting_get | `/v3/posting/fbs/get` | FBS 订单详情 |
| product_info | `/v3/product/info/list` | 商品名称/链接 |
| finance_transactions | `/v3/finance/transaction/list` | 单笔订单财务流水 |

## 账本文件（3 个 Sheet）

- **Sheet1「账本」**：主账本，每行一笔订单
- **Sheet2「运费明细」**：国际物流商运费数据（用户自定义结构）
- **Sheet3「采购价」**：ERP 导出的采购价（用户自定义结构）

### Sheet1 列结构

| 列 | 列名 | 来源 |
|---|---|---|
| A | 记账日期 | 自动（YYYY-MM-DD） |
| B | 到账日期 | finance 交易日期（Ozon 结算周期约 T+7） |
| C | 订单号 | posting_number |
| D | 追踪号码 | 订单详情 tracking_number |
| E | 商品名称 | product_info |
| F | Ozon链接 | `https://ozon.ru/context/detail/id/{product_id}/` |
| G | 售价（RMB） | finance 流水折算 |
| H | 销售佣金（RMB） | finance：Commission |
| I | 末公里配送（RMB） | finance：Last mile |
| J | 国际运输代理（RMB） | finance：rFBS 跨境代理费 |
| K | 收单费（RMB） | finance：Acquiring |
| L | 平台费用（RMB） | = \|H\|+\|I\|+\|J\|+\|K\| |
| M | 最终收入（RMB） | = G−L |
| N | 进货价（RMB） | Sheet3 按追踪号匹配 |
| O | 国际运费（RMB） | Sheet2 按追踪号匹配 |
| P | 利润（RMB） | = M−N−O |
| Q | 备注 | 含原始 RUB 金额，可追溯 |

辅助 Sheet 最低要求：一列**追踪号码** + 一列**金额**；首次使用时问清用户具体列号。

## 执行步骤

1. **拉单**：`/v4/posting/fbs/list`（statuses=["delivered"]）与 `/v3/posting/fbo/list`（statuses=["delivered"]），时间从账本最后一条记录日期到今天；游标/分页翻完
2. **去重**：读 Sheet1 C 列已有订单号，排除
3. **详情**：每笔新订单 → `/v3/posting/fbs/get` 或 `/v2/posting/fbo/get`（with.financial_data=true 取追踪号与商品）；`/v3/product/info/list` 取品名（多 SKU 只取一个 product_id 生成链接）；`/v3/finance/transaction/list` 按 `filter.posting_number` 查该单流水，从 `items[].items[]` 的 ServiceName 识别金额项（金额为负即平台扣费）
4. **算账**：RUB→CNY 折算；平台费用=四项扣费绝对值之和；利润待 N/O 匹配后再算
5. **写入**：openpyxl 找第一个空行追加；更新末行合计（G~P 求和）
6. **匹配**：对 N/O 为空的行按 D 列追踪号去 Sheet2/Sheet3 匹配回填，算 P 列
7. **报告**：新增 X 笔 / 匹配运费 Y 笔、进价 Z 笔 / 已算利润 W 笔；**未匹配的列出追踪号**，不得静默跳过

## 执行原则

- **只追加不删除**，写入前必须查重
- **禁止虚构**金额——只使用 API 实际返回值；汇率必须告知用户
- 匹配失败必须提醒；辅助表列结构以用户首次说明为准
- 财务流水的 operation/service 名称以实际返回为准（俄文/英文混合），拿不准的金额项在备注中保留原文
