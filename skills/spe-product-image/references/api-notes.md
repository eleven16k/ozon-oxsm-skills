# SPE 生图 API 笔记

实测于 2026-12-02（生产环境 `https://ozon.oxsm.gz.cn`，引擎 `zenmux`）。

## 端点

| 用途 | 端点 | 权限 |
|---|---|---|
| 直生直托管（agent 集成首选） | `POST /api/v1/ai/image/generate-hosted` | 登录用户，按 JWT 租户扣积分 |
| 引擎 + 能力 + 余额 | `GET /api/v1/ai/image/engine` | 登录用户；ADMIN 额外给引擎清单 |
| 切换引擎（热切） | `POST /api/v1/ai/image/engine` | ADMIN / SUPER_ADMIN |
| 积分余额 | `GET /api/v1/credit/balance` | 登录用户 |
| 价目配置 | `GET /api/v1/ai/credit/pricing-config` | 登录用户 |
| 单价估算 | `GET /api/v1/ai/credit/estimate?operation=IMAGE_GENERATE&imageSize=1k&quality=low&aspectRatio=3:4` | 登录用户 |
| 卖点俄语润色 | `POST /api/v1/ai/image/polish-selling-points` | 登录用户（5 积分/次） |
| 合规注入词 + 负面关键词 | `GET /api/v1/ai/image/sensitive-words/injection?platform=ozon` | 公开 |
| 采集箱套图提交 | `POST /api/v1/source-products/{id}/generate-images?count=N` | `integration:write` |
| 套图取消 | `POST /api/v1/source-products/{id}/generate-images/cancel` | `integration:write` |
| 套图进度 + 出图清单 | `GET /api/v1/source-products/{id}/draft` | 登录用户 |
| 套图历史批次 | `GET /api/v1/source-products/{id}/image-history` | `integration:read` |
| 套图 ZIP 下载（可按批次） | `GET /api/v1/source-products/{id}/images/zip[?taskUuid=…]` | `integration:read` |
| 选图（上架只用 selected=true） | `POST /api/v1/source-products/{id}/images/selection` body `{"selectedIds":[…]}` | `integration:write` |
| 单张重生成 | `POST /api/v1/source-products/{id}/images/{imageId}/regenerate` | `integration:write` |

**`{id}` 是 `source_product.id`，不是 `source_product_draft.id`**——草稿是货源下的一个版本，
接口路径用的是货源 id。搞错会 404。

## generate-hosted 请求/响应

```json
POST /api/v1/ai/image/generate-hosted
{
  "referenceImageUrls": ["https://…/a.jpg"],   // ≤5，公网可下载
  "imageTypes": ["white_bg", "lifestyle"],      // ≤5，每个类型出 1 张
  "additionalDescription": "俄语描述/卖点",      // ≤2000，注入提示词
  "sellingPoints": ["卖点1", "卖点2"]            // ≤10，仅 selling_point / a_plus 类型使用
}
→ {"success": true, "data": ["https://cdn.oxsm.gz.cn/api/v1/source-images/gen-xxxx.png", …]}
```

固定参数（服务端写死，调用方改不了）：`platform=ozon`、`aspectRatio=3:4`、`imageSize=1k`、
`quality=low`、`count=1`、价格档 `image-gen-1k-rect-low`。

类型白名单（`AiImageService.GEN_HOSTED_IMAGE_TYPES`，写错会 400 `未知生图类型`）：
`white_bg` 白底图、`selling_point` 卖点图、`lifestyle` 场景图、`closeup` 特写图、
`closeup_white_bg` 白底特写图、`a_plus` A+详情图、`dimension_chart` 尺寸图。

## 计费单位：厘，不是积分

- 余额字段 `creditBalance` 的单位是**厘**；`credit-rate=100` 时 **1 积分 = 10 厘**。
- 单价 `image-gen-1k-rect-low = 490 厘 = 49 积分/张`（`ai.credits.pricing.*`，可用
  `AI_CREDITS_IMAGE_GEN_1K_RECT_LOW` 环境变量覆盖）。
- 参考图附加费 `refImageSurchargeLi = 350 厘 = 35 积分/张`：
  - **hosted 通路不收**（实测 1 图 + 1 参考图 = 490 厘）；
  - **采集箱套图收**（`SourceProductImageGenService` / `StudioJobService` 调用 `chargeRefImages`，
    每张都收，`refImageTotalCost = max(1,min(n,5)) × 350`）。
- 报价优先查 `/api/v1/ai/credit/estimate`（权威），别用本地硬编码表。
- 额度不足 → HTTP 402 `AI 积分不足，请先充值`。

## 引擎

- 当前引擎存在 `system_config.ai_image_engine`（生产值 `zenmux`），管理面可热切：
  `gemini` / `openai` / `zenmux` / `seedream`。
- `zenmux` → `openai/gpt-image-2`（`ZENMUX_BASE_URL=https://zenmux.ai/api/v1`，国内走
  `zm.oxsm.gz.cn` 反代）；`seedream` → `doubao-seedream-5.0-pro`（Ark 兼容 `/images/generations`）。
- `GET /api/v1/ai/image/engine` 返回每个引擎的 `enabled` 与 `maxRefImages`
  （zenmux/seedream 5 张，openai/gemini 当前 0）。

## 提示词注入

服务端在生成前自动拼入：
1. **Ozon 俄区合规词**（38-FZ 广告法禁止词清单）；
2. **负面关键词**（禁 smoking/alcohol/military/weapon/暴露/政治旗帜/社媒 logo…）；
3. 采集箱套图还会注入：AI 分析出的卖点、尺寸信息、变体上下文、套图风格与主图类型。

所以：**不要自己往提示词里塞合规词**，会互相干扰；想让图变就改 `--desc` / `--point` / 风格参数。

## 产物与坑

- 托管地址形如 `https://cdn.oxsm.gz.cn/api/v1/source-images/gen-<hash>.png`，公网可访问、可直接上架 Ozon。
- **CDN 会挡 Python-urllib 的 UA**（curl 200 / urllib 403）——用脚本的 `download` 子命令（已带浏览器 UA）
  或直接 `curl -o`。
- 出图规格 3:4 → 1k 实际像素约 1024×1360。
- 采集箱套图一次批次几分钟（每张约 40–50 秒），进度看 `imageGenStatusJson`
  （`state` / `total` / `done` / `log[]` / `failedTypes`），失败会退未出图部分的积分（`refundedLi`）。

## 已知后端缺陷：polish-selling-points 恒 500

`POST /api/v1/ai/image/polish-selling-points` 目前**任何请求都返回 500**：

```
HV000030: No validator could be found for constraint 'jakarta.validation.constraints.Size'
validating type 'java.lang.Integer'. Check configuration for 'maxSuggestions'
```

原因：`PolishSellingPointsRequest.maxSuggestions` 是 `Integer`，却用了 `@Size(min=1,max=10)`
（`@Size` 只适用于 CharSequence/Collection/Map/数组）。字段有默认值 5 → 非空 → 校验器直接抛异常。
修法：改成 `@Min(1) @Max(10)`。

在此之前，卖点润色走 `--desc` / `--point` 直接写俄语（引擎自己会翻中文）。

## 实测记录（2026-12-02，生产）

- 直生 1 图 + 1 参考图 → 490 厘；2 图 → 980 厘（与 `/api/v1/ai/credit/estimate` 报价一致）。
- 参考图为 YIWU 店的 Ozon 图床 URL（`ir-21.ozonstatic.cn`）→ 服务端下载正常。
- 产物：白底图 1024×1360 纯白背景；场景图带俄语卖点浮层（"Для современной квартиры" 等）。
  样例见 `../assets/gen-47b07d8199de4dd1.png`。

## AI 套图工坊（Studio）契约

| 用途 | 端点 | 说明 |
|---|---|---|
| 上传参考图 | `POST /api/v1/studio/uploads`（multipart `files`） | 返回 `{images:[{url,mime}]}`，永久托管 |
| 租户画像 | `GET/PUT /api/v1/studio/tenant-profile` | 含行业、品牌、风格锚点、积分余额 |
| 板块清单 | `GET /api/v1/studio/modules?industry=` | 出图实际用**租户画像的行业** |
| 价目 | `GET /api/v1/studio/pricing` | 三档：standard 1k/low、hd 2k/medium、uhd 4k/high |
| 分析 | `POST /api/v1/studio/jobs/analyze` | 返回 `{taskUuid, status}`，异步出计划 |
| 查任务 | `GET /api/v1/studio/jobs/{taskUuid}` | `{status, stageText, plan, results[], errorMessage}` |
| 改规划 | `PUT /api/v1/studio/jobs/{taskUuid}/plan` | 可增删 `plan.images[]` |
| 生成 | `POST /api/v1/studio/jobs/{taskUuid}/generate` | body 可传 planOverride |
| 取消 | `POST /api/v1/studio/jobs/{taskUuid}/cancel` | |
| AI帮写 | `POST /api/v1/studio/ai-write` | 出 3 套需求文档方案，200 厘/次 |

AnalyzeRequest 字段：`productName, category, sellingPoints, productProfile, refImages[{url,mime}],
styleKey, imageType, platform, language, expert, ratio, imageSize, quality, count, modules[]`。
`plan.images[]` 的 **key 就是板块 key**，顺序即上架顺序。

## 上传 Ozon 的三个坑（2026-12 实锤）

1. **只能用 `/v2/product/pictures/import`（按 offer_id 定位）**：
   `{"items":[{"offer_id","primary_image","images":[...]}]}` → 返回 `task_id`（异步，Ozon 自己拉图）。
   v1（按 product_id）已下线（HTTP 400 code 9 obsolete method）。
2. **图太大 → Ozon 拉取超时 → 商品图被回滚成旧的**：
   报错形如 `can't write file: context deadline exceeded (Client.Timeout…)`。
   实测 ~2MB 的 PNG 会被拉爆（从我们 CDN 拉要 20s），1.3MB 勉强、2.17MB 必失败。
   解法：压成 JPEG（质量 82，1024×1360 → 30–190KB）再上传。
3. **连续多次 import 会互相覆盖，出现"此起彼伏"的翻转**：
   后一次 import 取代前一次，前一次若还在处理中会把图集回退。
   做法：一次只导一个商品，导完等 2–3 分钟用 `/v2/product/pictures/info` 校验再导下一个。
   注意两个接口可能不一致：`/v2/product/pictures/info`（含 errors）比 `/v4/product/info/attributes` 实时，
   `attributes` 里的 `images` 数组**包含主图**。
