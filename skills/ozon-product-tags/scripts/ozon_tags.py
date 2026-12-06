#!/usr/bin/env python3
"""给已上架 Ozon 商品批量补充/替换主题标签（属性 23171）。

只依赖 Python 3 标准库。凭证从环境变量读取：
  SPE_API_KEY  -> X-API-Key（推荐，需 ozon.products 能力域）
  SPE_TOKEN    -> Authorization: Bearer（兼容旧口径）
  SPE_BASE_URL -> 可选，默认 https://api.oxsm.gz.cn/api/v1

子命令：fetch / build / apply / verify / run
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

ATTR_ID = 23171
DEFAULT_BASE = "https://api.oxsm.gz.cn/api/v1"
TAG_RE = re.compile(r"^#[а-яёА-ЯЁ0-9A-Z_]+$")  # 俄语大小写均可（历史驼峰式先例）+ 大写 RU 后缀

# 2026-12-06 YIWU 店实跑验证过的标签词库（全俄语 + 下划线，无英文/品牌/营销词）
PRESETS = {
    "nightgown": {
        "common": [
            "#ночная_сорочка", "#женская_ночная_сорочка", "#сорочка_для_сна",
            "#домашняя_одежда", "#одежда_для_дома", "#ночная_одежда",
            "#удобная_одежда", "#комфортная_одежда", "#мягкая_ткань",
            "#свободного_кроя", "#свободный_силуэт", "#большие_размеры",
            "#плюс_сайз", "#женственная_одежда", "#стильная_сорочка",
            "#уютный_вечер_дома", "#отдых_дома", "#релакс_дома",
            "#выходные_дома", "#комфорт_на_каждый_день", "#модная_сорочка",
            "#практичная_одежда", "#домашний_уют", "#ночной_отдых",
            "#одежда_для_отдыха",
        ],
        "features": [
            "#стильный_наряд", "#повседневный_стиль", "#для_домашнего_отдыха",
            "#комфортный_сон", "#женственный_силуэт",
        ],
    },
    "pajama-set": {
        "common": [
            "#пижама_женская", "#комплект_пижамы", "#домашний_комплект",
            "#пижама_для_плюс_сайз", "#комфортная_пижама", "#женская_пижама",
            "#пижама_для_дома", "#пижама_для_сна", "#стильная_пижама",
            "#женский_домашний_комплект", "#ДомашняяОдеждаПлюсСайз",
            "#УютнаяОдеждаДляДома", "#КомплектДомашнейОдежды",
            "#МягкаяДомашняяОдежда", "#БольшиеРазмерыДляЖенщин",
            "#ОдеждаДляОтдыхаДома", "#ДомашняяОдеждаЛюбогоСезона",
            "#ЖенскаяДомашняяОдежда", "#ПрактичнаяДомашняяОдежда",
            "#пижама_с_принтом", "#романтичная_пижама", "#пижама_оверсайз",
            "#уютный_вечер_дома", "#отдых_выходные", "#релакс_дома",
        ],
        "features": [
            "#пижама_с_длинными_брюками", "#пижама_с_короткими_рукавами",
            "#пижама_с_сердечками", "#комфорт_на_каждый_день",
            "#пижама_52_68RU",
        ],
    },
    "generic": {
        "common": [
            "#домашняя_одежда", "#одежда_для_дома", "#ночная_одежда",
            "#удобная_одежда", "#комфортная_одежда", "#мягкая_ткань",
            "#свободного_кроя", "#свободный_силуэт", "#большие_размеры",
            "#плюс_сайз", "#женственная_одежда", "#стильная_одежда",
            "#уютный_вечер_дома", "#отдых_дома", "#релакс_дома",
            "#выходные_дома", "#комфорт_на_каждый_день", "#модная_одежда",
            "#практичная_одежда", "#домашний_уют", "#ночной_отдых",
            "#одежда_для_отдыха", "#на_каждый_день", "#женский_стиль",
            "#уютный_стиль",
        ],
        "features": [
            "#для_дома", "#для_сна", "#повседневная_одежда",
            "#комфортный_отдых", "#мягкий_материал",
        ],
    },
}

# --features 可用别名；直接传以 # 开头的俄语标签也可
FEATURE_TAGS = {
    "lace": "#кружевная_отделка",
    "geometric": "#геометрический_принт",
    "knit": "#трикотажная_сорочка",
    "floral": "#цветочный_принт",
    "short_sleeve": "#короткие_рукава",
    "long": "#длинная_сорочка",
    "violet": "#фиолетовая_сорочка",
    "size_52_66": "#сорочка_52_66RU",
    "size_52_68": "#сорочка_52_68RU",
    "hearts": "#пижама_с_сердечками",
}


def die(msg: str) -> None:
    print("ERROR:", msg, file=sys.stderr)
    sys.exit(1)


def api(base: str, headers: dict, method: str, path: str,
        body=None, timeout: int = 90, retries: int = 3):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    hdr = dict(headers)
    if data is not None:
        hdr["Content-Type"] = "application/json"
    last = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(base + path, data=data, method=method, headers=hdr)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode(errors="replace")
            try:
                last = (exc.code, json.loads(raw))
            except Exception:
                last = (exc.code, raw[:500])
        except Exception as exc:
            last = (0, {"err": str(exc)[:200]})
        if attempt < retries:
            time.sleep(3 * attempt)
    return last


def auth_headers(args) -> dict:
    key = None
    if os.environ.get("SPE_API_KEY"):
        key, kind = os.environ["SPE_API_KEY"].strip(), "key"
    elif os.environ.get("SPE_TOKEN"):
        key, kind = os.environ["SPE_TOKEN"].strip(), "token"
    elif getattr(args, "key_file", None):
        key, kind = Path(args.key_file).read_text(encoding="utf-8").strip(), "key"
    if not key:
        die("缺少凭证：请设置 SPE_API_KEY（推荐）或 SPE_TOKEN 环境变量")
    return {"X-API-Key": key} if kind == "key" else {"Authorization": "Bearer " + key}


def load_items(path: str) -> list:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("items") or raw.get("result", {}).get("items")
    if not isinstance(raw, list) or not raw:
        die(f"{path} 不是非空商品数组")
    return raw


def pick_tags(args) -> list[str]:
    if getattr(args, "tags_file", None):
        raw = json.loads(Path(args.tags_file).read_text(encoding="utf-8"))
        text = raw.get("tag_string") if isinstance(raw, dict) else " ".join(map(str, raw))
    elif getattr(args, "tags", None):
        text = args.tags
    else:
        preset = PRESETS[args.kind]
        tags = list(preset["common"])
        if getattr(args, "features", None):
            for token in args.features.split(","):
                token = token.strip()
                if token:
                    tags.append(FEATURE_TAGS.get(token, token))
        else:
            tags.extend(preset["features"])
        text = " ".join(tags)

    out: list[str] = []
    for token in text.split():
        tag = unicodedata.normalize("NFC", token)
        if not tag.startswith("#"):
            continue
        if not TAG_RE.match(tag):
            die(f"标签格式非法（只允许俄语/数字/下划线/大写RU后缀）: {tag}")
        if len(tag) > 30:
            die(f"标签超过 30 字符: {tag} ({len(tag)})")
        if tag not in out:
            out.append(tag)
    if not out:
        die("没有解析出任何标签")
    if len(out) > 30:
        die(f"标签数 {len(out)} 超过 Ozon 上限 30")
    return out


def cmd_fetch(args, base: str, headers: dict) -> None:
    offers = load_offers(args)
    status, info = api(base, headers, "POST", f"/ozon/products/info?storeId={args.store}", offers)
    if status != 200 or not isinstance(info, list):
        die(f"读取商品信息失败: HTTP{status} {str(info)[:300]}")
    status, attrs = api(base, headers, "POST", f"/ozon/products/attributes?storeId={args.store}",
                        {"offerIds": offers})
    if status != 200 or not isinstance(attrs, list):
        die(f"读取属性失败: HTTP{status} {str(attrs)[:300]}")
    attr_map = {p.get("offer_id"): (p.get("attributes") or []) for p in attrs}

    items = []
    for p in info:
        items.append({
            "name": p.get("name", ""),
            "offer_id": p.get("offer_id"),
            "category_id": p.get("category_id") or p.get("description_category_id"),
            "description_category_id": p.get("description_category_id"),
            "type_id": p.get("type_id"),
            "price": p.get("priceAsDecimal") or p.get("price"),
            "old_price": p.get("old_price") or p.get("oldPriceAsDecimal") or "",
            "currency_code": p.get("currency_code") or "RUB",
            "weight": p.get("weight"),
            "weight_unit": p.get("weight_unit") or "g",
            "dimension_unit": p.get("dimension_unit") or "mm",
            "width": p.get("width"),
            "height": p.get("height"),
            "depth": p.get("depth"),
            "images": p.get("images") or ([p["primary_image"]] if p.get("primary_image") else []),
            "primary_image": p.get("primary_image") or (p.get("images") or [None])[0] or "",
            "attributes": attr_map.get(p.get("offer_id"), []),
        })
    Path(args.out).write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"fetch: {len(items)} 个 SKU -> {args.out}")
    print("注意：图片与 category_id 来自 info 接口，提交前请人工核对；优先用上架时的原始 import JSON。")


def load_offers(args) -> list:
    if getattr(args, "offers", None):
        p = Path(args.offers)
        text = p.read_text(encoding="utf-8")
        return [x.strip() for x in text.replace(",", "\n").splitlines() if x.strip()]
    if getattr(args, "file", None):
        return [it["offer_id"] for it in load_items(args.file)]
    die("需要 --offers <文件> 或 --file <import JSON>")


def cmd_build(args, base: str = None, headers: dict = None) -> tuple[list, list[str]]:
    items = load_items(args.import_file)
    tags = pick_tags(args)
    tag_string = " ".join(tags)
    for item in items:
        attrs = item.get("attributes") or []
        item["attributes"] = [a for a in attrs if a.get("id") != ATTR_ID] + [{
            "complex_id": 0, "id": ATTR_ID,
            "values": [{"value": tag_string, "dictionary_value_id": 0}],
        }]
    Path(args.out).write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    if getattr(args, "tags_out", None):
        Path(args.tags_out).write_text(
            json.dumps({"tag_string": tag_string, "count": len(tags)}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    print(f"build: {len(items)} 个 SKU，每 SKU {len(tags)} 个标签 -> {args.out}")
    print("标签: " + tag_string)
    return items, tags


def cmd_apply(args, base: str, headers: dict) -> None:
    items = load_items(args.file)
    print(f"apply: {len(items)} 个 SKU -> POST /ozon/products/import?storeId={args.store}")
    if args.dry_run:
        first = next((a for a in items[0].get("attributes", []) if a.get("id") == ATTR_ID), None)
        print("DRY-RUN 未提交。首条标签: " + (first["values"][0]["value"][:200] if first else "无"))
        return
    status, result = api(base, headers, "POST",
                         f"/ozon/products/import?storeId={args.store}", items, timeout=120)
    print(f"HTTP {status}  task_id={result.get('task_id') if isinstance(result, dict) else '?'}")
    if status != 200:
        die(f"提交失败: {str(result)[:500]}")
    rows = result.get("items", []) if isinstance(result, dict) else []
    errs = [(r.get("offer_id"), r.get("errors")) for r in rows if r.get("errors")]
    print(f"回执条目 {len(rows)}，错误 {len(errs)}")
    for offer, err in errs[:10]:
        print("  ERR", offer, str(err)[:300])
    if errs:
        die("导入存在错误，请按 Ozon 原始错误修正后重试")
    if not isinstance(result, dict) or not result.get("task_id"):
        print("注意：回执未返回 task_id，请用 verify 直接核对商品属性。")


def cmd_verify(args, base: str, headers: dict) -> None:
    items = load_items(args.file)
    offers = [it["offer_id"] for it in items]
    expected = {it["offer_id"]: str(it.get("price")) for it in items}
    deadline = time.time() + args.wait * 60
    round_no = 0
    while time.time() < deadline:
        round_no += 1
        s1, info = api(base, headers, "POST", f"/ozon/products/info?storeId={args.store}", offers)
        s2, attrs = api(base, headers, "POST", f"/ozon/products/attributes?storeId={args.store}",
                        {"offerIds": offers})
        if s1 == 200 and s2 == 200 and isinstance(info, list) and isinstance(attrs, list):
            ready = all((p.get("statuses") or {}).get("moderate_status") == "approved"
                        and (p.get("statuses") or {}).get("is_created") for p in info)
            tagged = {}
            for p in attrs:
                for a in (p.get("attributes") or []):
                    if a.get("id") == ATTR_ID:
                        vals = a.get("values") or []
                        tagged[p.get("offer_id")] = len(
                            [t for t in str(vals[0].get("value", "")).split() if t.startswith("#")]
                        ) if vals else 0
            price_bad = [p["offer_id"] for p in info
                         if str(p.get("priceAsDecimal")) != expected.get(p.get("offer_id"))]
            print(f"round{round_no}: approved={sum(1 for p in info if (p.get('statuses') or {}).get('moderate_status')=='approved')}/{len(info)} "
                  f"tagged={len(tagged)}/{len(offers)} price_bad={len(price_bad)}", flush=True)
            if ready and len(tagged) == len(offers) and not price_bad:
                for p in info:
                    oid = p["offer_id"]
                    print(f"  {oid} tags={tagged.get(oid)} price={p.get('priceAsDecimal')} "
                          f"stock={p.get('totalStock')} status={(p.get('statuses') or {}).get('moderate_status')}")
                print("VERIFY OK: 全部标签已写入，审核通过，价格未变。")
                return
        else:
            print(f"round{round_no}: HTTP info={s1} attrs={s2}，稍后重试", flush=True)
        time.sleep(args.interval)
    die("验证超时：请人工检查审核状态与属性 23171（审核期间读回不全属正常）")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=int, required=True, help="SPE 店铺 ID")
    ap.add_argument("--base", default=os.environ.get("SPE_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--key-file", help="本地调试用的密钥文件（生产请用环境变量）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="从 SPE 读回商品，构造 import JSON")
    p.add_argument("--offers", help="offer_id 清单文件（每行一个或逗号分隔）")
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_fetch)

    p = sub.add_parser("build", help="生成带标签的 import JSON（不提交）")
    p.add_argument("--import", dest="import_file", required=True)
    p.add_argument("--kind", choices=list(PRESETS), default="nightgown")
    p.add_argument("--tags", help="自定义标签串（空格分隔，覆盖预设）")
    p.add_argument("--tags-file", help="自定义标签 JSON（含 tag_string 字段）")
    p.add_argument("--features", help="逗号分隔的特征别名或俄语标签，追加到预设")
    p.add_argument("--out", required=True)
    p.add_argument("--tags-out", help="可选：单独保存标签方案")
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("apply", help="提交 import 覆盖写入")
    p.add_argument("--file", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_apply)

    p = sub.add_parser("verify", help="审核通过后验证标签/价格/库存")
    p.add_argument("--file", required=True)
    p.add_argument("--wait", type=int, default=15, help="最长等待分钟数")
    p.add_argument("--interval", type=int, default=10, help="轮询间隔秒")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("run", help="build -> apply -> verify")
    p.add_argument("--import", dest="import_file", required=True)
    p.add_argument("--kind", choices=list(PRESETS), default="nightgown")
    p.add_argument("--tags", help="自定义标签串")
    p.add_argument("--tags-file", help="自定义标签 JSON")
    p.add_argument("--features", help="逗号分隔的特征别名或俄语标签")
    p.add_argument("--yes", action="store_true", help="确认提交（不加则只 build）")
    p.add_argument("--wait", type=int, default=15)
    p.add_argument("--interval", type=int, default=10)
    p.set_defaults(fn=None)

    args = ap.parse_args()
    if args.cmd == "build":
        cmd_build(args, args.base, {})
        return
    headers = auth_headers(args)
    if args.cmd == "run":
        args.out = "/tmp/ozon_tags_ready.json"
        items, _ = cmd_build(args, args.base, headers)
        if not args.yes:
            print("未加 --yes，只生成方案未提交。确认后重跑并加 --yes。")
            return
        args.file = args.out
        cmd_apply(args, args.base, headers)
        cmd_verify(args, args.base, headers)
        return
    args.fn(args, args.base, headers)


if __name__ == "__main__":
    main()
