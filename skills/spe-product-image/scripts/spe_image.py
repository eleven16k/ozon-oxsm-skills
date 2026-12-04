#!/usr/bin/env python3
"""
spe_image — 用 SPE 自家的生图能力做 Ozon 商品图（白底图/卖点图/场景图/套图/A+详情图/尺寸图）。

与外部服务（如青虎 qhkit）不同，这里走的是 SPE 自己的后端接口：
  POST /api/v1/ai/image/generate-hosted  公网参考图 URL → 参考生成（Ozon 3:4 / 1k / low）
                                          → 托管为公网 URL（cdn.oxsm.gz.cn），按租户积分计费

设计前提（详见 references/api-notes.md）：
  * 生图类型固定 7 种；每个类型出 1 张。referenceImageUrls ≤5，sellingPoints ≤10。
  * 计费：基础价 49 积分/张（1k rect low），参考图第 1 张含在基础价里、每多 1 张加 35 积分。
  * 一切消耗积分的动作默认**只出方案**，`--apply` 才真正提交；提交后用积分余额差算出实扣。
  * 凭证：环境变量 SPE_API_KEY（X-API-Key，推荐）或 SPE_TOKEN（Bearer）；租户由凭证自动识别。
  * 产物落在 ~/.cache/spe-product-image/runs/（不要写 /tmp，沙箱会清）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SPE_BASE = os.environ.get("SPE_BASE_URL", "https://ozon.oxsm.gz.cn").rstrip("/")
CACHE_DIR = Path(os.environ.get("SPE_IMAGE_CACHE", Path.home() / ".cache" / "spe-product-image"))
RUNS_DIR = CACHE_DIR / "runs"

# 生产实测价目。**余额与价目的单位是「厘」**，1 厘 = 0.001 元 = 0.1 积分（credit-rate=100 时）。
# 权威价目走接口（/api/v1/ai/credit/estimate），下面只是接口不可用时的兜底。
LI_PER_IMAGE = 490       # 1k + 3:4 + low（hosted 通路固定规格）→ 49 积分/张
LI_PER_REF = 350         # 参考图附加费 35 积分/张 —— 注意：hosted 通路【不收】，
                          # 只有采集箱套图(SourceProductImageGenService)与素材工作室(StudioJobService)收
LI_PER_POINT_POLISH = 50  # polish-selling-points → 5 积分/次
LI_PER_CREDIT = 10       # 1 积分 = 10 厘

IMAGE_TYPES = {
    "white_bg": "白底图",
    "selling_point": "卖点图",
    "lifestyle": "场景图",
    "closeup": "特写图",
    "closeup_white_bg": "白底特写图",
    "a_plus": "A+详情图",
    "dimension_chart": "尺寸图",
}
# 俄区消费者偏好：沉稳实用、不花哨；白底合规是 Ozon 上架硬要求。
RU_STYLE_HINT = ("俄罗斯实用风：沉稳、实用、不花哨；白底图必须纯白背景、无文字无logo无水印；"
                 "卖点图文字用俄语；场景图避免过度摆拍与夸张促销元素。")


# ---------------------------------------------------------------- transport

def api_bytes(method: str, path: str, token: str | None = None, timeout: int = 900) -> bytes:
    """取二进制响应（如套图 ZIP）。token 可以是 JWT 字符串，也可以是认证头 dict。"""
    headers = {}
    if isinstance(token, dict):
        headers.update(token)
    elif token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(SPE_BASE + path, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {path}: {e.read().decode(errors='replace')[:300]}") from None


def api(method: str, path: str, token: str | None = None, body: dict | None = None,
        timeout: int = 900) -> dict:
    """token 可以是 JWT 字符串，也可以是完整的认证头 dict（服务密钥走 X-API-Key）。"""
    headers = {"Content-Type": "application/json"}
    if isinstance(token, dict):
        headers.update(token)
    elif token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(SPE_BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        payload = e.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {e.code} {path}: {payload[:400]}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"请求失败 {path}: {e}") from None


# ---------------------------------------------------------------- auth

def resolve_auth(tenant_id: int | None = None) -> dict:
    """SPE 请求头。凭证优先级：

       1. **SPE_API_KEY** —— 服务密钥（推荐）：租户级、可撤销、可限能力域，走 ``X-API-Key``。
       2. **SPE_TOKEN** —— 用户自己的登录 JWT（``Authorization: Bearer``）。

    租户身份由凭证自动识别（服务密钥在 SPE 侧等同该租户管理员），
    tenant_id 参数仅为兼容旧调用点保留，不参与鉴权。
    """
    key = (os.environ.get("SPE_API_KEY") or "").strip()
    if key:
        return {"X-API-Key": key}
    tok = (os.environ.get("SPE_TOKEN") or "").strip()
    if tok:
        return {"Authorization": "Bearer " + tok}
    raise RuntimeError(
        "未配置 SPE_API_KEY / SPE_TOKEN。\n"
        "  · 服务密钥（推荐）：export SPE_API_KEY=sk_live_xxx\n"
        "  · 用户 JWT：export SPE_TOKEN=<你自己登录后拿到的 JWT>")


def current_tenant(auth: dict | None = None) -> dict:
    """GET /api/v1/tenants/current —— 由凭证识别当前租户（id/name/plan/creditBalance…）。"""
    return api("GET", "/api/v1/tenants/current", auth or resolve_auth())


# ---------------------------------------------------------------- helpers

def credit_balance(auth) -> int:
    """GET /api/v1/credit/balance → {"creditBalance": n, "creditFrozen": n}（顶层，无 data 包裹）。

    **单位是厘**（1 积分 = 10 厘，credit-rate=100 时）。
    """
    r = api("GET", "/api/v1/credit/balance", auth)
    if isinstance(r, dict):
        for src in (r, r.get("data") if isinstance(r.get("data"), dict) else {}):
            for k in ("creditBalance", "balance", "credits", "total"):
                if k in src:
                    return int(src[k])
    return 0


def engine_info(auth) -> dict:
    return api("GET", "/api/v1/ai/image/engine", auth)


def price_per_image_li(auth) -> int:
    """权威单价：GET /api/v1/ai/credit/estimate?operation=IMAGE_GENERATE&imageSize=1k&quality=low&aspectRatio=3:4"""
    try:
        r = api("GET", "/api/v1/ai/credit/estimate?operation=IMAGE_GENERATE"
                        "&imageSize=1k&quality=low&aspectRatio=3:4", auth)
        data = r.get("data") if isinstance(r.get("data"), dict) else r
        if isinstance(data, dict) and "estimatedCost" in data:
            return int(data["estimatedCost"])
    except Exception:
        pass
    return LI_PER_IMAGE


def estimate_li(types: list[str], ref_count: int, per_image_li: int | None = None) -> dict:
    """hosted 通路的报价：每种类型 1 张图 = 单价；hosted 通路不收参考图附加费。"""
    n_img = len(types)
    unit = per_image_li if per_image_li is not None else LI_PER_IMAGE
    total_li = n_img * unit
    return {
        "images": n_img,
        "refs": ref_count,
        "unit_li": unit,
        "li": total_li,
        "credits": total_li // LI_PER_CREDIT,
        "breakdown": f"{n_img} 张 × {unit} 厘 = {total_li} 厘"
                     f"（hosted 通路不计参考图附加费 {LI_PER_REF} 厘/张）",
    }


def save_run(name: str, payload) -> str:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = RUNS_DIR / f"{stamp}-{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def resolve_tenant(ref: str | None, require: bool = False) -> tuple[int, str]:
    """当前租户由凭证自动识别（GET /tenants/current），不再查库枚举。

    ref 若提供，仅作为防呆校验（id 或名称子串须匹配当前租户），避免误操作到别的账号。
    require 参数保留兼容调用点：积分归属由凭证锁定，不再强制显式指定租户。
    """
    t = current_tenant()
    tid, name = int(t["id"]), str(t.get("name", ""))
    if ref and str(ref) != str(tid) and ref != name and ref not in name:
        raise RuntimeError(
            f"--tenant {ref!r} 与当前凭证的租户 {name}(id={tid}) 不符；"
            "API KEY / TOKEN 只能操作自己的租户")
    if require and int(t.get("creditBalance") or 0) <= 0:
        raise RuntimeError(f"当前租户 {name}(id={tid}) 积分为 0，无法执行消耗积分的动作")
    return tid, name


# ---------------------------------------------------------------- commands

def cmd_tenants(args):
    t = current_tenant()
    print(f"{'id':>4}  {'name':<28} {'plan':<10} {'credits':>10}")
    print(f"{int(t['id']):>4}  {str(t.get('name','')):<28} {str(t.get('plan','')):<10} "
          f"{int(t.get('creditBalance') or 0):>10}")


def cmd_status(args):
    tenant_id, tenant_name = resolve_tenant(args.tenant)
    auth = resolve_auth(tenant_id)
    info = engine_info(auth)
    bal = credit_balance(auth)
    print(f"租户: {tenant_name} (id={tenant_id})")
    print(f"积分余额: {bal} 厘（= {bal // LI_PER_CREDIT} 积分）")
    print("引擎信息:")
    print(json.dumps(info, ensure_ascii=False, indent=2)[:1500])
    print("\n生图类型:")
    for k, v in IMAGE_TYPES.items():
        print(f"  {k:<20} {v}")


def cmd_types(args):
    for k, v in IMAGE_TYPES.items():
        print(f"{k:<20} {v}")
    print("\n规格: Ozon 3:4 / 1k / quality=low（hosted 通路固定）")
    print(f"计费: {LI_PER_IMAGE} 厘/张（= {LI_PER_IMAGE // LI_PER_CREDIT} 积分/张）；"
          f"hosted 通路不收参考图附加费（{LI_PER_REF} 厘/张）")
    try:
        inj = api("GET", "/api/v1/ai/image/sensitive-words/injection?platform=ozon")
        print("\nOzon 合规注入词（服务端会带进提示词，勿在提示词里重复）:")
        print((inj.get("injection") or "")[:600])
        print("负面关键词:", ", ".join((inj.get("negativeKeywords") or "").split(", ")[:20]))
    except Exception as e:  # 非致命
        print(f"\n（取合规注入词失败：{e}）")


def cmd_estimate(args):
    tenant_id, tenant_name = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    est = estimate_li(args.type, len(args.ref), price_per_image_li(auth))
    bal = credit_balance(auth)
    print(f"租户: {tenant_name} (id={tenant_id})  余额 {bal} 厘（= {bal // LI_PER_CREDIT} 积分）")
    print(f"计划: {len(args.type)} 张（{'、'.join(IMAGE_TYPES.get(t, t) for t in args.type)}），"
          f"参考图 {len(args.ref)} 张")
    print(f"预计消耗: {est['li']} 厘（= {est['credits']} 积分）—— {est['breakdown']}")
    print(f"余额{'充足' if bal >= est['li'] else '不足'}（{bal} / 需要 {est['li']} 厘）")
    if bal < est["li"]:
        print("余额不足，生成会返回 402 AI 积分不足。", file=sys.stderr)


def cmd_generate(args):
    tenant_id, tenant_name = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    est = estimate_li(args.type, len(args.ref), price_per_image_li(auth))
    bal_before = credit_balance(auth)
    print(f"租户: {tenant_name} (id={tenant_id})  当前余额 {bal_before} 厘"
          f"（= {bal_before // LI_PER_CREDIT} 积分）")
    print(f"计划生成 {len(args.type)} 张：{'、'.join(IMAGE_TYPES.get(t, t) for t in args.type)}")
    print(f"参考图 {len(args.ref)} 张：")
    for u in args.ref:
        print(f"  - {u}")
    if args.desc:
        print(f"俄语描述/卖点: {args.desc[:200]}")
    if args.point:
        print(f"卖点: {'; '.join(args.point)}")
    print(f"预计消耗: {est['li']} 厘（= {est['credits']} 积分）—— {est['breakdown']}")
    if bal_before < est["li"]:
        print(f"余额不足（{bal_before} < {est['li']} 厘），先充值再生成。", file=sys.stderr)
        sys.exit(2)
    if not args.apply:
        print("\n这是方案预览。加 --apply 才会真正提交（会扣积分）。")
        return
    body = {
        "referenceImageUrls": args.ref,
        "imageTypes": args.type,
        "additionalDescription": args.desc or "",
        "sellingPoints": args.point or [],
    }
    r = api("POST", "/api/v1/ai/image/generate-hosted", auth, body)
    if not r.get("success"):
        print("生成失败:", r.get("error"), file=sys.stderr)
        sys.exit(1)
    urls = r.get("data") or []
    bal_after = credit_balance(auth)
    spent = bal_before - bal_after
    print("\n生成完成:")
    for t, u in zip(args.type, urls):
        print(f"  {IMAGE_TYPES.get(t, t):<8} {u}")
    if len(urls) > len(args.type):
        for u in urls[len(args.type):]:
            print(f"  额外    {u}")
    print(f"\n本次实际消耗: {spent} 厘（= {spent // LI_PER_CREDIT} 积分，预计 {est['li']} 厘）")
    print(f"余额: {bal_before} → {bal_after} 厘")
    path = save_run(f"generate-{tenant_id}", {"types": args.type, "refs": args.ref,
                                             "urls": urls, "spent_li": spent,
                                             "estimated_li": est["li"]})
    print(f"记录已存: {path}")


def cmd_polish(args):
    tenant_id, tenant_name = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    cost = LI_PER_POINT_POLISH
    bal = credit_balance(auth)
    print(f"租户: {tenant_name}  余额 {bal} 厘；本次预计消耗 {cost} 厘"
          f"（= {cost // LI_PER_CREDIT} 积分）")
    if not args.apply:
        print("这是方案预览。加 --apply 才会真正提交（会扣积分）。")
        return
    body = {"rawPoints": args.text, "platform": args.platform}
    if args.tone:
        body["tone"] = args.tone
    if args.category:
        body["productCategory"] = args.category
    if args.max_suggestions:
        body["maxSuggestions"] = args.max_suggestions
    try:
        r = api("POST", "/api/v1/ai/image/polish-selling-points", auth, body)
    except RuntimeError as e:
        if "HTTP 500" in str(e) and "polish-selling-points" in str(e):
            print("后端 500：这是 SPE 的已知缺陷——PolishSellingPointsRequest.maxSuggestions "
                  "（Integer）误用了 @Size 约束，Hibernate Validator 直接抛 "
                  "HV000030，任何请求都会 500。\n"
                  "修法：把该字段的 @Size(min=1,max=10) 换成 @Min(1) @Max(10)。\n"
                  "在此之前，用 --desc/--point 直接写俄语卖点即可，不要依赖润色接口。", file=sys.stderr)
            sys.exit(1)
        raise
    print(json.dumps(r, ensure_ascii=False, indent=2)[:2000])
    bal_after = credit_balance(auth)
    print(f"\n本次实际消耗: {bal - bal_after} 厘（= {(bal - bal_after) // LI_PER_CREDIT} 积分）")


def cmd_download(args):
    """下载托管图片。CDN 会挡 Python-urllib 的 UA（curl 200、urllib 403），必须带浏览器 UA。"""
    outdir = Path(args.dir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
    for url in args.url:
        name = url.rsplit("/", 1)[-1].split("?")[0] or "image.png"
        target = outdir / name
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=180) as resp, open(target, "wb") as fh:
            fh.write(resp.read())
        print(f"{url} -> {target} ({target.stat().st_size} 字节)")


# ------------------------------------------------ 采集箱套图（source-product 草稿）

def cmd_batch_start(args):
    """POST /api/v1/source-products/{id}/generate-images（异步批次）。"""
    tenant_id, tenant_name = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    body = {"imageTypes": args.type, "sellingPoints": args.point or []}
    if args.ref:
        body["refImageUrls"] = args.ref
    if args.desc:
        body["additionalDescription"] = args.desc
    if args.suite_style:
        body["suiteStyle"] = args.suite_style
    if args.main_type:
        body["mainType"] = args.main_type
    if args.variant_offer_id:
        body["variantOfferId"] = args.variant_offer_id
    print(f"租户: {tenant_name}  草稿 #{args.draft}")
    print(f"提交套图批次：{len(args.type)} 类 × {args.count} 张"
          f"（{'、'.join(IMAGE_TYPES.get(t, t) for t in args.type)}）")
    print(f"请求体: {json.dumps(body, ensure_ascii=False)}")
    if not args.apply:
        print("\n这是方案预览。加 --apply 才会真正提交（会扣积分、耗时数分钟）。")
        return
    url = f"/api/v1/source-products/{args.draft}/generate-images?count={args.count}"
    r = api("POST", url, auth, body)
    print("已提交:", json.dumps(r, ensure_ascii=False))
    print(f"查进度: python3 scripts/spe_image.py batch-status --tenant {args.tenant} --draft {args.draft}")


def cmd_batch_status(args):
    """查草稿生图进度。

    注意：``{id}`` 是 **source_product id**（不是 source_product_draft.id），
    状态字段是 imageGenStatusJson（JSON 字符串）。
    """
    tenant_id, tenant_name = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    r = api("GET", f"/api/v1/source-products/{args.draft}/draft", auth)
    data = r.get("data") if isinstance(r.get("data"), dict) else r
    data = data or {}
    status = data.get("imageGenStatusJson")
    if isinstance(status, str) and status:
        try:
            status = json.loads(status)
        except json.JSONDecodeError:
            pass
    print(f"草稿 #{args.draft} 生图状态:")
    if status:
        print(json.dumps(status, ensure_ascii=False, indent=2)[:2000])
    else:
        print("  （无生图状态）")
    gen = data.get("generatedImagesJson")
    if isinstance(gen, str) and gen:
        try:
            items = json.loads(gen)
            print(f"\n生成图 {len(items)} 张：")
            for it in items:
                print(f"  {it.get('id')}  {it.get('sectionName')}  selected={it.get('selected')}  "
                      f"{it.get('hostedUrl')}")
        except json.JSONDecodeError:
            pass


def cmd_batch_history(args):
    tenant_id, _ = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    r = api("GET", f"/api/v1/source-products/{args.draft}/image-history", auth)
    if isinstance(r, list):
        rows = r
    elif isinstance(r.get("data"), list):
        rows = r["data"]
    else:
        rows = []
    print(f"草稿 #{args.draft} 套图历史批次：{len(rows)}")
    for row in rows:
        print(f"  taskUuid={row.get('taskUuid')}  {row.get('productTitle') or ''}  "
              f"图 {len(row.get('thumbnailUrls') or [])} 张")


def cmd_batch_zip(args):
    tenant_id, _ = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    url = f"/api/v1/source-products/{args.draft}/images/zip"
    if args.task_uuid:
        url += f"?taskUuid={args.task_uuid}"
    data = api_bytes("GET", url, auth)
    out = Path(args.out).expanduser()
    out.write_bytes(data)
    print(f"已保存 {out}（{len(data)} 字节）")


def cmd_batch_select(args):
    tenant_id, _ = resolve_tenant(args.tenant, require=True)
    auth = resolve_auth(tenant_id)
    r = api("POST", f"/api/v1/source-products/{args.draft}/images/selection", auth,
            {"selectedIds": args.ids})
    print("已更新选中状态:", json.dumps(r, ensure_ascii=False)[:400])


# ---------------------------------------------------------------- cli

def main():
    p = argparse.ArgumentParser(description="SPE 自家生图：Ozon 商品图 / 套图")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("tenants", help="列出可生图的租户与积分余额")
    s.set_defaults(func=cmd_tenants)

    s = sub.add_parser("status", help="引擎 + 余额 + 可用类型")
    s.add_argument("--tenant", default=None, help="租户 id 或名称（默认平台租户）")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("types", help="生图类型清单与计费口径")
    s.set_defaults(func=cmd_types)

    s = sub.add_parser("estimate", help="报价（不产生消耗）")
    s.add_argument("--tenant", default=None)
    s.add_argument("--type", action="append", required=True, help="可重复；默认 white_bg")
    s.add_argument("--ref", action="append", default=[], help="参考图 URL，可重复（≤5）")
    s.set_defaults(func=cmd_estimate)

    s = sub.add_parser("generate", help="生成商品图（默认只预览）")
    s.add_argument("--tenant", default=None)
    s.add_argument("--type", action="append", required=True)
    s.add_argument("--ref", action="append", default=[], help="公网参考图 URL，可重复（≤5）")
    s.add_argument("--desc", default="", help="俄语产品描述/卖点（注入提示词）")
    s.add_argument("--point", action="append", default=[], help="商品卖点，可重复（≤10）")
    s.add_argument("--apply", action="store_true", help="真正提交（会扣积分）")
    s.set_defaults(func=cmd_generate)

    s = sub.add_parser("polish", help="卖点俄语润色（默认只预览）")
    s.add_argument("--tenant", default=None)
    s.add_argument("--text", action="append", required=True, help="原始卖点（可中文），可重复 ≤20")
    s.add_argument("--platform", default="ozon")
    s.add_argument("--tone", default=None)
    s.add_argument("--category", default=None, help="商品类目，润色更准")
    s.add_argument("--max-suggestions", type=int, default=None, help="候选条数 1-10")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=cmd_polish)

    s = sub.add_parser("download", help="下载托管图片到本地")
    s.add_argument("url", nargs="+")
    s.add_argument("--dir", default="./spe-images")
    s.set_defaults(func=cmd_download)

    # --- 采集箱套图 ---
    s = sub.add_parser("batch-start", help="提交采集箱套图批次（默认只预览）")
    s.add_argument("--tenant", default=None)
    s.add_argument("--draft", type=int, required=True, help="source_product_draft id")
    s.add_argument("--count", type=int, default=1, help="每种类型生成几张")
    s.add_argument("--type", action="append", required=True)
    s.add_argument("--ref", action="append", default=[], help="参考图 URL")
    s.add_argument("--point", action="append", default=[])
    s.add_argument("--desc", default="")
    s.add_argument("--suite-style", default=None)
    s.add_argument("--main-type", default=None)
    s.add_argument("--variant-offer-id", default=None)
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=cmd_batch_start)

    s = sub.add_parser("batch-status", help="查草稿生图进度")
    s.add_argument("--tenant", default=None)
    s.add_argument("--draft", type=int, required=True)
    s.set_defaults(func=cmd_batch_status)

    s = sub.add_parser("batch-history", help="列套图历史批次")
    s.add_argument("--tenant", default=None)
    s.add_argument("--draft", type=int, required=True)
    s.set_defaults(func=cmd_batch_history)

    s = sub.add_parser("batch-zip", help="下载套图 ZIP（可按批次）")
    s.add_argument("--tenant", default=None)
    s.add_argument("--draft", type=int, required=True)
    s.add_argument("--task-uuid", default=None)
    s.add_argument("--out", default="./spe-images/suite.zip")
    s.set_defaults(func=cmd_batch_zip)

    s = sub.add_parser("batch-select", help="更新生成图选中状态（上架只用选中的）")
    s.add_argument("--tenant", default=None)
    s.add_argument("--draft", type=int, required=True)
    s.add_argument("--ids", nargs="+", required=True)
    s.set_defaults(func=cmd_batch_select)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
