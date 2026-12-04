# ozon-oxsm-skills

Ozon / OXSM 运营技能库 —— 给 ZCode、Claude Code 等 agent 装的**可复用技能包**。

一条命令接入：

```bash
git clone <repo> ~/ozon-oxsm-skills && cd ~/ozon-oxsm-skills
./install.sh install --scope public   # 只装对所有人开放的技能
./install.sh install --scope saas     # 装需要 SPE 后端账号的技能
./install.sh list                     # 看清单
./install.sh doctor                   # 自检（来源/版本/密钥风险/重复/环境变量）
```

> 注意：`install` 是子命令，不能省略。源技能默认装到 `~/.agents/skills/`
> （ZCode / Claude Code 运行时目录）；**WorkBuddy 从 `~/.workbuddy/skills/` 加载技能**，
> 要在 WorkBuddy 里用需加 `--dest ~/.workbuddy/skills` 或做个软链。

## scope 分级：谁能装

| scope | 含义 | 依赖 | 典型人群 |
|---|---|---|---|
| `public` | 对所有人开放 | 只有 Ozon 官方 API + 自己的 `OZON_CLIENT_ID` / `OZON_API_KEY` | 任何卖家、任何开发者 |
| `saas` | 需要 SPE 后端账号 | `SPE_BASE_URL` + `SPE_API_KEY`（或 `SPE_TOKEN`） | SPE 的付费客户 |

**授权统一走 API KEY，不碰任何生产库 / 内网**：所有脚本都只认环境变量里的凭证，
租户身份由凭证自动识别，不需要也不允许直连生产机、解密别人的 api_key 或自签 admin token。

```bash
# public 技能：自己的 Ozon 店铺 API Key
export OZON_CLIENT_ID=... OZON_API_KEY=...

# saas 技能：SPE 服务密钥（推荐）或自己的登录 JWT
export SPE_BASE_URL=https://ozon.oxsm.gz.cn
export SPE_API_KEY=sk_live_...     # X-API-Key，租户级、可撤销、可限能力域
# 或：export SPE_TOKEN=<自己的 JWT>
```

## 技能清单

| scope | 技能 | 说明 | 依赖 |
|---|---|---|---|
| public | `ozon-api` | Ozon 官方 API 全量目录（Seller 483 + Performance 48 端点）+ `lookup_endpoint.py` 查参数 | — |
| public | `ozon-seller-api` | Seller API 日常快捷入口：订单/商品/库存/财务/评分 | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `ozon-profit-ledger` | 利润账本：拉签收订单、拆全成本、RUB→RMB | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `ozon-listing-gen` | 读 Excel 生成多语 Listing | — |
| public | `ozon-price-ops` | 改售价、改促销限制价(min_price)、系列价格体检、找低价商品 | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `1688-Product-to-Ozon` | 1688 铺货上架 Ozon（类目映射/属性/上传/库存） | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `1688-distribution-ozon-stock` | Ozon 库存管理 | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `linkpix-ozon-image` ★ | 青虎 AI 出 Ozon 商品图（第三方来源，MIT-0，保留署名） | `QHKIT_TOKEN` |
| saas | `spe-product-image` | SPE 自家生图：1688/Ozon 链接或上传图直出套图、板块可选、AI 套图工坊、上架 Ozon | `SPE_BASE_URL` `SPE_TOKEN` |
| saas | `ozon-listing-fission` | 把出过单的链接裂变成新链接 | `SPE_BASE_URL` `SPE_TOKEN` |
| saas | `ozon-frozen-card-color-fix` | 修复冻结商品卡颜色 | `SPE_BASE_URL` `SPE_TOKEN` |
| saas | `watermarking-spe-products` | 商品图加水印 | `SPE_BASE_URL` `SPE_TOKEN` |

★ = 第三方来源，分发时保留 `skill-card.md` / `_meta.json` 与作者信息。

机器可读清单：[registry.json](registry.json)。

## 同名不同实现（改之前先看这里）

有 4 个技能在 **octop-spe 专家库**里也有同名版本，**它们不是旧版副本，是另一种实现**：

| 技能 | 本库（direct-key 直连版） | octop-spe（oxsm-proxy 代理版） |
|---|---|---|
| `ozon-api` | 用户自带 `OZON_CLIENT_ID`/`OZON_API_KEY`，直连官方 API | 走 SPE 策略代理（TEA-49 固定 origin）+ consent 授权，**用户零 Ozon key** |
| `ozon-seller-api` | 同上 | 同上 |
| `ozon-profit-ledger` | 同上 | 同上 |
| `ozon-listing-gen` | 同上 | 同上 |

两者服务于不同人群（开发者自持 Key vs 终端用户免 Key），**不要互相覆盖或同步**，改动前确认改的是哪一份。
registry.json 里用 `variant` + `related` 字段记录了这层关系。

## 源与副本

`ozon-price-ops`、`spe-product-image` 的**源在 SPE 仓库**（`~/ai-plan/SPE/.agents/skills/`），
本库里是**分发副本**。改完源侧后执行：

```bash
./install.sh sync --only spe-product-image    # 把项目侧改动同步进本库 skills/
```

`sync` 会同时更新 registry.json 里的 `synced_from` / `synced_at`。

## 目录结构

```
ozon-oxsm-skills/
├── README.md            本文件（人类索引）
├── registry.json        机器可读清单（安装器读它）
├── install.sh           安装入口（薄壳 → scripts/skillctl.py）
├── scripts/skillctl.py  list/install/link/uninstall/update/doctor/scan-secrets/register
├── template/            新技能模板（复制即用）
├── docs/
│   ├── CONTRIBUTING.md  新增/修改技能规范 + 提交自检清单
│   └── PUBLISHING.md    对外发布流程、scope 判定、许可证与署名
└── skills/              随库分发的技能（从各处源同步过来的副本）
```

## 常用命令

```bash
./install.sh list                     # 清单
./install.sh install --scope public   # 装（拷贝到 ~/.agents/skills）
./install.sh install --only spe-product-image --link   # 软链工作区（开发态，改完即时生效）
./install.sh update                    # git pull + 覆盖已装技能
./install.sh doctor                   # 自检
./install.sh scan-secrets ~/some/dir  # 扫硬编码凭据
./install.sh register --name x --summary "..." --scope public --path ~/.agents/skills/x
```

## 给开发者

- 新增技能：复制 `template/`，改 `SKILL.md`，在 `registry.json` 登记，跑 `./install.sh doctor`。
- 硬规则见 [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)；对外发布前必读 [docs/PUBLISHING.md](docs/PUBLISHING.md)。
