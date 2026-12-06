# 主题标签规则与实测记录

## 属性定义

- **id `23171` = `#主题标签`**（Ozon 官方 `theme_tags`），自由文本属性，`complex_id=0`，`dictionary_value_id=0`
- 一个SKU 所有标签写在**一个 value 的 `value` 字符串**里，空格分隔，不是每个标签一个 value
- 结构：

```json
{
  "complex_id": 0,
  "id": 23171,
  "values": [{"value": "#标签1 #标签2 #标签3", "dictionary_value_id": 0}]
}
```

## 格式规则

| 项 | 规则 | 违反后果 |
|---|---|---|
| 前缀 | 每个标签必须 `#` 开头 | Ozon 静默丢弃或报错 |
| 语言 | **全俄语**；多词用下划线连接 | 英文复合词触发 `BR_hashtag_brand`（被误判为品牌名） |
| 长度 | 单个标签 ≤30 字符（实测 33 字符偶尔也过，但别赌） | 可能拒收 |
| 数量 | 每 SKU 最多 30 个 | 超出拒收 |
| 内容 | 禁品牌词、禁营销词（купить/скидка/акция）、禁参数堆砌 | 审核风险 |
| 大小写 | 俄语小写下划线式 或 驼峰式均可（两者都有通过先例） | — |
| 数字 | `#сорочка_52_66RU` 这种「俄语词+数字+大写RU」已通过 | — |

**踩过的坑（2026-12-06）**：第一版标签混了英文 `#casualstyle #cozyhome #homewear #sleepwear #comfortstyle`，导入报错 `BR_hashtag_brand`。二分测试确认：纯俄语组 errs=0，英文组 errs=1。改成全俄语后通过。

## 写入方式：为什么必须用 SPE import 覆盖

Ozon 官方 `POST /v1/product/attributes/update` 对这个属性**写入无效**——2026-12-06 实测：
- 返回 `task_id`，看起来成功
- 但用 `/v1/product/attributes` 读回，SKU 里根本没有 23171
- 试过 `value` 里用空格 / 不留空格 / 逗号分隔三种格式，全部读回无值

**唯一可靠路径**：SPE `POST /api/v1/ozon/products/import?storeId=11`，纯数组 body（不是 `{"items":[]}` 包裹，包裹会 400 `INVALID_REQUEST_BODY`）。在商品**完整原数据**的 `attributes` 里追加/替换 23171，整卡提交。

- import 是**整卡替换语义**：漏字段 = 删字段。所以必须基于完整商品数据改。
- 覆盖后**价格、库存、图片、类目属性均不变**（2026-12-06 两批 50 SKU 实测确认）。
- 审核状态会短暂清空后重新 `approved`，属正常。

**回执格式**：`{"task_id": 6211304100}`（2026-12-06 那批只返回 task_id，无 items 明细；另一批返回 `{"items":[...]}`）。两种都正常。

## 读取与验证

```bash
# 读属性：body 必须驼峰 offerIds
curl -X POST "$BASE/ozon/products/attributes?storeId=11" \
  -H "X-API-Key: $SPE_API_KEY" -H 'Content-Type: application/json' \
  -d '{"offerIds":["1688-xxx-yyy"]}'
```

- `{"offer_ids":[...]}` 会报 400；必须用 `offerIds`
- 找到 `attributes` 数组里 `id=23171` 的项，取 `values[0].value`，按空格切分计数

**验证时机（关键）**：import 覆盖后商品重新审核。审核期间读属性，23171 会**短暂丢失**——实测 round1-5  tagged=25/25 但 approved=0，round6 approved=6 时 tagged 掉到 23，round7 approved=25 时 tagged=16，round8 才稳定 25/25。**必须等全部 `approved` + `is_created` 之后再验证**，否则误判失败、重复提交。

## 词库设计

见 `scripts/ozon_tags.py` 的 `PRESETS` 常量。三套预设：

- `nightgown` 单件睡裙：25 通用词 + 5 类目词
- `pajama-set` 睡衣套装：25 通用词 + 5 类目词
- `generic` 其他服饰：25 通用词 + 5 类目词

每套默认正好 30 个。自定义时可用 `--features` 追加以色/尺码/图案特征（别名表在 `FEATURE_TAGS`），或用 `--tags` / `--tags-file` 完全自定义。

## 2026-12-06 实跑记录（YIWU 店，storeId=11）

| 批次 | SKU 数 | 标签/SKU | task_id | 结果 |
|---|---:|---:|---|---|
| 睡衣套装 1024785301601 | 25 | 30 | 6211260312 | 25/25 写入，价格库存不变 |
| 单件睡裙 ×4 款 | 25 | 30 | 6211304100 | 25/25 写入，价格库存不变 |

凭证：SPE 服务密钥走 `X-API-Key`；OGL 仓 `1020005035791800`。
