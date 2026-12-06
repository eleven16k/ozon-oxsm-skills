---
name: ozon-product-tags
version: 1.0.0
description: 给已上架的 Ozon 商品批量补充/替换「主题标签」（Ozon 属性 23171 #主题标签）。用户说「生成标签」「补标签」「补充标签」「加主题标签」「SKU 标签」「给今天的商品打标签」「hashtag」「теги товара」「теги Ozon」，或要求按类目写俄语标签串并用 SPE 覆盖写入时，用本技能。也覆盖「标签写不进去」「读回没有标签」「英文标签报错 BR_hashtag_brand」这类排障。走 SPE API，不改价格/库存/图片。
---

# Ozon 商品主题标签（attr 23171）

给已有商品批量写入 Ozon 的 `#主题标签` 属性（id `23171`），**只改这一个属性**，价格、库存、图片、类目属性全部保持原值。

2026-12-06 在 YIWU 店实测：两批共 **50 个 SKU**（25 睡衣套装 + 25 单件睡裙），每 SKU 30 个标签，全部写入成功、审核通过、价格库存不变。

## 何时触发

- 「刚上架的 SKU 帮我生成标签」
- 「除了这几个，今天上架的其他 SKU 也补标签」
- 「Ozon 主题标签怎么写 / 标签写不进去」
- 「英文标签报 BR_hashtag_brand」

## 前置条件

| 变量 | 说明 |
|---|---|
| `SPE_API_KEY` | SPE 服务密钥（推荐），走 `X-API-Key`，需 `ozon.products` 能力域 |
| `SPE_TOKEN` | 兼容旧口径，JWT，走 `Authorization: Bearer` |
| `SPE_BASE_URL` | 可选，默认 `https://api.oxsm.gz.cn/api/v1` |
| `--store` | SPE 店铺 ID（如 YIWU = 11） |

脚本只依赖 Python 3 标准库。凭证**只从环境变量读**；本地调试可用 `--key-file` 指向自己缓存的密钥，但不要写进仓库或对话。

## 先读这几条（都是线上实测换来的）

1. **"生成标签" = 填属性 23171，不是条形码，也不是贴纸。** 先跟用户确认这一点再动手。
2. **Ozon 官方 `/v1/product/attributes/update` 写入无效**——返回 `task_id` 但读回根本没有 23171（space / nospace / comma 格式都试过）。**唯一可靠的写法是 SPE `import` 整卡覆盖**：在商品原有的 `attributes` 数组里追加/替换 23171，再整卡提交。
3. **整卡覆盖 = 漏字段即删字段。** 必须基于商品**当前的完整数据**改，不能只发 `offer_id` + 标签。优先用上架时生成的 import JSON；没有原文件时从 SPE `/ozon/products/info` 读回再构造（注意 4 字段视角差异，见 references）。
4. **只用全俄语标签 + 下划线连接多词。** 英文复合词（`#casualstyle` `#homewear` `#sleepwear`）会触发 Ozon `BR_hashtag_brand` 被误判成品牌名。`#сорочка_52_66RU` 这种「俄语词 + 数字 + 大写 RU 后缀」是已通过的先例。
5. **每 SKU 最多 30 个标签**，`#` 开头、无空格、无品牌词、无营销词（"купить"/"скидка" 之类）。实测 33 字符的超长词偶尔也过，但按 ≤30 生成更稳。
6. **审核期间读属性会短暂"丢标签"。** import 覆盖后商品重新进审核，这段时间 `attributes` 接口返回的 23171 数量会从 25 掉到 16 甚至 0，等全部 `approved` 后再读才稳定。**必须在审核全部通过后才验证，否则会误判失败并重提。**
7. **导入回执格式不固定**：有时返回 `{task_id, items:[...]}`，有时只有 `{task_id}`。只返回 task_id 是正常现象，不代表没提交。
8. 读属性接口 body 用 **`{"offerIds":[...]}`**（驼峰），`{"offer_ids":[...]}` 报 400。

## 工作流

脚本：`scripts/ozon_tags.py`

```bash
T() { python3 ~/.agents/skills/ozon-product-tags/scripts/ozon_tags.py "$@"; }
```

### 0. 确认范围与商品类型

向用户确认：哪些 SKU（offer_id 清单或上架 JSON）、商品类型（`nightgown` 单件睡裙 / `pajama-set` 睡衣套装 / `generic` 其他）、是否替换已有标签。

**必须拿到商品当前完整数据**。最稳的是上架时留下的 import JSON（本技能 `build` 直接吃它）；只有 offer_id 时先读回：

```bash
T fetch --store 11 --offers offers.txt --out current.json
```

### 1. 生成标签方案（只写文件，不提交）

```bash
T build --store 11 --import current.json --kind nightgown --out tagged.json --tags-out tags.json
```

- 内置三套词库：`nightgown` / `pajama-set` / `generic`，每套 25 个通用词 + 5 个类目特征词 = 30 个
- 自定义标签串用 `--tags "#标签1 #标签2 ..."`，或从文件读 `--tags-file tags.json`
- 脚本自动校验：`#` 开头、全俄语/数字/下划线、≤30 字符、≤30 个、无重复
- **把标签方案给用户看过再提交**

### 2. 提交（先 dry-run）

```bash
T apply --store 11 --file tagged.json --dry-run   # 只打印将提交什么
T apply --store 11 --file tagged.json             # 真正提交
```

回执里取 `task_id`。提交后价格/库存不动，审核状态会短暂清空再恢复。

### 3. 审核完成后验证

```bash
T verify --store 11 --file tagged.json --wait 15 --interval 10
```

`verify` 会等到**全部 SKU `approved` 且 `is_created`** 之后才读属性（避免中间态误判），并逐条打印：标签数、价格、库存、审核状态。任何一项不符就报错退出。

### 一步到位

```bash
T run --store 11 --import current.json --kind nightgown --yes
```

`run` = build → apply → verify，但仍会先打印标签方案；去掉 `--yes` 则只 build 不提交。

## 标签词库怎么来的

词库存在 `scripts/ozon_tags.py` 的 `PRESETS` 常量里，全部来自 2026-12-06 的实跑结果：

- `nightgown`：`#ночная_сорочка`、`#женская_ночная_сорочка`、`#сорочка_для_сна`、`#домашняя_одежда` … + 蕾丝/几何印花/针织系带/花卉荷叶边等特征词
- `pajama-set`：`#пижама_женская`、`#комплект_пижамы`、`#домашний_комплект`、`#пижама_для_плюс_сайз` … + 长裤/短袖/爱心印花/oversize 等特征词
- `generic`：无类目特征词的通用服饰池

要给新品类写标签，复制一份 preset 改特征词即可；**不要引入英文词**。

## 硬规则

1. **默认只预览** —— `apply` 必须显式调用，`run` 必须 `--yes`；不要在用户没看到标签方案时就提交。
2. **凭证只从环境变量取** —— 脚本不内置任何 key、店铺密钥或本地路径。
3. **整卡覆盖前先留底** —— 保留原 import JSON 副本；`build` 只追加/替换 23171，不动其他字段。
4. **验证必须在审核完成后** —— 见上面第 6 条，中途读属性会误判。
5. **失败如实回报** —— 打印 Ozon/SPE 原始错误与 task_id，不要编造成功。

## 排障

| 现象 | 原因 | 处理 |
|---|---|---|
| `BR_hashtag_brand` | 标签里有英文复合词 | 全部改成俄语 + 下划线 |
| 官方 attributes/update 返回 task_id 但读回无标签 | 该端点对此属性无效 | 改用本技能的 SPE import 覆盖 |
| 导入后读回标签数忽多忽少 | 审核未结束，中间态 | 等全部 approved 再验证 |
| `offer_ids` 报 400 | 驼峰要求 | 用 `offerIds` |
| 403 缺能力域 | 服务密钥没勾 `ozon.products` | 去 SPE 后台轮换密钥补勾 |
| 提交后价格/库存被清空 | 用了只有 offer_id + 标签的残缺 payload | 用完整商品数据整卡覆盖 |

## 深入资料

- `references/tag-rules.md` —— 标签格式、词库设计、SPE 接口字段与实测记录
