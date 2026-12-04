# Ozon 图片行为与 SPE 水印接口：实测记录

来源是 2026-11-27 在生产店铺「老农人」（storeId 41，预设 13）上逐个处理 237 个 SKU、1217 张图的那一次，以及对 SPE 代码的核对。文中的数字是那一次的观测值，不是 Ozon 的承诺；换店铺、换时间，以 `verify` 的实际结果为准。

## 1. 卡上的图片是怎么组成的

- `/products/info` 返回 `primary_image`（主图，1 个）和 `images`（其余轮播图）。那天全店 182 个多图商品的主图都不在 `images` 里；55 个只有一张图的商品是 `primary_image` 有值、`images` 为空。所以**张数 = `primary_image` 的个数 + `images` 的个数**。
- 发布只带轮播图时，Ozon 丢掉原主图，轮播第一张变成新主图。实测有 5 张变 4 张、12 张变 11 张。SPE 的批量水印接口就是这样丢图的。
- 发布列表的第一位会成为新主图。试点覆盖了 6 张、2 张、1 张三种形态，都是如此。
- 被替换下来的原图当天还能从 Ozon CDN 下载（`ir-21.ozonstatic.cn/...`），所以「从原图重烧」当天可行。能留多久没有验证。
- 不在售的商品只观察到一个样本：状态 `new`，带数字 SKU，价格已填，10 张图。给它发布图片之后，状态变成了 `price_sent`，也就是直接开卖。价格或必填属性不全的草稿会怎样，没有验证。脚本把一切不是 `price_sent` 的商品都按「不在售」跳过。

## 2. publish-to-ozon 实际做了什么

1. 先试 `/v1/product/pictures/import`。Ozon 已经废弃它，固定返回 code 9，直接失败。
2. 回退到 `/v3/product/import`。这是**整卡替换**：带类目、类型、现价、旧价、重量尺寸、全部属性和 `images`。所以 Ozon 会重新校验整张卡，草稿会被创建成在售商品。
3. 每 3 秒轮询一次导入结果，最多 20 次，共 60 秒。超时按 500 返回，错误文案里有「轮询超时」。
4. Ozon 接受后，往 `watermark_publish_verification` 写一行。SPE 的定时任务 60 分钟后开始核对卡上张数。

另外两点：

- 入参 `sku` 是 Ozon 的数字 SKU，不是货号 `offer_id`。服务端为了找到它，会把全店商品列表翻一遍，237 个商品是 3 页。
- `images` 只收 1 到 15 张。

## 3. 发布后的时间线

| 距发布 | 卡上的样子 |
|---|---|
| 0 到 60 秒 | `images` 里直接是推上去的 SPE 图床链接，形如 `cdn.oxsm.gz.cn/api/v1/ai-image/watermark/img/<uuid>`；`primary_image` 为空；状态 `offer_validated`，再到 `moderated` |
| 约 60 到 90 秒 | 状态回到 `price_sent`；链接变成 Ozon 自己的 `ir-21.ozonstatic.cn/s3/multimedia-1-*/<新 id>.jpg`；主图回到 `primary_image` |

所以发布后至少等 2 分钟再 `verify`。这段时间里库存接口也不接受这个商品，见第 8 节。这 60 到 90 秒里商品能不能下单，没有验证。

## 4. 同一组链接重推是空操作

- 6 张缺图卡原样重推，6 次都失败。接口返回 `data.uploaded = 0`、`data.error = "Ozon 拒绝该批图片"`；后端日志是 `v3 import 图片更新任务完成 … status=skipped errors=无`。
- 含义：链接和卡上已有的完全一样，Ozon 认为没有变化，就不重新抓图。
- 补图必须换链接，也就是用原图重新烧录，脚本里是 `reburn`。
- SPE 的「缺图自动补推」推的是同一组 `pushed_urls`，所以对这种情况不起作用。烧录结果在 SPE 图床按「文件时间加 24 小时」判过期、每小时清理一次（`watermark.storage.ttl-days: 1`，生产没有覆盖这个值），所以链接能活 24 到 25 小时。脚本对超过 20 小时的烧录结果一律重烧，宁可多烧一次。边缘缓存也许留得更久，不要指望。

## 5. Ozon 会漏抓个别图

- 233 张卡里有 6 张少 1 张。丢的都是轮播图，分别在第 2、4、5、12 位，主图都在。1217 张里丢 6 张，约 0.5%。
- 是随机的：同一组图片在兄弟尺码上完整上卡。
- 用原图重烧再发，6 张一轮就全部补齐。
- SPE 的定时核对任务在发布 60 分钟后发现缺图，会把同一组旧链接再推一次，对这种情况是空操作。在它核对之前把图补齐，它就直接记为通过。
- 导入任务报的是成功，只有核对张数才会发现。

## 6. 接口不稳定度（那一次）

- **发布**：237 次里有 4 次客户端断连，发生在约 5 秒处，报 `URLError`；另有 2 次 SPE 调 Ozon 超时，返回 502，`api-seller.ozonru.cn:443 failed to respond`。这 6 次都没落地：核对表里没有它们的记录，重做之前核对过，卡上仍是原图。
- **改库存**：88 次里有 7 次没拿到回执，是断连或 `OZON_API_ERROR`。设库存是幂等的，读一次实时库存再重做就行。
- 没有观察到网关在 100 秒处掐断请求。最长的一个 SKU 从烧录到发布返回共 38 秒，nginx 的读超时是 600 秒。
- 库里的时间和后端日志是北京时间，脚本的流水是 UTC，交叉核对时差 8 小时。

## 7. 速度

- 每个 SKU 7 到 35 秒，其中烧录 1 到 12 秒，发布多数在 7 到 15 秒。237 个串行用了 67 分钟，库存那一遍约 6 分钟。
- 发布接口有 15 张上限，还要全店翻页，店越大越慢。不要靠并行去抢时间。

## 8. 库存

- `PUT /api/v1/ozon/products/stocks?storeId=` 对应 Ozon 的 `/v2/products/stocks`。FBS 商品带上仓库 id（`warehouse_id`）成功了 88/88。不带会怎样，没有验证。
- Ozon 只在 `price_sent` 状态接受库存，同一商品同一仓库 30 秒内只能改一次。
- 每次成功都会让 SPE 把店铺快照标脏，并触发一次重同步。无害。
- 商品一有库存就能买了，所以放在水印之后做。

## 9. 判定「这次之前有没有打过水印」

SPE 没有任何一处记着「这个货号用的是哪个预设」，所以要靠几条证据合起来看。

**发布核对表 `watermark_publish_verification`。** `publish-to-ozon` 和界面上的批量水印成功后各写一行，记着货号、时间、推了几张。它不记预设 id，所以一行记录只能证明「某时刻有人给这个货号推过水印图」。

**后端日志里有预设 id。** 界面批量水印每次会打一行 `批量水印: storeId=41, presetId=13, count=10`，紧接着每个货号一行 `发布水印图到 Ozon(按商品): ... offerId=..., images=N`。查法见第 11 节。日志里的时间也是北京时间。

**预设的修改时间**：`GET /api/v1/ai-image/watermark/presets` 返回里的 `updatedAt`，不用查库。

把一个货号认定为「已经是这次的样式」，至少满足下面一条：

- 后端日志里它那次用的是本次的 `presetId`。
- 用户确认过当时用的就是这个预设。

预设后来改过、证据对不上、或者用户说之前用别的工具加过水印，都算认不定，问用户。认定了的加进 `run --skip`。宁可多问一句：漏做一个随时能补，把做过的再做一遍就是双层，修不回来。

## 10. 接口契约

基地址 `https://api.oxsm.gz.cn`，鉴权是 `Authorization: Bearer <租户 ADMIN 的 JWT>`。按设计只有 ADMIN 和 SUPER_ADMIN 角色有 `integration:read` 和 `integration:write`，实际上见第 13 节。服务间通道（`/api/v1/agent/tools/**`、策略代理）不覆盖这些接口。店铺必须是已激活且已验证。

| 用途 | 请求 | 要点 |
|---|---|---|
| 核对身份 | `GET /api/v1/auth/me` | 看 `tenantId`、`role`。响应里带着 token 本身，打印时只取这几个字段 |
| 找店铺 | `GET /api/v1/integration/ozon/stores` | 按返回的 `storeName` 匹配，取 `id` |
| 找预设 | `GET /api/v1/ai-image/watermark/presets` | `data[]` 里按 `name` 匹配，取 `id` |
| 商品列表 | `GET /api/v1/ozon/products?storeId=&limit=100&lastId=&visibility=ALL` | 按 `lastId` 翻页，到空为止；SPE 不传 `archived` 参数，那次返回的 237 个里没有已归档的 |
| 商品详情 | `POST /api/v1/ozon/products/info?storeId=`，请求体是货号数组 | 每批最多 100 个；返回实时的 `primary_image`、`images`、`sku`、`statuses.status`、`stocks.stocks[].present` |
| 烧录 | `POST /api/v1/ai-image/watermark`，`{"imageUrls": [...], "presetId": 13}` | `results[].success` 为 false 时，`watermarked` 里放的是原图链接，不能推 |
| 发布 | `POST /api/v1/ai-image/watermark/publish-to-ozon`，`{"storeId", "sku", "images"}` | `sku` 是 Ozon 数字 SKU；`images` 1 到 15 张；整卡替换 |
| 仓库 | `GET /api/v1/ozon/products/warehouses?storeId=` | 取 `warehouse_id` |
| 按仓库存 | `GET /api/v1/ozon/products/warehouse-stocks?storeId=&sku=` | 每个仓的 `present`、`reserved` |
| 改库存 | `PUT /api/v1/ozon/products/stocks?storeId=`，`[{"offer_id", "stock", "warehouse_id"}]` | `result[].updated` 为 true 才算成功 |
| 调用余量 | `GET /api/v1/subscription/usage` | `apiCallRemaining`；订阅过期或超限时其余接口返回 403 |

发布的返回有两种形态。成功是 `{"success": true, "data": {"productId", "total", "uploaded", "results", "error"}}`，`data.success` 恒为 true，Ozon 拒绝时表现为 `uploaded` 为 0。失败是 400 或 500，`{"success": false, "error"}`。

SPE 的本地快照表 `ozon_product_snapshot` 可能是一天前的，那次就比线上少 12 个商品。任何判断都以 `/products/info` 的实时结果为准。

## 11. 日志关键字

排查时可在服务端日志里检索这些关键字（日志访问由运维/后端提供，本技能不含生产机连接方式）：

- `发布水印图到 Ozon`
- `v3 import 图片更新任务完成`
- `发布到 Ozon 失败` / `水印烧录失败`

`v3 import 图片更新任务完成 taskId=… offerId=… status=…` 这一行里的 `status` 是 Ozon 的原话：`imported` 是成功，`skipped` 是链接没变化。

## 12. 现象对照

| 现象 | 含义 | 动作 |
|---|---|---|
| 发布返回 `uploaded = 0`，「Ozon 拒绝该批图片」 | 多半是 `skipped`：链接和卡上一样 | 看日志确认。要换图就用原图重烧，`reburn` |
| 客户端断连、502、504、524 | 结果未知 | 不重发。等 10 分钟后 `run --retry-lost`，由脚本核对卡未变再重做 |
| 500 且文案带「轮询超时」 | 导入任务已提交，Ozon 可能还在处理 | 同上，按未知处理 |
| 500，文案是 `v3 import 图片更新失败` | 导入可能提交了，也可能没有。SPE 把轮询时的异常也包成这句 | 按失败处理。`run --retry-lost` 会先核对卡未变再重做 |
| 400，「SKU … 不在当前选定的店铺中」 | 货号或店铺对不上 | 核对 `storeId` 和 `sku` |
| 400，「图片数量不能超过 15 张」 | 图太多 | 脚本在烧录前就会拦下，问用户留哪些 |
| `verify` 显示张数比推送少 | Ozon 漏抓 | `reburn --only`，等 2 分钟再核对 |
| `verify` 显示图片没变 | 还在 90 秒的处理期内，或者发布其实没落地 | 先等 2 分钟。状态是 `failed` 或 `unknown` 的用 `run --retry-lost`；状态是 `published` 的用 `reburn --only` |
| 状态 `failed` 或 `unknown`，卡上已经换了图 | 发布其实生效了，只是失败了或回执丢了 | 下载主图看一眼（`verify --all` 的每行里有 `main_image`），一层水印且张数对，就 `confirm --only` |
| 状态 `unknown`，说卡上的图和盘点时不一样 | 流水回滚过，或盘点之后有人改过图 | 下载主图看。是原图就重跑 `inventory`；是水印图说明做过而记录丢了，报告用户 |
| 状态停在 `offer_validated` 或 `moderated` | Ozon 还在处理 | 等。几分钟都不恢复再看日志 |
| 脚本退出码 0，但 `report` 还列着 SKU | 0 只表示命令跑完了 | 按 `report` 逐类收尾 |
| 脚本退出码 2 | 命令本身不对：空目录没带 `--new`、缺 token、缺盘点结果 | 按提示补上 |
| 脚本退出码 3 | token 失效 | 向用户重新要 token，重跑同一条命令续跑 |
| 脚本退出码 4 | 连续失败，自动熔断 | 先找原因（日志、预设、凭证），再重跑续跑 |
| 脚本退出码 5 | 同一工作目录已有实例在跑 | 不要再起一个，去看那个实例的日志 |
| 脚本退出码 6 | `reburn` 或 `confirm` 里有没成功的 | 看日志里每一行的原因 |

## 13. 鉴权的实际情况

SPE 这个仓库没有启用 `@EnableMethodSecurity`，所以控制器上写的 `@PreAuthorize("hasAuthority('integration:write')")` 之类不参与鉴权，`SecurityConfig.java` 的注释里也是这么写的。`/api/v1/integration/**`、`/api/v1/ozon/products/**`、`/api/v1/ai-image/watermark/**` 在 `SecurityConfig` 里没有单独的角色规则，落到 `anyRequest().authenticated()`。

- 同租户里任何登录用户都能调这些接口，包括 USER 角色。
- 跨租户仍然挡着：控制器和 Service 会用当前 JWT 的租户去校验店铺归属。
- `GET /api/v1/integration/ozon/stores/{storeId}/api-key` 会返回解密后的 Ozon Seller Key，同样在这条规则下。

这是 SPE 自己的权限缺口。做水印用不着依赖它，凭证照旧向用户要 ADMIN 的，但值得跟用户提一句。

## 14. 还没有验证的事

- Ozon 遇到已经失效的图片链接会怎样：漏掉那一张、整个导入失败，还是把卡清空。所以不要推可能过期的链接，用原图重烧。
- 被替换下来的原图能在 Ozon CDN 上留多久。只确认过当天能下载。
- 卡长时间停在 `offer_validated` 或 `moderated` 是什么情况，等多久算异常。
- 带 `tiled` 平铺的大面积水印会不会被 Ozon 的图片审核拒收。
- `skipped` 除了「链接和卡上一样」之外还有没有别的触发条件。遇到时看后端日志里的 `status=`。
