---
name: 1688-Product-to-Ozon
version: 1.0.0
category: official-1688
description: 将1688的商品铺货上架到Ozon（俄语市场），通过Ozon官方API完成类目映射、属性转换、上传与库存设置。触发词：上传到Ozon、上架Ozon、Ozon商品发布、Ozon产品上传、查询Ozon上传结果、铺货、1688商品铺货、1688铺货Ozon。
created: 2026-03-19
metadata:
  version: 2.0.0
  label: 1688铺货Ozon
  author: 1688官方技术团队
---

# 1688 到 Ozon 商品铺货

## 技能定位与分工

本技能负责三件事：**1688 侧数据获取（类目映射、图片翻译）、1688→Ozon 转换规则、提交前校验**。

**REQUIRED：所有 Ozon Seller API 调用统一通过 `ozon-api` 技能执行**：

1. 先查后调：`python3 ~/.agents/skills/ozon-api/scripts/lookup_endpoint.py show <路径>` 确认请求/响应 schema，禁止凭记忆拼请求
2. 统一调用：`bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh <路径> key=value`（复杂 body 用 `--json`）
3. 凭证同套：`OZON_CLIENT_ID` + `OZON_API_KEY`

⚠️ **Ozon 无沙箱环境，所有写操作直接生效于线上店铺。** 因此 Step 6 提交前校验门不可跳过。

## 什么时候使用

用户说需要铺货到Ozon、上架到Ozon、上传到Ozon、Ozon商品发布、Ozon产品上传、查询Ozon上传结果、铺货、1688商品铺货等。

## 前置配置（必须先完成）

⚠️ **使用本 SKILL 前，必须先配置以下参数，否则流程会失败。**

| 环境变量 | 说明 | 必填 | 用途 |
|---------|------|------|------|
| `OZON_CLIENT_ID` | Ozon 卖家 Client ID | ✅ | ozon-api 技能调用 |
| `OZON_API_KEY` | Ozon 卖家 API Key | ✅ | ozon-api 技能调用 |
| `OZON_CURRENCY` | 货币代码，必须与 Ozon 个人中心设置的币种匹配（`RUB` 或 `CNY`，默认 `RUB`） | ✅ | 定价与 `currency_code`，不匹配会报错 |
| `ALPHASHOP_ACCESS_KEY` | AlphaShop API Access Key | ✅ | 类目映射、图片翻译（AlphaShop） |
| `ALPHASHOP_SECRET_KEY` | AlphaShop API Secret Key | ✅ | 同上 |

如果用户没有提供这些参数，**必须先询问用户获取后再继续操作**。

**⚠️ AlphaShop 接口欠费处理：** 调用 AlphaShop（类目映射 / 图片翻译）返回欠费/余额不足错误时，**必须立即中断当前流程**，提示用户前往 https://www.alphashop.cn/seller-center/home/api-list 购买积分后再继续。

## 工作流程

```
 1. 解析1688商品（叶子类目 / itemId / SKU / 图片 / 标题）
         ↓
 2. queryCategoryMapping.py：1688类目 → Ozon类目（externalCategoryId，两个值都要用）
         ↓
 3. 并行：A) ozon-api 查类目属性列表   B) translate_images.py 翻译全部图片
         ↓
 4. ozon-api 查字典值（dictionary_id>0 的属性全部查询，禁止猜 dictionary_value_id）
         ↓
 5. AI 生成 Ozon 商品结构（定制化规则 + 定价规则，写入 tmp/my_products.json）
         ↓
 6. 提交前校验门（不通过 → 回 Step 5 修正，禁止带病提交）
         ↓
 7. ozon-api 上传 /v3/product/import（取 result.task_id）
         ↓
 8. ozon-api 查状态 /v1/product/import/info（result.items[].status = imported 即成功）
         ↓
 9. 失败回路：读 errors 定位属性 → 修正 → 重试（最多 2 次）
         ↓
10. imported 后设置库存（默认 9999）→ 输出结果与异常
```

**总则：任意一步失败，直接向用户报告原始错误，不要想象，不要编造。**

### Step 1 解析1688商品

- 解析叶子类目：优先取 `thirdCategoryId`，没有则取 `categoryId`——传的是**数字类目 ID**
- 必须拿到：1688 商品 `itemId`、每个 SKU 的 `SKU_ID` 与价格、标题、材质等属性、全部图片（主图 + SKU 图）
- **缺 `itemId` 或 `SKU_ID` 时必须向用户索取，禁止编造**（分别决定型号属性与 offer_id）

### Step 2 类目映射（唯一保留的 1688→Ozon 桥）

```bash
python3 queryCategoryMapping.py <1688类目数字ID>
```

- 返回的 externalCategoryId 一般是**两个逗号分隔的值**：`description_category_id,type_id`——**两个都要用，不要只取其中一个**
- 后文示例以 `17028922,91565` 为例，实际以映射返回为准

### Step 3 并行：属性列表 ∥ 图片翻译

**A) 查类目属性要求**（ozon-api）：

```bash
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v1/description-category/attribute \
  --json '{"description_category_id": 17028922, "type_id": 91565, "language": "RU"}'
```

从返回中记录每个属性的 `id`、是否必填（`is_required`）、`dictionary_id`；并确认：型号属性在本类目是 `22390` 还是 `8292`、品牌属性是 `85` 还是 `31`（**以本步返回为准**，不要凭记忆写死）。

**B) 翻译图片**（AlphaShop，源语种自动识别 → 俄语）：

```bash
python3 translate_images.py --image-url "<图片URL1>" "<图片URL2>" "<图片URL3>"
```

- **必须上传所有图片，不能只传一张**：主图 + SKU 图全部翻译
- 从响应 JSON 的 `translatedImageUrl` 提取翻译后 URL；单张失败（API 报错或无文字）保留原始 URL 继续
- 分配：`primary_image` = 第一张翻译后图片；`images` = **其余所有**翻译后图片（数组，不含 primary_image 那张）

### Step 4 字典值查询（禁止猜值）

对所有 `dictionary_id > 0` 的属性，必须查询合法的 `dictionary_value_id`，否则上架必报 `error_attribute_values_out_of_range`：

```bash
# 搜索模式（已知俄语关键词时，更精准）
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v1/description-category/attribute/values/search \
  --json '{"attribute_id": 85, "description_category_id": 17028922, "type_id": 91565, "search": "Нет бренда", "language": "RU"}'

# 列表模式（不确定关键词时；limit 最大 2000，翻页传 last_value_id）
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v1/description-category/attribute/values \
  --json '{"attribute_id": 10096, "description_category_id": 17028922, "type_id": 91565, "limit": 100, "language": "RU"}'
```

- 取返回中的 `id` 作为 `dictionary_value_id` 填入商品数据
- 品牌属性固定取 **"Нет бренда"**（不是 "Без бренда"），对应 dictionary_value_id 见 Step 4 查询结果
- 常见字典属性：品牌(85/31)、类型(8229)、颜色(10096)、尺码(4295)、性别(9163)、材质、季节

### Step 5 生成 Ozon 商品结构

- **结构规范**：严格参照 [references/ozon_item_structure.json](references/ozon_item_structure.json)，不得增删顶层字段
- **描述文案**：Seller API **无独立描述导入端点**，商品描述只能经属性 `4191` 提交。按 [references/offer_description.json](references/offer_description.json) 的结构构造俄语文案（可增加 content 数组元素，不可修改单个 content 的结构）
- **逐条执行下方「定制化规则」与「定价规则」**
- 结果写入 `tmp/my_products.json`

### Step 6 提交前校验门

逐项核对下方「提交前校验门」清单。**任何一项不过 → 回 Step 5 修正，禁止带病提交**（无沙箱，错值直接进线上店铺）。

### Step 7 上传

```bash
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v3/product/import --json "$(cat tmp/my_products.json)"
```

从响应的 `result.task_id` 取任务号，供 Step 8 / Step 10 使用。

### Step 8 查询上传状态

```bash
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v1/product/import/info task_id=<task_id>
```

`result.items[].status == "imported"` 即上传成功；`"skipped"` 表示内容与已有商品无变化，同样视为已入库，可继续 Step 10。

**轮询规则**：上传是异步任务，状态不会立即就绪——每 20~30 秒查询一次，最多轮询 10 次（约 5 分钟）；超时仍未 `imported` 则向用户报告 task_id，说明可稍后用 Step 8 命令复查，**不要死循环轮询**。

### Step 9 失败回路（最多重试 2 次）

1. 从 `result.items[].errors` 定位出错属性与原因
2. 修正 `tmp/my_products.json`（字典属性错误 → 回 Step 4 重新查询合法值）
3. 重走 Step 7 → Step 8
4. **第 3 次仍失败：停止重试**，向用户原样输出错误信息与已查询的候选字典值，等待人工决定
5. AlphaShop 欠费 → 立即中断（见前置配置）

### Step 10 库存联动（imported ≠ 可售）

**上传成功不代表商品可售——还必须设置库存：**

```bash
# 先查仓库，取一个 warehouse_id（默认取返回列表的第一个；用户指定仓库则用用户的）
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v1/warehouse/list

# 对 imported 商品设置库存（默认 9999 = 无限库存；每批最多 100 条）
bash ~/.agents/skills/ozon-api/scripts/ozon-call.sh /v2/products/stocks --json '{
  "stocks": [{"offer_id": "<SKU_ID>", "product_id": <product_id>, "sku": <sku>,
              "warehouse_id": <warehouse_id>, "stock": 9999}]
}'
```

> 等价做法：调用 `1688-distribution-ozon-stock` 技能的 `update --task-id <task_id>`（凭证同套）。
> `product_id` / `sku` 可从 `/v1/product/import/info` 或 `/v3/product/info/list`（按 offer_id）获取。

最后输出：task_id、各 SKU 上传状态、库存设置结果、异常清单。

## 定制化规则（Step 5 逐条执行）

| 字段 / 属性 | 规则 |
|---|---|
| `name` 标题 | **必须翻译成俄语**！不超过 500 字符（官方限制） |
| `items` | 与 1688 的 SKU **一一对应**，多 SKU 商品展开为多个 item。每个 item 的差异化属性（颜色、尺码等）取**该 SKU 自己**的规格值；共用属性（型号、货号、品牌、产地）同商品所有 item 一致 |
| `vat` | 固定 `"0"`（官方枚举：0 = 不征增值税） |
| `offer_id` | 使用 1688 的 SKU_ID（卖家自定义货号，≤50 字符） |
| 型号属性（`22390`，部分类目为 `8292`，以 Step 3 属性列表为准） | = 1688 商品 `itemId`（同商品所有 SKU 同型号） |
| `attributes` | 按 Step 3 属性要求生成。**优先必填**；`4191`（商品简介）必填；在保证正确的前提下尽量填满非必填项（能从 1688 数据提取或推断的都填） |
| `weight` / `weight_unit` | 统一换算为**克（g）**，注意 1688 原始单位（上限 1000kg）。1688 数据缺失时向用户索取，**禁止编造** |
| `dimension_unit` | 固定 `mm`；1688 的 cm 数据 **×10** 换算。缺失时同样向用户索取 |
| `color_image` | 默认空字符串 `""`（营销色图，可选字段） |
| `new_description_category_id` | 新铺货固定 `0`（仅给已有商品改挂类目时使用） |
| 值的语言 | 所有非数字、非单位类型的值（标题、颜色、材质、描述等）都要翻译成俄语 |
| `23487`、`4389` | 固定值为「中国」（俄语写作 «Китай»，以字典/属性要求为准） |
| `9048` 货号 | 随机生成的数字，**同一 1688 商品的所有 SKU 使用相同值** |
| 品牌属性（`85` 或 `31`，以 Step 3 为准） | 固定值 "Нет бренда"（dictionary_value_id 以 Step 4 查询为准；不是 "Без бренда"） |
| `4191` 商品简介 | **必须填写**。按 1688 标题/属性/材质生成俄语卖点文案（材质、功能、适用场景），结构参照 offer_description.json |
| `currency_code` | = `OZON_CURRENCY`，必须与卖家后台币种一致，否则报错 |
| `barcode` | 可选，默认不传 |
| `promotions` | 可选，默认不传 |
| `vendor_value` | **禁止传**——现行 `/v3/product/import` schema 无此字段（旧版遗留） |

## 定价规则

定价以用户的规则优先；未指定时用以下默认逻辑，结果填入 `price`，`old_price` 留空字符串 `""`（若填 `old_price`，官方要求**必须大于 `price`**）：

- **RUB**：1688 SKU 价 × 汇率 × 3。**汇率必须由用户提供或确认，禁止自行取数或拍脑袋**
- **CNY**：1688 SKU 价 × 3（无需汇率）

每个 item 的价格使用**对应 1688 SKU 的价格**分别计算。

## 提交前校验门（Step 6）

| # | 检查项 | 依据 |
|---|---|---|
| 1 | 所有 `is_required=true` 的属性已填值，且 `4191` 已填 | Step 3 属性列表 |
| 2 | 所有 `dictionary_id>0` 属性的 `dictionary_value_id` 全部来自 Step 4 查询结果，零猜测 | 字典规则 |
| 3 | item 必填字段齐全：`description_category_id`、`type_id`、`price`、`offer_id` | 官方 schema |
| 4 | `name` 为俄语且 ≤500 字符 | 官方限制 |
| 5 | 重量单位 g、尺寸单位 mm、数值已正确换算（cm→mm ×10） | 单位规则 |
| 6 | `primary_image` = 第一张翻译图，`images` = 其余全部翻译图 | 图片规则 |
| 7 | `price` 非空且符合定价规则；`old_price` 为空或 > `price` | 定价规则 |
| 8 | `currency_code` = `OZON_CURRENCY` | 币种一致 |
| 9 | `items` 数量 = 1688 SKU 数，`offer_id` 互不相同 | SKU 展开 |
| 10 | 不含 `vendor_value`、未传无依据的字段 | schema 约束 |

## Red Flags — 出现以下念头立即停下

- 「这个 dictionary_value_id 看起来像是对的，直接填」→ 禁止。回 Step 4 查询，否则 `error_attribute_values_out_of_range`
- 「imported 了，收工」→ 还差 Step 10 库存，商品目前**不可售**
- 「上传失败，再原样重传一次试试」→ 先读 `errors` 定位属性，盲传浪费重试次数
- 「校验门太繁琐，数据看起来没问题」→ 无沙箱环境，错值直接进线上店铺。必须过门
- 「汇率大概 13 左右吧」→ 汇率必须用户提供，禁止猜
- 「类目映射返回两个 ID，用第一个就行」→ 两个都要：`description_category_id` + `type_id`
- 「itemId/SKU_ID 找不到，编一个吧」→ 向用户索取

## 包含的脚本

| 脚本 | 用途 |
|---|---|
| `queryCategoryMapping.py` | 1688→Ozon 类目映射（AlphaShop，位置参数传类目数字 ID） |
| `translate_images.py` | 图片翻译为俄语（AlphaShop 翻译PRO，JWT 认证，`--image-url` 支持多张） |

**已废弃**（Ozon 侧调用已收敛到 `ozon-api` 技能，脚本可删）：`queryOzonProperties.py`、`queryDictionaryValues.py`、`upload_product.py`、`check_status.py`、`check_upload_status.py`、`batch_translate.py`（演示脚本）。

## 数据存储

所有临时文件（商品数据、翻译缓存、类目 ID 等）统一存放在 `tmp/` 目录（已被 .gitignore 排除）。商品数据固定为 `tmp/my_products.json`。

## 与其他技能的分工

- `ozon-api` — 所有 Ozon Seller API 的端点目录与调用（**REQUIRED**）
- `1688-distribution-ozon-stock` — 库存独立管理入口（Step 10 的等价替代）
- `ozon-listing-gen` — Excel 批量文案生成（标题/描述/Tag）；铺货源为 Excel 批量清单时先走它，再进本技能上传
- `ozon-product-tags` — 上架审核通过后，给商品批量补充「主题标签」（属性 23171）。本技能 Step 7 上传用的 `tmp/my_products.json` 可直接喂给它的 `build --import`，不必重新读回商品

---

**最后更新**: 2026-10-25
