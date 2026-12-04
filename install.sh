#!/usr/bin/env bash
# ozon-oxsm-skills 安装入口
#
#   ./install.sh install              # 安装全部（默认 scope=all，按需要选 --scope）
#   ./install.sh install --scope saas # 只装需要 SPE 后端的技能
#   ./install.sh install --only ozon-price-ops --link   # 只装一个，并软链到工作区（开发态）
#   ./install.sh doctor               # 自检
#   ./install.sh list                 # 看有哪些技能
#
# 成员首次接入：
#   git clone <repo> ~/ozon-oxsm-skills && cd ~/ozon-oxsm-skills && ./install.sh install --scope public
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
  echo "需要 python3（macOS 自带；Linux 装 python3 即可）" >&2
  exit 1
fi

exec "$PY" "$HERE/scripts/skillctl.py" "$@"
