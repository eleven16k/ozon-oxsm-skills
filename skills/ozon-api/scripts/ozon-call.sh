#!/usr/bin/env bash
# ozon-api 统一调用脚本：Seller API 与 Performance API
# 用法:
#   ozon-call.sh [--api seller|performance] [--dry-run] [-X GET|POST] <path> [key=value ... | --json '<json>']
#
#   seller      https://api-seller.ozon.ru       认证: Client-Id + Api-Key (OZON_CLIENT_ID / OZON_API_KEY)
#   performance https://api-performance.ozon.ru  认证: OAuth2 client_credentials
#               (OZON_PERF_CLIENT_ID / OZON_PERF_CLIENT_SECRET，token 自动换取并缓存)
#
# 示例:
#   ozon-call.sh /v3/product/info/list product_id=3339791176800
#   ozon-call.sh /v1/rating/summary
#   ozon-call.sh --dry-run /v4/posting/fbs/list --json '{"filter":{"since":"2026-10-01T00:00:00Z"},"limit":100}'
#   ozon-call.sh --api performance /api/client/campaign/list -X GET
#   ozon-call.sh --api performance /api/client/statistics --json '{"campaign_id":[123],"date_from":"2026-10-01","date_to":"2026-10-10"}'
set -euo pipefail

API="seller"
DRY_RUN=0
HTTP_METHOD=""
TOKEN_CACHE_DIR="${OZON_API_TOKEN_CACHE:-$HOME/.cache/ozon-api}"

usage() { sed -n '2,14p' "$0"; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --api) API="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -X) HTTP_METHOD="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) break ;;
  esac
done
[ $# -ge 1 ] || usage
case "$API" in seller|performance) ;; *) echo "未知 --api: $API" >&2; exit 2 ;; esac

PATH_="$1"; shift

RAW_JSON=""
PAIRS=()
while [ $# -gt 0 ]; do
  if [ "$1" = "--json" ]; then
    shift; [ $# -ge 1 ] || { echo "--json 需要跟 JSON 字符串" >&2; exit 2; }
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
      "{"*|"["*) val="$v" ;;
      "") val='""' ;;
      true|false) val="$v" ;;
      *[^0-9-]*) val="\"$(json_escape "$v")\"" ;;
      *) val="$v" ;;
    esac
    PAYLOAD="$PAYLOAD$sep\"$k\":$val"
    sep=","
  done
  PAYLOAD="$PAYLOAD}"
fi

if [ "$API" = seller ]; then
  BASE="https://api-seller.ozon.ru"
  HTTP_METHOD="${HTTP_METHOD:-POST}"          # Seller API 几乎全是 POST
  AUTH_HEADERS=(-H "Client-Id: ${OZON_CLIENT_ID:-}" -H "Api-Key: ${OZON_API_KEY:-}")
  NEED_ENV=(OZON_CLIENT_ID OZON_API_KEY)
else
  BASE="https://api-performance.ozon.ru"
  # Performance API 路径自带 /api/client 前缀；GET/POST 语义混用，按端点文档定
  HTTP_METHOD="${HTTP_METHOD:-POST}"
  NEED_ENV=(OZON_PERF_CLIENT_ID OZON_PERF_CLIENT_SECRET)
  TOKEN=""
  CACHE_FILE="$TOKEN_CACHE_DIR/perf-token.json"
  if [ -f "$CACHE_FILE" ]; then
    EXPIRES=$(python3 -c "import json,sys;print(json.load(open('$CACHE_FILE'))['expires_at'])" 2>/dev/null || echo 0)
    NOW=$(date +%s)
    if [ "${EXPIRES:-0}" -gt "$NOW" ]; then
      TOKEN=$(python3 -c "import json;print(json.load(open('$CACHE_FILE'))['access_token'])" 2>/dev/null || echo "")
    fi
  fi
  if [ -z "$TOKEN" ]; then
    [ $DRY_RUN -eq 1 ] || {
      RESP=$(curl -s -X POST "https://api-performance.ozon.ru/api/client/token" \
        -H "Content-Type: application/json" \
        -d "{\"client_id\":\"${OZON_PERF_CLIENT_ID:-}\",\"client_secret\":\"${OZON_PERF_CLIENT_SECRET:-}\",\"grant_type\":\"client_credentials\"}")
      TOKEN=$(printf '%s' "$RESP" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d.get('access_token',''))" 2>/dev/null || echo "")
      [ -n "$TOKEN" ] || { echo "错误: Performance token 换取失败: $RESP" >&2; exit 3; }
      EXPIRES_IN=$(printf '%s' "$RESP" | python3 -c "import json,sys;print(json.load(sys.stdin).get('expires_in',1800))" 2>/dev/null || echo 1800)
      mkdir -p "$TOKEN_CACHE_DIR"
      python3 - "$TOKEN" "$EXPIRES_IN" "$CACHE_FILE" <<'PYEOF'
import json, sys, time
token, expires_in, cache = sys.argv[1], int(sys.argv[2]), sys.argv[3]
json.dump({"access_token": token, "expires_at": int(time.time()) + max(expires_in - 60, 60)}, open(cache, "w"))
PYEOF
    }
  fi
  AUTH_HEADERS=(-H "Authorization: Bearer ${TOKEN:-<PERF_TOKEN>}")
fi

for v in "${NEED_ENV[@]}"; do
  if [ -z "${!v:-}" ] && [ $DRY_RUN -eq 0 ]; then
    echo "错误: 需要设置 $v 环境变量" >&2
    exit 3
  fi
done

if [ $DRY_RUN -eq 1 ]; then
  echo "$HTTP_METHOD $BASE$PATH_"
  echo "auth: ${AUTH_HEADERS[*]}" | sed -E 's/(Api-Key: |Bearer )[^ ]+/\1***/g'
  if [ -n "$RAW_JSON" ] || [ "${#PAIRS[@]:-0}" -gt 0 ]; then
    printf '%s' "$PAYLOAD" | python3 -m json.tool 2>/dev/null || printf '%s\n' "$PAYLOAD"
  fi
  exit 0
fi

CURL_ARGS=(-s -X "$HTTP_METHOD" "$BASE$PATH_" -H "Content-Type: application/json" "${AUTH_HEADERS[@]}")
# GET 请求不带 body（性能 API 的 GET 端点用 query 参数，自行拼在 path 里）
if [ "$HTTP_METHOD" != "GET" ]; then
  CURL_ARGS+=(-d "$PAYLOAD")
fi
exec curl "${CURL_ARGS[@]}"
