#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SPE Ozon「已出单链接裂变」工具。

把店铺里出过单的链接（商品卡，含全部尺码变体）各复制出一条新链接：
新货号、新合卡号、同色系不同颜色、售价乘系数、（可选）划线价乘系数，建卡后按仓补库存。

子命令（按顺序用）：
  token      查看当前凭证状态（不回显密钥）
  stores     列出租户下的店铺
  orders     列出已出单的货号（默认排除取消单）
  links      把出单货号归并成「链接」，列出每条链接的尺码变体
  plan       生成裂变方案（只写文件，不提交）；含字典值预检
  apply      按链接提交 v3/product/import（每条链接一个任务）
  receipt    读导入任务回执，按属性汇总告警
  fix        按回执告警修正失效字典值并重提
  stock      给新 SKU 按仓设库存
  verify     核对新链接（状态/价格/颜色/库存/合卡结构）与原链接未被改动

全部走 SPE 自己的 REST 接口，不直连 Ozon、不解密 Ozon Key。
凭证统一走 SPE_API_KEY（X-API-Key）或 SPE_TOKEN（Bearer）。
"""

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, OrderedDict, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

HOST = os.environ.get("SPE_HOST", "https://ozon.oxsm.gz.cn")
CACHE_DIR = Path(os.environ.get("SPE_CACHE", Path.home() / ".cache" / "spe-listing-fission"))
BASE = "/api/v1/ozon/products"

COLOR_ATTR = 10096          # 商品颜色（字典属性，变体轴）
COLOR_NAME_ATTR = 10097     # 颜色名称（自由文本，变体轴）
MERGE_ATTR = 8292           # 合并至一张卡片
SELLER_CODE_ATTR = 9024     # 卖家代码（全店唯一）
SIZE_ATTRS = {4295, 9533, 4508, 4296, 4506, 4497}   # 尺码/身高/随码变化 的重量
PER_SKU_FIELDS = {"offer_id", "price", "old_price", "currency_code", "weight",
                  "width", "height", "depth", "weight_unit", "dimension_unit"}
def _dict_capped(n):
    """字典值列表是否被截断。接口上限 2000；实测完整的字典都是非整数条数（576/615/651…），
    被截断的会是 500 的整数倍（品牌字典正好 2000）。被截断的不能拿来判「取值失效」。"""
    return n >= 500 and n % 500 == 0

# 色系 → 同色系候选（Ozon 颜色字典 id，运行时会校验存在性）
FAMILIES = OrderedDict([
    ("黑色系", [972075512, 970671251, 972075516, 972075525, 972075534, 972075560,
                972075570, 972075518, 61574, 61607]),
    ("灰色系", [972075517, 972075518, 972075540, 972075593, 61600, 61594,
                61576, 972075570, 61607, 972075691, 972075574, 61577]),
    ("白色系", [61597, 972075511, 972075526, 972075542, 972075543, 972075547,
                972075551, 61571, 972075624]),
    ("米色系", [61573, 61593, 972075521, 61604, 972075533, 258411648, 972075548,
                972075715, 972075522, 972075524]),
    ("棕咖系", [61575, 61591, 61598, 972075530, 972075531, 61606, 972075644,
                972075610, 972075565, 972075587, 972075650]),
    ("卡其系", [258411654, 972075618, 61605, 972075524]),
    ("粉红系", [61596, 61611, 972075514, 972075520, 972075536, 972075538, 972075541,
                972075552, 972075553, 972075557, 972075559, 972075563, 61580]),
    ("紫色系", [61588, 971039569, 972075535, 972075562, 972075585, 972075677,
                972075803, 61586]),
    ("蓝色系", [61584, 61592, 971001201, 972075519, 972075528, 972075561, 972075567,
                258411643, 972075555, 61581, 972075532]),
    ("红色系", [61590, 970832145, 972075571, 972075578, 61601, 972075641, 61579]),
    ("绿色系", [61602, 61589, 258411659, 972075515, 972075527, 972075529, 972075564, 61583]),
    ("黄色系", [970673967, 972075558, 972075573, 258411664, 61578]),
    ("橙色系", [972075580, 972075687, 972075659, 61585]),
])
# 关键词 → 色系。顺序有意义：先判黑再判灰（「черный меланж」属黑），先判棕再判粉（「кофейная роза」属棕咖）
FAMILY_KEYWORDS = [
    ("黑色系", ["черн", "уголь", "ворон", "black"]),
    ("灰色系", ["сер", "графит", "антрацит", "гранит", "стал", "серебр", "меланж", "grey", "gray"]),
    ("白色系", ["бел", "молочн", "айвори", "крем", "сливочн", "жемчуж", "white"]),
    ("米色系", ["беж", "персик", "абрикос", "песочн", "ваниль", "телесн", "beige"]),
    ("棕咖系", ["коричн", "кофе", "кофейн", "капучино", "мокко", "шоколад", "какао", "brown", "coffee"]),
    ("卡其系", ["хаки", "олив", "khaki", "olive"]),
    ("粉红系", ["розов", "роза", "фукси", "пудр", "малин", "пыльн", "pink"]),
    ("紫色系", ["фиолет", "сирен", "лилов", "лаванд", "аметист", "пурпур", "purple", "violet", "lilac"]),
    ("蓝色系", ["син", "голуб", "лазур", "индиго", "василёк", "васильк", "бирюз", "blue"]),
    ("红色系", ["красн", "бордо", "винн", "коралл", "вишн", "red", "burgundy"]),
    ("绿色系", ["зелен", "мятн", "мятный", "изумруд", "елов", "green"]),
    ("黄色系", ["желт", "горчич", "лимон", "золот", "yellow", "gold"]),
    ("橙色系", ["оранж", "orange"]),
]

CTX = ssl.create_default_context()


# ============================ 基础 ============================

def die(msg):
    print("错误: " + msg, file=sys.stderr)
    sys.exit(1)


def resolve_auth():
    """SPE 请求头。凭证优先级：

       1. SPE_API_KEY —— 服务密钥（推荐）：租户级、可撤销、可限能力域，走 X-API-Key。
       2. SPE_TOKEN   —— 用户自己的登录 JWT（Authorization: Bearer）。
       3. SPE_ADMIN_TOKEN —— 兼容旧口径的 admin JWT（Authorization: Bearer）。
    """
    key = (os.environ.get("SPE_API_KEY") or "").strip()
    if key:
        return {"X-API-Key": key}
    tok = (os.environ.get("SPE_TOKEN") or os.environ.get("SPE_ADMIN_TOKEN") or "").strip()
    if tok:
        return {"Authorization": "Bearer " + tok}
    die("未配置凭证。服务密钥（推荐）：export SPE_API_KEY=sk_live_xxx；"
        "用户 JWT：export SPE_TOKEN=<JWT>")


def api(method, path, body=None, params=None, timeout=180, quiet=False):
    url = HOST + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    headers.update(resolve_auth())
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            raw = r.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        if quiet:
            return None
        die("HTTP %s %s -> %s" % (e.code, path, e.read().decode("utf-8", "replace")[:400]))
    except urllib.error.URLError as e:
        if quiet:
            return None
        die("请求失败 %s: %s" % (path, e.reason))


def cmd_token(args):
    auth = resolve_auth()
    if args.show:
        # 服务密钥不回显完整值（等同密码），JWT 才打印
        if "X-API-Key" in auth:
            print("服务密钥已配置（X-API-Key，不回显完整值）")
        else:
            print(auth["Authorization"].split(" ", 1)[-1])
    else:
        src = ("服务密钥 SPE_API_KEY（X-API-Key）" if "X-API-Key" in auth
               else "环境变量 SPE_TOKEN/SPE_ADMIN_TOKEN")
        print("凭证已就绪，来自 %s。要看完整值加 --show" % src)
    return 0


def cmd_warehouses(args):
    for w in api("GET", BASE + "/warehouses", params={"storeId": args.store}) or []:
        print("%s\t%s\t%s" % (w.get("warehouse_id"), w.get("name"),
                                "rFBS" if w.get("is_rfbs") else "FBS"))
    return 0


def cmd_stores(args):
    data = api("GET", "/api/v1/integration/ozon/stores")
    rows = data if isinstance(data, list) else (data.get("stores") or data.get("items") or [])
    for s in rows:
        print("%s\t%s\tclient_id=%s" % (s.get("id"), s.get("storeName"), s.get("clientId")))
    return 0


# ============================ 读商品 ============================

def fetch_info(store, offers):
    out = {}
    for i in range(0, len(offers), 100):
        for it in api("POST", BASE + "/info", offers[i:i + 100], params={"storeId": store}) or []:
            out[it.get("offer_id")] = it
    return out


def fetch_attrs(store, offers):
    """v4 属性一次最多 ~100 个，超了会返回空——按 40 分批。"""
    out = {}
    for i in range(0, len(offers), 40):
        for a in api("POST", BASE + "/attributes", {"offerIds": offers[i:i + 40]},
                     params={"storeId": store}) or []:
            out[a.get("offer_id")] = a
    return out


def primary_of(info):
    pi = info.get("primary_image")
    if isinstance(pi, list):
        return pi[0] if pi else None
    return pi


def attr_values(attrs, aid):
    for x in (attrs or {}).get("attributes") or []:
        if x.get("id") == aid:
            return tuple(v.get("value") for v in (x.get("values") or []))
    return None


def stock_of(info):
    return sum(s.get("present", 0) for s in ((info.get("stocks") or {}).get("stocks") or []))


def page_items(store, params, max_pages=60):
    page = 1
    while page <= max_pages:
        q = dict(params)
        q.update({"storeId": store, "page": page, "size": 100})
        data = api("GET", BASE + "/page", params=q)
        items = data.get("items") or []
        for it in items:
            yield it
        if len(items) < 100:
            return
        page += 1


# ============================ orders ============================

def cmd_orders(args):
    offers = ordered_offers(args.store, args.days, args.include_cancelled)
    if getattr(args, "out", None):
        Path(args.out).write_text(json.dumps(list(offers.values()), ensure_ascii=False, indent=1))
    if args.json:
        print(json.dumps(list(offers.values()), ensure_ascii=False, indent=1))
        return 0
    rows = list(offers.items())
    if getattr(args, "out", None):
        print("已写 %s" % args.out)
    print("已出单货号 %d 个（订单 %d 单%s）" % (
        len(rows), sum(r["orders"] for _, r in rows),
        "" if args.include_cancelled else "，已排除取消单"))
    for o, r in sorted(rows, key=lambda x: (-x[1]["orders"], x[0])):
        print("  %-40s %d 单 / %d 件  最近 %s  %s" % (
            o, r["orders"], r["qty"], r["last"], (r["name"] or "")[:40]))
    return 0


def ordered_offers(store, days=None, include_cancelled=False):
    """从 SPE 订单表（经接口）聚合出单货号。默认排除 cancelled。"""
    out = OrderedDict()
    page = 0
    while True:
        params = {"storeId": store, "page": page, "size": 100}
        if days:
            end = time.strftime("%Y-%m-%d")
            start = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
            params.update({"startDate": start, "endDate": end})
        data = api("GET", "/api/v1/orders", params=params)
        content = data.get("content") or []
        for o in content:
            if o.get("status") == "cancelled" and not include_cancelled:
                continue
            for it in o.get("items") or []:
                oid = it.get("offerId")
                if not oid:
                    continue
                r = out.setdefault(oid, {"offer_id": oid, "orders": 0, "qty": 0, "name": None, "last": None})
                r["orders"] += 1
                r["qty"] += int(it.get("quantity") or 1)
                r["name"] = r["name"] or it.get("productName")
                d = (o.get("createdAt") or "")[:10]
                if d > (r["last"] or ""):
                    r["last"] = d
        if len(content) < 100:
            break
        page += 1
    return out


# ============================ links ============================

def cmd_links(args):
    if args.orders:
        data = json.loads(Path(args.orders).read_text())
        rows = data if isinstance(data, list) else (data.get("items") or list(data.values()))
        ordered = {r["offer_id"]: r for r in rows}
    else:
        ordered = ordered_offers(args.store, args.days, args.include_cancelled)
    if not ordered:
        die("没有出过单的货号")
    ordered = OrderedDict(sorted(ordered.items(), key=lambda x: (-x[1]["orders"], x[0])))
    links, used_colors = build_links(args.store, ordered)

    Path(args.out).write_text(json.dumps({"store_id": args.store, "links": links,
                                          "used_colors": used_colors}, ensure_ascii=False, indent=1))
    print("出单货号 %d 个 → 归并成 %d 条链接  （已写 %s）" % (len(ordered), len(links), args.out))
    for lk in links:
        print("\nL%d  %s" % (lk["n"], short_title(lk["title"])))
        extra = "" if lk["copies"] <= 1 else "  ← 同款（同标题同主图）已有 %d 条链接在售，这条已裂变过 %d 次" % (
            lk["copies"], lk["copies"] - 1)
        print("     商品颜色=%s | 颜色名称=%s | 出单 %d 单 / %d 件 | 在售尺码 %d 个%s" % (
            lk["color"], lk["color_name"], lk["orders"], lk["qty"], len(lk["variants"]), extra))
        prices = sorted({(v["price"], v["old_price"]) for v in lk["variants"]})
        print("     现价/划线价 %s %s" % (prices, lk["variants"][0]["currency"]))
        print("     " + "  ".join("%s%s" % ("★" if v["ordered"] else "", "/".join(v["size"] or ["-"]))
                                 for v in lk["variants"]) + "   （★=出过单的码）")
    return 0


def short_title(title, head=50, tail=30):
    """标题掐头留尾：同款不同尺码段的标题只在末尾不同（…размер 120-180RU / 44-56RU）。"""
    t = title or ""
    return t if len(t) <= head + tail + 1 else t[:head] + "…" + t[-tail:]


def build_links(store, ordered):
    info = fetch_info(store, list(ordered))
    missing = [o for o in ordered if o not in info]
    if missing:
        print("注意: 这些货号在店铺里查不到（已下架/归档/货号变了）: %s" % missing[:10])
    titles = OrderedDict()
    for o, i in info.items():
        titles.setdefault(i.get("name"), []).append(o)
    cands, seen = [], set()
    for title in titles:
        if not title:
            continue
        for it in page_items(store, {"statusFilter": "all", "title": title}):
            # title 过滤是左匹配，这里再按完整标题精确筛一遍
            if it.get("offer_id") in seen or it.get("name") != title:
                continue
            seen.add(it.get("offer_id"))
            cands.append(it["offer_id"])
    cinfo = fetch_info(store, cands)
    cattrs = fetch_attrs(store, cands)
    groups = OrderedDict()
    for o in cands:
        i, a = cinfo.get(o) or {}, cattrs.get(o) or {}
        key = (i.get("name"), attr_values(a, COLOR_ATTR), attr_values(a, COLOR_NAME_ATTR), primary_of(i))
        groups.setdefault(key, []).append(o)
    used_colors = defaultdict(set)
    for key in groups:
        used_colors[key[0]].add(tuple(key[1] or ()))
    # 「这条裂变过没有」看全部在售商品里同标题且同主图的链接数——泛标题（如「Пижама」）
    # 下几十款不同睡衣共用一个标题，光数标题下的颜色组合会误报
    copies_by_product = Counter((key[0], key[3]) for key in groups)
    links = []
    for key, members in groups.items():
        hit = [m for m in members if m in ordered]
        if not hit:
            continue
        variants = []
        for m in members:
            i, a = cinfo.get(m) or {}, cattrs.get(m) or {}
            variants.append({"offer": m, "size": list(attr_values(a, 4295) or ()),
                             "price": i.get("price"), "old_price": i.get("old_price"),
                             "currency": i.get("currency_code"),
                             "stock": stock_of(i), "status": (i.get("statuses") or {}).get("status_name"),
                             "ordered": m in ordered})
        links.append({
            "title": key[0], "color": list(key[1] or ()), "color_name": list(key[2] or ()),
            "primary": key[3], "variants": variants,
            "orders": sum(ordered[m]["orders"] for m in hit),
            "qty": sum(ordered[m]["qty"] for m in hit),
            "copies": copies_by_product[(key[0], key[3])],
        })
    links.sort(key=lambda l: (-l["orders"], -len(l["variants"]), l["title"] or ""))
    for n, lk in enumerate(links, 1):
        lk["n"] = n
    return links, {t: [list(c) for c in sorted(v, key=lambda x: [str(i) for i in x])]
                   for t, v in used_colors.items()}


# ============================ 颜色 ============================

def color_dict(store):
    """Ozon 颜色字典，缓存一天。

    language 必须用 DEFAULT：默认的 ZH_HANS 返回中文色名，发给 Ozon 会被判「取值不在列表里」，
    而且拿中文名去和线上已有的俄文色名比对「是否用过」永远比不中。
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / ("color_dict_%s.json" % store)
    if cache.exists() and time.time() - cache.stat().st_mtime < 86400:
        return {v["id"]: v for v in json.loads(cache.read_text())}
    vals = api("GET", "%s/categories/200000933/attributes/%d/values" % (BASE, COLOR_ATTR),
               params={"storeId": store, "typeId": 93176, "language": "DEFAULT"}) or []
    out = {v["id"]: v for v in vals}
    if not out:
        die("拉不到颜色字典")
    cache.write_text(json.dumps(list(out.values()), ensure_ascii=False))
    return out


def family_of(color_name):
    name = (color_name or "").lower()
    for fam, keys in FAMILY_KEYWORDS:
        if any(k in name for k in keys):
            return fam
    return None


def pick_new_color(old, used, dct):
    """原颜色组合 → 新组合：把主色（第一个）换成同色系里没用过的值，其余颜色保留。

    used: 该标题下已经出现过的 10096 组合（含本次已选的），用来避免和现有链接撞色。
    """
    if not old:
        return None, None, "原链接没有商品颜色，需人工指定"
    fam = family_of(old[0])
    if not fam:
        return None, None, "认不出色系「%s」，需人工指定颜色" % old[0]
    main_used = {t[0] for t in used if t}
    loose = None
    for cand in FAMILIES[fam]:
        if cand not in dct:
            continue
        new = [dct[cand]["value"]] + list(old[1:])
        if tuple(new) == tuple(old) or tuple(new) in used:
            continue
        if dct[cand]["value"] not in main_used:
            return [cand], new, None
        if loose is None:
            loose = ([cand], new)
    if loose:
        # 整组颜色没被用过，但主色已被同标题下另一条链接占用（只差次要色值）——撞色风险高
        return loose[0], loose[1], "注意：新主色「%s」已被同标题下另一条链接占用，只差次要色值，有被判重复的风险" % loose[1][0]
    return None, None, "色系「%s」的候选都已用过，需人工指定颜色" % old[0]


# ============================ 字典值预检 ============================

class DictGuard:
    """提交前把每个字典属性的取值跟 Ozon 当前字典对一遍。

    旧链接上常带着 Ozon 早年允许、后来下架的值（实测：用途 9168 的 «для дома»、
    模型特点 23078 的 «с подогревом»），照搬过去 Ozon 会告警并丢弃。

    怎么判断一个属性是字典属性：看取值里带不带 dictionary_value_id。属性定义接口的
    dictionary 字段恒为 null，不能用它。is_enabled 只有明确为 false 才算失效（接口常给 null）。
    """

    def __init__(self, store):
        self.store = store
        self.defs = {}
        self.values = {}
        self.skipped = set()

    def definitions(self, cat, typ):
        key = (cat, typ)
        if key not in self.defs:
            rows = api("GET", "%s/categories/%s/attributes" % (BASE, cat),
                       params={"storeId": self.store, "typeId": typ}, quiet=True) or []
            self.defs[key] = {r["id"]: r for r in rows}
        return self.defs[key]

    def valid_ids(self, cat, typ, aid):
        """返回合法字典 id 集合；取不全时返回 None（不校验）。"""
        key = (cat, typ, aid)
        if key in self.values:
            return self.values[key]
        vals = api("GET", "%s/categories/%s/attributes/%s/values" % (BASE, cat, aid),
                   params={"storeId": self.store, "typeId": typ, "language": "DEFAULT"},
                   quiet=True) or []
        if not vals or _dict_capped(len(vals)):
            self.skipped.add(aid)
            out = None
        else:
            out = {v["id"] for v in vals if v.get("is_enabled") is not False}
        self.values[key] = out
        return out

    def is_dict_attr(self, a):
        return any((v.get("dictionary_value_id") or 0) for v in a.get("values") or [])

    def sanitize(self, item, cat, typ, changes):
        defs = self.definitions(cat, typ)
        kept = []
        for a in item["attributes"]:
            if not self.is_dict_attr(a):
                kept.append(a)
                continue
            valid = self.valid_ids(cat, typ, a["id"])
            if valid is None:
                kept.append(a)
                continue
            keep = [v for v in a["values"] if v.get("dictionary_value_id") in valid]
            if len(keep) == len(a["values"]):
                kept.append(a)
                continue
            before = [v.get("value") for v in a["values"]]
            after = [v.get("value") for v in keep]
            if keep:
                kept.append(dict(a, values=keep))
                changes.append((item["offer_id"], a["id"], "%s → %s" % (before, after)))
            elif (defs.get(a["id"]) or {}).get("is_required"):
                changes.append((item["offer_id"], a["id"], "%s 全部失效且该属性必填，需人工选值" % before))
                kept.append(a)
            else:
                changes.append((item["offer_id"], a["id"], "%s 已失效，去掉该属性（非必填）" % before))
        item["attributes"] = kept


# ============================ plan ============================

def money(x, mult):
    return (Decimal(str(x)) * Decimal(str(mult))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalize_link(attrs_by_offer):
    """同一条链接各码的非尺码属性对齐：某码缺的属性，用该链接里多数码的值补上。

    原链接常有不一致的脏数据（实测：一条睡衣卡 5 个码里 2 个没带品牌），
    照搬会让新卡各码属性不同，Ozon 就不合成一张卡。
    attrs_by_offer: {货号: [属性 dict]}，原地修改。
    """
    filled = []
    all_ids = []
    for ats in attrs_by_offer.values():
        for a in ats:
            if a["id"] not in SIZE_ATTRS and a["id"] not in all_ids:
                all_ids.append(a["id"])
    for aid in all_ids:
        have = {o: [a for a in ats if a["id"] == aid] for o, ats in attrs_by_offer.items()}
        if all(have.values()):
            continue
        common = Counter(json.dumps(v[0]["values"], ensure_ascii=False, sort_keys=True)
                         for v in have.values() if v).most_common(1)
        if not common:
            continue
        values = json.loads(common[0][0])
        for o, v in have.items():
            if not v:
                attrs_by_offer[o].append({"complex_id": 0, "id": aid, "values": values})
                filled.append((o, aid))
    return filled


def build_plan(store, links, args, used_colors=None):
    dct = color_dict(store)
    guard = DictGuard(store)
    ts = format(int(time.time()), "x")[-6:]
    plan, notes = [], []
    selected = [l for l in links if not args.only or l["n"] in args.only]
    if not selected:
        die("没有选中的链接")

    # 该标题下已用的颜色组合（含本次选的），用于错开颜色
    # 该标题下已用的颜色组合——包括没出单的副本，避免新链接和现有链接撞色
    used = defaultdict(set)
    for title, colors in (used_colors or {}).items():
        used[title] |= {tuple(c) for c in colors}
    for lk in links:
        used[lk["title"]].add(tuple(lk["color"]))

    for lk in selected:
        title = lk["title"]
        old_color = tuple(lk["color"])
        new_ids, new_color, why = pick_new_color(old_color, used[title], dct)
        if why and not new_ids:
            notes.append("L%d: %s" % (lk["n"], why))
            continue
        used[title].add(tuple(new_color))
        if why:
            notes.append("L%d: %s" % (lk["n"], why))
        merge_code = "f2-%s-L%d" % (ts, lk["n"])
        offers = [v["offer"] for v in lk["variants"]]
        info = fetch_info(store, offers)
        attrs = fetch_attrs(store, offers)
        per = {o: json.loads(json.dumps((attrs.get(o) or {}).get("attributes") or [])) for o in offers}
        filled = normalize_link(per)
        for o, aid in filled:
            notes.append("L%d: %s 缺属性 %s，已按同链接多数码的值补齐（为了合成一张卡）" % (lk["n"], o, aid))

        link_items = []
        link_changes = []
        for o in offers:
            i, a, at = info.get(o) or {}, attrs.get(o) or {}, per[o]
            new_offer = "%s-f2%s" % (o, ts)
            if len(new_offer) > 50:
                notes.append("L%d: 新货号超长（>50）%s，跳过" % (lk["n"], new_offer))
                continue
            price, old_price = money(i.get("price"), args.mult), money(i.get("old_price"), args.old_mult)
            if price >= old_price:
                notes.append("L%d: %s 售价 %s 不低于划线价 %s，跳过" % (lk["n"], o, price, old_price))
                continue
            out = []
            for x in at:
                if x["id"] == COLOR_ATTR:
                    x = dict(x, values=[{"value": dct[c]["value"], "dictionary_value_id": c} for c in new_ids])
                elif x["id"] == SELLER_CODE_ATTR:
                    x = dict(x, values=[{"value": new_offer, "dictionary_value_id": 0}])
                elif x["id"] == MERGE_ATTR:
                    x = dict(x, values=[{"value": merge_code, "dictionary_value_id": 0}])
                out.append(x)
            item = OrderedDict()
            item["name"] = i.get("name") or title
            item["offer_id"] = new_offer
            item["category_id"] = a.get("description_category_id")
            item["description_category_id"] = a.get("description_category_id")
            item["type_id"] = a.get("type_id")
            item["price"] = "%s" % price
            item["old_price"] = "%s" % old_price
            item["currency_code"] = i.get("currency_code") or "CNY"
            if a.get("weight"):
                item["weight"] = int(a["weight"])
                item["weight_unit"] = a.get("weight_unit") or "g"
            if a.get("width"):
                item["dimension_unit"] = a.get("dimension_unit") or "mm"
                item["width"], item["height"], item["depth"] = int(a["width"]), int(a["height"]), int(a["depth"])
            images = i.get("images") or []
            p = primary_of(i)
            if not images and p:
                images = [p]
            if images:
                item["images"] = images
            if p:
                item["primary_image"] = p
            # 条码不复制：原卡没有就不带；原卡有条码也不能复用（全店唯一）
            item["attributes"] = out
            changes = []
            guard.sanitize(item, item["category_id"] or 0, item["type_id"] or 0, changes)
            link_changes.extend((ch[1], ch[2]) for ch in changes)
            link_items.append({
                "link": lk["n"], "src_offer": o, "size": (attr_values(a, 4295) or ["-"]),
                "new_offer": new_offer, "price": item["price"], "old_price": item["old_price"],
                "src_price": i.get("price"), "src_old_price": i.get("old_price"),
                "src_stock": stock_of(i), "item": item})
        if not link_items:
            continue
        for (aid, what), cnt in sorted(Counter(link_changes).items()):
            notes.append("L%d: 属性 %s 取值失效已修正（%d 个 SKU）：%s" % (lk["n"], aid, cnt, what))
        if not all_same_signature(link_items):
            notes.append("L%d: 各码除尺码外仍不一致，可能合不成一张卡，提交前请核对" % lk["n"])
        plan.append({"link": lk["n"], "title": title, "orders": lk["orders"],
                     "old_color": list(old_color), "new_color": new_color, "merge": merge_code,
                     "variants": link_items, "tasks": []})
    if guard.skipped:
        notes.append("这些属性的字典太大、接口取不全，未做取值预检（以导入回执为准）: %s" % sorted(guard.skipped))
    return plan, notes


def price_summary(variants):
    """（售价串, 划线价串），各自是「原值… → 新值…」，按原值升序一一对应。"""
    def uniq(vals):
        return sorted({Decimal(str(v)) for v in vals if v is not None})
    sp = uniq(v["src_price"] for v in variants)
    so = uniq(v["src_old_price"] for v in variants)
    npr = {Decimal(str(v["src_price"])): v["price"] for v in variants}
    nold = {Decimal(str(v["src_old_price"])): v["old_price"] for v in variants}
    sell = "%s → %s" % (", ".join("%s" % x.quantize(Decimal("0.01")) for x in sp),
                        ", ".join(npr[x] for x in sp))
    old = "%s → %s" % (", ".join("%s" % x.quantize(Decimal("0.01")) for x in so),
                       ", ".join(nold[x] for x in so))
    return sell, old


def signature(item):
    d = {k: v for k, v in item.items() if k not in PER_SKU_FIELDS}
    d["attributes"] = sorted(json.dumps(a, sort_keys=True, ensure_ascii=False)
                             for a in item["attributes"] if a["id"] not in SIZE_ATTRS and a["id"] != SELLER_CODE_ATTR)
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


def all_same_signature(variants):
    return len({signature(v["item"]) for v in variants}) == 1


def cmd_plan(args):
    doc = json.loads(Path(args.links).read_text())
    store = doc.get("store_id") or args.store
    plan, notes = build_plan(store, doc["links"], args, doc.get("used_colors"))
    out = {"store_id": store, "mult": args.mult, "old_mult": args.old_mult,
           "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "links": plan, "notes": notes}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    total = sum(len(l["variants"]) for l in plan)
    print("方案已写 %s：%d 条链接 / %d 个新 SKU（只写文件，没有提交）" % (args.out, len(plan), total))
    print("售价系数 %s，划线价系数 %s" % (args.mult, args.old_mult))
    for l in plan:
        sell, old = price_summary(l["variants"])
        print("L%-3d %2d 码  出单 %d  %s → %s" % (
            l["link"], len(l["variants"]), l["orders"], "+".join(l["old_color"]), "+".join(l["new_color"])))
        print("      售价 %s   划线价 %s" % (sell, old))
    for n in notes:
        print("注意: " + n)
    return 0


# ============================ apply / receipt / fix ============================

def import_items(store, items):
    """提交一个导入任务并等结果。网关偶发 502（实测重提已存在的卡时出现过），隔几秒重试。"""
    tid, resp = None, None
    for attempt in range(1, 4):
        resp = api("POST", BASE + "/import", items, params={"storeId": store}, quiet=True)
        if isinstance(resp, dict) and resp.get("task_id"):
            break
        print("  导入接口没返回任务号（第 %d 次）：%s，%d 秒后重试" % (
            attempt, json.dumps(resp, ensure_ascii=False)[:120] if resp is not None else "HTTP 5xx/超时", 8 * attempt),
            flush=True)
        time.sleep(8 * attempt)
    if not (isinstance(resp, dict) and resp.get("task_id")):
        die("导入接口连续失败，未提交任何任务")
    tid = resp.get("task_id")
    res = []
    for _ in range(45):
        time.sleep(4)
        st = api("GET", "%s/import/%s" % (BASE, tid), params={"storeId": store}) or {}
        res = st.get("items") or []
        if res:
            break
    if not res:
        print("  注意: 任务 %s 暂未返回结果，稍后用 receipt 查看" % tid, flush=True)
    return tid, res


def split_results(res):
    """导入回执分三类：imported 成功 / skipped 空操作 / 其余算失败。

    skipped 是 Ozon 发现卡片数据和线上完全一样、什么都没做——不是失败。修正取值后
    为刷新回执而重提时，常常就是这个结果。
    """
    ok = [r for r in res if r.get("status") == "imported"]
    skipped = [r for r in res if r.get("status") == "skipped"]
    bad = [r for r in res if r.get("status") not in ("imported", "skipped")]
    return ok, skipped, bad


def task_result(store, tid):
    return (api("GET", "%s/import/%s" % (BASE, tid), params={"storeId": store}) or {}).get("items") or []


def ts_of(merge_code):
    """合卡号形如 f2-<时间戳>-L3，取时间戳（新货号后缀就是 -f<时间戳>）。"""
    parts = (merge_code or "").split("-")
    return parts[1] if len(parts) >= 3 else "?"


def cmd_apply(args):
    doc = json.loads(Path(args.plan).read_text())
    store = doc["store_id"]
    links = doc["links"]
    if args.pilot:
        links = [l for l in links if l["link"] == args.pilot]
        if not links:
            die("方案里没有 L%s" % args.pilot)
    elif args.only:
        links = [l for l in links if str(l["link"]) in args.only.split(",")]
    skipped = [l["link"] for l in links if l["tasks"]]
    if skipped:
        links = [l for l in links if not l["tasks"]]
        print("已提交过（方案里有任务记录），跳过: L%s" % ", L".join(map(str, skipped)))
    if not links:
        print("没有需要提交的链接")
        return 0
    if args.dry_run:
        for l in links:
            sell, old = price_summary(l["variants"])
            print("  L%d: 1 个导入任务，%d 个 SKU  %s → %s" % (
                l["link"], len(l["variants"]), "+".join(l["old_color"]), "+".join(l["new_color"])))
            print("       售价 %s   划线价 %s" % (sell, old))
            print("       新货号后缀 -f%s，合卡号 %s" % (ts_of(l["merge"]), l["merge"]))
        print("干跑结束，没有提交任何东西。真实提交要加 --yes")
        return 0
    if not args.yes:
        die("这会真实提交到线上店铺。确认方案无误后加 --yes 再跑（想先看会提交什么，用 --dry-run）。")
    print("共 %d 条链接 / %d 个 SKU，每条链接一个导入任务（同链接各码一起创建才好合卡）" % (
        len(links), sum(len(l["variants"]) for l in links)))
    for l in links:
        items = [v["item"] for v in l["variants"]]
        tid, res = import_items(store, items)
        ok, skipped, bad = split_results(res)
        warn = sum(1 for r in res for e in (r.get("errors") or []) if e.get("code", "").startswith("warning"))
        print("  L%d → 任务 %s：导入 %d/%d，空操作 %d，失败 %d，告警 %d" % (
            l["link"], tid, len(ok), len(items), len(skipped), len(bad), warn), flush=True)
        for b in skipped:
            print("     空操作 %s（Ozon 判定与线上数据相同；新货号不该出现这个，请核对货号是否已存在）" % b.get("offer_id"))
        for b in bad:
            print("     失败 %s: %s %s" % (b.get("offer_id"), b.get("status"),
                                            json.dumps(b.get("errors"), ensure_ascii=False)[:300]), flush=True)
        l["tasks"].append(tid)
        Path(args.plan).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
        time.sleep(3)
    print("\n下一步：receipt 看告警 → fix 修正 → 等建卡 → stock 设库存 → verify 核对")
    return 0


def submitted_links(doc):
    """已经提交过（方案里记了导入任务）的链接。"""
    return [l for l in doc["links"] if l["tasks"]]


def need_submitted(doc, what):
    links = submitted_links(doc)
    if not links:
        die("方案还没有提交过（没有任何导入任务记录），先跑 `apply --plan ... --pilot <链接号>`。" + what)
    return links


def latest_receipts(doc, store):
    """每个货号只取「最近一次包含它的任务」的回执——修正后旧任务里的告警还留着，按全部任务算会一直显示。"""
    latest = {}
    for l in doc["links"]:
        for tid in l["tasks"]:
            for r in task_result(store, tid):
                if r.get("offer_id"):
                    latest[r["offer_id"]] = (l["link"], r)
    return latest


def cmd_receipt(args):
    doc = json.loads(Path(args.plan).read_text())
    need_submitted(doc, "")
    latest = latest_receipts(doc, doc["store_id"])
    stat, warns = Counter(), defaultdict(list)
    for offer, (ln, r) in latest.items():
        stat[r.get("status")] += 1
        for e in r.get("errors") or []:
            warns[e.get("attribute_id") or e.get("code")].append((ln, offer, e.get("code")))
    print("按每个货号最近一次回执统计：%d 个货号，状态 %s" % (len(latest), dict(stat)))
    if not warns:
        print("没有告警")
        return 0
    for aid, lst in sorted(warns.items(), key=lambda x: str(x[0])):
        print("  属性/代码 %s：%d 个货号有告警（%s）涉及链接 %s" % (
            aid, len(lst), lst[0][2], sorted({x[0] for x in lst})))
    print("跑 `fix` 可自动修正其中的失效字典值")
    return 0


def cmd_fix(args):
    """按导入回执里的字典值告警修正取值并重提。

    只看每个货号「最近一次包含它的任务」的回执——旧任务里的告警在修正后仍然留在那里，
    按全部任务算会永远修不完。
    """
    if not args.yes:
        die("`fix` 会把修正后的卡片重新提交到线上。确认后加 --yes 再跑。")
    doc = json.loads(Path(args.plan).read_text())
    store = doc["store_id"]
    need_submitted(doc, "")
    guard = DictGuard(store)
    by_offer = {v["new_offer"]: (l, v) for l in doc["links"] for v in l["variants"]}
    refreshed = set()                   # 已经为刷新回执重提过的货号
    for round_ in range(1, 4):
        latest = {}                     # offer → 最近一次回执里的告警属性
        for l in doc["links"]:
            for tid in l["tasks"]:
                for r in task_result(store, tid):
                    aids = set()
                    for e in r.get("errors") or []:
                        if e.get("attribute_id") and str(e.get("code", "")).startswith("warning"):
                            try:
                                aids.add(int(e["attribute_id"]))
                            except (TypeError, ValueError):
                                pass
                    latest[r.get("offer_id")] = aids
        bad = {o: a for o, a in latest.items() if a}
        if not bad:
            print("第 %d 轮：回执已无字典值告警" % round_)
            break
        touched = defaultdict(list)     # link n → 需要重提的货号
        unchanged = set()               # 取值本就合法、只是回执是旧的
        for offer, aids in sorted(bad.items()):
            if offer not in by_offer:
                continue
            l, v = by_offer[offer]
            item = v["item"]
            cat, typ = item.get("category_id") or 0, item.get("type_id") or 0
            defs = guard.definitions(cat, typ)
            kept, changed = [], False
            for a in item["attributes"]:
                if a["id"] not in aids:
                    kept.append(a)
                    continue
                valid = guard.valid_ids(cat, typ, a["id"])
                if valid is None:       # 字典取不全，无法判断，交给人工
                    print("  L%d %s 属性 %s 有告警但字典取不全，需人工核对" % (l["link"], offer, a["id"]))
                    kept.append(a)
                    continue
                keep = [x for x in a["values"] if x.get("dictionary_value_id") in valid]
                before = [x.get("value") for x in a["values"]]
                if len(keep) == len(a["values"]):
                    kept.append(a)      # 值都合法：告警来自旧回执，重提一次刷新即可
                    unchanged.add(offer)
                    continue
                if keep:
                    print("  L%d %s 属性 %s: %s → %s" % (
                        l["link"], offer, a["id"], before, [x.get("value") for x in keep]))
                    kept.append(dict(a, values=keep))
                elif (defs.get(a["id"]) or {}).get("is_required"):
                    print("  L%d %s 属性 %s 取值全部失效且必填，需人工选值: %s" % (
                        l["link"], offer, a["id"], before))
                    kept.append(a)
                    continue
                else:
                    print("  L%d %s 属性 %s: %s 已失效，去掉（非必填）" % (l["link"], offer, a["id"], before))
                changed = True
            if changed:
                item["attributes"] = kept
                touched[l["link"]].append(offer)
            elif offer in unchanged and offer not in refreshed:
                touched[l["link"]].append(offer)
        stale = sorted(o for o in unchanged if o in refreshed)
        if stale:
            print("这些货号取值合法但重提后仍有告警，不是字典失效引起的，需人工看回执原文: %s" % stale)
        if not touched:
            print("没有可自动修正的取值，剩余告警需人工处理")
            break
        for ln, offers in touched.items():
            l = next(x for x in doc["links"] if x["link"] == ln)
            tid, res = import_items(store, [by_offer[o][1]["item"] for o in offers])
            ok, skipped, bad_n = split_results(res)
            print("第 %d 轮 L%d 重提 %d 个 → 任务 %s：导入 %d，空操作 %d，失败 %d" % (
                round_, ln, len(offers), tid, len(ok), len(skipped), len(bad_n)), flush=True)
            for b in bad_n:
                print("     失败 %s: %s" % (b.get("offer_id"), json.dumps(b.get("errors"), ensure_ascii=False)[:300]))
            l["tasks"].append(tid)
        refreshed.update(o for offers in touched.values() for o in offers if o in unchanged)
        Path(args.plan).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return 0


# ============================ stock ============================

def resolve_warehouse(store, key):
    ws = api("GET", BASE + "/warehouses", params={"storeId": store}) or []
    for w in ws:
        if str(key) in {str(w.get("warehouse_id")), str(w.get("name"))}:
            return w.get("warehouse_id"), w.get("name")
    die("店铺 %s 下没有仓库「%s」。可选：%s" % (
        store, key, ", ".join("%s=%s" % (w.get("name"), w.get("warehouse_id")) for w in ws)))


def cmd_stock(args):
    if not args.yes:
        die("`stock` 会真实修改线上库存。确认后加 --yes 再跑（仓库和货号可用 `warehouses` / `verify` 先看）。")
    doc = json.loads(Path(args.plan).read_text())
    store = doc["store_id"]
    wh, wname = resolve_warehouse(store, args.warehouse)
    # 只给已提交过的链接设库存：没提交的新货号在 Ozon 那边还不存在
    offers = [v["new_offer"] for l in need_submitted(doc, "") for v in l["variants"]]
    print("仓库 %s (%s)，目标库存 %d，共 %d 个 SKU" % (wname, wh, args.quantity, len(offers)))
    todo = list(offers)
    info = {}
    for attempt in range(1, 5):
        if not todo:
            break
        for s in range(0, len(todo), 40):
            chunk = todo[s:s + 40]
            r = api("PUT", BASE + "/stocks",
                    [{"offer_id": o, "stock": args.quantity, "warehouse_id": wh} for o in chunk],
                    params={"storeId": store}, timeout=300) or {}
            rl = r.get("result") or []
            bad = [b for b in rl if not b.get("updated")]
            print("  提交 %d → 更新 %d，未更新 %d" % (len(chunk), len(rl) - len(bad), len(bad)), flush=True)
            for b in bad[:5]:
                print("     %s %s" % (b.get("offer_id"), json.dumps(b.get("errors"), ensure_ascii=False)[:160]), flush=True)
            time.sleep(2)
        time.sleep(75)                 # Ozon 侧生效有延迟，读实际库存再判断
        info = fetch_info(store, offers)
        todo = [o for o in offers if stock_of(info.get(o) or {}) != args.quantity]
        print("第 %d 轮后库存≠%d 的: %d" % (attempt, args.quantity, len(todo)), flush=True)
    info = fetch_info(store, offers)
    print("库存分布: %s" % dict(Counter(stock_of(info.get(o) or {}) for o in offers)))
    return 0


# ============================ verify ============================

def cmd_verify(args):
    doc = json.loads(Path(args.plan).read_text())
    store = doc["store_id"]
    submitted = submitted_links(doc)

    # 原链接：有没有被这次操作改动（没提交过也照查，作为提交前的基线）
    scope = submitted or doc["links"]
    src = sorted({v["src_offer"] for l in scope for v in l["variants"]})
    want = {v["src_offer"]: v["src_price"] for l in scope for v in l["variants"]}
    sinfo = fetch_info(store, src)
    changed = [(o, want[o], (sinfo.get(o) or {}).get("price")) for o in src
               if (sinfo.get(o) or {}).get("price") != want[o]]
    print("原链接 %d 个货号：价格被改动 %d 个 %s，库存分布 %s，状态 %s" % (
        len(src), len(changed), changed[:3] or "",
        dict(Counter(stock_of(sinfo.get(o) or {}) for o in src)),
        dict(Counter((sinfo.get(o) or {}).get("statuses", {}).get("status_name") for o in src))))

    print("\n合卡结构（每条链接各码除尺码外是否一致）：")
    for l in doc["links"]:
        merges = {json.dumps([a["values"] for a in v["item"]["attributes"] if a["id"] == MERGE_ATTR])
                  for v in l["variants"]}
        sigs = {signature(v["item"]) for v in l["variants"]}
        print("  L%d: %d 码 → 非尺码内容 %d 种，合卡号 %d 个 %s" % (
            l["link"], len(l["variants"]), len(sigs), len(merges),
            "✓" if len(sigs) == 1 and len(merges) == 1 else "✗ 提交前请核对"))

    if not submitted:
        print("\n方案还没有提交过，没有新 SKU 可核对。")
        return 0

    new = [v["new_offer"] for l in submitted for v in l["variants"]]
    ninfo = fetch_info(store, new)
    nattrs = fetch_attrs(store, [o for o in new if o in ninfo])
    print("\n%-4s %-13s %-44s %-16s %-6s %s" % ("链接", "尺码", "新货号", "状态", "库存", "价格/划线价  颜色"))
    stat = Counter()
    for l in submitted:
        want_color = tuple(l["new_color"])
        for v in sorted(l["variants"], key=lambda z: [str(x) for x in z["size"]]):
            i, a = ninfo.get(v["new_offer"]) or {}, nattrs.get(v["new_offer"]) or {}
            st = (i.get("statuses") or {})
            color = attr_values(a, COLOR_ATTR)
            ok_price = i.get("price") == v["price"] and i.get("old_price") == v["old_price"]
            stat[(st.get("status_name"), st.get("is_created"), ok_price, color == want_color)] += 1
            print("L%-3d %-13s %-44s %-16s %-6s %s/%s  %s" % (
                l["link"], "/".join(map(str, v["size"]))[:13], v["new_offer"], st.get("status_name"),
                stock_of(i), i.get("price"), i.get("old_price"), "+".join(color or ["-"])))
    print("\n新 SKU 汇总 (状态, 已创建, 价格正确, 颜色正确): %s" % dict(stat))
    return 0


# ============================ CLI ============================

def parse_only(raw):
    if not raw:
        return None
    return [int(x) for x in re.split(r"[,\s]+", raw.strip()) if x]


def main():
    ap = argparse.ArgumentParser(description="SPE Ozon 已出单链接裂变")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("token", help="准备 admin JWT（默认只显示状态，不打印 token）")
    p.add_argument("--force", action="store_true")
    p.add_argument("--show", action="store_true", help="把完整 token 打到屏幕上")
    p.set_defaults(func=cmd_token)

    sub.add_parser("stores", help="列出店铺").set_defaults(func=cmd_stores)

    p = sub.add_parser("warehouses", help="列出店铺的仓库（只读）")
    p.add_argument("--store", required=True, type=int)
    p.set_defaults(func=cmd_warehouses)

    p = sub.add_parser("orders", help="列出已出单货号")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--days", type=int, help="只看最近 N 天的订单")
    p.add_argument("--include-cancelled", action="store_true")
    p.add_argument("--out", help="把货号清单写成 JSON 文件（汇总仍会打到屏幕）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_orders)

    p = sub.add_parser("links", help="把出单货号归并成链接")
    p.add_argument("--store", required=True, type=int)
    p.add_argument("--orders", help="orders --json 的输出文件；不给就现查")
    p.add_argument("--days", type=int)
    p.add_argument("--include-cancelled", action="store_true")
    p.add_argument("--out", default="links.json")
    p.set_defaults(func=cmd_links)

    p = sub.add_parser("plan", help="生成裂变方案（不提交）")
    p.add_argument("--store", type=int)
    p.add_argument("--links", required=True, help="links 的输出文件")
    p.add_argument("--only", help="只做这些链接，如 1,5,8")
    p.add_argument("--mult", default="2", help="售价系数，默认 2")
    p.add_argument("--old-mult", default="1", help="划线价系数，默认 1（不动）")
    p.add_argument("--out", default="fission_plan.json")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", help="提交方案")
    p.add_argument("--plan", required=True)
    p.add_argument("--pilot", type=int, help="只提交这一条链接做试点")
    p.add_argument("--only", help="只提交这些链接，如 1,5")
    p.add_argument("--dry-run", action="store_true", help="只打印将要提交什么")
    p.add_argument("--yes", action="store_true", help="确认真实提交")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("receipt", help="看导入回执告警")
    p.add_argument("--plan", required=True)
    p.set_defaults(func=cmd_receipt)

    p = sub.add_parser("fix", help="按回执告警修正失效字典值并重提")
    p.add_argument("--plan", required=True)
    p.add_argument("--yes", action="store_true", help="确认真实提交")
    p.set_defaults(func=cmd_fix)

    p = sub.add_parser("stock", help="给新 SKU 设库存")
    p.add_argument("--plan", required=True)
    p.add_argument("--warehouse", required=True, help="仓库名或 id")
    p.add_argument("--quantity", type=int, default=100)
    p.add_argument("--yes", action="store_true", help="确认真实修改库存")
    p.set_defaults(func=cmd_stock)

    p = sub.add_parser("verify", help="核对结果")
    p.add_argument("--plan", required=True)
    p.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    args.only = parse_only(getattr(args, "only", None))
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
