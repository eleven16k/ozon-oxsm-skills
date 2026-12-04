#!/usr/bin/env python3
"""
ozon_price_ops — Ozon Seller API 的改价 / 改促销限制价 / 价格体检工具。

设计前提（都在 references/api-notes.md 里有出处）：
  * 促销限制价 = Ozon 的 price.min_price（自动促销/акции 的价格下限）。
    写入端点 POST /v1/product/import/prices。
  * 该端点会拿**本次请求里的 price** 去校验 min_price，所以写 min_price 时
    必须同请求带 price/old_price/vat，且**都是字符串**。只发 min_price 会报
    "MinPrice must be less or equals than Price"。
  * "系列"（Платье/连衣裙…）的粒度是 Ozon 的 type_id，不是 description_category_id。

子命令：
  resolve <store>             解析店铺凭证并连 Ozon 校验（seller/info）
  series <store> <关键词>      俄语/中文系列名 → type_id + 路径
  list <store> --type <id>    列某系列在售商品（价格/限制价/促销）
  low <store> --type <id> --below 20   找价格低于阈值的商品（防价格错误出单）
  set-price <store> --type <id> --price X [--old-price Y] [--multiply F]
      改价默认带三道护栏（防 Ozon 价格冻结）：幂等跳过 / 划线价虚高拦截 / 同 SKU 改价冷却。
      强推用 --allow-high-old / --force-recent / --no-idempotent；阈值见 OZON_MAX_OLD_RATIO /
      OZON_REPRICE_COOLDOWN_MIN 环境变量。
  set-min-price <store> --type <id> --min-price 68
      写操作默认**只出方案不落库**，加 --apply 才真正提交。

凭证来源：环境变量 OZON_CLIENT_ID / OZON_API_KEY（自己的 Ozon 店铺 Key）。
产物落在 ~/.cache/ozon-price-ops/runs/（不要写 /tmp，会被沙箱清掉）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

OZON_BASE = os.environ.get("OZON_BASE_URL", "https://api-seller.ozon.ru")
CACHE_DIR = Path(os.environ.get("OZON_PRICE_OPS_CACHE", Path.home() / ".cache" / "ozon-price-ops"))
RUNS_DIR = CACHE_DIR / "runs"
TREE_TTL = 6 * 3600

MIN_INTERVAL = float(os.environ.get("OZON_MIN_INTERVAL", "1.2"))
_last_call = [0.0]

# 改价护栏：避免同一 SKU 被反复写价/虚构划线价触发 Ozon 价格冻结。

MAX_OLD_RATIO = float(os.environ.get("OZON_MAX_OLD_RATIO", "1.3"))     # 划线价/售价 上限
REPRICE_COOLDOWN_MIN = float(os.environ.get("OZON_REPRICE_COOLDOWN_MIN", "30"))  # 同一 SKU 改价冷却（分钟）
PRICE_GUARD_DIR = CACHE_DIR / "price-guard"


# ---------------------------------------------------------------- utilities

def _throttle():
    delta = time.time() - _last_call[0]
    if delta < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - delta)
    _last_call[0] = time.time()


def api_post(client_id: str, api_key: str, path: str, body: dict, retries: int = 5) -> dict:
    """POST 到 Ozon Seller API；429 退避重试；HTTP 错误原样抛出（别把失败说成成功）。"""
    for attempt in range(retries):
        _throttle()
        req = urllib.request.Request(
            OZON_BASE + path,
            data=json.dumps(body).encode(),
            headers={"Client-Id": client_id, "Api-Key": api_key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            payload = e.read().decode(errors="replace")
            if e.code == 429 and attempt < retries - 1:
                wait = 5 * (attempt + 1)
                print(f"  [429] 限流，{wait}s 后重试", file=sys.stderr)
                time.sleep(wait)
                continue
            raise RuntimeError(f"HTTP {e.code} {path}: {payload[:400]}") from None
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(4)
                continue
            raise RuntimeError(f"网络错误 {path}: {e}") from None
    raise RuntimeError(f"{path} 重试耗尽")


def save_run(name: str, payload) -> str:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = RUNS_DIR / f"{stamp}-{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- credentials

class Store:
    def __init__(self, client_id: str, api_key: str, store_name: str, tenant_id: int,
                 currency: str = "", company: str = ""):
        self.client_id = client_id
        self.api_key = api_key
        self.store_name = store_name
        self.tenant_id = tenant_id
        self.currency = currency
        self.company = company

    def __repr__(self):
        return f"<Store {self.store_name} client_id={self.client_id} currency={self.currency}>"


def resolve_store(store_ref: str) -> Store:
    """凭证一律来自环境变量 OZON_CLIENT_ID / OZON_API_KEY（自己的 Ozon 店铺 Key）。

    store_ref 只作为店铺标识（用于缓存文件名与日志），不参与凭证解析。
    """
    env_cid, env_key = os.environ.get("OZON_CLIENT_ID"), os.environ.get("OZON_API_KEY")
    if not (env_cid and env_key):
        raise RuntimeError(
            "未配置 OZON_CLIENT_ID / OZON_API_KEY。\n"
            "  export OZON_CLIENT_ID=xxx OZON_API_KEY=yyy（用自己的 Ozon 店铺 Key）")
    st = Store(env_cid, env_key, store_ref, 0)

    info = api_post(st.client_id, st.api_key, "/v1/seller/info", {})
    comp = info.get("company", {})
    st.company = comp.get("name", "")
    st.currency = comp.get("currency") or st.currency
    return st


# ---------------------------------------------------------------- category tree

def category_tree(store: Store, language: str = "DEFAULT") -> dict:
    """类目树（带本地缓存）。返回 {type_id: {...}, desc_id: {...}}"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"tree-{language}.json"
    if path.exists() and time.time() - path.stat().st_mtime < TREE_TTL:
        return json.loads(path.read_text())
    raw = api_post(store.client_id, store.api_key, "/v1/description-category/tree", {"language": language})
    index = {"types": {}, "categories": {}}

    def walk(nodes, path_parts):
        for n in nodes:
            name = n.get("category_name")
            child_parts = path_parts
            if name:
                dc = n.get("description_category_id")
                child_parts = path_parts + [name]
                index["categories"][str(dc)] = {"name": name, "path": " / ".join(child_parts)}
            tn = n.get("type_name")
            if tn:
                index["types"][str(n.get("type_id"))] = {
                    "name": tn, "path": " / ".join(child_parts + [tn]),
                }
            for c in n.get("children") or []:
                walk([c], child_parts)

    walk(raw.get("result") or [], [])
    path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return index


def find_series(store: Store, keyword: str) -> list[dict]:
    """按俄语/中文关键词找系列（type 粒度）。返回 [{type_id, ru_name, zh_path, ...}]"""
    ru = category_tree(store, "DEFAULT")
    zh = category_tree(store, "ZH_HANS")
    kw = keyword.strip().lower()
    hits = []
    for tid, info in ru["types"].items():
        zh_info = zh["types"].get(tid, {})
        hay = " ".join([info["name"], zh_info.get("path", ""), info["path"]]).lower()
        if kw and kw in hay:
            hits.append({
                "type_id": int(tid),
                "ru_name": info["name"],
                "ru_path": info["path"],
                "zh_path": zh_info.get("path", ""),
                "zh_name": zh_info.get("path", "").split(" / ")[-1] if zh_info.get("path") else "",
            })
    return hits


# ---------------------------------------------------------------- product reads

def fetch_attributes(store: Store, visibility: str = "ALL", limit_pages: int = 200) -> list[dict]:
    out, offset = [], 0
    for _ in range(limit_pages):
        r = api_post(store.client_id, store.api_key, "/v4/product/info/attributes",
                     {"filter": {"visibility": visibility}, "limit": 1000, "offset": offset})
        items = r.get("result") or []
        if not items:
            break
        out.extend(items)
        offset += 1000
        if len(items) < 1000:
            break
    return out


def fetch_prices(store: Store, offer_ids: list[str], visibility: str = "ALL") -> dict:
    """按 offer_id 批量取价（避免 cursor 翻页死循环）。返回 {offer_id: price对象}"""
    out = {}
    for i in range(0, len(offer_ids), 500):
        chunk = offer_ids[i:i + 500]
        r = api_post(store.client_id, store.api_key, "/v5/product/info/prices",
                     {"filter": {"visibility": visibility, "offer_id": chunk},
                      "limit": 1000, "cursor": ""})
        for it in r.get("items") or []:
            out[it["offer_id"]] = it
    return out


def fetch_attributes_by_ids(store: Store, offer_ids: list[str], visibility: str = "ALL") -> list[dict]:
    """按 offer_id 批量取类目信息（≤1000/次）。"""
    out = []
    for i in range(0, len(offer_ids), 1000):
        r = api_post(store.client_id, store.api_key, "/v4/product/info/attributes",
                     {"filter": {"visibility": visibility, "offer_id": offer_ids[i:i + 1000]},
                      "limit": 1000})
        out.extend(r.get("result") or [])
    return out


def collect_series_products(store: Store, type_id: int, visibility: str = "ALL") -> list[dict]:
    attrs = [a for a in fetch_attributes(store, visibility) if a.get("type_id") == type_id]
    if not attrs:
        return []
    prices = fetch_prices(store, [a["offer_id"] for a in attrs], visibility)
    rows = []
    for a in attrs:
        it = prices.get(a["offer_id"], {})
        pr = it.get("price") or {}
        ma = it.get("marketing_actions") or {}
        rows.append({
            "offer_id": a.get("offer_id"),
            "name": a.get("name"),
            "type_id": a.get("type_id"),
            "description_category_id": a.get("description_category_id"),
            "price": pr.get("price"),
            "old_price": pr.get("old_price"),
            "min_price": pr.get("min_price"),
            "marketing_seller_price": pr.get("marketing_seller_price"),
            "currency": pr.get("currency_code"),
            "auto_action_enabled": pr.get("auto_action_enabled"),
            "min_price_for_auto_actions_enabled": pr.get("auto_add_to_ozon_actions_list_enabled"),
            "ozon_actions_exist": ma.get("ozon_actions_exist"),
            "actions": [a2.get("title") for a2 in (ma.get("actions") or [])],
            "visibility": visibility,
        })
    return rows


# ---------------------------------------------------------------- writes

def _num(v) -> str:
    """价格统一成 Ozon 接受的十进制字符串：68 而不是 68.0，103.39 而不是 103.3900001。"""
    f = float(v)
    s = f"{f:.2f}".rstrip("0").rstrip(".")
    return s or "0"


def _price_item(row: dict, price=None, old_price=None, min_price=None, currency="CNY",
                enable_min_price=True) -> dict:
    """构造 import/prices 的 item。

    price/old_price/vat 必须与现状一致且是字符串；min_price 单独给也要带上它们，
    否则 Ozon 报 "MinPrice must be less or equals than Price"。
    """
    item = {
        "offer_id": row["offer_id"],
        "price": _num(row["price"] if price is None else price),
        "old_price": _num(row["old_price"] or 0 if old_price is None else old_price),
        "vat": "0",
        "currency_code": currency or row.get("currency") or "CNY",
    }
    if min_price is not None:
        item["min_price"] = _num(min_price)
        item["min_price_for_auto_actions_enabled"] = bool(enable_min_price)
    return item


def submit_prices(store: Store, items: list[dict], batch: int = 100) -> list[dict]:
    results = []
    for i in range(0, len(items), batch):
        chunk = items[i:i + batch]
        r = api_post(store.client_id, store.api_key, "/v1/product/import/prices", {"prices": chunk})
        res = r.get("result")
        if isinstance(res, list):
            results.extend(res)
        else:
            print(f"  [warn] 批量响应异常: {json.dumps(r, ensure_ascii=False)[:200]}", file=sys.stderr)
    return results


# ---------------------------------------------------------------- 改价护栏（防价格冻结）

def _guard_path(store: Store) -> Path:
    """改价历史落盘路径：按店铺 + 系列(scope) 分开，避免跨店串扰。"""
    safe_store = re.sub(r"[^A-Za-z0-9_-]", "_", store.store_name)
    return PRICE_GUARD_DIR / f"{safe_store}-set-price.json"


def load_price_log(store: Store) -> dict:
    """读改价历史 {offer_id: {ts, price, old_price}}；文件不存在/损坏都当空。"""
    p = _guard_path(store)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_price_writes(store: Store, items: list[dict]) -> None:
    """把本次成功写入的价格记入历史，作为下次冷却判断的依据。"""
    PRICE_GUARD_DIR.mkdir(parents=True, exist_ok=True)
    log = load_price_log(store)
    now = time.time()
    for it in items:
        log[it["offer_id"]] = {"ts": now, "price": it["price"], "old_price": it["old_price"]}
    _guard_path(store).write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


def guard_price_items(store: Store, rows: list[dict], items: list[dict], *,
                      max_old_ratio: float, cooldown_min: float,
                      allow_high_old: bool, force_recent: bool,
                      idempotent: bool = True) -> tuple[list[dict], list[tuple], list[tuple], dict]:
    """三道护栏，把待写价格拆成 (可写, 幂等跳过, 拦截, 改价历史)。

    1) 幂等：目标 price/old_price 都与现值一致 → 跳过（避免无意义重写触发风控）
    2) 划线价虚高：old_price / price > max_old_ratio → 拦截（虚构原价 → 价格冻结）
    3) 改价冷却：同一 offer_id 距上次改价 < cooldown_min 分钟 → 拦截（频繁改价 → 价格冻结）

    返回跳过/拦截项都带 (item, row, 原因)，供方案表打印。
    """
    now = time.time()
    log = load_price_log(store)
    allowed, skipped, blocked = [], [], []
    for it, r in zip(items, rows):
        oid = it["offer_id"]
        new_p = float(it["price"])
        new_old = float(it["old_price"] or 0)
        cur_p = float(r["price"]) if r.get("price") is not None else None
        cur_old = float(r["old_price"] or 0)
        reasons = []

        # 1) 幂等：售价和划线价都没变就不写
        if idempotent and cur_p is not None and abs(cur_p - new_p) < 0.005 and abs(cur_old - new_old) < 0.005:
            skipped.append((it, r, f"售价 {cur_p} / 划线 {cur_old} 与现值一致，跳过"))
            continue

        # 2) 划线价虚高（Ozon 会把虚构原价判为异常价格变动并冻结）
        if new_old > 0 and new_old / new_p > max_old_ratio and not allow_high_old:
            reasons.append(f"划线价/售价 = {new_old / new_p:.2f} > {max_old_ratio}（虚构原价风险）")

        # 3) 改价冷却
        prev = log.get(oid)
        if prev and cooldown_min > 0 and not force_recent:
            elapsed_min = (now - float(prev.get("ts", 0))) / 60
            if elapsed_min < cooldown_min:
                reasons.append(f"距上次改价仅 {elapsed_min:.1f} 分钟 < {cooldown_min} 分钟冷却")

        if reasons:
            blocked.append((it, r, "；".join(reasons)))
        else:
            allowed.append(it)
    return allowed, skipped, blocked, log


def print_price_plan(allowed: list[dict], skipped: list[tuple], blocked: list[tuple],
                     rows_by_offer: dict, *, store_name: str, type_id) -> None:
    """打印改价方案表：可写 / 幂等跳过 / 风控拦截 三段。"""
    print(f"改价方案（store={store_name} type={type_id}）— 护栏已启用：")
    if allowed:
        print(f"\n【将写入 {len(allowed)} 个】")
        for it in allowed:
            r = rows_by_offer.get(it["offer_id"], {})
            print(f"  {it['offer_id']:<32} {r.get('price')} → {it['price']}  "
                  f"old {r.get('old_price')} → {it['old_price']}")
    if skipped:
        print(f"\n【幂等跳过 {len(skipped)} 个】")
        for it, r, why in skipped:
            print(f"  {it['offer_id']:<32} {why}")
    if blocked:
        print(f"\n【风控拦截 {len(blocked)} 个】")
        for it, r, why in blocked:
            print(f"  {it['offer_id']:<32} {why}")
        print("  → 确认要强推：划线价加 --allow-high-old；冷却加 --force-recent；完全关掉幂等加 --no-idempotent")


def verify_min_price(store: Store, offer_ids: list[str], expect) -> tuple[int, int]:
    after = fetch_prices(store, offer_ids)
    want = float(expect)
    ok = 0
    for oid in offer_ids:
        raw = ((after.get(oid) or {}).get("price") or {}).get("min_price")
        try:
            same = raw is not None and abs(float(raw) - want) < 0.005
        except (TypeError, ValueError):
            same = False
        if same:
            ok += 1
        else:
            print(f"  [校验失败] {oid}: min_price={raw}（期望 {expect}）", file=sys.stderr)
    return ok, len(offer_ids)


# ---------------------------------------------------------------- commands

def cmd_resolve(args):
    st = resolve_store(args.store)
    print(f"store_name = {st.store_name}")
    print(f"tenant_id  = {st.tenant_id}")
    print(f"client_id  = {st.client_id}")
    print(f"company    = {st.company}")
    print(f"currency   = {st.currency}")
    print("连通性 OK（/v1/seller/info 返回 200）")


def cmd_series(args):
    st = resolve_store(args.store)
    hits = find_series(st, args.keyword)
    if not hits:
        print(f"没找到系列 '{args.keyword}'", file=sys.stderr)
        sys.exit(1)
    print(f"{'type_id':>12}  {'ru_name':<28} zh_path")
    for h in hits[: args.limit]:
        print(f"{h['type_id']:>12}  {h['ru_name']:<28} {h['zh_path']}")
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))


def cmd_list(args):
    st = resolve_store(args.store)
    rows = collect_series_products(st, args.type, args.visibility)
    print(f"{'offer_id':<32} {'price':>9} {'min_price':>10} {'old':>8} {'promo':>6}  name")
    for r in sorted(rows, key=lambda x: (x["price"] is None, x["price"] or 0)):
        print(f"{r['offer_id']:<32} {str(r['price']):>9} {str(r['min_price']):>10} "
              f"{str(r['old_price']):>8} {str(r['ozon_actions_exist']):>6}  {(r['name'] or '')[:36]}")
    print(f"\n共 {len(rows)} 个（visibility={args.visibility}）")
    path = save_run(f"list-{st.store_name}-{args.type}-{args.visibility}", rows)
    print(f"明细已存: {path}")


def cmd_low(args):
    st = resolve_store(args.store)
    if args.offer_ids:
        # 定向体检：只查给定 SKU，避免为找归档品扫全量
        attrs = fetch_attributes_by_ids(st, args.offer_ids, args.visibility)
        prices = fetch_prices(st, [a["offer_id"] for a in attrs], args.visibility)
        rows = []
        for a in attrs:
            it = prices.get(a["offer_id"], {})
            pr = it.get("price") or {}
            rows.append({
                "offer_id": a.get("offer_id"), "name": a.get("name"), "type_id": a.get("type_id"),
                "price": pr.get("price"), "old_price": pr.get("old_price"),
                "min_price": pr.get("min_price"), "currency": pr.get("currency_code"),
                "visibility": args.visibility,
            })
    else:
        rows = collect_series_products(st, args.type, args.visibility)
    priced = [r for r in rows if r["price"] is not None]
    low = sorted([r for r in priced if float(r["price"]) < args.below], key=lambda x: x["price"])
    print(f"价格 < {args.below} 的商品：{len(low)} / {len(priced)}（有价商品 {len(priced)}）")
    for r in low:
        flag = " [低于促销限制价]" if r["min_price"] and float(r["price"]) < float(r["min_price"]) else ""
        print(f"  {r['offer_id']:<32} price={r['price']:<9} min_price={r['min_price']} "
              f"old={r['old_price']} | {(r['name'] or '')[:40]}{flag}")
    if not low:
        print("  （没有低于阈值的商品）")
    path = save_run(f"low-{st.store_name}-{args.type}-{args.below}", low)
    print(f"清单已存: {path}")


def cmd_set_price(args):
    st = resolve_store(args.store)
    rows = collect_series_products(st, args.type, args.visibility)
    if args.offer_ids:
        wanted = set(args.offer_ids)
        rows = [r for r in rows if r["offer_id"] in wanted]
    rows = [r for r in rows if r["price"] is not None]
    items = []
    for r in rows:
        new_price = args.price
        if args.multiply is not None:
            new_price = round(float(r["price"]) * args.multiply, 2)
        if new_price is None:
            continue
        new_old = args.old_price
        if new_old is None and args.clear_old_price:
            new_old = 0
        items.append(_price_item(r, price=new_price, old_price=new_old))
    if not items:
        print("没有匹配到商品", file=sys.stderr)
        sys.exit(1)

    # 改价护栏：幂等跳过 + 划线价虚高 + 改价冷却
    allowed, skipped, blocked, _ = guard_price_items(
        st, rows, items,
        max_old_ratio=args.max_old_ratio, cooldown_min=args.cooldown_min,
        allow_high_old=args.allow_high_old, force_recent=args.force_recent,
        idempotent=not args.no_idempotent)
    rows_by_offer = {r["offer_id"]: r for r in rows}
    print_price_plan(allowed, skipped, blocked, rows_by_offer,
                     store_name=st.store_name, type_id=args.type)

    if not args.apply:
        print("\n这是方案预览。加 --apply 才会真正提交到 Ozon。")
        return
    if not allowed:
        print("\n护栏后没有可写入的商品，未提交。")
        return
    results = submit_prices(st, allowed)
    ok = [x for x in results if x.get("updated")]
    bad = [x for x in results if not x.get("updated")]
    print(f"\n提交完成: updated={len(ok)} failed={len(bad)}（护栏跳过 {len(skipped)} / 拦截 {len(blocked)}）")
    for b in bad:
        print(f"  [失败] {b.get('offer_id')}: {b.get('errors')}", file=sys.stderr)
    after = fetch_prices(st, [i["offer_id"] for i in allowed])
    changed = sum(1 for i in allowed
                  if str(((after.get(i["offer_id"]) or {}).get("price") or {}).get("price")) == i["price"])
    print(f"回读校验: {changed}/{len(allowed)} 个商品价格已是新值")
    # 只把真正 updated 的记入冷却历史，失败的不记（否则下次合法改价被误拦）
    ok_offers = {x.get("offer_id") for x in ok}
    save_price_writes(st, [i for i in allowed if i["offer_id"] in ok_offers])
    save_run(f"set-price-{st.store_name}-{args.type}",
             {"items": allowed, "skipped": [x[0] for x in skipped],
              "blocked": [{"item": x[0], "reason": x[2]} for x in blocked], "results": results})


def cmd_set_min_price(args):
    st = resolve_store(args.store)
    rows = collect_series_products(st, args.type, args.visibility)
    if args.offer_ids:
        wanted = set(args.offer_ids)
        rows = [r for r in rows if r["offer_id"] in wanted]
    rows = [r for r in rows if r["price"] is not None]
    ok_rows, blocked = [], []
    for r in rows:
        if float(r["price"]) < args.min_price:
            blocked.append((r, f"price={r['price']} < min_price={args.min_price}（Ozon 会拒）"))
        else:
            ok_rows.append(r)
    items = [_price_item(r, min_price=args.min_price,
                         currency=r.get("currency") or st.currency,
                         enable_min_price=not args.no_auto_flag)
             for r in ok_rows]
    print(f"计划设置促销限制价 min_price={args.min_price}（{st.currency}）共 {len(items)} 个商品：")
    for it, r in zip(items, ok_rows):
        print(f"  {it['offer_id']:<32} min_price {r['min_price']} -> {it['min_price']}  "
              f"(price={r['price']} 保持不变)")
    if blocked:
        print(f"\n被跳过 {len(blocked)} 个（价格低于目标限制价）：")
        for r, why in blocked:
            print(f"  [跳过] {r['offer_id']:<32} {why}")
    if not items:
        print("\n没有可提交的商品")
        return
    if not args.apply:
        print("\n这是方案预览。加 --apply 才会真正提交到 Ozon。")
        return
    results = submit_prices(st, items)
    ok = [x for x in results if x.get("updated")]
    bad = [x for x in results if not x.get("updated")]
    print(f"\n提交完成: updated={len(ok)} failed={len(bad)}")
    for b in bad:
        print(f"  [失败] {b.get('offer_id')}: {b.get('errors')}", file=sys.stderr)
    good, total = verify_min_price(st, [i["offer_id"] for i in items], args.min_price)
    print(f"回读校验: {good}/{total} 个商品 min_price == {args.min_price}")
    save_run(f"set-min-price-{st.store_name}-{args.type}", {"items": items, "results": results})


# ---------------------------------------------------------------- cli

def main():
    p = argparse.ArgumentParser(description="Ozon 改价 / 促销限制价 / 价格体检")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("resolve", help="解析店铺凭证并连 Ozon 校验")
    s.add_argument("store")
    s.set_defaults(func=cmd_resolve)

    s = sub.add_parser("series", help="系列名（俄/中）→ type_id")
    s.add_argument("store")
    s.add_argument("keyword")
    s.add_argument("--limit", type=int, default=30)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_series)

    s = sub.add_parser("list", help="列某系列商品")
    s.add_argument("store")
    s.add_argument("--type", type=int, required=True)
    s.add_argument("--visibility", default="ALL", choices=["ALL", "ARCHIVED", "INVISIBLE"])
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("low", help="找价格低于阈值的商品")
    s.add_argument("store")
    s.add_argument("--type", type=int, required=True)
    s.add_argument("--below", type=float, required=True)
    s.add_argument("--offer-ids", nargs="*", default=None,
                   help="定向体检：只查这些 SKU（跳过全量扫描）")
    s.add_argument("--visibility", default="ALL", choices=["ALL", "ARCHIVED", "INVISIBLE"])
    s.set_defaults(func=cmd_low)

    s = sub.add_parser("set-price", help="改价（默认仅预览）")
    s.add_argument("store")
    s.add_argument("--type", type=int, required=True)
    s.add_argument("--price", type=float, help="新售价（绝对值）")
    s.add_argument("--multiply", type=float, help="按现价乘系数改价，如 0.95")
    s.add_argument("--old-price", type=float, help="划线价（默认沿用现值）")
    s.add_argument("--clear-old-price", action="store_true", help="清空划线价（默认不动它）")
    s.add_argument("--offer-ids", nargs="*", default=None)
    s.add_argument("--visibility", default="ALL", choices=["ALL", "ARCHIVED", "INVISIBLE"])
    # 改价护栏参数
    s.add_argument("--max-old-ratio", type=float, default=MAX_OLD_RATIO,
                   help=f"划线价/售价上限，超过默认拦截（默认 {MAX_OLD_RATIO}，env OZON_MAX_OLD_RATIO）")
    s.add_argument("--cooldown-min", type=float, default=REPRICE_COOLDOWN_MIN,
                   help=f"同一 SKU 改价冷却分钟数（默认 {REPRICE_COOLDOWN_MIN}，env OZON_REPRICE_COOLDOWN_MIN；0=关）")
    s.add_argument("--allow-high-old", action="store_true", help="放行虚高划线价（默认拦截，用于真实原价确实是高倍的场景）")
    s.add_argument("--force-recent", action="store_true", help="忽略改价冷却强推（默认拦截）")
    s.add_argument("--no-idempotent", action="store_true", help="关闭幂等跳过（默认目标价=现价就不写）")
    s.add_argument("--apply", action="store_true", help="真正提交（默认只出方案）")
    s.set_defaults(func=cmd_set_price)

    s = sub.add_parser("set-min-price", help="改促销限制价（默认仅预览）")
    s.add_argument("store")
    s.add_argument("--type", type=int, required=True)
    s.add_argument("--min-price", type=float, required=True)
    s.add_argument("--offer-ids", nargs="*", default=None)
    s.add_argument("--visibility", default="ALL", choices=["ALL", "ARCHIVED", "INVISIBLE"])
    s.add_argument("--no-auto-flag", action="store_true",
                   help="不设 min_price_for_auto_actions_enabled")
    s.add_argument("--apply", action="store_true", help="真正提交（默认只出方案）")
    s.set_defaults(func=cmd_set_min_price)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
