# ozon-oxsm-skills

Ozon / OXSM 运营技能库 —— 给 Claude Code、ZCode、WorkBuddy 等 AI Agent 安装的**可复用技能包**。每个技能是一份 `SKILL.md`（提示词 + 工作流）+ 可选脚本，复制到 Agent 的技能目录即可使用。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE) ![Version](https://img.shields.io/badge/version-0.1.3-green) ![Skills](https://img.shields.io/badge/skills-13-orange)

- **覆盖 Ozon 运营全链路**：官方 API、铺货上架、库存、定价、利润账本、Listing 生成、AI 生图、水印、冻结卡修复、链接裂变。
- **授权统一走 API KEY**：所有脚本只认环境变量凭证，租户身份由凭证自动识别；不含任何生产库直连、SSH 运维或自签令牌路径。
- **两种接入方式**：`public` 技能自带 Ozon Key 即可用；`saas` 技能需 SPE 后端服务密钥。

## 快速开始

需要 Python 3（macOS 自带，Linux 自行安装）。

```bash
git clone git@github.com:eleven16k/ozon-oxsm-skills.git && cd ozon-oxsm-skills
./install.sh install --scope public   # 安装 public 技能（自带 Ozon Key 即可用）
./install.sh list                     # 查看技能清单
./install.sh doctor                   # 自检：来源 / 版本 / 密钥风险 / 环境变量
```

`install` 是子命令，不能省略。源技能默认装到 `~/.agents/skills/`（Claude Code / ZCode 运行时目录）。**WorkBuddy 从 `~/.workbuddy/skills/` 加载**，在 WorkBuddy 里使用需加 `--dest ~/.workbuddy/skills`：

```bash
./install.sh install --scope public --dest ~/.workbuddy/skills
```

## 凭证配置

按要装的技能档位配置环境变量，二选一：

```bash
# public 技能：自己的 Ozon 店铺 API Key（在 Ozon Seller 后台获取）
export OZON_CLIENT_ID=...
export OZON_API_KEY=...

# saas 技能：SPE 服务密钥（推荐）或自己的登录 JWT
export SPE_BASE_URL=https://ozon.oxsm.gz.cn
export SPE_API_KEY=sk_live_...     # X-API-Key，租户级、可撤销、可限能力域
# 或：export SPE_TOKEN=<自己的 JWT>
```

`linkpix-ozon-image` 另需 `QHKIT_TOKEN`。

### SPE 服务密钥（`SPE_API_KEY`）怎么拿

适用 `saas` 技能（`spe-product-image`、`ozon-listing-fission`、`ozon-frozen-card-color-fix`、`watermarking-spe-products`）；`public` 技能跳过这节，用自己的 `OZON_CLIENT_ID` / `OZON_API_KEY` 即可。

1. 登录 SPE 网页（默认 `https://ozon.oxsm.gz.cn`）。
2. 左侧菜单 **系统设置 → API密钥**，进入「服务密钥」页。这里列出已创建的密钥，显示备注、前缀、状态（活跃 / 已过期 / 已撤销）、创建/过期/最后使用时间与能力域标签。

   ![菜单路径：系统设置 → API密钥](docs/assets/api-key-1-menu.png)

3. 点右上角 **+ 创建密钥**。

   ![服务密钥页与创建按钮](docs/assets/api-key-2-list.png)

4. 在「创建服务密钥」弹窗里填：
   - **备注（谁在用）**：写清楚用途和机器，例如 `运营同学 MacBook 上的生图 skill`，日后好辨认和撤销。
   - **能力域**：按用途勾选，不要无脑全选；界面默认勾 `ai.image`，「全选」会勾上所有具体域。
   - **有效期（天）**：默认 90 天，到期后需重新颁发。

   ![创建服务密钥弹窗](docs/assets/api-key-3-create.png)

5. 点 **创建**。页面会展示完整明文密钥，**只显示一次**；立刻复制，不要贴进对话、截图、日志或仓库。
6. 在调用方（跑 skill 的机器 / Agent 环境）导出：

   ```bash
   export SPE_BASE_URL=https://ozon.oxsm.gz.cn
   export SPE_API_KEY='sk_live_...'   # 粘贴刚复制的完整密钥，不是列表里的掩码前缀
   ```

   需要长期生效就写进 `~/.zshrc` 或 Agent 的环境注入配置，并收紧文件权限（`chmod 600`）。

**能力域怎么勾**（名称与后端 `ServiceKeyScopes` 一致）：

| 能力域 | 界面名称 | 用到它的技能 / 接口面 |
|---|---|---|
| `ai.image` | 生图/素材工坊 | `spe-product-image`、`watermarking-spe-products`；`/api/v1/ai/image`、`/api/v1/ai-image`、`/api/v1/studio` |
| `ozon.products` | Ozon 商品与价格 | `ozon-listing-fission`、`ozon-frozen-card-color-fix`、`watermarking-spe-products`；`/api/v1/ozon/products`（商品 / 库存 / 上下架 / 价格） |
| `ozon.stores` | Ozon 店铺 | 上述技能查店铺列表 `GET /api/v1/integration/ozon/stores` |
| `source.draft` | 货源草稿 | `spe-product-image` 从草稿生图、`ozon-frozen-card-color-fix` 读货源；`/api/v1/source-products` |
| `credit` | 积分 | 查积分余额 / 用量，生图类技能会用到；`/api/v1/credit`、`/api/v1/credits` |
| `tenant` | 租户设置 | `spe-product-image` 读当前租户；`/api/v1/tenants` |
| `pricing` | 定价 | `/api/v1/pricing`（当前技能库未直接用到，按需预留） |

按技能的最小可用组合（按需取用，宁少勿多）：

| 技能 | 建议勾选 |
|---|---|
| `spe-product-image` | `ai.image` + `credit` + `tenant`；走 `--draft` 时再加 `source.draft` |
| `ozon-listing-fission` | `ozon.products` + `ozon.stores` |
| `ozon-frozen-card-color-fix` | `ozon.products` + `ozon.stores`；需要 AI 图分析加 `ai.image`，读货源加 `source.draft` |
| `watermarking-spe-products` | `ai.image` + `ozon.products` + `ozon.stores` |
| `ozon-product-tags` | `ozon.products` |

**日常维护**：

- 密钥列表里可**轮换**（刷新图标：发新密钥并立刻作废旧的）或**撤销**（垃圾桶图标：立即失效）。轮换/重建后记得同步更新调用方环境变量。
- 看到 `403 {"code":"FORBIDDEN","message":"该服务密钥没有访问此接口的能力域。"}`，说明该密钥缺对应 scope：回页面新建或轮换一把、补勾能力域即可，不要去改数据库或找管理员签 token。
- `401` 多半是密钥过期 / 已撤销 / 明文没写对（比如误把列表里的掩码前缀当密钥）。
- 能力域是框架层收口，**不等同于租户管理员权限的完整替代**；密钥仍然等同于该租户身份，按密码保管，别共享、别提交到 Git。

## scope 分档

| scope | 含义 | 依赖 | 适合谁 |
|---|---|---|---|
| `public` | 对所有人开放 | 仅 Ozon 官方 API + 自己的 `OZON_CLIENT_ID` / `OZON_API_KEY` | 任何卖家、任何开发者 |
| `saas` | 需 SPE 后端账号 | `SPE_BASE_URL` + `SPE_API_KEY`（或 `SPE_TOKEN`） | SPE 付费客户 |

所有脚本只认环境变量里的凭证，租户身份由凭证自动识别 —— 不需要、也不允许直连生产机、解密他人 api_key 或自签 admin token。

## 技能清单

| scope | 技能 | 说明 | 依赖 |
|---|---|---|---|
| public | `ozon-api` | Ozon 官方 API 全量目录（Seller 483 + Performance 48 端点）+ `lookup_endpoint.py` 查参数 | — |
| public | `ozon-seller-api` | Seller API 日常快捷入口：订单 / 商品 / 库存 / 财务 / 评分 | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `ozon-profit-ledger` | 利润账本：拉签收订单、拆全成本、RUB→RMB | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `ozon-listing-gen` | 读 Excel 生成多语 Listing（商品名 / 描述 / SEO Tag / 规格） | — |
| public | `ozon-price-ops` | 改售价 / 划线价 / 促销限制价（min_price）、系列价格体检、找低价商品；内置防价格冻结护栏（幂等 / 划线价风控 / 改价冷却） | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `1688-Product-to-Ozon` | 1688 铺货上架 Ozon（类目映射 / 属性转换 / 上传 / 库存） | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `1688-distribution-ozon-stock` | Ozon 库存管理：查仓库、按 task_id / offer_id 批量设库存 | `OZON_CLIENT_ID` `OZON_API_KEY` |
| public | `linkpix-ozon-image` ★ | 青虎 AI 出 Ozon 商品图（白底 / 俄文卖点 / 场景 / 详情）——第三方来源，MIT-0 | `QHKIT_TOKEN` |
| saas | `spe-product-image` | SPE 自家生图：链接或上传图直出套图、板块可选、AI 套图工坊、上架 Ozon | `SPE_BASE_URL` `SPE_API_KEY` |
| saas | `ozon-listing-fission` | 把出过单的链接裂变成新链接 | `SPE_BASE_URL` `SPE_API_KEY` |
| saas | `ozon-frozen-card-color-fix` | 修复「不出售 / 未创建」冻结商品卡的颜色 | `SPE_BASE_URL` `SPE_API_KEY` |
| saas | `ozon-product-tags` | 给已上架商品批量补充/替换主题标签（属性 23171），俄语标签生成 + 覆盖写入 + 审核后验证 | `SPE_BASE_URL` `SPE_API_KEY` |
| saas | `watermarking-spe-products` | 给租户下 Ozon 店铺商品图加水印 | `SPE_BASE_URL` `SPE_API_KEY` |

★ = 第三方来源，分发时保留 `skill-card.md` / `_meta.json` 与作者信息（见[第三方署名](#第三方署名)）。

机器可读清单见 [registry.json](registry.json)。

## 同名不同实现（改之前先看这里）

有 4 个技能在 **octop-spe 专家库**里也有同名版本，**它们不是旧版副本，而是另一种实现**：

| 技能 | 本库（direct-key 直连版） | octop-spe（oxsm-proxy 代理版） |
|---|---|---|
| `ozon-api` | 用户自带 `OZON_CLIENT_ID` / `OZON_API_KEY`，直连官方 API | 走 SPE 策略代理（TEA-49 固定 origin）+ consent 授权，用户零 Ozon Key |
| `ozon-seller-api` | 同上 | 同上 |
| `ozon-profit-ledger` | 同上 | 同上 |
| `ozon-listing-gen` | 同上 | 同上 |

两者服务于不同人群（开发者自持 Key vs 终端用户免 Key），**不要互相覆盖或同步**。`registry.json` 用 `variant` + `related` 字段记录了这层关系。

## 源与副本

`ozon-price-ops`、`spe-product-image` 的**源在 SPE 仓库**（`~/ai-plan/SPE/.agents/skills/`），本库里是**分发副本**。改完源侧后执行：

```bash
./install.sh sync --only spe-product-image    # 同步进本库 skills/
```

`sync` 会同时更新 `registry.json` 里的 `synced_from` / `synced_at`。其他技能的源即本库 `skills/` 目录，直接改即可。

## 常用命令

```bash
./install.sh list                                          # 清单
./install.sh install --scope public                        # 安装（拷贝到 ~/.agents/skills）
./install.sh install --only ozon-price-ops --link          # 软链单个技能到工作区（开发态，改完即时生效）
./install.sh install --scope saas --dest ~/.workbuddy/skills  # 装到 WorkBuddy
./install.sh update                                        # 拉取最新并覆盖已装技能
./install.sh uninstall <name>                              # 卸载
./install.sh doctor                                        # 自检
./install.sh scan-secrets ~/some/dir                       # 扫描目录里的硬编码凭据
./install.sh register --name x --summary "..." --scope public --path ~/.agents/skills/x
```

## 目录结构

```
ozon-oxsm-skills/
├── README.md            本文件（人类索引）
├── registry.json        机器可读清单（安装器读它）
├── install.sh           安装入口（薄壳 → scripts/skillctl.py）
├── scripts/skillctl.py  list / install / link / uninstall / update / sync / doctor / scan-secrets / register
├── template/            新技能模板（复制即用）
├── docs/
│   ├── CONTRIBUTING.md  新增 / 修改技能规范 + 提交自检清单
│   └── PUBLISHING.md    对外发布流程、scope 判定、许可证与署名
└── skills/              随库分发的技能
```

## 给开发者

- **新增技能**：复制 `template/`，改 `SKILL.md`，在 `registry.json` 登记，跑 `./install.sh doctor`。
- **硬规则**见 [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)；对外发布前必读 [docs/PUBLISHING.md](docs/PUBLISHING.md)。
- **提交前自检**：`./install.sh doctor` + `./install.sh scan-secrets skills/`（应为 0 处）。

## 许可证

本项目采用 [MIT License](LICENSE) —— Copyright (c) 2026 OXSM。可自由使用、复制、修改、合并、发布、分发、再许可及出售，唯须保留版权与许可声明。

### 第三方署名

- `linkpix-ozon-image`：作者 autoagc，来源 `clawhub.ai/autoagc/skills/linkpix-ozon-image`，**MIT-0**。已保留原始 `skill-card.md` / `_meta.json` 与作者信息。

本项目不含任何生产环境凭证、内网地址或私有基础设施信息；所有凭证均由使用方通过环境变量自行提供。
