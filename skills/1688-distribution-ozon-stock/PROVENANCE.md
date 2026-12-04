# 溯源说明（PROVENANCE）

**本目录是重建版，不是官方原始 zip 的解压产物。**

- 官方技能：`1688铺货到Ozon库存管理`（slug `1688-distribution-ozon-stock`，v0.1.0，作者 1688官方）
- 官方页面：https://clawhub.1688.com/community/skill/68113
- 官方注册表包路径：`1688-distribution-ozon-stock/public/0.1.0/1688-distribution-ozon-stock_0.1.0.zip`

## 为什么是重建

官方唯一下载入口 `https://wry-manatee-359.convex.site/api/v1/download?slug=1688-distribution-ozon-stock`
固定 307 重定向到 clawhub.ai 的同名 slug，而该技能从未同步到 clawhub.ai（注册表标记
`type: clawhubInternal`，下载计数 0），因此官方安装指令与手动安装步骤中的 curl 命令均返回
404 "Skill not found"。2026-10-11 探测确认 convex / clawhub.ai / skill.alphashop.cn 网关 /
Wayback 均无原始包可用。

## 重建依据

1. **SKILL.md 为官方原文**：经页面浏览器会话重放 1688 mtop 详情接口
   `mtop.alibaba.cbu.ai.clawhub.platform.skill.detail`（skillId=68113）取得逐字内容，
   frontmatter 与正文未做任何改动。
2. **scripts/update_stock.py 为按文档契约的重新实现**：官方原始脚本未能获取。
   严格按官方 SKILL.md/README 描述的行为实现——子命令（warehouses / update）、
   三种选择器（--task-id / --offer-ids / --product-ids）、默认库存 9999、
   自动选第一个仓库、只更新 imported 商品、每批最多 100 条，
   以及全部四个 Ozon API 端点；仅用 Python 标准库，保持 `python3 scripts/update_stock.py`
   的官方用法不变。凭据支持环境变量与脚本同目录 `ozon_config.json` 两种方式（同官方文档）。

与官方原版可能的差异：错误提示措辞、stdout JSON 汇总格式（官方未定义）。
核心行为契约与官方文档一致；首次对真实店铺使用时建议先用 `warehouses` 子命令验证凭据。

## 同源参考

同系列上架技能（1688-product-to-ozon）在 clawhub.ai 可正常下载，已装于
`~/.agents/skills/1688-distribution-ozon-list/`，可对照其风格。
