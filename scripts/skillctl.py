#!/usr/bin/env python3
"""
skillctl — ozon-oxsm-skills 技能库的安装 / 更新 / 自检工具。

纯标准库实现（macOS / Linux 通用，bash 3.2 也能跑）。

  skillctl list [--scope public|saas|all] [--json]
  skillctl install [--only a,b] [--scope ...] [--dest DIR] [--link] [--force]
  skillctl link <name> --path DIR [--dest DIR]
  skillctl uninstall <name> [--dest DIR]
  skillctl update [--dest DIR]
  skillctl doctor [--dest DIR]
  skillctl scan-secrets [DIR ...]
  skillctl register --name --summary --scope --path [--tags] [--requires]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "registry.json"
DEFAULT_DEST = Path(os.environ.get("SKILLS_DEST", Path.home() / ".agents" / "skills"))
STATE_NAME = ".skills-state.json"

# 明文密钥启发式：命中即报（占位符/环境变量引用除外）
SECRET_PATTERNS = [
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}"), "疑似 openai/sk- 风格密钥"),
    (re.compile(r"\b(?:api[_-]?key|apikey|secret|passwd|password|token)\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}['\"]", re.I), "疑似硬编码凭据"),
    (re.compile(r"\b(?:api[_-]?key|secret|password)\s*[:=]\s*[A-Za-z0-9_\-]{24,}", re.I), "疑似硬编码凭据"),
    # os.environ.get("KEY", "默认值") / getenv("KEY", "默认值") 里的非空默认值
    (re.compile(r"(?:environ\.get|getenv)\s*\(\s*['\"][A-Za-z0-9_\-]*(?:PASS|SECRET|TOKEN|KEY|SSH|HOST)[A-Za-z0-9_\-]*['\"]\s*,\s*['\"](?!https?://|/|~|\$\{|sk_live_)[^'\"]{6,}['\"]", re.I),
     "环境变量默认值疑似硬编码凭据/地址"),
    # 硬编码生产机 IP（ssh 目标）
    (re.compile(r"\broot@\d{1,3}(?:\.\d{1,3}){3}\b"), "硬编码生产机 SSH 目标"),
    # 裸 IP 出现在 ssh 命令里
    (re.compile(r"\bssh\s+[^\n]*?\b\d{1,3}(?:\.\d{1,3}){3}\b"), "ssh 命令里硬编码 IP"),
]
TEXT_EXT = {".md", ".py", ".sh", ".js", ".jsx", ".ts", ".tsx", ".json", ".yml", ".yaml", ".txt", ".env"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv"}


# ---------------------------------------------------------------- helpers

def load_registry() -> dict:
    if not REGISTRY.exists():
        sys.exit(f"找不到 registry: {REGISTRY}")
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def state_path(dest: Path) -> Path:
    return dest.parent / STATE_NAME


def load_state(dest: Path) -> dict:
    p = state_path(dest)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("installed", {})
        except json.JSONDecodeError:
            return {}
    return {}


def save_state(dest: Path, installed: dict) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    state_path(dest).write_text(
        json.dumps({"dest": str(dest), "updated": time.strftime("%Y-%m-%d %H:%M:%S"), "installed": installed},
                   ensure_ascii=False, indent=2), encoding="utf-8")


def expand(p: str) -> Path:
    """展开 ~ 与 $VAR；相对路径按仓库根解析（registry 里存的是 skills/<name> 这类仓库内路径）。"""
    q = os.path.expanduser(os.path.expandvars(p))
    path = Path(q)
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path


def frontmatter_version(skill_md: Path) -> str | None:
    if not skill_md.exists():
        return None
    head = skill_md.read_text(encoding="utf-8", errors="replace")[:600]
    m = re.search(r"^version:\s*(\S+)", head, re.M)
    return m.group(1) if m else None


def skill_version(skill_dir: Path) -> str | None:
    return frontmatter_version(skill_dir / "SKILL.md")


def copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_DIRS))


def iter_text_files(root: Path):
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() in TEXT_EXT or p.name.startswith("."):
            yield p


def scan_secrets_in(root: Path) -> list[tuple[str, int, str]]:
    hits = []
    for p in iter_text_files(root):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            # 环境变量【引用】本身不是风险（如 ${VAR} / os.environ["X"] / getenv("X")），
            # 但「带非空默认值的 get」恰恰是硬编码，不能一整行跳过——否则漏掉
            # os.environ.get("SPE_CRYPT_PASSWORD", "明文口令") 这类写法。
            # 做法是：先跑所有规则；仅当命中来自"纯引用"模式且行内没有默认值时才豁免。
            for pat, why in SECRET_PATTERNS:
                if pat.search(line):
                    hits.append((str(p.relative_to(root)), i, why))
                    break
    return hits


# ---------------------------------------------------------------- commands

def cmd_list(args):
    reg = load_registry()
    skills = reg["skills"]
    if args.scope != "all":
        skills = [s for s in skills if s["scope"] == args.scope]
    if args.json:
        print(json.dumps(skills, ensure_ascii=False, indent=2))
        return
    print(f"{reg['registry']} v{reg['version']}  ({len(skills)} 个技能)\n")
    print(f"{'scope':<9} {'技能':<30} 说明")
    print("-" * 100)
    for s in skills:
        mark = " *" if s.get("thirdParty") else ""
        print(f"{s['scope']:<9} {s['name'] + mark:<30} {s['summary']}")
    print("\n* = 第三方来源（分发时保留署名与许可证）")


def cmd_install(args):
    reg = load_registry()
    dest = expand(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    installed = load_state(dest)

    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    targets = [s for s in reg["skills"]
               if (args.scope == "all" or s["scope"] == args.scope)
               and (only is None or s["name"] in only)]

    if only:
        missing = only - {s["name"] for s in reg["skills"]}
        if missing:
            sys.exit(f"registry 里没有这些技能: {', '.join(sorted(missing))}")

    n_new = n_upd = n_skip = 0
    for s in targets:
        src = expand(s["source"]["path"])
        if not (src / "SKILL.md").exists():
            print(f"  [跳过] {s['name']:<30} 来源不存在或没有 SKILL.md: {src}")
            continue
        dst = dest / s["name"]
        cur = installed.get(s["name"])
        if dst.exists() and not args.force:
            if cur and cur.get("source") == str(src) and not args.link:
                print(f"  [已装] {s['name']:<30} {cur.get('version') or '无版本号'} → {dst}")
                n_skip += 1
                continue
        if args.link:
            if dst.exists() or dst.is_symlink():
                (dst.unlink() if dst.is_symlink() else shutil.rmtree(dst))
            dst.symlink_to(src)
            kind = "软链"
        else:
            copy_tree(src, dst)
            kind = "拷贝"
        installed[s["name"]] = {
            "scope": s["scope"], "source": str(src), "path": str(dst),
            "version": skill_version(src) or s.get("version"),
            "kind": kind, "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        n_new += 1
        print(f"  [安装] {s['name']:<30} {kind} → {dst}")

    save_state(dest, installed)
    print(f"\n完成：新增 {n_new}，跳过 {n_skip}。安装目录 {dest}")
    if n_new:
        print("提示：新装的技能需要重启 ZCode/Claude Code 才会被发现。")


def cmd_link(args):
    dest = expand(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    src = expand(args.path)
    if not (src / "SKILL.md").exists():
        sys.exit(f"{src} 不是技能目录（缺 SKILL.md）")
    dst = dest / args.name
    if dst.exists() or dst.is_symlink():
        (dst.unlink() if dst.is_symlink() else shutil.rmtree(dst))
    dst.symlink_to(src)
    installed = load_state(dest)
    installed[args.name] = {"scope": "dev", "source": str(src), "path": str(dst),
                             "version": skill_version(src), "kind": "软链",
                             "installed_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    save_state(dest, installed)
    print(f"已软链 {args.name} → {src}（开发态：改代码即时生效）")


def cmd_uninstall(args):
    dest = expand(args.dest)
    installed = load_state(dest)
    dst = dest / args.name
    if dst.is_symlink():
        dst.unlink()
        print(f"已移除软链 {args.name}")
    elif dst.exists():
        shutil.rmtree(dst)
        print(f"已删除 {dst}")
    else:
        print(f"{args.name} 未安装")
    installed.pop(args.name, None)
    save_state(dest, installed)


def cmd_update(args):
    reg = load_registry()
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "pull", "--ff-only"],
                             capture_output=True, text=True, timeout=120)
        print(out.stdout.strip() or out.stderr.strip())
    except Exception as e:
        print(f"（git pull 跳过：{e}）")
    reg = load_registry()
    dest = expand(args.dest)
    installed = load_state(dest)
    n = 0
    for s in reg["skills"]:
        if s["name"] not in installed:
            continue
        src = expand(s["source"]["path"])
        if not (src / "SKILL.md").exists():
            continue
        if installed[s["name"]].get("kind") == "软链":
            continue
        copy_tree(src, dest / s["name"])
        installed[s["name"]]["version"] = skill_version(src) or s.get("version")
        installed[s["name"]]["installed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        n += 1
        print(f"  [更新] {s['name']}")
    save_state(dest, installed)
    print(f"更新完成：{n} 个技能")


def cmd_sync(args):
    """把源技能复制进本仓库 skills/，并把 registry 的 source 改成仓库内相对路径。

    这样仓库自包含：别人 clone 下来就能 install，不依赖你本机的路径。
    """
    reg = load_registry()
    dest_root = ROOT / "skills"
    if not dest_root.exists():
        dest_root.mkdir(parents=True, exist_ok=True)
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    n = 0
    for s in reg["skills"]:
        if only and s["name"] not in only:
            continue
        # 源可能在仓库外（第一次同步前的原始路径），也可能已是仓库内副本
        src = expand(s.get("synced_from") or s["source"]["path"])
        if not (src / "SKILL.md").exists():
            src = expand(s["source"]["path"])   # 回退到当前登记的路径
        if not (src / "SKILL.md").exists():
            print(f"  [跳过] {s['name']:<30} 来源缺失: {src}")
            continue
        dst = dest_root / s["name"]
        copy_tree(src, dst)
        s["source"] = {"type": "path", "path": f"skills/{s['name']}"}
        s["synced_from"] = str(src)
        s["synced_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        n += 1
        print(f"  [同步] {s['name']:<30} → {dst}")
    REGISTRY.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n同步 {n} 个技能；registry 已改为仓库内相对路径（自包含）")


def cmd_doctor(args):
    reg = load_registry()
    dest = expand(args.dest)
    installed = load_state(dest)
    problems = 0

    print(f"== 注册表 {reg['registry']} v{reg['version']} ==")
    for s in reg["skills"]:
        src = expand(s["source"]["path"])
        if not (src / "SKILL.md").exists():
            print(f"  [缺来源] {s['name']:<30} {src}")
            problems += 1
        v = skill_version(src)
        if not v:
            print(f"  [无版本] {s['name']:<30} SKILL.md frontmatter 缺 version 字段")
            problems += 1

    print(f"\n== 已装（{dest}）==")
    for name, info in sorted(installed.items()):
        p = Path(info.get("path", ""))
        alive = p.exists()
        print(f"  {'OK ' if alive else '缺失'} {name:<30} {info.get('version') or '无版本号'}  {info.get('kind')}")
        if not alive:
            problems += 1
            continue
        hits = scan_secrets_in(p)
        for f, line, why in hits:
            print(f"       [密钥风险] {name}/{f}:{line} — {why}")
            problems += 1

    print("\n== 仓库内技能本体（不依赖安装状态，发布前必扫）==")
    repo_skills = ROOT / "skills"
    if repo_skills.exists():
        hits = scan_secrets_in(repo_skills)
        if hits:
            for f, line, why in hits:
                print(f"       [密钥风险] {f}:{line} — {why}")
                problems += 1
        else:
            print("  未发现硬编码凭据/生产地址")
    else:
        print("  （仓库内无 skills/ 目录）")

    print("\n== 源副本版本一致性（sourceOfTruth / synced_from）==")
    for s in reg["skills"]:
        synced = s.get("synced_from")
        if not synced:
            continue
        src = expand(synced)
        if not (src / "SKILL.md").exists():
            print(f"  [跳过] {s['name']:<30} 源不存在（旧机器路径）: {src}")
            continue
        src_v = skill_version(src)
        here_v = skill_version(expand(s["source"]["path"]))
        if src_v and here_v and src_v != here_v:
            print(f"  [版本不一致] {s['name']:<30} 源={src_v} 副本={here_v} —— 跑 ./install.sh sync --only {s['name']}")
            problems += 1
        else:
            print(f"  [一致] {s['name']:<30} {here_v or '无版本'}")

    print("\n== 多目录同名（软链 = 正常布局，不算问题）==")
    seen: dict[str, list[Path]] = {}
    for base in (Path.home() / ".agents" / "skills", Path.home() / ".zcode" / "skills"):
        if base.exists():
            for d in base.iterdir():
                if d.is_dir() and (d / "SKILL.md").exists():
                    seen.setdefault(d.name, []).append(d)
    for name, paths in seen.items():
        if len(paths) < 2:
            continue
        # 软链指向同一份 = 跨工具布局（.zcode → .agents），不是重复拷贝
        real = {str(x.resolve()) for x in paths}
        if len(real) == 1:
            print(f"  [软链] {name:<32} " + " → ".join(str(x) for x in paths))
            continue
        print(f"  [重复] {name}: " + " | ".join(str(x) for x in paths) + "  ← 两份独立拷贝，需删一份")
        problems += 1

    print("\n== 运行环境 ==")
    for var in ("OZON_CLIENT_ID", "OZON_API_KEY", "SPE_BASE_URL", "SPE_API_KEY", "SPE_TOKEN"):
        print(f"  {'✔' if os.environ.get(var) else '·'} {var}")
    print("\n结论：" + ("发现问题，见上" if problems else "无异常"))
    sys.exit(1 if problems else 0)


def cmd_scan_secrets(args):
    roots = [expand(a) for a in args.paths] or [Path.cwd()]
    total = 0
    for root in roots:
        hits = scan_secrets_in(root)
        print(f"{root}: {len(hits)} 处疑似硬编码凭据")
        for f, line, why in hits:
            print(f"   {f}:{line} — {why}")
        total += len(hits)
    sys.exit(1 if total else 0)


def cmd_register(args):
    reg = load_registry()
    entry = {
        "name": args.name, "scope": args.scope, "summary": args.summary,
        "source": {"type": "path", "path": args.path},
        "requires": [x for x in (args.requires or []) if x],
        "tags": [x for x in (args.tags or []) if x],
    }
    reg["skills"] = [s for s in reg["skills"] if s["name"] != args.name] + [entry]
    reg["updated"] = time.strftime("%Y-%m-%d")
    REGISTRY.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已登记 {args.name}（{args.scope}）→ {REGISTRY}")


def main():
    ap = argparse.ArgumentParser(prog="skillctl", description="ozon-oxsm-skills 技能库管理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="列出技能")
    p.add_argument("--scope", default="all", choices=["public", "saas", "all"])
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("install", help="安装技能")
    p.add_argument("--only", default=None)
    p.add_argument("--scope", default="all", choices=["public", "saas", "all"])
    p.add_argument("--dest", default=str(DEFAULT_DEST))
    p.add_argument("--link", action="store_true", help="软链到工作区（开发态）")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("link", help="软链一个技能到工作区")
    p.add_argument("name")
    p.add_argument("--path", required=True)
    p.add_argument("--dest", default=str(DEFAULT_DEST))
    p.set_defaults(func=cmd_link)

    p = sub.add_parser("uninstall", help="卸载技能")
    p.add_argument("name")
    p.add_argument("--dest", default=str(DEFAULT_DEST))
    p.set_defaults(func=cmd_uninstall)

    p = sub.add_parser("update", help="拉取最新并覆盖已装技能")
    p.add_argument("--dest", default=str(DEFAULT_DEST))
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("sync", help="把源技能同步进本仓库 skills/（让仓库自包含）")
    p.add_argument("--only", default=None)
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("doctor", help="自检：来源/版本/密钥/重复/环境")
    p.add_argument("--dest", default=str(DEFAULT_DEST))
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("scan-secrets", help="扫描目录里的硬编码凭据")
    p.add_argument("paths", nargs="*")
    p.set_defaults(func=cmd_scan_secrets)

    p = sub.add_parser("register", help="把一个技能登记进 registry")
    p.add_argument("--name", required=True)
    p.add_argument("--summary", required=True)
    p.add_argument("--scope", required=True, choices=["public", "saas"])
    p.add_argument("--path", required=True)
    p.add_argument("--tags", nargs="*", default=[])
    p.add_argument("--requires", nargs="*", default=[])
    p.set_defaults(func=cmd_register)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
