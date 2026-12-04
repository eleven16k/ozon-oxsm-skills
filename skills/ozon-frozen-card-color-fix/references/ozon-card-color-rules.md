# Ozon 冻结卡 / 颜色属性 实测规则

2026-11-27 在 SPE 生产的 YIWU 店（`ozon_stores.id=11`，client_id 4988459，租户 1）实测得出。代码里读不出来，规则都来自线上报文。

## 1. 冻结卡长什么样

Ozon `/v3/product/info/list` 的每条商品里有一块 `statuses`：

```json
"statuses": {
  "status": "moderated",            // Ozon 内部状态
  "status_name": "Не продаётся",    // 面向人的状态名：不出售
  "status_failed": "moderated",
  "moderate_status": "approved",    // 审核通过
  "validation_status": "success",   // 校验通过
  "is_created": false               // 卡还没被创建出来
}
```

- **冻结卡 = `status_name == "Не продаётся"` 且 `is_created == false`**（俄语「Не продаётся」＝不出售，`is_created=false`＝未创建）。
- `status == "moderated"` 只表示过了审核，**不表示卡建好了**。同一批里既有 `moderated + is_created=true`（已建成待售），也有 `moderated + is_created=false`（冻结）。
- 对照：正常的在售卡是 `status_name = "Готов к продаже"`（待售）或 `"Продаётся"`（在售），`is_created = true`，`sku` 是真实 SKU 号；冻结卡 `sku = "0"`（Ozon 还没分配 SKU）。
- SPE 的商品页签（销售中/等待库存/错误/已下架）是按 `status` 分桶的，**分不出冻结卡**；`statuses` 字段在 `/api/v1/ozon/products/page` 的每条 item 里都有，直接读它。

## 2. 两个颜色属性，别搞混

| 属性 | id | 类型 | 填什么 |
|---|---|---|---|
| «Цвет товара» 商品颜色 | **10096** | **字典属性**（dictionary_id=1494，500+ 条） | 只能填字典里的 `dictionary_value_id` + 对应俄语 value |
| «Название цвета» 颜色名称 | **10097** | 自由文本 | 任意文字（AI 翻译的俄语色名、营销色号） |

Ozon 对 10096 的官方说明（`/v1/description-category/attribute` 返回的 description）：

> Основной или доминирующий цвет товара. Если точного соответствия нет, используйте ближайшие цвета. Сложные цвета нужно описывать перечислением простых цветов. … Атрибут «Цвет товара» — это основной цвет. **Все остальные цвета можно перечислить в атрибуте «Название цвета»**, если он доступен в категории.

要点：
- 10096 只能填**一个**字典值，没有「追加第二个」的接口。
- **多色商品 = 10096 填主色，其余颜色写 10097。** 这是 Ozon 自己规定的表达方式。
- 字典里有 48 条双色调条目（如 972075641 `черно-красный` 黑红色、972075628 `бело-синий` 白蓝色、61607 `черно-серый` 黑灰色），真正的拼色商品可以直接选复合色 id；`черно-белый` 这种在取到的前 500 条里没有，用 `/v1/description-category/attribute/values/search` 搜更全。

拉字典：
`GET /api/v1/source-products/{有草稿的源货id}/draft/attributes/values?storeId=<店铺>&attributeId=10096&dictionaryId=1494`
（要有一个已生成草稿的源货，因为接口要靠它的类目/类型；返回 `[{id, value(俄), valueZh(中)}]`）

## 3. 同色系近色怎么挑

字典里每个色系都有 3–16 个候选值（例如黑色系有 11 个：`черный` 61574、`глубокий черный` 972075512、`черный матовый` 970671251、`черный графит` 972075516、`черный меланж` 972075525、`черный кристалл` 972075534、`черный каменный` 972075560、`антрацитовый` 972075570、`черно-серый` 61607、`графит` 972075518、`темно-серый` 61600）。

规则：
1. **同款同色算一组**，组内变体（尺码）必须用同一个新色值，否则 Ozon 按颜色把变体拆到不同的卡上。
2. 不同组尽量用不同的新色值，避免卡片之间撞属性。
3. 挑不出近色时再看主图（见 image-color-fallback.md）。

色系候选表在 `assets/color-families.json`（从线上字典生成，2026-11-27 版本）。

## 4. 重提的坑

- **`v3/product/import` 是整卡替换。** payload 里没带的字段＝被清空。所以除颜色外的字段一律沿用卡上现值。
- **重量尺寸在 `v3` 里是 null**（`weight/width/height/depth` 都在 v3 返回 null），但 `v4 product/info/attributes` 里有真实值。重提时用 v4 的值，不然等于把已填的重量尺寸清空。
- **单图商品的 `images` 是空数组**，主图只在 `primary_image` 里。`images` 空时把主图塞进 `images`，否则卡可能没图。
- **`primary_image` 是字符串**（v4 返回时是数组，取第一个），提交时按字符串给。
- **条码**从卡上现取（`barcodes[0]`），没有就不给；给了错的条码会撞货。
- 币种是 `CNY`（这些店用人民币报价），价格照抄 `price` / `old_price`。
- **导入任务返回 `imported` ≠ 卡建好了**：重提后 Ozon 要走一轮处理，1–2 分钟内状态才会从 `Не продаётся` 变成 `Готов к продаже`。
- 导入任务的结果在 `GET /api/v1/ozon/products/import/{taskId}?storeId=<店铺>`，每项带 `offer_id/status/product_id/errors`。

## 5. 凭证与调用路径

- 凭证统一走 `SPE_API_KEY`（X-API-Key，推荐）或 `SPE_TOKEN`（Bearer），租户由凭证自动识别。
  不直连 Ozon、不解密 Ozon Key、不连生产库、不自签令牌——这些事 SPE 后端自己做。
- 用到的接口（都在 `/api/v1/ozon/products` 下，需要 `integration:read` / `integration:write` 能力域）：
  - `GET  /page?storeId=&statusFilter=all&createdFrom=&createdTo=` —— 找冻结卡（item 里有 `statuses`）
  - `POST /info?storeId=` body `[offerId...]` —— 实时卡面（名称/价格/条码/图/状态）
  - `POST /attributes?storeId=` body `{"offerIds":[...]}` —— v4 完整属性 + 重量尺寸
  - `POST /import?storeId=` body `[OzonProductImportRequest...]` —— 整卡重提
  - `GET  /import/{taskId}?storeId=` —— 导入任务结果
- 生产表的结构变更要手动执行 SQL（`SPRING_FLYWAY_ENABLED=false`），但本流程**不碰表结构**，只读 SQL + 走接口。

## 6. 2026-11-27 那次实录的数

- YIWU 店当天 Ozon 新增 100 张卡，其中 75 张冻结（23 个款式组、17 种色名）。
- 23 组的原色 → 新色：黑→深黑/哑光黑/黑石墨/黑色混色/无烟煤/黑灰、白→象牙白/乳白/冷白、灰→灰石墨/灰色混色/黑灰、浅灰→金属灰、深灰→黑灰、卡其→橄榄、深卡其→沙土、杏→桃、咖→卡布奇诺、粉→柔和粉/红莓粉/芭比粉、浅粉→淡粉、粉玫→粉紫红、紫→淡紫、蓝→天蓝。
- 提交：1 个试点 + 4 批 8 个任务，**导入 0 失败**。
- 结果：19:52 试点卡转「Готов к продаже」，19:54 全部 75 张转成已创建并分配 SKU。
- 改色前后逐字段比对：名称/价格/old_price/币种/条码/类目/type_id/图片全部一致，只有 10096 变了；36 张原本 `images` 为空的卡补上了主图（没丢图）。
- **卡建出来了但库存仍是 0**，要开卖还得推库存。
