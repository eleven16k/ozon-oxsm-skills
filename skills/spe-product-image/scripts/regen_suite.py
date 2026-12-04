#!/usr/bin/env python3
"""
给 Ozon 已上架商品重新生成套图并上传（卖点图排第一）。

流程（复用 spe-product-image 技能的能力）：
  1. 用 Ozon API 取商品现有图片（作为参考图）
  2. 调 SPE /api/v1/ai/image/generate-hosted 生成套图，imageTypes 顺序即出图顺序
     （selling_point=旧版卖点图 → white_bg=白底图 → lifestyle=场景图）
  3. 调 Ozon /v2/product/pictures/import 上传（全量替换语义，images[0]=主图）

用法：
  python3 scripts/regen_suite.py --store MANTUN4 --prefix 602632318489- --apply
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import spe_image as S          # noqa: E402
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "ozon-price-ops" / "scripts"))
import ozon_price_ops as P     # noqa: E402

# 套图板块顺序：卖点图必须第一（= 上架主图）
TYPES = ["selling_point", "white_bg", "lifestyle"]

SELLING_POINTS = [
    "Беспроводной фен с литиевым аккумулятором — работает без провода",
    "Холодный и горячий воздух в одном устройстве",
    "Мощность 300 Вт — быстрая сушка",
    "Лёгкий корпус 1,55 кг — удобно держать в руке",
    "В комплекте зарядная база, зарядное устройство и концентратор воздуха",
]

DESC_BASE = ("Aorisse — беспроводной фен с литиевым аккумулятором, холодный/горячий воздух, 300 Вт. "
             "Корпус navy/золотой/белый, вес 1,55 кг, размеры 10,2×34,5×10,2 см. "
             "Комплект: фен, зарядная база, зарядное устройство, концентратор воздуха. "
             "Товар для российского рынка: все надписи на карточке — на русском языке, "
             "без китайского текста, без логотипов и водяных знаков.")


def fetch_products(st, prefix):
    """全量扫 /v4/product/info/attributes，按 offer_id 前缀挑出目标商品。"""
    offers = []
    offset = 0
    while True:
        rr = P.api_post(st.client_id, st.api_key, "/v4/product/info/attributes",
                        {"filter": {"visibility": "ALL"}, "limit": 1000, "offset": offset})
        items = rr.get("result") or []
        if not items:
            break
        offers.extend([a for a in items if (a.get("offer_id") or "").startswith(prefix)])
        offset += 1000
        if len(items) < 1000:
            break
    return offers


def generate_for_product(token, prod):
    refs = []
    if prod.get("primary_image"):
        refs.append(prod["primary_image"])
    refs.extend(prod.get("images") or [])
    refs = list(dict.fromkeys(refs))[:5]
    desc = DESC_BASE
    color = "золотой" if "золотой" in (prod.get("name") or "") else (
        "синий" if "синий" in (prod.get("name") or "") else "белый")
    desc = f"{desc} Цвет товара: {color}."
    body = {
        "referenceImageUrls": refs,
        "imageTypes": TYPES,
        "additionalDescription": desc,
        "sellingPoints": SELLING_POINTS,
    }
    print(f"  参考图 {len(refs)} 张，类型顺序 {TYPES}（卖点图第一）", flush=True)
    r = S.api("POST", "/api/v1/ai/image/generate-hosted", auth, body, timeout=1200)
    if not r.get("success"):
        raise RuntimeError(f"生成失败: {r.get('error')}")
    urls = r.get("data") or []
    if len(urls) != len(TYPES):
        raise RuntimeError(f"返回 {len(urls)} 张图，期望 {len(TYPES)} 张")
    for t, u in zip(TYPES, urls):
        print(f"    {S.IMAGE_TYPES.get(t, t):<10} {u}", flush=True)
    return urls


def upload_to_ozon(st, offer_id, urls):
    images = list(urls)  # 卖点图第一 → 主图
    primary = images[0]
    body = {"items": [{"offer_id": offer_id, "primary_image": primary, "images": images}]}
    r = P.api_post(st.client_id, st.api_key, "/v2/product/pictures/import", body)
    return r


def main():
    ap = argparse.ArgumentParser(description="给已上架 Ozon 商品重新生成套图并上传")
    ap.add_argument("--store", required=True, help="SPE 店铺名，如 MANTUN4")
    ap.add_argument("--prefix", required=True, help="offer_id 前缀")
    ap.add_argument("--tenant", default="1")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    st = P.resolve_store(args.store)
    auth = S.resolve_auth(int(args.tenant))
    bal_before = S.credit_balance(auth)
    print(f"店铺 {st.store_name} (client {st.client_id}) | 租户 {args.tenant} 余额 {bal_before} 厘")

    prods = fetch_products(st, args.prefix)
    print(f"\n命中 offer_id 前缀 '{args.prefix}' 的商品: {len(prods)}")
    for p in prods:
        print(f"  {p['offer_id']}  现有图 {len(p.get('images') or []) + 1} 张  {p.get('name')}")

    if not prods:
        return
    est_li = len(prods) * len(TYPES) * S.LI_PER_IMAGE
    print(f"\n预计消耗: {len(prods)} 商品 × {len(TYPES)} 图 × {S.LI_PER_IMAGE} 厘 = {est_li} 厘"
          f"（= {est_li // S.LI_PER_CREDIT} 积分）")
    if not args.apply:
        print("\n这是方案预览。加 --apply 才会真正生成并上传（会扣积分 + 改 Ozon 商品图）。")
        return

    result = {}
    for p in prods:
        print(f"\n=== 生成 {p['offer_id']} ===", flush=True)
        urls = generate_for_product(token, p)
        result[p["offer_id"]] = urls

    bal_mid = S.credit_balance(auth)
    print(f"\n生成完成，消耗 {bal_before - bal_mid} 厘")

    print("\n=== 上传 Ozon（卖点图作为主图，全量替换）===")
    for p in prods:
        urls = result[p["offer_id"]]
        r = upload_to_ozon(st, p["offer_id"], urls)
        print(f"  {p['offer_id']}: {json.dumps(r, ensure_ascii=False)[:200]}")

    bal_after = S.credit_balance(auth)
    print(f"\n本次实际消耗: {bal_before - bal_after} 厘（= {(bal_before - bal_after) // S.LI_PER_CREDIT} 积分）")
    print(f"余额: {bal_before} → {bal_after} 厘")
    path = S.save_run(f"regen-suite-{st.store_name}-{args.prefix}",
                      {"products": result, "spent_li": bal_before - bal_after})
    print(f"记录已存: {path}")


if __name__ == "__main__":
    main()
