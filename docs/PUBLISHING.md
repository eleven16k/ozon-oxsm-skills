# 对外发布

面向**公司外**的卖家/开发者分发时的规则。核心一句：**能公开的是能力，不能公开的是凭证捷径。**

## 发布前判定（逐项过）

| 检查项 | public | saas |
|---|---|---|
| 只依赖 Ozon 官方 API + 用户自己的 Key | ✅ | — |
| 依赖 SPE 后端（用户有自己的租户账号，走 API KEY） | — | ✅ |
| 会读公司生产库 / 内网 IP / 内部表结构 / 自签令牌 | ❌ | ❌ |
| 含公司内部 SOP、经营数据、客户信息 | ❌ | ❌ |
| 含第三方来源的技能 | 保留署名与许可证 | 同左 |

**本库已彻底移除生产库 / SSH / 自签令牌路径**：所有脚本只认环境变量里的 API KEY，
租户身份由凭证自动识别。`doctor` 能扫出硬编码密钥，发布前仍需人工确认没有内网地址、
没有客户/经营数据。

## 凭证必须显式化

所有凭证从环境变量注入，不写在代码/文档里，也不贴进对话或日志：

```python
# public 技能：自己的 Ozon 店铺 Key（直连 Ozon Seller API）
client_id = os.environ.get("OZON_CLIENT_ID")
api_key = os.environ.get("OZON_API_KEY")
if not (client_id and api_key):
    sys.exit("请先设置 OZON_CLIENT_ID / OZON_API_KEY")

# saas 技能：SPE 服务密钥（推荐）或用户自己的 JWT
#   SPE_BASE_URL=https://ozon.oxsm.gz.cn
#   SPE_API_KEY=sk_live_...   → 请求头 X-API-Key
#   或 SPE_TOKEN=<自己的 JWT>  → Authorization: Bearer
key = os.environ.get("SPE_API_KEY")
tok = os.environ.get("SPE_TOKEN")
if not (key or tok):
    sys.exit("请先设置 SPE_API_KEY 或 SPE_TOKEN")
```

禁止任何"连生产库解密别人 api_key / 读 JWT_SECRET 自签 admin token"的写法——
这类基础设施捷径一律不进公开仓库。

## 许可与署名

- 自研技能：本库 LICENSE 统一声明（建议 MIT-0 或 Apache-2.0），单技能若有特殊条款在
  `registry.json` 与技能目录里单独写明。
- 第三方技能（如 `linkpix-ozon-image`，来自 ClawHub，MIT-0）：
  - 原样保留 `skill-card.md` / `_meta.json` / 作者信息；
  - 在 `registry.json` 里登记 `thirdParty: {author, license, source}`；
  - 不要改写它的正文措辞（尤其署名段），更新走上游。

## 分发形态

1. **Git 仓库（首选）**：`git clone` + `./install.sh`。可审计、可打 tag、无需账号体系。
2. **npm 薄封装（可选）**：把 `install.sh` 包成 bin，让用户 `npx ozon-oxsm-skills install`。
   只是分发便利，不改技能内容。
3. **离线包**：给无外网环境时打 tar（含 registry.json + skills/ + scripts/），解压后同样 `./install.sh`。

发布前把仓库设为**公开可读**（若走公开 Git），并确认：

- `registry.json` 里没有指向公司内网绝对路径的 `source.path`（公开库里应是 `skills/<name>` 相对路径）；
- `scripts/skillctl.py` 的默认安装目录是用户目录，不是任何共享目录；
- git 历史里没有生产机 IP / SSH 命令（必要时重建干净历史）。

## 版本与回滚

- 库版本 = git tag（`v0.1.0`）。
- 技能版本 = frontmatter `version`，装到用户机器后 `doctor` 会显示已装版本；
  `update` 会用库里的最新版覆盖。
- 出问题回滚：用户切到上一个 tag 重新 `install.sh install --force`；
  技能自身有破坏性操作时，必须能靠 `update` 恢复到一致状态（不要把状态写进技能目录）。

## 发布检查单

```bash
./install.sh doctor                                   # 无密钥风险、无缺失来源
./install.sh scan-secrets skills/                      # 无硬编码凭据
./install.sh install --dest /tmp/skill-test --scope all # 干净环境能装上
```
再人工确认：没有生产库/SSH 依赖、没有内网地址、没有客户/经营数据。
