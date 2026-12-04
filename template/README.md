# 新技能模板

复制这个目录就能开始写一个新技能。

```bash
cp -r template ~/.agents/skills/<skill-name>
cd ~/.agents/skills/<skill-name>
```

然后：

1. 改 `SKILL.md` 的 frontmatter：`name`（= 目录名）、`version`、`description`。
   `description` 决定技能会不会被触发，写得像"用户会怎么说"。
2. 改 `scripts/example.py`（可改名）：照抄它的四个要点——
   凭证只从环境变量取 / 写操作默认只预览 / 执行后回读校验 / 产物落 `~/.cache`。
3. 登记进技能库：

   ```bash
   cd <ozon-oxsm-skills>
   ./install.sh register --name <skill-name> --summary "一句话" --scope public \
       --path ~/.agents/skills/<skill-name> --tags ozon price
   ```

4. 自检后再提交：

   ```bash
   ./install.sh doctor
   ./install.sh scan-secrets ~/.agents/skills/<skill-name>
   ```

规则细节见 `../docs/CONTRIBUTING.md`；对外发布前读 `../docs/PUBLISHING.md`。

## 目录

```
template/
├── SKILL.md          骨架：frontmatter + 何时触发 + 前置条件 + 工作流 + 硬规则
├── README.md         本文件
└── scripts/
    └── example.py    安全脚本模板
```
