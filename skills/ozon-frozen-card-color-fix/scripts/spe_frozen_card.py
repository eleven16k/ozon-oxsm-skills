#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SPE Ozon 冻结卡改色重提工具。

冻结卡 = Ozon 上 status_name="Не продаётся"（不出售）且 is_created=false（未创建）的商品卡。
这类卡改一下「商品颜色」属性（10096）再整卡重提（v3/product/import），Ozon 会重新走创建流程。

子命令：
  token                     查看当前凭证状态（不回显密钥）
  stores                    列出租户下的 Ozon 店铺
  frozen                    列出冻结卡（可按日期、货号前缀过滤）
  dict                      拉 Ozon「商品颜色」字典（attribute 10096 / dictionary 1494）
  attrs                     拉 v4 完整属性（含 10096/10097、重量尺寸）
  plan                      生成改色重提方案（只写文件，不提交）
  apply                     按方案分组提交 v3/product/import 并轮询任务
  verify                    核对提交后的状态与颜色

所有子命令都走 SPE 自己的 REST 接口（/api/v1/ozon/products/**），不直连 Ozon、不解密 Ozon Key。
凭证统一走 SPE_API_KEY（X-API-Key）或 SPE_TOKEN（Bearer）。
"""

import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict
from pathlib import Path

HOST = os.environ.get("SPE_HOST", "https://ozon.oxsm.gz.cn")
CACHE_DIR = Path(os.environ.get("SPE_CACHE", Path.home() / ".cache" / "spe-frozen-card"))
SKILL_DIR = Path(__file__).resolve().parent.parent
FAMILY_FILE = SKILL_DIR / "assets" / "color-families.json"

COLOR_ATTR_ID = 10096      # 「商品颜色」Цвет товара —— 字典属性，只能填字典 id
COLOR_NAME_ATTR_ID = 10097  # 「颜色名称」Название цвета —— 自由文本
COLOR_DICT_ID = 1494        # 10096 的字典 id
FROZEN_NAME = "Не продаётся"

CTX = ssl.create_default_context()


# ============================ 基础工具 ============================

def die(msg):
    print("错误: " + msg, file=sys.stderr)
    sys.exit(1)


def resolve_auth():
    """SPE 请求头。凭证优先级：SPE_API_KEY（X-API-Key，推荐）→ SPE_TOKEN（Bearer）。"""
    key = (os.environ.get("SPE_API_KEY") or "").strip()
    if key:
        return {"X-API-Key": key}
    tok = (os.environ.get("SPE_TOKEN") or os.environ.get("SPE_ADMIN_TOKEN") or "").strip()
    if tok:
        return {"Authorization": "Bearer " + tok}
    die("未配置凭证。服务密钥（推荐）：export SPE_API_KEY=sk_live_xxx；"
        "用户 JWT：export SPE_TOKEN=<JWT>")


def api(method, path, body=None, params=None, token=None, timeout=180, quiet=False):
    """调 SPE REST 接口。返回解析后的 JSON。quiet=True 时出错返回 None 而不退出。
    token 可以是 JWT 字符串，或完整认证头 dict（服务密钥走 X-API-Key）。"""
    url = HOST + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if isinstance(token, dict):
        headers.update(token)
    elif token:
        headers["Authorization"] = "Bearer " + token
    else:
        headers.update(resolve_auth())
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            raw = r.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        if quiet:
            return None
        die("HTTP %s %s -> %s" % (e.code, path, detail))
    except urllib.error.URLError as e:
        if quiet:
            return None
        die("请求失败 %s: %s" % (path, e.reason))


def cmd_token(args):
    auth = resolve_auth()
    if args.show:
        # 服务密钥等同密码，不回显完整值
        print("服务密钥已配置（X-API-Key，不回显完整值）" if "X-API-Key" in auth
              else auth["Authorization"].split(" ", 1)[-1])
    else:
        src = ("服务密钥 SPE_API_KEY（X-API-Key）" if "X-API-Key" in auth
               else "环境变量 SPE_TOKEN/SPE_ADMIN_TOKEN")
        print("凭证已就绪，来自 %s。要看完整值加 --show" % src)
    return 0


# ============================ 读取类子命令 ============================

def cmd_stores(args):
    data = api("GET", "/api/v1/integration/ozon/stores")
    rows = data if isinstance(data, list) else (data.get("stores") or data.get("items") or [])
    for s in rows:
        print("%s\t%s\tclient_id=%s\ttenant=%s" % (
            s.get("id"), s.get("storeName"), s.get("clientId"), s.get("tenantId")))
    return 0


def _page_items(store_id, params, max_pages=60):
    page = 1
    total = None
    while page <= max_pages:
        q = dict(params)
        q.update({"storeId": store_id, "page": page, "size": 100})
        data = api("GET", "/api/v1/ozon/products/page", params=q)
        items = data.get("items") or []
        total = data.get("total")
        for it in items:
            yield it
        if len(items) < 100:
            return
        page += 1


def cmd_frozen(args):
    """列出冻结卡：status_name=Не продаётся 且 is_created=false。"""
    params = {"statusFilter": "all"}
    if args.date:
        params["createdFrom"] = args.date
        params["createdTo"] = args.date
    if args.offer_prefix:
        params["offerPrefixes"] = args.offer_prefix
    out = []
    for it in _page_items(args.store, params):
        st = it.get("statuses") or {}
        if st.get("status_name") == FROZEN_NAME and st.get("is_created") is False:
            out.append(it)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    print("冻结卡 %d 张（storeId=%s%s）" % (
        len(out), args.store, " date=%s" % args.date if args.date else ""))
    for it in out:
        st = it.get("statuses") or {}
        print("  %-22s sku=%-12s %s" % (it.get("offer_id"), it.get("sku"),
                                        (it.get("name") or "")[:50]))
    return 0


def cmd_attrs(args):
    offers = _split_offers(args.offers)
    res = {}
    for i in range(0, len(offers), 200):
        chunk = offers[i:i + 200]
        for item in api("POST", "/api/v1/ozon/products/attributes",
                        {"offerIds": chunk}, params={"storeId": args.store}):
            res[item.get("offer_id")] = item
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    for oid, item in res.items():
        c96 = c97 = None
        for a in item.get("attributes") or []:
            if a.get("id") == COLOR_ATTR_ID:
                c96 = (a["values"][0].get("value"), a["values"][0].get("dictionary_value_id"))
            if a.get("id") == COLOR_NAME_ATTR_ID:
                c97 = a["values"][0].get("value")
        print("%-22s 10096=%s  10097=%s  weight=%s %sx%sx%s" % (
            oid, c96, c97, item.get("weight"), item.get("width"), item.get("height"), item.get("depth")))
    return 0


def cmd_dict(args):
    """拉 10096 颜色字典（需要租户下有一个已生成草稿的源货）。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / "color_dict.json"
    if cache.exists() and not args.refresh and not args.force:
        age = time.time() - cache.stat().st_mtime
        if age < 7 * 86400:
            print("用缓存 %s（%.1f 小时前）" % (cache, age / 3600))
            return 0
    src_id = _source_product_with_draft()
    vals = api("GET", "/api/v1/source-products/%s/draft/attributes/values" % src_id,
               params={"storeId": args.store, "attributeId": COLOR_ATTR_ID,
                       "dictionaryId": COLOR_DICT_ID})
    cache.write_text(json.dumps(vals, ensure_ascii=False, indent=1))
    print("拉到 %d 个颜色字典值 → %s（源货 %s）" % (len(vals), cache, src_id))
    return 0


def _source_product_with_draft():
    """找一个已生成草稿的源货 id（字典值接口要靠它的类目/类型）。"""
    data = api("GET", "/api/v1/source-products", params={"page": 1, "size": 50})
    items = data if isinstance(data, list) else (data.get("items") or data.get("content") or [])
    for it in items:
        sid = it.get("id")
        if not sid:
            continue
        try:
            d = api("GET", "/api/v1/source-products/%s/draft" % sid, quiet=True)
        except SystemExit:
            continue
        if d and d.get("categoryId"):
            return sid
    die("租户下没有已生成草稿的源货，拉不了颜色字典")


def load_dict():
    cache = CACHE_DIR / "color_dict.json"
    if not cache.exists():
        die("没有颜色字典缓存，先跑 `dict --store <店铺>`")
    return {v["id"]: v for v in json.loads(cache.read_text())}


def load_families():
    if not FAMILY_FILE.exists():
        die("缺少色系表: %s" % FAMILY_FILE)
    return json.loads(FAMILY_FILE.read_text())


def _split_offers(raw):
    if not raw:
        return []
    if os.path.exists(raw):
        text = Path(raw).read_text()
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return [x["offer_id"] if isinstance(x, dict) else x for x in data]
        except json.JSONDecodeError:
            pass
        return [x.strip() for x in text.replace("\n", ",").split(",") if x.strip()]
    return [x.strip() for x in raw.replace("\n", ",").split(",") if x.strip()]


# ============================ 颜色方案 ============================

def family_candidates(current_id, families):
    """当前色所在的色系 → 同色系候选（排除自身）。"""
    cands, seen = [], set()
    for fam, ids in families.items():
        if current_id in ids:
            for cid in ids:
                if cid != current_id and cid not in seen:
                    seen.add(cid)
                    cands.append(cid)
    return cands


VISION_PROMPT = (
    "分析这张电商商品图，只输出 JSON："
    '{"dominant":"主色俄语名","secondary":["次要颜色俄语名，最多2个"],'
    '"pattern":"纯色|条纹|印花|格纹|拼接|其他"}。'
    "颜色名用 Ozon 俄语色名（如 черный/белый/серый/розовый/сиреневый）。"
    "禁止臆造，看不清就填 null。")


def _parse_vision(text):
    """解析图片分析返回：JSON 数组 / JSON 对象 / 裸色名，都要能吃下。"""
    if not text:
        return []
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    t = t.strip()
    try:
        parsed = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("["), t.rfind("]")
        if i < 0 or j <= i:
            i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            # 模型没按格式输出：裸色名就当主色
            bare = t.strip().strip('"').strip()
            return [{"dominant": bare, "secondary": [], "pattern": None}] if bare else []
        try:
            parsed = json.loads(t[i:j + 1])
        except json.JSONDecodeError:
            return []
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        return [x for x in parsed if isinstance(x, dict)]
    return []


def vision_batch(image_urls, timeout=240):
    """一次调用识别多张图，返回与 image_urls 同序的结果列表。

    一次多图比一图一次稳：模型会按数组逐图输出 JSON。
    """
    out = []
    urls = [u for u in image_urls if u]
    for start in range(0, len(urls), 12):
        chunk = urls[start:start + 12]
        body = {"imageUrls": chunk, "customPrompt": VISION_PROMPT, "skipBilling": True}
        data = api("POST", "/api/v1/ai/image/analyze", body, timeout=timeout, quiet=True)
        parsed = _parse_vision(((data or {}).get("data") or ""))
        if len(parsed) < len(chunk):
            # 数量对不上就逐张补，宁可少认也不要错位
            for u in chunk[len(parsed):]:
                one = api("POST", "/api/v1/ai/image/analyze",
                          {"imageUrls": [u], "customPrompt": VISION_PROMPT, "skipBilling": True},
                          timeout=timeout, quiet=True)
                parsed += _parse_vision(((one or {}).get("data") or ""))
        out += parsed[:len(chunk)]
    return out


def vision_colors(image_url, timeout=180):
    """单图识别（薄封装）。"""
    res = vision_batch([image_url], timeout=timeout)
    return res[0] if res else None


def match_dict_by_name(name, dct):
    """俄语色名 → 字典 id（精确 → 去修饰词 → 前缀）。"""
    if not name:
        return None
    key = name.strip().lower()
    for cid, v in dct.items():
        if v["value"].lower() == key:
            return cid
    for cid, v in dct.items():
        if key in v["value"].lower() or v["value"].lower() in key:
            return cid
    return None


def build_plan(store_id, offers, families, dct, vision_mode="fallback"):
    """为每个冻结卡生成整卡重提 payload（只改颜色）。"""
    info, attrs = {}, {}
    for i in range(0, len(offers), 200):
        chunk = offers[i:i + 200]
        for item in api("POST", "/api/v1/ozon/products/info", chunk, params={"storeId": store_id}):
            info[item.get("offer_id")] = item
        for item in api("POST", "/api/v1/ozon/products/attributes",
                        {"offerIds": chunk}, params={"storeId": store_id}):
            attrs[item.get("offer_id")] = item
    missing = [o for o in offers if o not in info]
    if missing:
        die("这些货号在店铺里查不到: %s" % ", ".join(missing[:10]))

    # 分组：同款同色（标题 + 当前颜色）算一组，组内变体必须一起改，否则 Ozon 会拆卡
    groups = OrderedDict()
    for oid in offers:
        at = attrs.get(oid) or {}
        c96 = c97 = None
        for a in at.get("attributes") or []:
            if a.get("id") == COLOR_ATTR_ID and a.get("values"):
                c96 = a["values"][0]
            if a.get("id") == COLOR_NAME_ATTR_ID and a.get("values"):
                c97 = a["values"][0].get("value")
        key = ((info[oid].get("name") or "").strip(), (c96 or {}).get("dictionary_value_id"))
        groups.setdefault(key, []).append((oid, c96, c97))

    used, plan, notes = set(), [], []

    # 第一轮：先给能走同色系的组挑颜色
    pending = []          # 需要看主图的组：(name, cur_id, members)
    picks = {}            # group key → (new_id, mode, extra_name)
    for gkey, members in groups.items():
        name, cur_id = gkey
        cur_id = cur_id or 0
        cands = family_candidates(cur_id, families)
        free = [c for c in cands if c not in used]
        if free:
            picks[gkey] = (free[0], "family", None)
            used.add(free[0])
        elif vision_mode in ("fallback", "always"):
            pending.append(gkey)
        else:
            notes.append("组「%s…」无同色系候选（当前 %s）" % (name[:30], members[0][1]))

    # 第二轮：同色系用尽 → 批量看主图
    if pending:
        need = OrderedDict()
        for gkey in pending:
            name, cur_id = gkey
            img = _primary_image(info[groups[gkey][0][0]])
            if img:
                need[gkey] = img
        dets = vision_batch(list(need.values())) if need else []
        det_by_url = dict(zip(need.values(), dets))
        for gkey in pending:
            name, cur_id = gkey
            cur_id = cur_id or 0
            det = det_by_url.get(need.get(gkey)) or {}
            dom = (det.get("dominant") or "").strip()
            secs = [s for s in (det.get("secondary") or []) if s]
            dom_id = match_dict_by_name(dom, dct) if dom else None
            if dom_id and dom_id != cur_id:
                picks[gkey] = (dom_id, "vision-dominant", ", ".join([dom] + secs) if secs else dom)
                used.add(dom_id)
            elif dom:
                picks[gkey] = (cur_id, "vision-keep-10096", ", ".join([dom] + secs) if secs else dom)
            else:
                notes.append("组「%s…」无候选且主图分析失败，需人工指定颜色" % name[:30])

    for gkey, members in groups.items():
        name, cur_id = gkey
        cur_id = cur_id or 0
        cur_val = (members[0][1] or {}).get("value")
        if gkey not in picks:
            continue
        new_id, mode, extra_name = picks[gkey]

        used.add(new_id)
        for oid, c96, c97 in members:
            at = attrs.get(oid) or {}
            it = info[oid]
            out_attrs = []
            for a in at.get("attributes") or []:
                a = json.loads(json.dumps(a))
                if a.get("id") == COLOR_ATTR_ID and a.get("values"):
                    a["values"] = [{"value": dct[new_id]["value"], "dictionary_value_id": new_id}]
                if a.get("id") == COLOR_NAME_ATTR_ID and extra_name and a.get("values"):
                    a["values"] = [{"value": extra_name, "dictionary_value_id": 0}]
                out_attrs.append(a)
            images = it.get("images") or []
            primary = _primary_image(it)
            if not images and primary:
                images = [primary]
            item = OrderedDict()
            item["name"] = it.get("name")
            item["offer_id"] = oid
            item["category_id"] = at.get("description_category_id")
            item["description_category_id"] = at.get("description_category_id")
            item["type_id"] = at.get("type_id")
            item["price"] = it.get("price")
            item["old_price"] = it.get("old_price")
            item["currency_code"] = it.get("currency_code") or "CNY"
            if at.get("weight"):
                item["weight"] = int(at["weight"])
                item["weight_unit"] = at.get("weight_unit") or "g"
            if at.get("width"):
                item["dimension_unit"] = at.get("dimension_unit") or "mm"
                item["width"] = int(at["width"])
                item["height"] = int(at["height"])
                item["depth"] = int(at["depth"])
            bc = it.get("barcodes") or []
            if bc:
                item["barcode"] = bc[0]
            if images:
                item["images"] = images
            if primary:
                item["primary_image"] = primary
            item["attributes"] = out_attrs
            plan.append({"offer_id": oid, "group": name[:60],
                         "group_key": "%s#%s" % (name[:40], cur_id),
                         "old_color": cur_val, "old_id": cur_id,
                         "new_color": dct[new_id]["value"], "new_zh": dct[new_id].get("valueZh"),
                         "new_id": new_id, "mode": mode,
                         "new_color_name": extra_name, "item": item})
    return plan, notes


def _primary_image(it):
    pi = it.get("primary_image")
    if isinstance(pi, list):
        return pi[0] if pi else None
    return pi


def cmd_plan(args):
    offers = _split_offers(args.offers)
    if not offers:
        die("没给货号。用 --offers <货号|文件>，或先跑 frozen 拿列表")
    families = load_families()
    dct = load_dict()
    plan, notes = build_plan(args.store, offers, families, dct, args.vision)
    out = {"store_id": args.store, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "items": plan, "notes": notes}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print("方案已写 %s（%d 个商品，%d 个组）" % (args.out, len(plan), len({p['group_key'] for p in plan})))
    print("%-22s %-16s → %-16s %s" % ("货号", "原色", "新色", "方式"))
    seen = set()
    for p in plan:
        if p["group_key"] in seen:
            continue
        seen.add(p["group_key"])
        extra = ("  颜色名称=%s" % p["new_color_name"]) if p.get("new_color_name") else ""
        print("%-22s %-16s → %-16s %s%s" % (p["offer_id"], p["old_color"], p["new_color"], p["mode"], extra))
    for n in notes:
        print("注意: " + n)
    return 0


# ============================ 提交 ============================

def cmd_apply(args):
    data = json.loads(Path(args.plan).read_text())
    items = data["items"]
    store_id = data.get("store_id") or args.store
    by_group = OrderedDict()
    for p in items:
        by_group.setdefault(p.get("group_key") or p["group"], []).append(p["item"])
    batches, cur = [], []
    for group, gitems in by_group.items():
        if len(cur) + len(gitems) > args.batch:
            batches.append(cur)
            cur = []
        cur += gitems
    if cur:
        batches.append(cur)
    if args.pilot:
        batches = batches[:1]
        batches[0] = [it for it in batches[0] if it["offer_id"] == args.pilot] or batches[0][:1]
        print("试点模式：只提交 %s" % [i["offer_id"] for i in batches[0]])
    print("共 %d 个商品，分 %d 批提交（组不拆散）" % (len(items), len(batches)))
    if args.dry_run:
        for bi, batch in enumerate(batches, 1):
            print("  批次 %d: %s" % (bi, ", ".join(i["offer_id"] for i in batch)))
        print("干跑结束，没有提交任何东西")
        return 0
    all_results = []
    for bi, batch in enumerate(batches, 1):
        resp = api("POST", "/api/v1/ozon/products/import", batch, params={"storeId": store_id})
        task_id = resp.get("task_id")
        print("批次 %d/%d：%d 个商品 → 任务 %s" % (bi, len(batches), len(batch), task_id), flush=True)
        results = []
        for _ in range(45):
            time.sleep(4)
            st = api("GET", "/api/v1/ozon/products/import/%s" % task_id, params={"storeId": store_id})
            results = st.get("items") or []
            if results:
                break
        ok = [r for r in results if r.get("status") == "imported"]
        bad = [r for r in results if r.get("status") != "imported"]
        print("  任务 %s：成功 %d，失败 %d" % (task_id, len(ok), len(bad)))
        for r in bad:
            errs = [e.get("message") or e.get("level") for e in (r.get("errors") or [])]
            print("    失败 %s: status=%s %s" % (r.get("offer_id"), r.get("status"), errs))
        all_results += results
        if args.pilot:
            print("试点结束，核对后再跑完整批次")
            break
    Path(CACHE_DIR / "last_apply_results.json").write_text(
        json.dumps(all_results, ensure_ascii=False, indent=1))
    print("结果存 %s" % (CACHE_DIR / "last_apply_results.json"))
    return 0


def cmd_stock(args):
    """按仓设置库存（Ozon /v2/products/stocks，set 语义不是累加）。"""
    offers = _split_offers(args.offers)
    if not offers:
        die("没给货号")
    warehouses = api("GET", "/api/v1/ozon/products/warehouses", params={"storeId": args.store})
    wh_id = None
    if args.warehouse:
        for w in warehouses or []:
            cand = {str(w.get("warehouse_id")), str(w.get("warehouseId")), str(w.get("id")),
                    str(w.get("name"))}
            if str(args.warehouse) in cand:
                wh_id = w.get("warehouse_id") or w.get("warehouseId") or w.get("id")
                print("仓库: %s (%s)" % (w.get("name"), wh_id))
                break
        if wh_id is None:
            die("店铺 %s 下没有仓库 '%s'。可选：%s" % (
                args.store, args.warehouse,
                ", ".join("%s=%s" % (w.get("name"), w.get("warehouse_id"))
                          for w in (warehouses or []))))
    else:
        die("要指定仓库（--warehouse 名字或 id）")

    def put(items):
        return api("PUT", "/api/v1/ozon/products/stocks", items, params={"storeId": args.store}, timeout=300)

    def stock_of(offers):
        out = {}
        for i in range(0, len(offers), 200):
            chunk = offers[i:i + 200]
            for item in api("POST", "/api/v1/ozon/products/info", chunk, params={"storeId": args.store}):
                out[item.get("offer_id")] = item
        return out

    todo = list(offers)
    for attempt in range(1, 5):
        if not todo:
            break
        failed = []
        for start in range(0, len(todo), args.batch):
            chunk = todo[start:start + args.batch]
            res = put([{"offer_id": o, "stock": args.quantity, "warehouse_id": wh_id} for o in chunk])
            rl = res.get("result") or []
            ok = [x for x in rl if x.get("updated")]
            bad = [x for x in rl if not x.get("updated")]
            print("  提交 %d → 成功 %d，未更新 %d" % (len(chunk), len(ok), len(bad)), flush=True)
            for b in bad[:6]:
                print("     未更新: %s %s" % (b.get("offer_id"),
                      json.dumps(b.get("errors"), ensure_ascii=False)[:150]), flush=True)
            failed += [b.get("offer_id") for b in bad]
            time.sleep(3)
        # Ozon 侧生效有延迟，等一会儿再读一次实际库存，别用提交结果当准
        time.sleep(75)
        info = stock_of(offers)
        todo = []
        for o in offers:
            it = info.get(o) or {}
            present = sum(s.get("present", 0) for s in ((it.get("stocks") or {}).get("stocks") or []))
            if present != args.quantity:
                todo.append(o)
        print("第 %d 轮后库存不等于 %d 的: %d" % (attempt, args.quantity, len(todo)), flush=True)
    print("\n最终库存分布:", _stock_dist(stock_of(offers)), flush=True)
    return 0


def _stock_dist(info):
    dist = {}
    for it in info.values():
        present = sum(s.get("present", 0) for s in ((it.get("stocks") or {}).get("stocks") or []))
        dist[present] = dist.get(present, 0) + 1
    return dist


def cmd_verify(args):
    offers = _split_offers(args.offers)
    if not offers:
        die("没给货号")
    info = {}
    for i in range(0, len(offers), 200):
        chunk = offers[i:i + 200]
        for item in api("POST", "/api/v1/ozon/products/info", chunk, params={"storeId": args.store}):
            info[item.get("offer_id")] = item
    attrs = {}
    for i in range(0, len(offers), 200):
        chunk = offers[i:i + 200]
        for item in api("POST", "/api/v1/ozon/products/attributes",
                        {"offerIds": chunk}, params={"storeId": args.store}):
            attrs[item.get("offer_id")] = item
    stat = defaultdict(int)
    for oid in offers:
        it = info.get(oid) or {}
        st = it.get("statuses") or {}
        c96 = None
        for a in (attrs.get(oid) or {}).get("attributes") or []:
            if a.get("id") == COLOR_ATTR_ID and a.get("values"):
                c96 = a["values"][0]
        stat[(st.get("status_name"), st.get("is_created"))] += 1
        print("%-22s %-16s is_created=%-5s sku=%-12s 10096=%s" % (
            oid, st.get("status_name"), st.get("is_created"), it.get("sku"),
            (c96 or {}).get("value")))
    print("\n状态分布: %s" % dict(stat))
    return 0


# ============================ CLI ============================

def main():
    ap = argparse.ArgumentParser(description="SPE Ozon 冻结卡改色重提")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("token", help="打印/缓存 admin JWT")
    p.add_argument("--force", action="store_true", help="强制重新签发")
    p.set_defaults(func=cmd_token)

    p = sub.add_parser("stores", help="列出店铺")
    p.set_defaults(func=cmd_stores)

    p = sub.add_parser("frozen", help="列出冻结卡")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--date", help="按 Ozon 创建日期过滤，如 2026-11-27")
    p.add_argument("--offer-prefix", help="按货号前缀过滤")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_frozen)

    p = sub.add_parser("dict", help="拉颜色字典")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_dict)

    p = sub.add_parser("attrs", help="拉 v4 属性")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--offers", required=True, help="货号，逗号分隔或文件路径")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_attrs)

    p = sub.add_parser("plan", help="生成改色方案")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--offers", required=True, help="货号，逗号分隔或文件路径")
    p.add_argument("--out", default="plan.json")
    p.add_argument("--vision", choices=["none", "fallback", "always"], default="fallback",
                   help="没有同色系候选时是否用主图分析（默认 fallback）")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", help="提交方案")
    p.add_argument("--plan", required=True)
    p.add_argument("--store", type=int)
    p.add_argument("--batch", type=int, default=15, help="每批商品数（组不拆散）")
    p.add_argument("--pilot", help="只提交这一个货号做试点")
    p.add_argument("--dry-run", action="store_true", help="只打印分批结果，不提交")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("stock", help="按仓设置库存")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--offers", required=True, help="货号，逗号分隔或文件路径")
    p.add_argument("--warehouse", required=True, help="仓库名或 id（名字可含中文）")
    p.add_argument("--quantity", type=int, default=100)
    p.add_argument("--batch", type=int, default=40)
    p.set_defaults(func=cmd_stock)

    p = sub.add_parser("verify", help="核对状态与颜色")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--offers", required=True)
    p.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
