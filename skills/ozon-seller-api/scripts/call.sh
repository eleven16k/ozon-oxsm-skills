#!/usr/bin/env bash
# ozon-seller-api 统一调用脚本（官方 REST）
# 用法:
#   call.sh [--dry-run] <path> [key=value ...]     顶层字段，数字/布尔自动识别
#   call.sh [--dry-run] <path> --json '<json>'     复杂嵌套 body 原样发送
set -euo pipefail

BASE="https://api-seller.ozon.ru"

usage() {
  cat <<'EOF'
用法: call.sh [--dry-run] <path> [key=value ... | --json '<json>']

示例:
  call.sh /v3/product/info/list product_id=3339791176800
  call.sh /v1/rating/summary
  call.sh /v4/posting/fbs/list --json '{"filter":{"since":"2026-10-01T00:00:00Z","to":"2026-10-17T00:00:00Z","statuses":["delivered"]},"limit":100}'

类型规则: 纯数字 -> number; true/false -> boolean; { 或 [ 开头 -> 原样 JSON; 其余 -> string
环境变量: OZON_CLIENT_ID + OZON_API_KEY 必填
EOF
  exit 1
}

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=1; shift; fi
[ $# -ge 1 ] || usage

PATH_="$1"; shift

RAW_JSON=""
PAIRS=()
while [ $# -gt 0 ]; do
  if [ "$1" = "--json" ]; then
    shift
    [ $# -ge 1 ] || { echo "--json 需要跟 JSON 字符串" >&2; exit 2; }
    RAW_JSON="$1"
  else
    PAIRS+=("$1")
  fi
  shift
done

json_escape() {
  local s=$1
  s=${s//\\/\\\\}; s=${s//\"/\\\"}
  s=${s//$'\n'/\\n}; s=${s//$'\r'/\\r}; s=${s//$'\t'/\\t}
  printf '%s' "$s"
}

if [ -n "$RAW_JSON" ]; then
  PAYLOAD="$RAW_JSON"
else
  PAYLOAD="{"
  sep=""
  for kv in "${PAIRS[@]:-}"; do
    [ -z "$kv" ] && continue
    case "$kv" in *=*) ;; *) echo "参数格式应为 key=value: $kv" >&2; exit 2 ;; esac
    k="${kv%%=*}"; v="${kv#*=}"
    case "$v" in
      "{"*|"["*) val="$v" ;;                                  # 原样 JSON
      *[^0-9-]*) val="\"$(json_escape "$v")\"" ;;             # 字符串
      "" ) val="\"\"" ;;
      * ) val="$v" ;;                                         # 数字
    esac
    case "$v" in true|false) val="$v" ;; esac
    PAYLOAD="$PAYLOAD$sep\"$k\":$val"
    sep=","
  done
  PAYLOAD="$PAYLOAD}"
fi

if [ $DRY_RUN -eq 1 ]; then
  echo "POST $BASE$PATH_"
  echo "$PAYLOAD" | python3 -m json.tool >/dev/null 2>&1 && echo "$PAYLOAD" || { echo "警告: JSON 可能不合法"; echo "$PAYLOAD"; }
  exit 0
fi

CLIENT_ID="${OZON_CLIENT_ID:-}"
API_KEY="${OZON_API_KEY:-}"
if [ -z "$CLIENT_ID" ] || [ -z "$API_KEY" ]; then
  echo "错误: 需要设置 OZON_CLIENT_ID 和 OZON_API_KEY 环境变量" >&2
  exit 3
fi

curl -s -X POST "$BASE$PATH_" \
  -H "Content-Type: application/json" \
  -H "Client-Id: $CLIENT_ID" \
  -H "Api-Key: $API_KEY" \
  -d "$PAYLOAD"
