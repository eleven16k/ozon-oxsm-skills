#!/usr/bin/env python3
"""
AI 套图（商品图工坊）流程 —— 与 SPE「货源 AI 套图 / 素材工作室」同一套后端能力，
但**不需要进采集箱**：

  输入（任选其一）
    · 1688 商品链接        → 采集接口拿标题/属性/图片
    · Ozon 商品链接/货号   → Ozon API 拿标题/图片（需 --store 指定店铺）
    · 本地商品图           → /api/v1/studio/uploads 托管成公网 URL
  流程（与货源/AI 套图一致）
    分析（analyze，LLM 产设计规范）→ 规划（plan：每张图对应哪个板块）→ 用户确认
    → 生成（generate，逐张出图）→ 交付（结果顺序 = 板块顺序，images[0] 即主图）
    → 可选上架 Ozon（/v2/product/pictures/import，images[0] 为主图）

子命令：
  modules    列可选板块（按行业）+ 租户风格锚点
  input      解析输入 → 商品简报 JSON（--out 落盘）
  run        分析 → 规划 → （--apply）生成 → 轮询 → 交付
  status     查任务状态
  publish    把任务结果按顺序上传到已有 Ozon 商品（卖点图放第一）

写操作默认只出方案，--apply 才提交。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import spe_image as S  # noqa: E402

HERE = Path(__file__).parent
PRICE_SKILL = HERE.parent.parent / "ozon-price-ops" / "scripts"
if PRICE_SKILL.exists():
    sys.path.insert(0, str(PRICE_SKILL))
    import ozon_price_ops as P  # noqa: E402
else:
    P = None

TIERS = {
    "standard": {"imageSize": "1k", "quality": "low"},
    "hd": {"imageSize": "2k", "quality": "medium"},
    "uhd": {"imageSize": "4k", "quality": "high"},
}
BRIEF_DIR = S.CACHE_DIR / "briefs"


# ------------------------------------------------------------------ helpers

def multipart_upload(token: str, url: str, files: list[str], field: str = "files") -> dict:
    """multipart/form-data 上传（urllib 手写 multipart，不引第三方依赖）。"""
    boundary = "----zcode" + os.urandom(12).hex()
    body = b""
    for path in files:
        p = Path(path)
        data = p.read_bytes()
        ctype = mimetypes.guess_type(p.name)[0] or "image/jpeg"
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                 f"filename=\"{p.name}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
        body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    })
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} 上传失败: {e.read().decode(errors='replace')[:300]}") from None


def parse_1688(url: str) -> str:
    m = re.search(r"(?:offer/|/)([0-9]{6,})", url)
    if not m:
        raise RuntimeError(f"无法从 1688 链接解析商品 id: {url}")
    return m.group(1)


def parse_ozon(url: str) -> dict:
    """从 Ozon 商品链接里解析 offer_id / product_id / sku。"""
    u = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(u.query)
    out = {}
    for k in ("offer_id", "product_id", "sku"):
        if q.get(k):
            out[k] = q[k][0]
    if not out:
        m = re.search(r"-(\d{5,})/?(?:$|[?#])", u.path)
        if m:
            out["product_id"] = m.group(1)
    if not out:
        raise RuntimeError(f"无法从 Ozon 链接解析商品标识: {url}（可用 ?offer_id=xxx）")
    return out


UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def scrape_1688_page(item_id: str) -> dict:
    """直接抓 1688 商品页（无需登录）：取标题 + 全尺寸主图 URL。

    SPE 的采集接口（collect/sku）在没有插件会话时只返回「请升级插件」的空壳记录，
    所以链接直连时用页面抓取兜底 —— alicdn 图床是公网可直接下载的。
    必须用 curl 取：1688 对 urllib 这类非浏览器客户端只回 2KB 的反爬页，curl 带浏览器
    头能拿到完整 HTML。
    """
    url = f"https://detail.1688.com/offer/{item_id}.html"
    html = subprocess.run(
        ["curl", "-sL", "-m", "45", "-A", UA, url], capture_output=True, text=True,
        timeout=60).stdout
    title = ""
    for pat in (r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"',
                r"<title>([^<]+)</title>",
                r'"title":"([^"]{4,120})"'):
        m = re.search(pat, html)
        if m:
            title = m.group(1).strip()
            if title:
                break
    title = re.sub(r"\s*-\s*阿里巴巴\s*$", "", title)
    images = []
    for u in re.findall(r"https?://cbu01\.alicdn\.com/img/ibank/[^\"'\\\s]+?\.(?:jpg|png|jpeg)", html):
        if re.search(r"\.(220x220|310x310|60x60|search|summ|avatar)\.", u):
            continue
        if u not in images:
            images.append(u)
    return {"title": title, "images": images}


def collect_1688(token: str, item_id: str) -> dict:
    brief = None
    try:
        r = S.api("POST", "/api/v1/products/collect/sku", token, {"skus": [item_id]})
        items = r if isinstance(r, list) else (r.get("data") if isinstance(r.get("data"), list) else [])
        if items:
            p = items[0]
            images = []
            if p.get("mainImage"):
                images.append(p["mainImage"])
            raw = p.get("images")
            if isinstance(raw, str) and raw.strip():
                try:
                    for u in json.loads(raw):
                        if isinstance(u, str) and u not in images:
                            images.append(u)
                except json.JSONDecodeError:
                    images.extend([u for u in raw.split(",") if u and u not in images])
            if images:
                brief = {
                    "source": "1688",
                    "itemId": item_id,
                    "productName": p.get("name") or "",
                    "category": " ".join(x for x in (p.get("category1"), p.get("category2"),
                                                   p.get("category3")) if x),
                    "sellingPoints": p.get("description") or "",
                    "attributes": p.get("attributes") or "",
                    "priceCny": p.get("avgPriceCny"),
                    "refImages": [{"url": u, "mime": "image/jpeg"} for u in images[:9]],
                    "url": p.get("url") or "",
                    "collectedBy": "SPE 采集接口",
                }
    except Exception as e:
        print(f"  （采集接口不可用，改为抓页面：{str(e)[:80]}）")
    if brief:
        return brief
    page = scrape_1688_page(item_id)
    if not page["images"]:
        raise RuntimeError(
            f"1688 商品 {item_id} 直采失败（采集接口返回空壳 + 1688 页面反爬/限流）。\n"
            "可行替代：\n"
            "  ① Chrome 插件采集该链接 → 进采集箱 → 走货源 AI 套图"
            "（spe_image.py batch-start --draft <货源id>）\n"
            "  ② 把 1688 商品图存到本地 → input <图片路径...> 上传\n"
            "  ③ 已上架的 Ozon 商品 → input <ozon链接> --store <店铺>")
    return {
        "source": "1688",
        "itemId": item_id,
        "productName": page["title"],
        "category": "",
        "sellingPoints": "",
        "attributes": "",
        "refImages": [{"url": u, "mime": "image/jpeg"} for u in page["images"][:9]],
        "url": f"https://detail.1688.com/offer/{item_id}.html",
        "collectedBy": "1688 页面抓取",
    }


def collect_ozon(token: str, store_ref: str, ident: dict) -> dict:
    if P is None:
        raise RuntimeError("需要 ozon-price-ops 技能（同仓库 .agents/skills/ozon-price-ops）")
    st = P.resolve_store(store_ref)
    filter_ = {k: [v] for k, v in ident.items()}
    r = P.api_post(st.client_id, st.api_key, "/v4/product/info/attributes",
                   {"filter": filter_, "visibility": "ALL", "limit": 100})
    items = r.get("result") or []
    if not items:
        raise RuntimeError(f"在店铺 {store_ref} 没找到商品 {ident}")
    it = items[0]
    images = []
    if it.get("primary_image"):
        images.append(it["primary_image"])
    images.extend([u for u in (it.get("images") or []) if u not in images])
    attrs = []
    for a in it.get("attributes") or []:
        vals = a.get("values") or []
        txt = " ".join(str(v.get("value") or v.get("text") or "") for v in vals).strip()
        if txt:
            attrs.append(f"{a.get('id')}: {txt}"[:200])
    return {
        "source": "ozon",
        "store": st.store_name,
        "clientId": st.client_id,
        "offerId": it.get("offer_id"),
        "productId": it.get("id"),
        "productName": it.get("name") or "",
        "category": "",
        "sellingPoints": "",
        "attributes": "\n".join(attrs[:40]),
        "refImages": [{"url": u, "mime": "image/jpeg"} for u in images[:9]],
        "url": "",
    }


def collect_upload(token: str, files: list[str]) -> dict:
    r = multipart_upload(token, f"{S.SPE_BASE}/api/v1/studio/uploads", files)
    imgs = r.get("images") or []
    if not imgs:
        raise RuntimeError(f"上传失败: {json.dumps(r, ensure_ascii=False)[:200]}")
    return {
        "source": "upload",
        "productName": Path(files[0]).stem,
        "category": "",
        "sellingPoints": "",
        "attributes": "",
        "refImages": [{"url": i.get("url"), "mime": i.get("mime") or "image/jpeg"} for i in imgs],
        "url": "",
    }


# ------------------------------------------------------------------ commands

def cmd_modules(args):
    auth = S.resolve_auth(args.tenant)
    prof = S.api("GET", "/api/v1/studio/tenant-profile", auth)
    industry = args.industry or prof.get("industry") or "general"
    mods = S.api("GET", f"/api/v1/studio/modules?industry={industry}", auth)
    print(f"行业: {industry} | 租户风格: {prof.get('brandName') or '-'}")
    styles = prof.get("styles") or []
    if styles:
        print("风格锚点:")
        for s in styles:
            print(f"  {s.get('key'):<20} {s.get('name')}")
    print(f"\n可选板块（modules 传 key）：")
    for m in mods.get("modules") or []:
        print(f"  {m.get('key'):<20} {m.get('name')}")
    print("\n不传 modules 时，服务端按行业顺序智能推荐前 N 个板块（N=count）。")
    print("注意：出图时的行业取【租户画像】的行业（管理面设置），--industry 只是预览；"
          "租户画像行业与商品不符时，建议改用直生成路径（spe_image.py generate --type ...）。")


def cmd_input(args):
    auth = S.resolve_auth(args.tenant)
    src = args.source[0]
    if src.startswith("http") and "1688" in src:
        brief = collect_1688(token, parse_1688(src))
    elif src.startswith("http") and "ozon" in src:
        if not args.store:
            raise RuntimeError("Ozon 链接需要 --store 指定店铺（如 MANTUN4）")
        brief = collect_ozon(token, args.store, parse_ozon(src))
    elif src.startswith("http"):
        raise RuntimeError(f"不支持的链接: {src}（支持 1688 / Ozon）")
    else:
        files = [f for f in args.source if not f.startswith("http")]
        brief = collect_upload(token, files)
    if args.ref:
        brief["refImages"] = [{"url": u, "mime": "image/jpeg"} for u in args.ref][:9]
        brief["source"] = brief.get("source", "") + "+ref"
    if args.name:
        brief["productName"] = args.name
    if args.points:
        brief["sellingPoints"] = args.points
    if args.category:
        brief["category"] = args.category
    BRIEF_DIR.mkdir(parents=True, exist_ok=True)
    out = Path(args.out) if args.out else BRIEF_DIR / f"{int(time.time())}-{brief['source']}.json"
    out.write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"来源: {brief['source']} | 商品: {brief.get('productName')}")
    print(f"参考图 {len(brief['refImages'])} 张:")
    for i in brief["refImages"]:
        print("  ", i["url"])
    print(f"\n简报已存: {out}")


def cmd_run(args):
    auth = S.resolve_auth(args.tenant)
    brief = json.loads(Path(args.brief).read_text())
    tier = TIERS[args.tier]
    modules = [m for m in (args.modules or "").split(",") if m]
    req = {
        "productName": brief.get("productName") or "未命名商品",
        "category": brief.get("category") or None,
        "sellingPoints": brief.get("sellingPoints") or None,
        "productProfile": brief.get("attributes") or None,
        "refImages": brief["refImages"],
        "platform": "ozon",
        "language": "ru",
        "expert": args.expert,
        "ratio": "3:4",
        "imageSize": tier["imageSize"],
        "quality": tier["quality"],
        "count": args.count,
        "modules": modules,
    }
    if args.style_key:
        req["styleKey"] = args.style_key
    unit_li = S.price_per_image_li(auth)
    # Studio 通路：参考图费按【每张】收（refImageTotalCost = n × 350），与采集箱口径不同
    est_li = args.count * unit_li + S.LI_PER_REF * len(brief["refImages"])
    bal = S.credit_balance(token)
    print(f"商品: {req['productName']}")
    print(f"参考图 {len(req['refImages'])} 张 | 板块 {modules or '智能推荐'} | {args.count} 张 | "
          f"{tier['imageSize']}/{tier['quality']}")
    print(f"预计消耗: {est_li} 厘（= {est_li // S.LI_PER_CREDIT} 积分）| 余额 {bal} 厘")
    if not args.apply:
        print("\n这是方案预览。加 --apply 才会提交（分析免费，生成扣积分）。")
        return
    r = S.api("POST", "/api/v1/studio/jobs/analyze", auth, req)
    task = r.get("taskUuid")
    print(f"\n已提交分析: {task}")
    job = poll_job(auth, task, until=("PLAN_READY", "FAILED"), timeout=args.timeout)
    if job.get("status") == "FAILED":
        print("分析失败:", job.get("errorMessage"), file=sys.stderr)
        sys.exit(1)
    plan = job.get("plan") or {}
    print("\n规划（板块 → 每张图）：")
    for i, im in enumerate(plan.get("images") or []):
        print(f"  {i+1}. [{im.get('key')}] {im.get('title')} — {(im.get('description') or '')[:70]}")
    print(f"\n板块顺序即上架顺序：第 1 张是主图。")
    if not args.generate:
        print("（未加 --generate：只分析到规划这一步。确认后加 --generate 提交生成）")
        print(f"继续: python3 scripts/studio_suite.py run --brief {args.brief} "
              f"--modules {args.modules or ''} --count {args.count} --tier {args.tier} "
              f"--tenant {args.tenant} --apply --generate --task-uuid {task}")
        return
    S.api("POST", f"/api/v1/studio/jobs/{task}/generate", auth, None)
    print("\n生成中…")
    job = poll_job(auth, task, until=("DONE", "FAILED"), timeout=args.timeout * 3)
    results = job.get("results") or []
    print(f"\n完成（{job.get('status')}）:")
    ok = []
    for r_ in results:
        st = r_.get("status")
        print(f"  [{st}] {r_.get('title')}  {r_.get('url') or r_.get('error')}")
        if st == "DONE":
            ok.append(r_["url"])
    bal_after = S.credit_balance(auth)
    print(f"\n本次实际消耗: {bal - bal_after} 厘（= {(bal - bal_after) // S.LI_PER_CREDIT} 积分）")
    path = S.save_run(f"studio-suite-{task}", {"task": task, "results": results, "brief": brief})
    print(f"记录已存: {path}")


def poll_job(auth, task: str, until=("PLAN_READY", "FAILED"), timeout: int = 900):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        job = S.api("GET", f"/api/v1/studio/jobs/{task}", auth)
        st = job.get("status")
        if st != last:
            print(f"  [{st}] {job.get('stageText') or ''}", flush=True)
            last = st
        if st in until:
            return job
        time.sleep(8)
    raise RuntimeError(f"任务 {task} 超时（{timeout}s）")


def cmd_status(args):
    auth = S.resolve_auth(args.tenant)
    job = S.api("GET", f"/api/v1/studio/jobs/{args.task_uuid}", token)
    print(json.dumps(job, ensure_ascii=False, indent=2)[:3000])


def cmd_publish(args):
    if P is None:
        raise RuntimeError("需要 ozon-price-ops 技能")
    auth = S.resolve_auth(args.tenant)
    job = S.api("GET", f"/api/v1/studio/jobs/{args.task_uuid}", token)
    results = [r for r in (job.get("results") or []) if r.get("status") == "DONE"]
    if not results:
        raise RuntimeError("任务没有成功的图")
    urls = [r["url"] for r in results]
    st = P.resolve_store(args.store)
    print(f"店铺 {st.store_name} | 商品 {args.offer}")
    print(f"上传顺序（images[0]=主图）：")
    for i, (r, u) in enumerate(zip(results, urls)):
        print(f"  {i+1}. {r.get('title')}  {u}")
    body = {"items": [{"offer_id": args.offer, "primary_image": urls[0], "images": urls}]}
    if not args.apply:
        print("\n这是方案预览。加 --apply 才真正上传到 Ozon（全量替换商品图）。")
        return
    resp = P.api_post(st.client_id, st.api_key, "/v2/product/pictures/import", body)
    print(f"\nOzon 已受理: {json.dumps(resp, ensure_ascii=False)}")
    print("Ozon 异步拉图，数分钟后达卡；图片过大时可能被拉取超时（建议先压到 <1.5MB）。")


def main():
    ap = argparse.ArgumentParser(description="SPE AI 套图：链接/上传 → 选板块 → 生成 → 上架")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("modules", help="列可选板块与风格锚点")
    p.add_argument("--tenant", type=int, default=1)
    p.add_argument("--industry", default=None)
    p.set_defaults(func=cmd_modules)

    p = sub.add_parser("input", help="解析输入 → 商品简报")
    p.add_argument("source", nargs="+", help="1688 链接 / Ozon 链接 / 本地图片")
    p.add_argument("--tenant", type=int, default=1)
    p.add_argument("--store", default=None, help="Ozon 链接用：店铺名")
    p.add_argument("--name", default=None)
    p.add_argument("--points", default=None, help="卖点（俄语最佳）")
    p.add_argument("--category", default=None)
    p.add_argument("--ref", action="append", default=None,
                   help="直接指定参考图 URL（可重复）；与链接/上传并存时以此为准")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_input)

    p = sub.add_parser("run", help="分析 → 规划 → 生成")
    p.add_argument("--brief", required=True)
    p.add_argument("--tenant", type=int, default=1)
    p.add_argument("--modules", default="", help="板块 key，逗号分隔；空=智能推荐")
    p.add_argument("--count", type=int, default=4)
    p.add_argument("--tier", default="standard", choices=list(TIERS))
    p.add_argument("--style-key", default=None)
    p.add_argument("--expert", action="store_true")
    p.add_argument("--timeout", type=int, default=900)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--generate", action="store_true", help="规划后直接出图")
    p.add_argument("--task-uuid", default=None, help="复用已有分析任务")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("status", help="查任务")
    p.add_argument("task_uuid")
    p.add_argument("--tenant", type=int, default=1)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("publish", help="结果按顺序上传到已有 Ozon 商品")
    p.add_argument("--task-uuid", required=True)
    p.add_argument("--offer", required=True)
    p.add_argument("--store", required=True)
    p.add_argument("--tenant", type=int, default=1)
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_publish)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
