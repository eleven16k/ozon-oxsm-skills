# Changelog

本文件记录**技能库**的变更；单个技能的变更记在该技能自己的 SKILL.md 与版本号里。

## [0.1.3] - 2026-12-06

### 新增
- **`ozon-product-tags` 1.0.0**（saas）：给已上架 Ozon 商品批量补充/替换主题标签（属性 `23171`）。
  - `scripts/ozon_tags.py` 五个子命令：`fetch`（读回商品构造 import JSON）/ `build`（生成标签方案，本地纯运算）/ `apply`（SPE import 覆盖写入，带 dry-run）/ `verify`（审核完成后才验证）/ `run`（一条龙）。
  - 内置三套实跑验证过的俄语标签词库：`nightgown` / `pajama-set` / `generic`，每套 25 通用 + 5 类目 = 30 个；脚本强制校验格式（禁英文以防 `BR_hashtag_brand`）。
  - 固化两条 2026-12-06 实测结论：①Ozon 官方 `attributes/update` 对 23171 写入无效，只能走 SPE import 整卡覆盖；②审核期间读属性会短暂丢标签，必须等全部 approved 后再验证。
  - `references/tag-rules.md` 记录属性结构、格式规则、接口字段与两批 50 SKU 实跑数据。

## [0.1.2] - 2026-12-04

### 安全 / 开源清理
- **移除全部 SSH 直连生产机的凭证捷径**：授权统一走 API KEY。
  - `ozon-price-ops`：删 `stores` 子命令与 `psql`/`decrypt_spe_api_key`/生产库认店路径，
    凭证只认 `OZON_CLIENT_ID` / `OZON_API_KEY`。
  - `spe-product-image` / `ozon-frozen-card-color-fix` / `ozon-listing-fission`：
    删 SSH 取 `JWT_SECRET` 自签 admin token 的 fallback；凭证只认 `SPE_API_KEY`（X-API-Key）
    / `SPE_TOKEN`（Bearer），租户由凭证自动识别（`GET /tenants/current`）。
  - 删除 `ozon-price-ops/references/spe-credentials.md`（生产库解密说明）。
  - README / PUBLISHING / 各 SKILL.md / references 全面改为 API KEY 口径，去掉 `internal` scope。
  - 顺带修复 `spe_image.py` 三处 `api(..., token, ...)` 应为 `auth` 的未定义变量 bug。

## [0.1.1] - 2026-12-04

### 变更
- `ozon-price-ops` 升至 **1.1.0**：`set-price` 新增三道**防价格冻结护栏**——
  ①幂等跳过（目标价=现价不写）②划线价虚高拦截（`old_price/price>1.3`，`--allow-high-old` 放行）
  ③同 SKU 30 分钟改价冷却（`--force-recent` 强推）。阈值可用 `OZON_MAX_OLD_RATIO` /
  `OZON_REPRICE_COOLDOWN_MIN` 环境变量调；方案表分「将写入/幂等跳过/风控拦截」三段。
  SKILL.md 增补 Ozon Price Freeze 事故复盘与 SPE 采集箱→草稿→上架链路的正确写价顺序
  （价格只在草稿定一次、publish 与 import 二选一、先 publish 后 import）。

## [0.1.0] - 2026-12-02

首个版本。

### 新增
- 技能库骨架：`registry.json`（机器可读清单）、`install.sh` + `scripts/skillctl.py`
  （`list` / `install` / `link` / `uninstall` / `update` / `doctor` / `scan-secrets` / `sync` / `register`）。
- `scope` 分级：`public`（任何人，自带 Ozon Key）/ `saas`（需 SPE 账号，走 API KEY）。
- 收录 12 个 Ozon 相关技能（见 README 清单）。
- `template/`：新技能模板（SKILL.md 骨架 + 安全的脚本模板）。
- `docs/CONTRIBUTING.md`（贡献规范与自检清单）、`docs/PUBLISHING.md`（对外发布规则）。

### 变更
- `ozon-price-ops`、`spe-product-image` 的凭证来源统一为**环境变量 API KEY**：
  public 用 `OZON_CLIENT_ID` / `OZON_API_KEY`，saas 用 `SPE_API_KEY` / `SPE_TOKEN`。
  公开的是能力，不公开的是凭证捷径。

### 清理（本轮）
- 全局目录去重：`~/.zcode/skills/*` 里 10 个条目**不是重复拷贝，而是指向
  `~/.agents/skills/*` 的软链**（跨工具布局）。`doctor` 之前把软链误报成"重复"，
  已修正判定：解析后指向同一份 = 软链（正常），两份独立拷贝才报问题。
- octop-spe 专家库里的 4 个同名技能（`ozon-api`/`ozon-seller-api`/`ozon-profit-ledger`/
  `ozon-listing-gen`）**不是旧版副本**，是 **OXSM 代理版**（走 SPE 策略代理 + consent 授权，
  用户零 Ozon key），与本库的直连版（用户自带 Key）服务不同人群。
  已在 registry.json 用 `variant` + `related` 标注关系，README/CONTRIBUTING 写明"不要互串"。
- 明确"源 vs 分发副本"：`ozon-price-ops`、`spe-product-image` 的源在 SPE 仓库，
  本库是副本，改完跑 `./install.sh sync` 同步；registry 记录 `sourceOfTruth`/`synced_from`。

### 已知问题
- `ozon-api` 自带的 OpenAPI spec 快照约 4.6MB，仓库整体 7.6MB。
  为了"clone 完离线可用"暂时保留；后续可改为安装时按需下载。
