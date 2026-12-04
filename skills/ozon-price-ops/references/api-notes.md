# Ozon 价格相关 API 笔记

实测于 2026-12（YIWU 店，client_id 4988459，主体 OBYATIYA HOME，货币 CNY）。
端点权威定义查全局技能 `ozon-api`：`python3 ~/.agents/skills/ozon-api/scripts/lookup_endpoint.py show <路径>`。

## 端点

| 用途 | 端点 | 关键点 |
|---|---|---|
| 写价格 / 促销限制价 | `POST /v1/product/import/prices` | body `{"prices":[{offer_id, price, old_price, vat, currency_code, min_price, min_price_for_auto_actions_enabled}]}`；返回 `result[]` 每项 `{offer_id, product_id, updated, errors[], warnings[]}` |
| 读价格 + 促销 | `POST /v5/product/info/prices` | `filter={visibility, offer_id}`，返回 `items[]`：`price` 对象 + `marketing_actions` |
| 读类目 | `POST /v4/product/info/attributes` | 返回 `type_id` / `description_category_id` / 名称 / 重量尺寸 |
| 类目树 | `POST /v1/description-category/tree` | `language=DEFAULT`(俄) / `ZH_HANS`(中)；三层层级：L1/L2 描述类目 → 商品类型(type_name/type_id) |
| 店铺信息 | `POST /v1/seller/info` | `company.currency` 确认货币；`company.name` 确认主体 |
| 促销清单 | `GET /v1/actions` | 店内促销（акции）列表，标题/起止/是否参与 |

## 价格对象（`/v5/product/info/prices` → `items[].price`）

```json
{
  "price": 68.35,              // 售价
  "old_price": 178,            // 划线价
  "min_price": 68,             // 促销限制价 = 自动促销价格下限
  "marketing_seller_price": 68.35,
  "currency_code": "CNY",
  "vat": 0,
  "auto_action_enabled": false,                    // 是否参与 Ozon 自动促销
  "auto_add_to_ozon_actions_list_enabled": true
}
```
`items[].marketing_actions` = `{actions:[{title, value, date_from, date_to}], ozon_actions_exist}`。
`value` 是百分比（如 20 = 8 折）； installment（Рассрочка）、积分抵扣（ВАУ баллов）等也在列表里，
它们**不是**打折，不影响「促销限制价」口径。

## 写价格/限制价时踩过的坑

1. **min_price 必须与 price 同请求出现，且都是字符串。**
   只发 `min_price: "68"` → `VALIDATION: value of MinPrice must be less or equals than Price`
   （连 `"1"` 也一样失败——Ozon 拿请求里的 price 比对，缺省视作 0）。
   `price: 68.35`（数字）→ HTTP 400 `invalid value for string field price`。
   正确形态（回填现状，其余字段不动）：
   ```json
   {"offer_id":"...","price":"68.35","old_price":"178","vat":"0","currency_code":"CNY",
    "min_price":"68","min_price_for_auto_actions_enabled":true}
   ```
2. `min_price > price` 一定被拒（"less or equals than Price"）。
3. `min_price_for_auto_actions_enabled=true` 只是**让下限对自动促销生效**，不会自己开启促销
   （`auto_action_enabled` 仍是 false）。想彻底不参加促销要另设 `auto_action_enabled`。
4. 返回 HTTP 200 不代表成功：看 `result[].updated`，`errors[]` 里是 Ozon 原文。

## 可见性（visibility）

| 值 | 含义 | 备注 |
|---|---|---|
| `ALL` | 在售 | **不含归档品**。Ozon 卖断货会自动归档，所以"历史货盘"很多在 ARCHIVED |
| `ARCHIVED` | 归档 | 不可下单；重新上架会按当前价卖 → 低价体检必须覆盖 |
| `INVISIBLE` | 隐藏 | 搜不到但可直达下单 |

## 分页与限流

- `/v4/product/info/attributes`：`offset` + `limit`(≤1000) 翻页。
- `/v5/product/info/prices`：cursor 翻页，但按 `visibility` 大批量翻会**死循环**；
  改用 `filter.offer_id`（≤1000/次）分批请求，稳定且能指定 visibility。
- 限流按 Api-Key 计。脚本默认请求间隔 1.2s，429 退避 5/10/15s 重试 5 次。
- 单店归档品可达几十万级，`/v4/product/info/attributes` 深 offset 会越来越慢，
  全量扫描要放后台跑并把结果落到 `~/.cache/ozon-price-ops/runs/`。

## 价格冻结（Price Freeze）— 2026-12-04 YIWU 实锤

Ozon 有价格监控（约每 6 小时抓一次价格快照），命中以下模式会把商品**隐藏**（不是归档/下架），
卖家后台显示"检测到异常价格变动"，需手动到 **价格和促销活动 → 价格冻结** 解锁：

1. **虚构原价**：`old_price`（划线价）必须真实存在过、通常需持续展示 30 天。新品新卡
   直接挂高倍划线价制造假折扣（实测 1.8 倍）→ 判价格操纵。
2. **短时间高频改价**：同一 SKU 约 10 分钟内被写价 6 次（draft PUT + import×3 + publish×2），
   且初稿价 → 手改价有 +30% 跳变 → 判"价格急剧变化"。
3. **新建卡片期间改价**：卡片 `is_created=False` / `sku_created` 阶段写价，Ozon 看到的
   是"新建卡价格剧烈变动"，这批 SKU 最容易被冻结（本次黑/红/灰 3 个中招，其余 3 个正常）。

**解锁后处理**：若仍挂着高倍划线价，有再次被冻结风险。先降到接近售价或清空划线价，
解锁后再用 Ozon 官方促销工具 gradual 设置折扣，别靠虚构原价。

**护栏**：`ozon_price_ops.py set-price` 默认启用幂等跳过 + 划线价比值拦截（>1.3）
+ 同 SKU 30 分钟改价冷却，历史落 `~/.cache/ozon-price-ops/price-guard/`。
参数/环境变量见 SKILL.md「必须守住的规矩」第 8 条。
SPE 的 `source-products` 采集箱上架链路护栏脚本管不到，正确写价顺序见 SKILL.md 事故复盘章节。

## 已知业务背景（SPE）

- SPE 后端 `SourceProductPublishService.applyMinPrices` 在上架后写 `min_price`（保本价 × 汇率）
  到同一个端点，但**只发 min_price 不发 price**，会撞上上面的 VALIDATION；
  该处还发 `currency_code: "CNY"`。改这块代码前先读本文件。
- SPE 的 `ozon_product_snapshot` 是 Ozon 状态的本地镜像（`price_amount` / `min_price` /
  `category_id`），但归档品的价格不写入镜像（恒为 0），价格体检必须直接打 Ozon API。
