#!/usr/bin/env python3
"""
<技能脚本名> —— 一句话说明。

模板要点（照抄这套结构）：
  1. 凭证只从环境变量取；没有就明确报错，不要偷偷去读内部数据库。
  2. 会花钱/写生产数据的动作默认只预览，必须显式 --apply 才执行。
  3. 执行完回读校验，用真实值回报，不要报预计值。
  4. 产物落到用户缓存目录（~/.cache/...），不要写 /tmp（会被清）。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

CACHE = Path(os.environ.get("MY_SKILL_CACHE", Path.home() / ".cache" / "my-skill"))


def require_env(*names: str) -> dict:
    """从环境变量取凭证；缺失就报错退出（不要兜底去读内部库）。"""
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        sys.exit("缺少环境变量: " + ", ".join(missing) + "\n设置方式见 SKILL.md 的『前置条件』。")
    return {n: os.environ[n] for n in names}


def do_read(dry_run: bool) -> None:
    """读操作：没有副作用，直接做。"""
    print("读取中…")


def do_write(dry_run: bool) -> None:
    """写操作：默认只出方案，--apply 才真的做。"""
    print("计划：<把要改什么、影响多少条、预计消耗写清楚>")
    if dry_run:
        print("\n这是方案预览。加 --apply 才会真正执行。")
        return
    print("执行中…")
    # 真实执行 + 回读校验
    # print("本次实际消耗: X")


def main():
    ap = argparse.ArgumentParser(description="<一句话>")
    ap.add_argument("--apply", action="store_true", help="真正执行（默认只预览）")
    args = ap.parse_args()
    require_env("EXAMPLE_API_KEY")
    do_read(args.apply)
    do_write(args.apply)


if __name__ == "__main__":
    main()
