# 三条生图链路对照

同一个 SPE 后端，三条入口，状态机不同但计费口径与产出一致（都是 `cdn.oxsm.gz.cn` 公网图）。

| | 货源（采集箱）AI 套图 | AI 套图工坊（Studio） | 直生成（hosted） |
|---|---|---|---|
| 入口 | `POST /api/v1/source-products/{id}/generate-images` | `POST /api/v1/studio/jobs/analyze` → `…/generate` | `POST /api/v1/ai/image/generate-hosted` |
| 需要草稿 | ✅ 要（source_product 草稿） | ❌ 不要 | ❌ 不要 |
| 板块词表 | 24 类（7 基础 + 黄金主图公式 17 副图） | 行业模块（hair_appliance / furniture / general） | 仅 7 基础类 |
| 板块怎么定 | 请求 `imageTypes` / `suiteStyle` / `mainType` | 请求 `modules[]` 或智能推荐（按 count 取前 N） | 请求 `imageTypes[]`（顺序即顺序） |
| 两阶段 | 异步批次（轮询草稿 `imageGenStatus`） | ✅ 分析 → PLAN_READY → 生成 | ❌ 同步返回 URL |
| 参考图 | 草稿的采集图（可上传补充） | 调用方给 `refImages[{url,mime}]` | 调用方给 `referenceImageUrls` |
| 参考图计费 | **每张 350 厘** | **每张 350 厘** | **不收** |
| 出图单价 | 490 厘（3:4/1k/low） | 490 / 1090 / 3390 厘（standard/hd/uhd） | 490 厘 |
| 出图规格 | 3:4 / 1k / low 固定 | ratio 3:4，尺寸/品质三档可选 | 3:4 / 1k / low 固定 |
| 板块顺序 = 上架顺序 | ✅ | ✅（plan.images 顺序 = results 顺序） | ✅ |
| 结果字段 | 草稿 `generatedImagesJson` | 任务 `results[]{idx,title,url,status}` | 响应 `data[]`（URL 数组） |
| 历史/下载 | `GET /{id}/image-history`、`GET /{id}/images/zip?taskUuid=` | `GET /api/v1/studio/jobs/{uuid}` | 无（只有 run 记录） |
| 选中态 | `POST /{id}/images/selection`（上架只用 selected=true） | 无（顺序即全部上架） | 无 |

## 板块词表

**7 基础类**（三条链路里 hosted 与货源共用）：
`white_bg` 白底图 · `selling_point` **旧版卖点图** · `lifestyle` 场景图 · `closeup` 特写图 ·
`closeup_white_bg` 白底特写图 · `a_plus` A+详情图 · `dimension_chart` 尺寸图

**黄金主图公式 + 副图**（仅采集箱链路支持）：
`main_preset` 主图设计 · `hero_visual` 首屏主视觉 · `key_selling_points` 核心卖点图 ·
`usage_scene` 使用场景图 · `multi_angle` 多角度图 · `lifestyle_mood` 场景氛围图 ·
`product_detail` 商品细节图 · `brand_story` 品牌故事图 · `size_capacity` 尺寸/尺码图 ·
`effect_comparison` 效果对比图 · `spec_table` 规格参数表 · `craft_process` 工艺制作图 ·
`accessories_gifts` 配件/赠品图 · `series_showcase` 系列展示图 · `ingredients` 商品成分图 ·
`after_sales` 售后保障图 · `usage_tips` 使用建议图

**Studio 行业模块**（`GET /api/v1/studio/modules?industry=`）：
- `hair_appliance`：hero_visual / main_white / scene / detail_closeup / spec_label / comparison / safety / noise / gift_scene / after_sales
- `furniture`：hero_visual / fireplace_scene / bedroom_scene / carving_detail / size_spec / multi_angle / matching / series / texture / soft_furnish / comparison / spec_table / packaging / after_sales
- 其他（general）：hero_visual / scene / detail / size_spec / multi_angle / spec_table / comparison / after_sales

⚠️ Studio 出图时的行业取**租户画像的行业**（管理面设置），请求里改不了；
`--industry` 只是预览板块集。租户行业与商品不符时走直生成路径。

## 状态机

**采集箱**：`POST generate-images` → 202 `{"started":true}` → 草稿 `imageGenStatusJson`
`{state, total, done, current, log[], failedTypes[], refundedLi}` → `DONE`。
`state=running` 时可 `POST generate-images/cancel`（已出的张保留计费，未出的退费）。

**Studio**：`POST jobs/analyze` → 202 `{taskUuid, status=ANALYZING}` → `PLAN_READY`
（`plan.designSpec` + `plan.images[]{key,title,description,skill}`）→ 可 `PUT /jobs/{uuid}/plan` 改规划 →
`POST /jobs/{uuid}/generate` → `GENERATING`（`stageText` 报进度）→ `DONE`（`results[]`，
部分失败也 DONE，失败在 `results[].status=FAILED`）。
中途可 `POST /jobs/{uuid}/cancel`。

**hosted**：一次 POST 同步返回，失败即抛异常（无重试语义）。
