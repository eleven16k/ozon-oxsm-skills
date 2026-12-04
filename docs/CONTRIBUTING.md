# 贡献规范

新增或修改一个技能前先读这一页。目标是：**任何人都能读懂这个技能会干什么、会不会花钱、会不会动生产数据**。

## 目录约定

```
<skill-name>/
├── SKILL.md          必需。YAML frontmatter + 正文
├── scripts/          可执行脚本（可选）
├── references/       按需加载的深度资料（可选）
└── assets/           模板/示例文件（可选）
```

- 技能名 = 目录名 = frontmatter 的 `name`（小写连字符，1–64 字符）。
  **例外**：第三方官方技能保留其原名（如 `1688-Product-to-Ozon` 含大写），不改名——
  改名会破坏上游引用；third-party 技能的 `metadata.version` 是上游版本，
  frontmatter `version` 是本库治理版本，两者不同是预期行为，不必强行对齐。
- 正文控制在 500 行内；细节拆到 `references/`，SKILL.md 里写明"什么时候读哪个参考文件"。
- 脚本用 `python3`（标准库优先；确需第三方依赖要在 SKILL.md 里写明安装方式）。

## frontmatter 必填

```yaml
---
name: ozon-price-ops
version: 1.0.0
description: <何时触发 + 做什么。一段话，把触发词写进去>
---
```

`description` 是唯一的常驻上下文，决定技能会不会被触发 —— 写得像"用户会怎么说"，
把中英文关键词都列上（例：`Ozon 改价 / 促销限制价 / min_price / 价格体检`）。

## 提交自检清单

`./install.sh doctor` 会自动检查前四项（含直接扫描仓库内 `skills/` 本体，不依赖安装状态），其余人工确认：

- [ ] `SKILL.md` 有 `name` / `version` / `description`
- [ ] **没有硬编码密钥**（`doctor` 会扫 `sk-`、`api_key=...` 之类）
- [ ] 已在 `registry.json` 登记（`name` / `scope` / `summary` / `source.path` / `requires`）
- [ ] 会消耗外部资源（积分 / 钱 / 真实数据写入）的动作**默认只预览**，
      需要显式 `--apply` 之类开关才真正执行
- [ ] 任何写生产数据的动作，都有可复核的产出（回读校验 + 报实扣/影响条数）
- [ ] 依赖的凭证来自**环境变量**，不来自硬编码；内部专用路径要有显式开关
- [ ] 文档里的命令**能直接复制执行**（路径用相对脚本目录或明确写全）
- [ ] 长表格/长输出不要塞进 SKILL.md，放 `references/`

## 消耗型技能的三条硬规则

1. **先报价再执行**：把「类型 / 张数 / 参数 / 预计消耗」一次性列给用户，等明确同意再提交。
2. **报实扣**：执行完用前后余额差算真实消耗，不要报预计值。
3. **可回滚**：写操作前先读现状，失败要能恢复到原状态；不可逆的（删除、归档、发布）
   必须单独确认。

## 版本号

- `patch`：文案/参数修正，不改行为。
- `minor`：新增能力、新增板块类型。
- `major**：改了契约（请求/响应字段、默认行为、依赖的接口版本）。

改动记在 `CHANGELOG.md`（仓库级），技能自身的版本写进 frontmatter。

## 提交流程

```bash
# 1. 建技能
cp -r template/ ~/.agents/skills/<name>   # 或在项目 .agents/skills/ 下建
# 2. 登记
./install.sh register --name <name> --summary "一句话" --scope public \
    --path ~/.agents/skills/<name> --tags ozon price
# 3. 自检
./install.sh doctor
./install.sh scan-secrets ~/.agents/skills/<name>
# 4. 提交（技能目录 + registry.json 改动）
```

## 技能放在哪：L1 / L2

- **L1 通用**：只依赖公共 API 与环境变量 → 收进本库 `skills/`，scope=`public`。
- **L2 项目绑定**：依赖某项目的库/表结构/内部接口 → **留在该项目仓库的 `.agents/skills/`**，
  本库只在 `registry.json` 里登记一个指针（`source.path` 指向项目路径），
  不要把同一份技能复制到两处。

## 源 vs 分发副本（重要）

有些技能**不在本库里开发**，它的源在项目仓库（`sourceOfTruth` 字段指定），本库是分发副本：

```bash
# 改源（项目仓库里）→ 同步进本库
./install.sh sync --only <skill-name>
```

同步后 registry.json 会记录 `synced_from` / `synced_at`（路径用 `~/...` 形式，不写绝对路径），
`doctor` 会比对**源与本库副本的 frontmatter 版本**，不一致就报 `[版本不一致]`。
**改了源忘了 sync = 别人拿到的是旧版**——提交前记得跑一次 sync。
注意：在另一台机器上源路径不存在时，doctor 会 `[跳过]` 该项（不误报），此时以仓库内副本为准。

## 同名不同实现

同一个技能名可能存在多个实现（本库直连版 vs octop-spe 的 OXSM 代理版）。
registry.json 用 `variant` + `related` 标注；**不要把两者当作重复去合并或覆盖**。

## 与全局目录的关系

本库是**分发与治理层**，不是运行时目录：

- 运行时：技能装在 `~/.agents/skills/`（或 `~/.zcode/skills/`）。
- 同一技能在多个目录存在会互相覆盖（`.zcode` 优先），`doctor` 会报「重复」——发现后删掉旧的那份。
